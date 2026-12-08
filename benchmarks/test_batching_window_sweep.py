"""Tests for batching_window_sweep.py and batching_window_sweep_report.py. Standard library plus matplotlib for the plot test.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
No simulator runs: the metrics are checked on small hand-made output files and the runner on a fake run function.
"""
import csv
import json
import tempfile
import unittest
from pathlib import Path

import batching_window_sweep as sweep
import batching_window_sweep_report as report

BASE = Path(__file__).with_name("density_study_settings.toml").read_text()


def fake_set(label, replicate, requests=100, kind="ladder"):
    return {"name": f"{label}|r{replicate}", "label": label, "kind": kind, "replicate": replicate, "k": 10, "requests": requests,
            "supply_csv": "s.csv", "requests_csv": "r.csv", "window_start": 0, "window_end": 7200}


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


class PlanTests(unittest.TestCase):
    def test_every_set_runs_every_window(self):
        sets = [fake_set("a", 0), fake_set("a", 1), fake_set("b", 0)]
        runs = sweep.plan_runs(sets)
        self.assertEqual(len(runs), 3 * 6)
        self.assertEqual({w for _, w in runs}, {0, 5, 10, 20, 30, 60})

    def test_full_study_is_72_runs(self):
        self.assertEqual(len(sweep.LADDER_LEVELS) * len(sweep.REPLICATES) * len(sweep.WINDOWS)
                         + len(sweep.DENSE_SEEDS) * len(sweep.WINDOWS), 72)

    def test_timing_first_orders_extremes_of_first_replicate_first(self):
        sets = [fake_set("a", 0), fake_set("a", 1), fake_set("b", 0)]
        runs = sweep.plan_runs(sets, timing_first=True)
        self.assertEqual([(s["name"], w) for s, w in runs[:4]], [("a|r0", 0), ("a|r0", 60), ("b|r0", 0), ("b|r0", 60)])
        self.assertEqual(len(runs), 18)
        self.assertEqual(len({(s["name"], w) for s, w in runs}), 18)


class SettingsTests(unittest.TestCase):
    def test_window_zero_is_unchanged(self):
        self.assertEqual(sweep.settings_text(BASE, 0, "m.toml"), BASE)

    def test_batched_window_adds_the_interval_and_the_matching_config(self):
        text = sweep.settings_text(BASE, 20, "/x/m.toml")
        self.assertIn("batch_matching_interval_seconds = 20\n", text)
        self.assertIn('matching_config = "/x/m.toml"\n', text)
        self.assertEqual(len(text.splitlines()), len(BASE.splitlines()) + 2)
        self.assertIn("batch_assignment_enabled = true", sweep.MATCHING_CONFIG_TEXT)

    def test_unexpected_settings_are_refused(self):
        with self.assertRaises(ValueError):
            sweep.settings_text("[other]\n", 5, "m.toml")


class ProjectionTests(unittest.TestCase):
    def test_uses_same_set_and_kind(self):
        a = fake_set("a", 0)
        durations = {("a|r0", 0): 10.0, ("a|r0", 5): 4.0, ("a|r0", 10): 6.0}
        self.assertAlmostEqual(sweep.projection(100, [(a, 0), (a, 20)], durations), 100 + 10 + 5)

    def test_falls_back_to_seconds_per_request(self):
        sweep._REQUESTS.update({"a|r0": 100})
        durations = {("a|r0", 0): 10.0}
        big = fake_set("b", 0, requests=1000)
        self.assertAlmostEqual(sweep.projection(0, [(big, 5)], durations), 100.0)

    def test_guard_stops_before_a_run_that_would_pass_the_limit(self):
        a = fake_set("a", 0)
        runs = [(a, w) for w in (0, 5, 10)]
        ticks = iter(range(0, 10000, 1))
        calls = []

        def runner(binary, s, w, work, base):
            calls.append(w)
            return {"wall_seconds": 100.0, "full": {"completion_percent": 99.0}}
        with tempfile.TemporaryDirectory() as d:
            logs = []
            results, finished = sweep.execute(runs, "bin", d, 150, BASE, log=logs.append, clock=lambda: 0.0, runner=runner)
        self.assertFalse(finished)
        self.assertEqual(calls, [0])
        self.assertTrue(any("STOP" in line for line in logs))


class MetricTests(unittest.TestCase):
    def test_rates_are_percent_of_requests(self):
        trips = [{"requested_at": "10", "status": "completed", "wait_seconds": "100"},
                 {"requested_at": "20", "status": "completed", "wait_seconds": "300"},
                 {"requested_at": "30", "status": "canceled", "wait_seconds": ""},
                 {"requested_at": "40", "status": "completed", "wait_seconds": "200"}]
        row = sweep.window_row(trips, 0, 1000)
        self.assertEqual(row["completion_percent"], 75.0)
        self.assertEqual(row["cancellation_percent"], 25.0)
        self.assertEqual(row["median_wait"], 200)
        self.assertEqual(sweep.window_row(trips, 0, 25)["completion_percent"], 100.0)

    def test_assignment_delay_only_for_assigned_requests(self):
        trips = [{"requested_at": "10", "first_assigned_at": "25"}, {"requested_at": "10", "first_assigned_at": ""}]
        self.assertEqual(sweep.assignment_delays(trips), [15])

    def test_batch_size_zero_window_is_one_and_batched_skips_empty_ticks(self):
        with tempfile.TemporaryDirectory() as d:
            write_csv(Path(d) / "batch_ticks.csv", ["tick_at", "requests"], [[0, 0], [10, 2], [20, 4], [30, 0], [40, 6]])
            self.assertEqual(sweep.batch_stats(d, 0)["batch_mean_size"], 1.0)
            stats = sweep.batch_stats(d, 10)
            self.assertAlmostEqual(stats["batch_mean_size"], 4.0)
            self.assertEqual(stats["batch_max_size"], 6)
            self.assertEqual(stats["batches_with_requests"], 3)
            self.assertEqual(stats["batch_ticks"], 5)

    def test_assignment_cost_counts_first_assignments_only(self):
        header = ["decided_at", "request_id", "supply_id", "previous_supply_id", "cost"]
        rows = [[10, "r1", "c1", "", "2.0"], [10, "r2", "c2", "", "4.0"], [20, "r3", "c1", "", "3.0"],
                [30, "r1", "c3", "c1", "9.0"], [30, "r4", "", "", "7.0"]]
        with tempfile.TemporaryDirectory() as d:
            write_csv(Path(d) / "dispatch_decisions.csv", header, rows)
            batched = sweep.assignment_cost(d, 10)
            immediate = sweep.assignment_cost(d, 0)
        self.assertAlmostEqual(batched["assignment_cost_total"], 9.0)
        self.assertAlmostEqual(batched["assignment_cost_per_request"], 3.0)
        self.assertAlmostEqual(batched["assignment_cost_per_batch_mean"], 4.5)
        self.assertAlmostEqual(immediate["assignment_cost_per_batch_mean"], 3.0)

    def test_bar(self):
        good = {"completion_percent": 99.5, "median_wait": 224, "p90_wait": 550}
        self.assertTrue(sweep.meets_bar(good))
        self.assertFalse(sweep.meets_bar({**good, "p90_wait": 551}))
        self.assertFalse(sweep.meets_bar({**good, "completion_percent": 99.4}))


class CsvTests(unittest.TestCase):
    def test_reassignment_value_is_read_from_the_settings_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "settings.toml"
            path.write_text("[a]\nreassignment_enabled = false\n")
            self.assertIs(sweep.reassignment_enabled(path), False)
            path.write_text("[a]\nreassignment_enabled = true\n")
            self.assertIs(sweep.reassignment_enabled(path), True)
            path.write_text("[a]\nx = 1\n")
            self.assertIsNone(sweep.reassignment_enabled(path))
        self.assertIs(sweep.reassignment_enabled(Path(__file__).with_name("density_study_settings.toml")), False)
        self.assertIn("reassignment_enabled", sweep.COLUMNS)

    def test_headline_columns_are_percent_and_counts_come_last(self):
        columns = sweep.COLUMNS
        self.assertIn("full_completion_percent", columns)
        self.assertIn("full_cancellation_percent", columns)
        self.assertLess(columns.index("full_completion_percent"), columns.index("full_completed"))
        self.assertEqual(columns[-1], "assigned_requests")
        self.assertFalse(any(c in ("completed", "canceled") for c in columns[:columns.index("full_requests")]))

    def test_csv_row_round_trip(self):
        full = {"requests": 100, "completed": 99, "canceled": 1, "completion_percent": 99.0, "cancellation_percent": 1.0,
                "median_wait": 200, "p90_wait": 500, "utilization": 0.5, "empty_share": 0.2}
        metrics = {"window": 10, "full": full, "steady": dict(full), "batch_mean_size": 2.5, "wall_seconds": 3.0}
        row = sweep.csv_row(fake_set("a", 1), metrics)
        self.assertEqual(row["replicate_or_seed"], 1)
        self.assertEqual(row["full_completion_percent"], 99.0)
        with tempfile.TemporaryDirectory() as d:
            sweep.write_csv(Path(d) / "x.csv", [row])
            with open(Path(d) / "x.csv") as f:
                self.assertEqual(next(csv.DictReader(f))["window_seconds"], "10")


def report_rows():
    rows = []
    for rep, base in ((0, 99.0), (1, 98.0)):
        for window, drop in ((0, 0.0), (10, 1.0 + rep), (60, 2.0 + rep)):
            rows.append({"set": "a", "set_kind": "ladder", "replicate_or_seed": float(rep), "window_seconds": float(window),
                         "full_completion_percent": base - drop, "full_cancellation_percent": 1.0 + drop, "full_median_wait": 200.0 + window,
                         "full_utilization": 0.5, "steady_utilization": 0.6 + window / 1000, "meets_bar": "True"})
    return rows


class ReportTests(unittest.TestCase):
    def test_summary_is_mean_with_min_max(self):
        series = report.summarize(report_rows(), "full_completion_percent")["a"]
        window, mean, low, high, n = series[1]
        self.assertEqual((window, n), (10, 2))
        self.assertAlmostEqual(mean, 97.0)
        self.assertAlmostEqual(low, 96.0)
        self.assertAlmostEqual(high, 98.0)

    def test_change_is_paired_with_the_same_replicate_zero_run(self):
        ch = dict((w, v) for w, v, n in report.changes(report_rows(), "full_completion_percent")["a"])
        self.assertAlmostEqual(ch[10], -(1.0 + 2.0) / 2)
        self.assertAlmostEqual(ch[60], -(2.0 + 3.0) / 2)
        self.assertNotIn(0, ch)

    def test_shares_are_shown_as_percentage_points(self):
        ch = dict((w, v) for w, v, n in report.changes(report_rows(), "steady_utilization")["a"])
        self.assertAlmostEqual(ch[60], 6.0)

    def test_change_table_files_and_header(self):
        with tempfile.TemporaryDirectory() as d:
            text = report.write_change_table(report_rows(), d)
            self.assertTrue((Path(d) / "change_versus_immediate.csv").exists())
        lines = text.splitlines()
        self.assertIn("completion (pp)", lines[0])
        self.assertEqual(len(lines), 2 + 2)

    def test_metric_list_has_the_requested_metrics(self):
        columns = {m[0] for m in report.METRICS}
        for needed in ("full_completion_percent", "full_cancellation_percent", "full_median_wait", "full_p90_wait", "assignment_median",
                       "assignment_p90", "full_utilization", "steady_utilization", "full_empty_share", "steady_empty_share",
                       "batch_mean_size", "batch_p90_size", "assignment_cost_per_request", "assignment_cost_per_batch_mean",
                       "matcher_cpu_seconds", "routing_calls"):
            self.assertIn(needed, columns)
        self.assertFalse(any("completed" == c or "canceled" == c for c in columns))

    def test_plot_is_written(self):
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            self.skipTest("matplotlib is not installed")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x.png"
            report.plot_metric(report_rows(), "full_completion_percent", "Completion", "%", 99.5, path)
            self.assertGreater(path.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
