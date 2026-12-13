"""RU: Пакетный запуск заданий. EN: Batch job execution (memory only)."""
import argparse
import asyncio
import math
import sys
from collections import deque
from dataclasses import asdict
from pathlib import Path

from school_lab.analysis_process import ProcessAnalysis, analyzer_config_hash
from school_lab.assignments import parse_assignments
from school_lab.errors import SubmissionError
from school_lab.job_runner import AsyncJobRunner, QueueCapacityError
from school_lab.jobs import JobStatus, create_job
from school_lab.models import AnalysisContext
from school_lab.repository import InMemorySubmissionRepository
from school_lab.serialization import canonical_json, submission_hash
from school_lab.service import accept_submission
from school_lab.validation import decode_json, parse_submission


def execution_record(execution):
    job = asdict(execution.job)
    job["status"] = execution.job.status.value
    for key in ("created_at", "updated_at", "started_at", "finished_at"):
        if job[key] is not None:
            job[key] = job[key].isoformat()
    return {"job": job, "error_code": execution.error_code,
            "report": asdict(execution.result) if execution.result is not None else None}


async def run_batch(args, lines, output, context):
    repository = InMemorySubmissionRepository()
    counts = {"accepted": 0, "duplicate": 0, "jobs": 0, "succeeded": 0, "errors": 0}
    pending = deque()
    async with AsyncJobRunner(concurrency_limit=args.concurrency,
                              queue_limit=args.queue_limit) as runner:
        async def save_oldest():
            result = await runner.wait(pending.popleft())
            output.write(canonical_json(execution_record(result)) + "\n")
            if result.job.status is JobStatus.SUCCEEDED:
                counts["succeeded"] += 1
            else:
                counts["errors"] += 1

        for number, line in enumerate(lines, 1):
            try:
                submission = parse_submission(decode_json(line))
                if submission.assignment_id != context.assignment.assignment_id:
                    raise SubmissionError("assignment_mismatch", "assignment_id", "Wrong assignment")
                stored, duplicate = accept_submission(submission, repository)
            except SubmissionError as error:
                counts["errors"] += 1
                print(f"Line {number}: {error.code}, field={error.field}", file=sys.stderr)
                continue
            if duplicate:
                counts["duplicate"] += 1
                continue
            counts["accepted"] += 1
            for analyzer_id in dict.fromkeys(args.analyzer):
                job = create_job(stored.submission_id, submission_hash(stored),
                                 analyzer_id, analyzer_config_hash(analyzer_id, context))
                operation = ProcessAnalysis(stored, context, analyzer_id)
                # RU: При полной очереди ждём результат, затем повторяем постановку.
                # EN: Apply backpressure: wait for a result before retrying a full queue.
                while True:
                    try:
                        runner.enqueue(job, operation, timeout=args.timeout)
                        break
                    except QueueCapacityError:
                        await save_oldest()
                pending.append(job.job_id)
                counts["jobs"] += 1
        while pending:
            await save_oldest()
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description="Задания анализа / Analysis jobs")
    parser.add_argument("path", type=Path)
    parser.add_argument("--assignments", type=Path, required=True)
    parser.add_argument("--assignment-id", required=True)
    parser.add_argument("--analyzer", action="append", required=True,
                        choices=("length", "template", "ai_declaration"))
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--queue-limit", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.concurrency < 1 or args.queue_limit < 1:
        parser.error("Concurrency and queue limit must be positive")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("Timeout must be finite and positive")
    try:
        catalog = parse_assignments(decode_json(args.assignments.read_text(encoding="utf-8")))
        if args.assignment_id not in catalog:
            raise SubmissionError("unknown_assignment", "assignment_id", "Unknown assignment")
        context = AnalysisContext(catalog[args.assignment_id])
        # RU: Режим x запрещает перезапись существующего результата.
        # EN: Mode x prevents overwriting an existing result file.
        with args.path.open(encoding="utf-8") as lines:
            with args.output.open("x", encoding="utf-8") as output:
                counts = asyncio.run(run_batch(args, lines, output, context))
    except (OSError, UnicodeError, SubmissionError) as error:
        print(f"File/configuration error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted; active child processes have been stopped.", file=sys.stderr)
        return 130
    print(canonical_json(counts))
    return 1 if counts["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
