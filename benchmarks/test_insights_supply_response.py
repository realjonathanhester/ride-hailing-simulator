"""Tests for insights_supply_response.py. Standard library only; no simulator runs.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import json
import tempfile
import unittest
from pathlib import Path

import insights_supply_response as insights

PROVENANCE = {"main_commit": "abc", "settings_sha256": None, "settings_file_sha256": "file", "reassignment_enabled": False,
              "reassignment_mode": "re_decide_all", "routing": "straight_line"}


def result_row(replicate, ratio, k, completion, capped="False", k_star=100):
    row = {"multiple": "1.0", "replicate": str(replicate), "k_star": str(k_star), "master_cars": "500", "grid_ratio": str(ratio), "grid_k": str(k),
           "k": str(k), "capped": capped, "k_over_k_star": str(k / k_star), "cars_per_request": "0.1", "source": "new",
           "steady_dropoffs_percent_of_requests_made": "101.5"}
    for window in ("full", "steady"):
        for m in insights.RATE_METRICS:
            row[f"{window}_{m}"] = "200"
        row[f"{window}_completion_percent"] = str(completion)
        for c in ("requests", "completed", "canceled"):
            row[f"{window}_{c}"] = "1000"
    return row


def old_row(replicate, ratio, completion):
    row = {"multiple": "1.0", "replicate": str(replicate), "grid_ratio": str(ratio), "k_star": "98", "k": "98"}
    for m in insights.OLD_COLUMNS:
        row[f"full_{m}"] = str(completion if m == "completion_percent" else 100)
    return row


class SupplyResponseInsightsTests(unittest.TestCase):
    def test_provenance_old_comparison_and_trailing_counts(self):
        probes = {("multiple_1_replicate_0", 100): {"settings_sha256_run": "run", "wall_seconds": 1.5}}
        rows = insights.replicate_rows([result_row(0, 1.0, 100, 99.6)], [old_row(0, 1.0, 99.0)], probes, PROVENANCE)
        row = rows[0]
        self.assertEqual(list(row)[:6], insights.PROVENANCE)
        self.assertEqual(row["settings_sha256"], "run")
        self.assertEqual(row["old_full_completion_percent_reassignment_on"], 99.0)
        self.assertEqual(row["full_completion_percent_change_versus_reassignment_on"], 0.6)
        self.assertEqual(row["old_k_star_reassignment_on"], 98)
        self.assertEqual(list(row)[-3:], ["steady_requests", "steady_completed", "steady_canceled"])

    def test_missing_old_row_and_capped_flag(self):
        rows = insights.replicate_rows([result_row(0, 2.0, 285, 100, capped="True")], [], {}, PROVENANCE)
        self.assertTrue(rows[0]["capped"])
        self.assertIsNone(rows[0]["old_full_completion_percent_reassignment_on"])
        self.assertIsNone(rows[0]["full_completion_percent_change_versus_reassignment_on"])

    def test_level_rows_average_replicates_and_sum_counts(self):
        rows = insights.replicate_rows([result_row(0, 1.0, 100, 99.0), result_row(1, 1.0, 100, 100.0, k_star=100)],
                                       [old_row(0, 1.0, 98.0), old_row(1, 1.0, 98.0)], {}, PROVENANCE)
        level = insights.level_rows(rows, PROVENANCE)[0]
        self.assertEqual(level["replicates"], 2)
        self.assertEqual(level["mean_full_completion_percent"], 99.5)
        self.assertEqual((level["min_full_completion_percent"], level["max_full_completion_percent"]), (99.0, 100.0))
        self.assertEqual(level["mean_full_completion_percent_change_versus_reassignment_on"], 1.5)
        self.assertEqual(level["full_requests"], 2000)


if __name__ == "__main__":
    unittest.main()
