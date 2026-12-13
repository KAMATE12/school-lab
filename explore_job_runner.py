import asyncio
from collections import Counter

from school_lab.job_runner import AsyncJobRunner, QueueCapacityError
from school_lab.jobs import create_job


def new_job(index):
    # RU: Используем учебные идентификаторы и отпечатки.
    # EN: Use demonstration identifiers and fingerprints.
    return create_job(f"demo-{index}", "a" * 64, "demo", "b" * 64)


async def main():
    release = asyncio.Event()
    three_started = asyncio.Event()
    active = peak = 0

    async def controlled_operation():
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == 3:
            three_started.set()
        try:
            await release.wait()
            return "Completed"
        finally:
            active -= 1

    # RU: Сначала ставим задания в очередь, затем ждём их выполнения.
    # EN: Enqueue jobs first, then wait for their execution.
    async with AsyncJobRunner(concurrency_limit=3, queue_limit=20) as runner:
        ids = [runner.enqueue(new_job(i), controlled_operation, timeout=30)
               for i in range(20)]
        try:
            runner.enqueue(new_job(20), controlled_operation, timeout=30)
        except QueueCapacityError as error:
            print("Overflow rejected:", error.code)
        await asyncio.wait_for(three_started.wait(), 10)
        print("Active before release:", runner.active_count)
        print("Waiting before release:", runner.pending_count)
        release.set()
        results = await asyncio.gather(*(runner.wait(i) for i in ids))
        counts = Counter(result.job.status.value for result in results)
        print("Final statuses:", dict(counts))
        print("Peak active:", peak)
    print("Workers after shutdown:", runner.worker_count)

    started = asyncio.Event()
    cleaned = asyncio.Event()

    async def blocked_operation():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            # RU: Очистка выполняется и при отмене.
            # EN: Cleanup also runs when the operation is cancelled.
            cleaned.set()

    async with AsyncJobRunner(concurrency_limit=1, queue_limit=1) as runner:
        job_id = runner.enqueue(new_job(21), blocked_operation, timeout=30)
        await asyncio.wait_for(started.wait(), 10)
        runner.cancel(job_id)
        result = await runner.wait(job_id)
        print("Cancelled job:", result.job.status.value)
        print("Cleanup completed:", cleaned.is_set())


if __name__ == "__main__":
    # RU: Создаём event loop только при прямом запуске файла.
    # EN: Create the event loop only when running this file directly.
    asyncio.run(main())
