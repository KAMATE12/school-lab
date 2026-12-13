"""RU: Воспроизводимые измерения. EN: Reproducible execution measurements."""
import argparse
import hashlib
import json
import math
import multiprocessing
import os
import platform
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from school_lab.ast_features import prepare_ast_code


@dataclass(frozen=True)
class WorkItem:
    index: int
    workload: str
    delay: float
    iterations: int
    fail: bool


def workload(item):
    # RU: Один и тот же код выполняется во всех сравниваемых режимах.
    # EN: All compared modes execute exactly the same workload function.
    digest = hashlib.sha256()
    if item.workload == "io":
        # RU: Имитируем ожидание внешнего источника, а не скорость реальной сети.
        # EN: Simulate waiting for a source, not real network performance.
        time.sleep(item.delay)
        digest.update(f"source-record-{item.index}".encode())
    elif item.workload == "cpu":
        source = "def solve(value):\n"
        source += "    total = value\n"
        for number in range(16):
            source += f"    total = total + value * {number + item.index + 1}\n"
        source += "    return total\n"
        for _ in range(item.iterations):
            # RU: Реально используем AST-анализ из лабораторной 2, без кеша.
            # EN: Use the actual lab 2 AST preparation without caching.
            features = prepare_ast_code(source, "")
            payload = {
                "keys": sorted(features.keys),
                "occurrences": [asdict(o) for o in features.occurrences],
                "template_lines": features.template_lines,
                "config_hash": features.config_hash,
            }
            digest.update(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    else:
        raise ValueError("Unknown workload")
    # RU: Контролируемая ошибка возвращается после той же нагрузки.
    # EN: Return a controlled failure after the same amount of work.
    return {"index": item.index, "status": "failed" if item.fail else "succeeded",
            "error_code": "controlled_error" if item.fail else None,
            "digest": digest.hexdigest()}


def validate_settings(jobs, workers, repeats, cpu_iterations, delay):
    for name, value in (("jobs", jobs), ("workers", workers), ("repeats", repeats),
                        ("cpu_iterations", cpu_iterations)):
        if type(value) is not int or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    if type(delay) not in (int, float) or not math.isfinite(delay) or delay < 0:
        raise ValueError("delay must be finite and nonnegative")


def make_items(count, kind, delay, iterations):
    # RU: Каждое десятое задание имеет заранее заданный ошибочный исход.
    # EN: Every tenth job has a predefined failure outcome.
    return [WorkItem(i, kind, delay, iterations, (i + 1) % 10 == 0)
            for i in range(count)]


def run_once(items, mode, workers):
    started = time.perf_counter()
    if mode == "sequential":
        results = [workload(item) for item in items]
    elif mode == "threads":
        with ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(workload, items))
    elif mode == "processes":
        # RU: spawn воспроизводит способ запуска Windows также на Linux.
        # EN: Use spawn on Linux as well as Windows.
        with ProcessPoolExecutor(max_workers=workers,
                                 mp_context=multiprocessing.get_context("spawn")) as executor:
            results = list(executor.map(workload, items))
    else:
        raise ValueError("Unknown execution mode")
    # RU: Время включает создание пула, передачу данных и закрытие ресурсов.
    # EN: Timing includes pool startup, data transfer, and resource shutdown.
    elapsed = time.perf_counter() - started
    errors = sum(result["status"] == "failed" for result in results)
    checksum = hashlib.sha256(json.dumps(results, sort_keys=True).encode()).hexdigest()
    return {"mode": mode, "wall_seconds": elapsed, "completed": len(results),
            "succeeded": len(results) - errors, "errors": errors,
            "throughput_completed_per_second": len(results) / elapsed,
            "throughput_successful_per_second": (len(results) - errors) / elapsed,
            "result_checksum": checksum}


def measure(*, jobs=20, workers=3, repeats=3, cpu_iterations=30, delay=0.04):
    validate_settings(jobs, workers, repeats, cpu_iterations, delay)
    groups = {}
    for kind, parallel_mode in (("io", "threads"), ("cpu", "processes")):
        items = make_items(jobs, kind, delay, cpu_iterations)
        runs = []
        expected = None
        for repeat in range(repeats):
            # RU: Чередуем порядок режимов, сохраняя одинаковые входные данные.
            # EN: Alternate mode order while keeping identical input data.
            order = ["sequential", parallel_mode]
            if repeat % 2:
                order.reverse()
            for mode in order:
                print(f"{kind}: repetition {repeat + 1}/{repeats}, {mode}",
                      file=sys.stderr, flush=True)
                result = run_once(items, mode, workers)
                result["repeat"] = repeat + 1
                if expected is None:
                    expected = result["result_checksum"]
                if result["result_checksum"] != expected:
                    raise RuntimeError("Results differ across execution modes")
                runs.append(result)
        medians = {
            mode: statistics.median(r["wall_seconds"] for r in runs if r["mode"] == mode)
            for mode in ("sequential", parallel_mode)
        }
        groups[kind] = {"runs": runs, "median_wall_seconds": medians,
                        "speedup": medians["sequential"] / medians[parallel_mode],
                        "same_results": True}
    import school_lab.ast_features as ast_module
    import school_lab.ast_scopes as scopes_module
    source_hashes = {
        Path(p).name: hashlib.sha256(Path(p).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for p in (__file__, ast_module.__file__, scopes_module.__file__)
    }
    return {"schema_version": 1, "settings": {
                "jobs": jobs, "workers": workers, "repeats": repeats,
                "cpu_iterations": cpu_iterations, "delay_seconds": delay,
                "controlled_errors_per_run": jobs // 10},
            "environment": {"python": sys.version, "platform": platform.platform(),
                            "cpu_count": os.cpu_count(), "process_start_method": "spawn"},
            "source_sha256": source_hashes, "workloads": groups}


def report_ru(data):
    s = data["settings"]
    lines = ["# ЛР 3 — Измерения конкурентного выполнения", "",
             "Студент: Камате Эммануэль. Группа: M80-103CB-26.", "",
             f"Заданий: {s['jobs']}; workers: {s['workers']}; повторов: {s['repeats']}.",
             "", "| Нагрузка | Режим | Медиана, с |", "|---|---|---:|"]
    for kind, group in data["workloads"].items():
        for mode, seconds in group["median_wall_seconds"].items():
            lines.append(f"| {kind} | {mode} | {seconds:.6f} |")
    lines += ["", "Коэффициент = время sequential / время concurrent; больше 1 означает ускорение."]
    for kind, group in data["workloads"].items():
        lines.append(f"- {kind}: {group['speedup']:.3f}; результаты идентичны: {group['same_results']}.")
    lines += ["", f"В каждом запуске заранее заданы {s['controlled_errors_per_run']} ошибочных исхода.",
              "Это контролируемые исходы нагрузки, а не неожиданные сбои исполнителя.",
              "Полные времена, throughput, число успехов/ошибок и контрольные суммы находятся в JSON.",
              "", "## Методика и ограничения",
              f"I/O: time.sleep({s['delay_seconds']}) имитирует ожидание источника; реальная сеть не используется.",
              f"CPU: {s['cpu_iterations']} повторений AST-подготовки синтетического кода на задание, без кеша.",
              "Студенческий код не исполняется. Время включает запуск, передачу данных и закрытие пула.",
              "Режимы чередуются; новые пулы создаются для каждого измерения; используется spawn.",
              "Throughput completed учитывает все завершённые задания, successful — только успешные.",
              "Отсутствие ускорения допустимо: малые задачи могут не окупить запуск процессов.",
              "Это эксперимент с пулом concurrent.futures, а не измерение пропускной способности jobs_cli.",
              "В jobs_cli процесс создаётся на каждый анализ для независимого принудительного завершения.",
              "Пул переиспользует процессы, но отмена Future не останавливает уже выполняющийся вызов.",
              "Поэтому результаты пула не доказывают ускорение или жёсткую отмену jobs_cli.",
              "Данные относятся только к данной машине и нагрузке, не являются обещанием production-производительности.",
              "Это приложение с измерениями, не полный итоговый отчёт лабораторной работы 3.", "",
              "Среда: " + data["environment"]["platform"],
              "Python: " + data["environment"]["python"], ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="ЛР 3: измерения / Lab 3 measurements")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=20)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--cpu-iterations", type=int, default=30)
    parser.add_argument("--delay", type=float, default=0.04)
    args = parser.parse_args(argv)
    try:
        validate_settings(args.jobs, args.workers, args.repeats, args.cpu_iterations, args.delay)
    except ValueError as error:
        parser.error(str(error))
    # RU: Не перезаписываем старые измерения.
    # EN: Never overwrite an existing measurement directory.
    args.output_dir.mkdir(parents=True, exist_ok=False)
    data = measure(jobs=args.jobs, workers=args.workers, repeats=args.repeats,
                   cpu_iterations=args.cpu_iterations, delay=args.delay)
    (args.output_dir / "measurements.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output_dir / "MEASUREMENTS_RU.md").write_text(report_ru(data), encoding="utf-8")
    print(json.dumps({kind: {"speedup": group["speedup"], "same_results": group["same_results"]}
                      for kind, group in data["workloads"].items()}, indent=2))
    print(f"Results: {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
