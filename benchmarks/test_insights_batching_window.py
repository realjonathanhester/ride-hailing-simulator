"""Tests for insights_batching_window.py. Standard library only; no simulator runs.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import unittest

import insights_batching_window as insights

PROVENANCE = {"main_commit": "abc", "settings_sha256": None, "settings_file_sha256": "file", "reassignment_enabled": False,
              "reassignment_mode": "re_decide_all", "routing": "straight_line"}


def new_row(window, median, cpu=1.0, replicate="0"):
    row = {"set": "ladder 1x", "set_kind": "ladder", "replicate_or_seed": replicate, "window_seconds": str(window), "reassignment_enabled": "False",
           "k": "300", "requests": "1000", "cars_per_request": "0.3", "meets_bar": "True", "assignment_median": str(window // 2),
           "assignment_p90": str(window), "batch_mean_size": "1", "batch_p90_size": "1", "batch_max_size": "1",
           "assignment_cost_per_request": "1.5", "objective_dollars_per_request": "1.6", "assigned_requests": "990"}
    for w in ("full", "steady"):
        for m in insights.RATES:
            row[f"{w}_{m}"] = "50"
        row[f"{w}_median_wait"] = str(median)
        for c in ("requests", "completed", "canceled"):
            row[f"{w}_{c}"] = "10"
    for m in insights.TIMINGS:
        row[m] = str(cpu) if m == "matcher_cpu_seconds" else "7"
    return row


def old_row(window, median, cpu=2.0):
    row = new_row(window, median, cpu)
    row["k"] = "310"
    row["reassignment_enabled"] = "True"
    return row


class BatchingInsightsTests(unittest.TestCase):
    def test_changes_from_zero_and_versus_reassignment_on(self):
        new = [new_row(0, 200, 1.0), new_row(30, 220, 0.5)]
        old = [old_row(0, 190, 2.0), old_row(30, 230, 3.0)]
        hashes = {("ladder 1x", 0, 0): "h0", ("ladder 1x", 0, 30): "h30"}
        rows = insights.run_rows(new, old, hashes, PROVENANCE)
        zero, thirty = rows
        self.assertEqual(list(thirty)[:6], insights.PROVENANCE)
        self.assertEqual(thirty["settings_sha256"], "h30")
        self.assertEqual(thirty["full_median_wait_change_from_0_seconds"], 20.0)
        self.assertEqual(thirty["matcher_cpu_seconds_change_from_0_seconds"], -0.5)
        self.assertEqual(thirty["old_full_median_wait_change_from_0_seconds_reassignment_on"], 40.0)
        self.assertEqual(thirty["full_median_wait_change_versus_reassignment_on"], -10.0)
        self.assertEqual(thirty["old_k_reassignment_on"], 310)
        self.assertEqual(zero["full_median_wait_change_from_0_seconds"], 0.0)
        self.assertEqual(list(thirty)[-1], "assigned_requests")

    def test_level_rows_average_replicates_and_count_runs_meeting_the_bar(self):
        new = [new_row(0, 200, replicate="0"), new_row(0, 210, replicate="1"), new_row(10, 205, replicate="0"), new_row(10, 235, replicate="1")]
        runs = insights.run_rows(new, [], {}, PROVENANCE)
        runs[3]["meets_bar"] = False
        levels = insights.level_rows(runs, PROVENANCE)
        ten = next(r for r in levels if r["window_seconds"] == 10)
        self.assertEqual(ten["runs"], 2)
        self.assertEqual(ten["mean_full_median_wait"], 220.0)
        self.assertEqual(ten["mean_full_median_wait_change_from_0_seconds"], 15.0)
        self.assertEqual((ten["runs_meeting_bar"], ten["runs_meeting_bar_percent"]), (1, 50.0))
        self.assertIsNone(ten["old_runs_meeting_bar_percent_reassignment_on"])


if __name__ == "__main__":
    unittest.main()
