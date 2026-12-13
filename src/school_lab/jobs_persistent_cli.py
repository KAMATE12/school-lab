"""RU: CLI заданий с хранением SQLite. EN: SQLite-backed jobs CLI."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from school_lab.analysis_process import analyzer_config_hash
from school_lab.analysis_service import analyze_submission
from school_lab.assignments import parse_assignments
from school_lab.errors import SubmissionError
from school_lab.jobs import JobStatus, create_job
from school_lab.models import AnalysisContext
from school_lab.serialization import canonical_json, submission_hash
from school_lab.sqlite_jobs import SQLiteJobRepository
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
    status = commands.add_parser("status", help="Show a stored job")
    status.add_argument("job_id")
    report = commands.add_parser("report", help="Show the report stored for a job")
    report.add_argument("job_id")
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
                try:
                    result = analyze_submission(submission, context, args.analyzer)
                    finished = repository.save_success(job.job_id, result)
                    print(canonical_json({"job_id": finished.job_id, "status": finished.status.value,
                                          "report_id": result.report_id, "duplicate": False}))
                    return 0
                except SubmissionError as error:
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
                print(_jsonable_report(report))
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
