"""RU: Проверяем ограниченные повторы и безопасные журналы.
EN: Test bounded retries and safe diagnostic logs.
"""
import json
import unittest

from school_lab.errors import SubmissionError
from school_lab.reliability import RetryPolicy, run_with_retry, safe_log_record


class RetryPolicyTests(unittest.TestCase):
    def test_transient_error_retries_with_injected_jitter(self):
        calls, delays = [], []
        def operation(attempt):
            calls.append(attempt)
            if attempt == 1:
                raise SubmissionError("dependency_unavailable", "service", "temporary")
            return "ok"
        result, attempts = run_with_retry(
            operation, RetryPolicy(3, 1.0, 5.0, 0.2), sleep=delays.append,
            random_value=lambda: 0.5,
        )
        self.assertEqual((result, attempts), ("ok", 2))
        self.assertEqual(calls, [1, 2])
        self.assertEqual(delays, [1.0])

    def test_permanent_error_is_never_retried(self):
        calls = []
        def operation(attempt):
            calls.append(attempt)
            raise SubmissionError("invalid_json", "json", "bad input")
        with self.assertRaises(SubmissionError):
            run_with_retry(operation, RetryPolicy(4), sleep=lambda _: None,
                           random_value=lambda: 0.5)
        self.assertEqual(calls, [1])

    def test_transient_error_stops_at_max_attempts(self):
        calls = []
        def operation(attempt):
            calls.append(attempt)
            raise SubmissionError("database_busy", "db", "busy")
        with self.assertRaises(SubmissionError):
            run_with_retry(operation, RetryPolicy(2, 0, 0), sleep=lambda _: None,
                           random_value=lambda: 0.5)
        self.assertEqual(calls, [1, 2])

    def test_backoff_is_capped_and_jitter_is_reproducible(self):
        policy = RetryPolicy(5, 1.0, 3.0, 0.25)
        self.assertEqual(policy.delay_for(5, 0.5), 3.0)
        self.assertEqual(policy.delay_for(2, 0.0), 1.5)
        self.assertEqual(policy.delay_for(5, 1.0), 3.0)

    def test_log_contains_only_allowed_metadata(self):
        line = safe_log_record(correlation_id="corr-1", job_id="job-1", attempt_no=1,
                               status="failed", duration_ms=4.2, error_code="plugin_error",
                               analyzer_version="1.0")
        self.assertEqual(json.loads(line)["job_id"], "job-1")
        self.assertNotIn("submission code", line)
        with self.assertRaises(ValueError):
            safe_log_record(correlation_id="c", job_id="j", attempt_no=1,
                            status="failed", duration_ms=1, error_code=None,
                            analyzer_version="1", code="secret source")


if __name__ == "__main__":
    unittest.main()
