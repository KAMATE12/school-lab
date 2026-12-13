import unittest
from school_lab.execution_benchmark import make_items, run_once, validate_settings, workload


class ExecutionBenchmarkTests(unittest.TestCase):
    def test_fixed_failures_and_deterministic_payload(self):
        # RU: Проверяем воспроизводимость и заранее заданные ошибки.
        # EN: Check reproducibility and predefined failures.
        items = make_items(20, "io", 0, 1)
        self.assertEqual(sum(item.fail for item in items), 2)
        self.assertEqual(workload(items[0]), workload(items[0]))
        self.assertEqual(workload(items[9])["error_code"], "controlled_error")

    def test_threads_preserve_results_and_counts(self):
        items = make_items(10, "io", 0, 1)
        baseline = run_once(items, "sequential", 2)
        parallel = run_once(items, "threads", 2)
        self.assertEqual(baseline["result_checksum"], parallel["result_checksum"])
        self.assertEqual(parallel["errors"], 1)
        self.assertEqual(parallel["succeeded"], 9)

    def test_spawn_processes_preserve_ast_results(self):
        # RU: Реально запускаем дочерние процессы с методом spawn.
        # EN: Actually start child processes using spawn.
        items = make_items(2, "cpu", 0, 1)
        baseline = run_once(items, "sequential", 2)
        parallel = run_once(items, "processes", 2)
        self.assertEqual(baseline["result_checksum"], parallel["result_checksum"])
        self.assertEqual(parallel["completed"], 2)
        self.assertEqual(parallel["errors"], 0)

    def test_throughput_uses_measured_elapsed_time(self):
        row = run_once(make_items(10, "io", 0, 1), "sequential", 1)
        self.assertAlmostEqual(row["throughput_completed_per_second"] * row["wall_seconds"], 10)
        self.assertAlmostEqual(row["throughput_successful_per_second"] * row["wall_seconds"], 9)

    def test_invalid_settings_rejected(self):
        for bad in (0, -1, True, 1.5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_settings(bad, 3, 3, 30, 0.04)
        for bad in (-1, True, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                validate_settings(20, 3, 3, 30, bad)

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            run_once(make_items(1, "io", 0, 1), "invalid", 1)


if __name__ == "__main__":
    unittest.main()
