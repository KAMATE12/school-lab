"""RU: CLI заданий с хранением SQLite. EN: SQLite-backed jobs CLI."""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from school_lab.analysis_process import analyzer_config_hash
from school_lab.analysis_service import ANALYZER_FACTORIES, analyze_submission
from school_lab.assignments import parse_assignments
from school_lab.errors import SubmissionError
from school_lab.jobs import JobStatus, create_job
from school_lab.models import AnalysisContext
from school_lab.serialization import canonical_json, submission_hash
from school_lab.sqlite_jobs import SQLiteJobRepository
from school_lab.reliability import RetryPolicy, is_transient, safe_log_record
from school_lab.validation import decode_json, parse_submission


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Persistent analysis jobs / Задания SQLite")
    parser.add_argument("--database", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit", help="Validate and store one JSON submission")
    submit.add_argument("path", type=Path)
    analyze = commands.add_parser("analyze", help="Run and persist one analyzer result")
    analyze.add_argument("submission_id")
    analyze.add_argument("--assignments", type=Path, required=True)
    analyze.add_argument("--assignment-id", required=True)
    analyze.add_argument("--analyzer", choices=("length", "template", "ai_declaration"), required=True)
    analyze.add_argument("--idempotency-key", required=True)
    analyze.add_argument("--max-attempts", type=int, default=3)
    analyze.add_argument("--base-delay", type=float, default=0.05)
    analyze.add_argument("--max-delay", type=float, default=1.0)
    status = commands.add_parser("status", help="Show a stored job")
    status.add_argument("job_id")
    report = commands.add_parser("report", help="Show the report stored for a job")
    report.add_argument("job_id")
    decision = commands.add_parser("decision", help="Record a teacher review decision")
    decision.add_argument("job_id")
    decision.add_argument("--teacher-id", required=True)
    decision.add_argument("--outcome", choices=("no_issue", "needs_clarification", "policy_violation"), required=True)
    decision.add_argument("--rationale", default="")
    student_report = commands.add_parser("student-report", help="Read a student's own report")
    student_report.add_argument("job_id")
    student_report.add_argument("--student-id", required=True)
    commands.add_parser("diagnostics", help="Show stored job and attempt diagnostics")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        with SQLiteJobRepository(args.database) as repository:
            # RU: После аварийного завершения помечаем незавершённые задания.
            # EN: Mark unfinished jobs found after a process restart.
            repository.recover_interrupted()
            if args.command == "submit":
                accepted = duplicates = errors = 0
                for number, line in enumerate(args.path.read_text(encoding="utf-8-sig").splitlines(), 1):
                    if not line.strip():
                        continue
                    try:
                        submission = parse_submission(decode_json(line))
                        created = repository.add_submission(submission)
                        accepted += int(created)
                        duplicates += int(not created)
                    except SubmissionError as error:
                        errors += 1
                        print(f"Line {number}: {error.code}, field={error.field}: {error.message}",
                              file=sys.stderr)
                print(canonical_json({"accepted": accepted, "duplicate": duplicates,
                                      "errors": errors}))
                return 1 if errors else 0

            if args.command == "analyze":
                policy = RetryPolicy(args.max_attempts, args.base_delay, args.max_delay)
                submission = repository.get_submission(args.submission_id)
                if submission is None:
                    raise SubmissionError("not_found", "submission_id", "Submission not found")
                catalog = parse_assignments(decode_json(args.assignments.read_text(encoding="utf-8-sig")))
                assignment = catalog.get(args.assignment_id)
                if assignment is None or submission.assignment_id != args.assignment_id:
                    raise SubmissionError("assignment_mismatch", "assignment_id", "Assignment does not match")
                context = AnalysisContext(assignment)
                config_hash = analyzer_config_hash(args.analyzer, context)
                attempt = repository.next_attempt_no(submission.submission_id, args.analyzer, config_hash)
                job = create_job(submission.submission_id, submission_hash(submission),
                                 args.analyzer, config_hash, attempt_no=attempt)
                job, duplicate = repository.enqueue(submission, job, args.idempotency_key)
                if duplicate:
                    print(canonical_json({"job_id": job.job_id, "status": job.status.value,
                                          "duplicate": True}))
                    return 0
                repository.mark_running(job.job_id)
                analyzer_version = ANALYZER_FACTORIES[args.analyzer]().analyzer_version
                correlation_id = str(uuid4())
                for attempt_no in range(1, policy.max_attempts + 1):
                    repository.start_attempt(job.job_id, attempt_no, correlation_id, analyzer_version)
                    start = time.perf_counter()
                    print(safe_log_record(correlation_id=correlation_id, job_id=job.job_id,
                                          attempt_no=attempt_no, status="running", duration_ms=0.0,
                                          error_code=None, analyzer_version=analyzer_version), file=sys.stderr)
                    try:
                        result = analyze_submission(submission, context, args.analyzer)
                        duration_ms = (time.perf_counter() - start) * 1000
                        finished = repository.save_success(
                            job.job_id, result, attempt_no, duration_ms
                        )
                        print(safe_log_record(correlation_id=correlation_id, job_id=job.job_id,
                                              attempt_no=attempt_no, status="succeeded", duration_ms=round(duration_ms, 3),
                                              error_code=None, analyzer_version=analyzer_version), file=sys.stderr)
                        print(canonical_json({"job_id": finished.job_id, "status": finished.status.value,
                                              "report_id": result.report_id, "duplicate": False}))
                        return 0
                    except SubmissionError as error:
                        duration_ms = (time.perf_counter() - start) * 1000
                        repository.finish_attempt(job.job_id, attempt_no, "failed", duration_ms, error.code)
                        retrying = is_transient(error) and attempt_no < policy.max_attempts
                        print(safe_log_record(correlation_id=correlation_id, job_id=job.job_id,
                                              attempt_no=attempt_no, status="retrying" if retrying else "failed",
                                              duration_ms=round(duration_ms, 3), error_code=error.code,
                                              analyzer_version=analyzer_version), file=sys.stderr)
                        if retrying:
                            delay = policy.delay_for(attempt_no, random.random())
                            time.sleep(delay)
                            continue
                        failed = repository.save_failure(job.job_id, error.code)
                        print(canonical_json({"job_id": failed.job_id, "status": failed.status.value,
                                              "error_code": error.code}), file=sys.stderr)
                        return 1

            if args.command == "status":
                job = repository.get_job(args.job_id)
                if job is None:
                    raise SubmissionError("not_found", "job_id", "Job not found")
                job_data = asdict(job)
                job_data["status"] = job.status.value
                for field in ("created_at", "updated_at", "started_at", "finished_at"):
                    if job_data[field] is not None:
                        job_data[field] = job_data[field].isoformat()
                print(canonical_json({"job": job_data,
                                      "error_code": repository.error_code(args.job_id)}))
                return 0

            if args.command == "report":
                report = repository.get_report(args.job_id)
                if report is None:
                    raise SubmissionError("not_found", "report", "Report not found for this job")
                print(canonical_json({"report": json.loads(_jsonable_report(report)),
                                      "teacher_decisions": [asdict(item) for item in
                                                            repository.decisions_for_report(report.report_id)]}))
                return 0

            if args.command == "student-report":
                report, decisions = repository.get_student_report(args.job_id, args.student_id)
                print(canonical_json({"report": json.loads(_jsonable_report(report)),
                                      "teacher_decisions": [asdict(item) for item in decisions]}))
                return 0

            if args.command == "decision":
                report = repository.get_report(args.job_id)
                if report is None:
                    raise SubmissionError("not_found", "report", "Report not found for this job")
                decision = repository.record_teacher_decision(
                    report.report_id, args.teacher_id, args.outcome, args.rationale
                )
                print(canonical_json(asdict(decision)))
                return 0

            if args.command == "diagnostics":
                print(canonical_json(repository.diagnostic_summary()))
                return 0

    except SubmissionError as error:
        print(canonical_json({"error_code": error.code, "field": error.field,
                              "message": error.message}), file=sys.stderr)
        return 1
    except (OSError, ValueError, json.JSONDecodeError, KeyError) as error:
        print(canonical_json({"error_code": "cli_error", "message": str(error)}), file=sys.stderr)
        return 2
    return 0


def _jsonable_report(report) -> str:
    data = asdict(report)
    return canonical_json(data)


if __name__ == "__main__":
    raise SystemExit(main())
