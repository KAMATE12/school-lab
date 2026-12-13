import asyncio
import unittest

from school_lab.job_runner import AsyncJobRunner, QueueCapacityError
from school_lab.jobs import JobStatus, create_job


class JobRunnerTests(unittest.IsolatedAsyncioTestCase):
    def job(self, index=0):
        return create_job(f"sub-{index}", "a" * 64, "test", "b" * 64)

    async def wait_event(self, event):
        # RU: Ограничиваем время ожидания неисправного теста.
        # EN: Bound the wait if the implementation under test is broken.
        await asyncio.wait_for(event.wait(), 5)

    async def test_twenty_jobs_never_exceed_three_active(self):
        release = asyncio.Event()
        three_started = asyncio.Event()
        active = peak = completed = 0

        async def operation():
            nonlocal active, peak, completed
            active += 1
            peak = max(peak, active)
            if active == 3:
                three_started.set()
            try:
                await release.wait()
                completed += 1
                return "finished"
            finally:
                active -= 1

        async with AsyncJobRunner(concurrency_limit=3, queue_limit=20) as runner:
            ids = [runner.enqueue(self.job(i), operation, timeout=10)
                   for i in range(20)]
            await self.wait_event(three_started)
            self.assertEqual(runner.active_count, 3)
            self.assertEqual(runner.pending_count, 17)
            release.set()
            results = await asyncio.wait_for(
                asyncio.gather(*(runner.wait(i) for i in ids)), 5)
            self.assertEqual(completed, 20)
            self.assertEqual(peak, 3)
            self.assertTrue(all(r.job.status is JobStatus.SUCCEEDED for r in results))
        self.assertEqual(runner.worker_count, 0)
        self.assertEqual(active, 0)

    async def test_queue_overflow_is_explicit_and_does_not_register_job(self):
        called = False

        async def operation():
            nonlocal called
            called = True

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            runner.enqueue(self.job(1), operation, timeout=10)
            refused = self.job(2)
            # RU: До первого await worker ещё не получил управление.
            # EN: Before the first await no worker has had a chance to run.
            with self.assertRaises(QueueCapacityError):
                runner.enqueue(refused, operation, timeout=10)
            with self.assertRaises(KeyError):
                runner.get(refused.job_id)
            self.assertEqual(refused.status, JobStatus.QUEUED)
            self.assertFalse(called)

    async def test_cancel_before_start_releases_queue_capacity(self):
        called = False

        async def operation():
            nonlocal called
            called = True
            return 42

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            first = runner.enqueue(self.job(1), operation, timeout=10)
            self.assertTrue(runner.cancel(first))
            self.assertEqual(runner.pending_count, 0)
            self.assertFalse(called)
            self.assertIsNone(runner.get(first).job.started_at)
            second = runner.enqueue(self.job(2), operation, timeout=10)
            result = await runner.wait(second)
            self.assertEqual(result.result, 42)
            self.assertFalse(runner.cancel(first))

    async def test_cancel_running_waits_for_cleanup_and_worker_continues(self):
        started = asyncio.Event()
        cleaned = asyncio.Event()

        async def blocked():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        async def success():
            return 7

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=2) as runner:
            first = runner.enqueue(self.job(1), blocked, timeout=10)
            second = runner.enqueue(self.job(2), success, timeout=10)
            await self.wait_event(started)
            runner.cancel(first)
            result = await runner.wait(first)
            self.assertTrue(cleaned.is_set())
            self.assertEqual(result.job.status, JobStatus.CANCELLED)
            self.assertEqual((await runner.wait(second)).result, 7)

    async def test_timeout_cleans_up_operation(self):
        cleaned = asyncio.Event()

        async def blocked():
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            job_id = runner.enqueue(self.job(), blocked, timeout=0.02)
            result = await asyncio.wait_for(runner.wait(job_id), 5)
            self.assertTrue(cleaned.is_set())
            self.assertEqual(result.job.status, JobStatus.TIMED_OUT)
            self.assertEqual(result.error_code, "timeout")

    async def test_adapter_failure_does_not_lose_other_results(self):
        async def failure():
            raise RuntimeError("Controlled failure")

        async def success():
            return 9

        async with AsyncJobRunner(concurrency_limit=2, queue_limit=2) as runner:
            bad = runner.enqueue(self.job(1), failure, timeout=10)
            good = runner.enqueue(self.job(2), success, timeout=10)
            self.assertEqual((await runner.wait(bad)).job.status, JobStatus.FAILED)
            self.assertEqual((await runner.wait(good)).result, 9)

    async def test_adapter_timeout_error_is_not_runner_deadline(self):
        async def failure():
            raise TimeoutError("An adapter raised this exception itself")

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            job_id = runner.enqueue(self.job(), failure, timeout=10)
            result = await runner.wait(job_id)
            self.assertEqual(result.job.status, JobStatus.FAILED)
            self.assertEqual(result.error_code, "adapter_error")

    async def test_context_exit_cancels_active_and_queued_jobs(self):
        started = asyncio.Event()
        cleaned = asyncio.Event()

        async def blocked():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=2) as runner:
            first = runner.enqueue(self.job(1), blocked, timeout=10)
            second = runner.enqueue(self.job(2), blocked, timeout=10)
            await self.wait_event(started)
        self.assertTrue(cleaned.is_set())
        self.assertEqual(runner.active_count, 0)
        self.assertEqual(runner.pending_count, 0)
        self.assertEqual(runner.worker_count, 0)
        for job_id in (first, second):
            self.assertEqual(runner.get(job_id).job.status, JobStatus.CANCELLED)

    async def test_cancellation_of_owner_propagates_after_cleanup(self):
        started = asyncio.Event()
        cleaned = asyncio.Event()
        runners = []

        async def blocked():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        async def owner():
            async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
                runners.append(runner)
                runner.enqueue(self.job(), blocked, timeout=10)
                await asyncio.Event().wait()

        task = asyncio.create_task(owner())
        await self.wait_event(started)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(cleaned.is_set())
        self.assertEqual(runners[0].worker_count, 0)

    async def test_cancelling_waiter_does_not_cancel_job(self):
        release = asyncio.Event()
        started = asyncio.Event()

        async def operation():
            started.set()
            await release.wait()
            return 8

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            job_id = runner.enqueue(self.job(), operation, timeout=10)
            waiter = asyncio.create_task(runner.wait(job_id))
            await self.wait_event(started)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertEqual(runner.get(job_id).job.status, JobStatus.RUNNING)
            release.set()
            self.assertEqual((await runner.wait(job_id)).result, 8)

    async def test_invalid_settings_and_duplicate_job_are_rejected(self):
        for value in (0, -1, True, 1.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    AsyncJobRunner(concurrency_limit=value, queue_limit=1)
                with self.assertRaises(ValueError):
                    AsyncJobRunner(concurrency_limit=1, queue_limit=value)

        async def operation():
            return None

        async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
            job = self.job()
            for timeout in (0, -1, True, float("inf"), float("nan")):
                with self.assertRaises(ValueError):
                    runner.enqueue(job, operation, timeout=timeout)
            runner.enqueue(job, operation, timeout=10)
            with self.assertRaises(ValueError):
                runner.enqueue(job, operation, timeout=10)
        with self.assertRaises(RuntimeError):
            runner.enqueue(self.job(), operation, timeout=10)


if __name__ == "__main__":
    unittest.main()
