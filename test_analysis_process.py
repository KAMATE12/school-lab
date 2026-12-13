import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from school_lab.analysis_process import ProcessAnalysis, analyzer_config_hash, decode_report
from school_lab.analysis_service import analyze_submission
from school_lab.errors import SubmissionError
from school_lab.job_runner import AsyncJobRunner
from school_lab.jobs import JobStatus, create_job
from school_lab.models import AIDeclaration, AnalysisContext, Assignment, Submission
from school_lab.serialization import submission_hash


def example():
    # RU: Используем искусственную работу без исполнения её кода.
    # EN: Use a synthetic submission without executing its source code.
    submission = Submission(1, "process-001", "student-001", "assignment-01",
                            "2026-12-09T00:00:00+00:00", "Explanation", "print(1)",
                            None, AIDeclaration(False, None, None, True))
    context = AnalysisContext(Assignment("assignment-01", "print(1)", ()))
    return submission, context


class AnalysisProcessTests(unittest.IsolatedAsyncioTestCase):
    def job(self, submission, context):
        return create_job(submission.submission_id, submission_hash(submission),
                          "length", analyzer_config_hash("length", context))

    async def test_three_builtin_analyzers_match_direct_results(self):
        submission, context = example()
        for analyzer_id in ("length", "template", "ai_declaration"):
            with self.subTest(analyzer=analyzer_id):
                operation = ProcessAnalysis(submission, context, analyzer_id)
                report = await asyncio.wait_for(operation(), 20)
                direct = analyze_submission(submission, context, analyzer_id)
                self.assertEqual(report.findings, direct.findings)
                self.assertEqual(report.review_required, direct.review_required)
                self.assertEqual(report.config_hash, direct.config_hash)
                self.assertEqual(report.submission_hash, direct.submission_hash)
                self.assertEqual(operation.process.returncode, 0)

    async def test_cancel_hanging_sync_process_reaps_it(self):
        submission, context = example()
        operation = ProcessAnalysis(submission, context, "length", test_mode="hang")
        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            job_id = runner.enqueue(self.job(submission, context), operation, timeout=30)
            await asyncio.wait_for(operation.started.wait(), 15)
            runner.cancel(job_id)
            result = await asyncio.wait_for(runner.wait(job_id), 10)
            self.assertEqual(result.job.status, JobStatus.CANCELLED)
            self.assertIsNotNone(operation.process.returncode)
            self.assertEqual(runner.active_count, 0)

    async def test_timeout_reaps_hanging_sync_process(self):
        submission, context = example()
        operation = ProcessAnalysis(submission, context, "length", test_mode="hang")
        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            job_id = runner.enqueue(self.job(submission, context), operation, timeout=5)
            result = await asyncio.wait_for(runner.wait(job_id), 15)
            self.assertTrue(operation.started.is_set())
            self.assertEqual(result.job.status, JobStatus.TIMED_OUT)
            self.assertIsNotNone(operation.process.returncode)

    async def test_failure_does_not_prevent_next_real_analysis(self):
        submission, context = example()
        bad = ProcessAnalysis(submission, context, "length", test_mode="error")
        good = ProcessAnalysis(submission, context, "length")
        async with AsyncJobRunner(concurrency_limit=1, queue_limit=2) as runner:
            first = runner.enqueue(self.job(submission, context), bad, timeout=30)
            second = runner.enqueue(self.job(submission, context), good, timeout=30)
            self.assertEqual((await runner.wait(first)).error_code, "adapter_error")
            result = await runner.wait(second)
            self.assertEqual(result.job.status, JobStatus.SUCCEEDED)
            self.assertEqual(result.result.submission_id, submission.submission_id)

    async def test_context_exit_stops_hanging_process(self):
        submission, context = example()
        operation = ProcessAnalysis(submission, context, "length", test_mode="hang")
        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            job_id = runner.enqueue(self.job(submission, context), operation, timeout=30)
            await asyncio.wait_for(operation.started.wait(), 15)
        self.assertIsNotNone(operation.process.returncode)
        self.assertEqual(runner.get(job_id).job.status, JobStatus.CANCELLED)
        self.assertEqual(runner.worker_count, 0)

    async def test_parent_rejects_report_with_wrong_configuration(self):
        submission, context = example()
        direct = analyze_submission(submission, context, "length")
        raw = asdict(replace(direct, config_hash="0" * 64))
        with self.assertRaises(SubmissionError) as caught:
            decode_report(raw, submission, context, "length")
        self.assertEqual(caught.exception.code, "invalid_report")


class JobsCliTests(unittest.TestCase):
    def test_batch_continues_after_bad_line_and_preserves_existing_output(self):
        submission, context = example()
        second = replace(submission, submission_id="process-002", student_id="student-002")
        changed = replace(submission, code="print(99)")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "submissions.jsonl"
            source.write_text("\n".join([
                json.dumps(asdict(submission)), json.dumps(asdict(submission)),
                "{broken", json.dumps(asdict(changed)), json.dumps(asdict(second)),
            ]) + "\n", encoding="utf-8")
            catalog = root / "assignments.json"
            catalog.write_text(json.dumps([asdict(context.assignment)]), encoding="utf-8")
            output = root / "jobs.jsonl"
            command = [sys.executable, "-m", "school_lab.jobs_cli", str(source),
                       "--assignments", str(catalog), "--assignment-id", "assignment-01",
                       "--analyzer", "length", "--concurrency", "2", "--queue-limit", "1",
                       "--output", str(output)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout), {
                "accepted": 2, "duplicate": 1, "jobs": 2, "succeeded": 2, "errors": 2})
            records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(records), 2)
            for record in records:
                self.assertEqual(record["job"]["status"], "succeeded")
                self.assertEqual(record["job"]["config_hash"], record["report"]["config_hash"])
                self.assertEqual(record["job"]["submission_hash"], record["report"]["submission_hash"])
            previous = output.read_bytes()
            again = subprocess.run(command, capture_output=True, timeout=60)
            self.assertEqual(again.returncode, 2)
            self.assertEqual(output.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
