import unittest
from dataclasses import FrozenInstanceError

from school_lab.jobs import (
    JobStatus,
    create_job,
    transition_job,
)


class JobTests(unittest.TestCase):
    # RU: Создаём отдельное задание для каждого теста.
    # EN: Create a separate job for every test.
    def setUp(self):
        self.job = create_job(
            submission_id="sub-001",
            submission_hash="a" * 64,
            analyzer_id="length",
            config_hash="b" * 64,
        )

    def test_new_job_is_queued(self):
        self.assertEqual(self.job.status, JobStatus.QUEUED)
        self.assertEqual(self.job.attempt_no, 1)
        self.assertIsNone(self.job.started_at)
        self.assertIsNone(self.job.finished_at)
        self.assertIsNotNone(self.job.created_at.tzinfo)

    def test_start_preserves_original_snapshot(self):
        running = transition_job(self.job, JobStatus.RUNNING)

        self.assertEqual(self.job.status, JobStatus.QUEUED)
        self.assertEqual(running.status, JobStatus.RUNNING)
        self.assertEqual(running.job_id, self.job.job_id)
        self.assertIsNotNone(running.started_at)
        self.assertIsNone(running.finished_at)

    def test_cancel_before_start(self):
        cancelled = transition_job(self.job, JobStatus.CANCELLED)

        self.assertIsNone(cancelled.started_at)
        self.assertIsNotNone(cancelled.finished_at)

    def test_running_job_can_reach_each_terminal_state(self):
        running = transition_job(self.job, JobStatus.RUNNING)

        # RU: Проверяем каждый конечный исход отдельно.
        # EN: Check each terminal outcome separately.
        for target in (
            JobStatus.SUCCEEDED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.TIMED_OUT,
        ):
            with self.subTest(target=target):
                finished = transition_job(running, target)

                self.assertEqual(finished.status, target)
                self.assertEqual(finished.started_at, running.started_at)
                self.assertIsNotNone(finished.finished_at)

                # RU: Завершённую попытку нельзя запустить повторно.
                # EN: A finished attempt cannot be started again.
                with self.assertRaises(ValueError):
                    transition_job(finished, JobStatus.RUNNING)

    def test_success_before_start_is_rejected(self):
        with self.assertRaises(ValueError):
            transition_job(self.job, JobStatus.SUCCEEDED)

    def test_snapshot_is_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.job.status = JobStatus.RUNNING

    def test_invalid_attempt_number_is_rejected(self):
        for attempt in (0, -1, True, 1.5):
            with self.subTest(attempt=attempt):
                with self.assertRaises(ValueError):
                    create_job(
                        "sub-001",
                        "a" * 64,
                        "length",
                        "b" * 64,
                        attempt_no=attempt,
                    )


if __name__ == "__main__":
    unittest.main()