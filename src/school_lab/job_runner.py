"""Bounded, single-event-loop runner for cooperative async operations.

RU: Синхронный CPU-анализ требует отдельного адаптера.
EN: Synchronous CPU analysis requires a separate adapter.
"""
import asyncio
import math
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from school_lab.jobs import AnalysisJob, JobStatus, transition_job

Operation = Callable[[], Awaitable[object]]


class QueueCapacityError(Exception):
    """RU: Очередь заполнена. EN: The waiting queue is full."""
    code = "queue_full"


@dataclass(frozen=True)
class JobExecution:
    # RU: Результат пока хранится только в памяти.
    # EN: The result is currently stored only in memory.
    job: AnalysisJob
    result: object = None
    error_code: str | None = None


class AsyncJobRunner:
    """Collect errors per job; do not stop unrelated operations.

    RU: Использовать внутри одного event loop через async with.
    EN: Use in one event loop through async with.
    """

    def __init__(self, *, concurrency_limit: int, queue_limit: int):
        for name, value in (("concurrency_limit", concurrency_limit),
                            ("queue_limit", queue_limit)):
            if type(value) is not int or value < 1:
                raise ValueError(f"{name}: positive integer required")
        self.concurrency_limit = concurrency_limit
        self.queue_limit = queue_limit
        self._pending = deque()
        self._executions = {}
        self._completed = {}
        self._active = {}
        self._workers = []
        self._wake = asyncio.Event()
        self._loop = None
        self._closing = False
        self._close_task = None

    async def __aenter__(self):
        if self._loop is not None:
            raise RuntimeError("Runner cannot be reopened")
        self._loop = asyncio.get_running_loop()
        self._workers = [
            asyncio.create_task(self._worker(), name=f"school-lab-worker-{i}")
            for i in range(self.concurrency_limit)
        ]
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        await self.aclose()
        return False

    def _check_loop(self):
        if self._loop is None or asyncio.get_running_loop() is not self._loop:
            raise RuntimeError("Use the runner inside its async context")

    @property
    def pending_count(self):
        return len(self._pending)

    @property
    def active_count(self):
        return len(self._active)

    @property
    def worker_count(self):
        return sum(not task.done() for task in self._workers)

    def enqueue(self, job: AnalysisJob, operation: Operation, *, timeout: float):
        self._check_loop()
        if self._closing:
            raise RuntimeError("Runner is closing")
        if job.status is not JobStatus.QUEUED:
            raise ValueError("Only queued jobs can be submitted")
        if job.job_id in self._executions:
            raise ValueError("Job ID is already registered")
        if not callable(operation):
            raise TypeError("Pass an operation factory, not a coroutine object")
        if (type(timeout) not in (int, float)
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout must be finite and positive")
        # RU: Отказ происходит до регистрации задания.
        # EN: Reject before registering the job.
        if len(self._pending) >= self.queue_limit:
            raise QueueCapacityError("Очередь заполнена / Queue is full")
        self._executions[job.job_id] = JobExecution(job)
        self._completed[job.job_id] = asyncio.Event()
        self._pending.append((job.job_id, operation, timeout))
        self._wake.set()
        return job.job_id

    def get(self, job_id: str) -> JobExecution:
        return self._executions[job_id]

    async def wait(self, job_id: str) -> JobExecution:
        self._check_loop()
        # RU: Отмена ожидания не отменяет само задание.
        # EN: Cancelling this wait does not cancel the job itself.
        await self._completed[job_id].wait()
        return self.get(job_id)

    def cancel(self, job_id: str) -> bool:
        self._check_loop()
        execution = self.get(job_id)
        if execution.job.status is JobStatus.QUEUED:
            self._pending = deque(item for item in self._pending
                                  if item[0] != job_id)
            self._finish(job_id, JobStatus.CANCELLED, error_code="cancelled")
            return True
        if execution.job.status is JobStatus.RUNNING:
            # RU: Не посылаем повторную отмену во время очистки ресурсов.
            # EN: Do not interrupt cleanup with a repeated cancellation.
            task = self._active[job_id]
            if not task.done() and not task.cancelling():
                task.cancel()
            return True
        return False

    def _finish(self, job_id, status, *, result=None, error_code=None):
        job = transition_job(self.get(job_id).job, status)
        self._executions[job_id] = JobExecution(job, result, error_code)
        self._completed[job_id].set()

    async def _invoke(self, operation):
        # RU: Фабрика вызывается только после извлечения из очереди.
        # EN: Invoke the factory only after taking the job from the queue.
        return await operation()

    async def _execute(self, job_id, operation, timeout):
        job = transition_job(self.get(job_id).job, JobStatus.RUNNING)
        self._executions[job_id] = JobExecution(job)
        task = asyncio.create_task(self._invoke(operation))
        self._active[job_id] = task
        deadline = asyncio.timeout(timeout)
        try:
            async with deadline:
                result = await task
        except asyncio.CancelledError:
            self._finish(job_id, JobStatus.CANCELLED, error_code="cancelled")
            # RU: Передаём отмену границе управления заданиями.
            # EN: Propagate cancellation to the job-management boundary.
            raise
        except TimeoutError:
            if deadline.expired():
                self._finish(job_id, JobStatus.TIMED_OUT, error_code="timeout")
            else:
                self._finish(job_id, JobStatus.FAILED, error_code="adapter_error")
        except Exception as error:
            code = getattr(error, "code", "adapter_error")
            if not isinstance(code, str):
                code = "adapter_error"
            self._finish(job_id, JobStatus.FAILED, error_code=code)
        else:
            self._finish(job_id, JobStatus.SUCCEEDED, result=result)
        finally:
            self._active.pop(job_id, None)

    async def _worker(self):
        while True:
            # RU: Между проверкой очереди и clear нет await: гонки здесь нет.
            # EN: No await separates the queue check and clear in this loop.
            if not self._pending:
                if self._closing:
                    return
                self._wake.clear()
                await self._wake.wait()
                continue
            item = self._pending.popleft()
            try:
                await self._execute(*item)
            except asyncio.CancelledError:
                # RU: Отмена одного задания не останавливает остальные.
                # EN: A cancelled job does not stop other jobs.
                # RU: Но внешнюю отмену самого worker передаём дальше.
                # EN: Still propagate external cancellation of the worker.
                if asyncio.current_task().cancelling():
                    raise

    async def _shutdown(self):
        # RU: При выходе отменяем очередь и активные задания, ждём очистки.
        # EN: On exit cancel queued and active jobs and await cleanup.
        for job_id in list(self._executions):
            self.cancel(job_id)
        self._wake.set()
        await asyncio.gather(*self._workers)

    async def aclose(self):
        self._check_loop()
        if self._close_task is None:
            self._closing = True
            self._close_task = asyncio.create_task(self._shutdown())
        try:
            await asyncio.shield(self._close_task)
        except asyncio.CancelledError:
            # RU: Сначала завершаем очистку, затем передаём отмену вызывающему.
            # EN: Finish cleanup before propagating cancellation to the caller.
            await asyncio.shield(self._close_task)
            raise
