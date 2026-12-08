"""Tests for insights_density_ladder.py. Standard library only; no simulator runs.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import json
import tempfile
import unittest
from pathlib import Path

import insights_density_ladder as insights

PROVENANCE = {"main_commit": "abc", "settings_sha256": None, "settings_file_sha256": "file", "reassignment_enabled": False,
              "reassignment_mode": "re_decide_all", "routing": "straight_line"}


def aggregate_row(multiple, replicate, k, status="searched"):
    row = {"multiple": str(multiple), "replicate": str(replicate), "status": status, "requests": "1000", "requests_per_hour": "500",
           "master_cars": "1200", "k_star": "" if k is None else str(k), "cars_per_request": "" if k is None else str(k / 1000),
           "median_wait": "200", "p90_wait": "500", "binding_at_k_star": "p90", "runs": "6", "wall_seconds": "3.0",
           "settings_sha256": "file", "build_seed": "1", "ramp_seed": "1", "requests_sha256": "r", "master_supply_sha256": "m",
           "binary_sha256": "b"}
    for window in ("steady", "full"):
        for m in insights.METRICS:
            row[f"{window}_{m}"] = "0.5"
    return row


class InsightsLadderTests(unittest.TestCase):
    def test_rates_counts_and_comparison(self):
        with tempfile.TemporaryDirectory() as d:
            level = Path(d) / "multiple_1_replicate_0"
            level.mkdir()
            probes = [{"k": 300, "completed": 990, "canceled": 10, "settings_sha256_run": "x"},
                      {"k": 330, "completed": 996, "canceled": 4, "settings_sha256_run": "run"}]
            (level / "probes.jsonl").write_text("".join(json.dumps(p) + "\n" for p in probes))
            old = [{"multiple": "1.0", "replicate": "0", "k_star": "300", "status": "searched"}]
            rows = insights.replicate_rows([aggregate_row(1.0, 0, 330)], old, d, PROVENANCE)
        row = rows[0]
        self.assertEqual(row["completion_percent"], 99.6)
        self.assertEqual(row["cancellation_percent"], 0.4)
        self.assertEqual(row["settings_sha256"], "run")
        self.assertEqual(row["k_star_change_percent_versus_reassignment_on"], 10.0)
        self.assertEqual(list(row)[-2:], ["completed", "canceled"])
        self.assertEqual(list(row)[:6], insights.PROVENANCE)

    def test_censored_replicate_has_no_rates(self):
        rows = insights.replicate_rows([aggregate_row(0.125, 1, None, "supply_starved")], [], "/nonexistent", PROVENANCE)
        self.assertIsNone(rows[0]["k_star"])
        self.assertIsNone(rows[0]["completion_percent"])

    def test_level_comparison_over_the_replicates_the_old_study_has(self):
        summary = [{"multiple": "8.0", "requests_per_hour": "4000", "geometric_mean_k_star": "300", "min_k_star": "200", "max_k_star": "450",
                    "geometric_mean_cars_per_request": "0.3", "min_cars_per_request": "0.2", "max_cars_per_request": "0.45",
                    "pooled_median_wait": "200", "pooled_p90_wait": "500", **{f"mean_{w}_{m}": "0.5" for w in ("steady", "full") for m in insights.METRICS}}]
        replicates = [{"multiple": 8.0, "replicate": r, "k_star": k, "completion_percent": 99.6, "cancellation_percent": 0.4}
                      for r, k in ((0, 200), (1, 300), (2, 450))]
        old = [{"multiple": "8.0", "replicate": "0", "k_star": "250", "status": "searched"}]
        row = insights.level_rows(summary, replicates, old, PROVENANCE)[0]
        self.assertEqual(row["old_k_star_geometric_mean_reassignment_on"], 250.0)
        self.assertEqual(row["k_star_geometric_mean_over_old_replicates"], 200.0)
        self.assertEqual(row["k_star_change_percent_over_old_replicates"], -20.0)
        self.assertEqual(row["k_star_change_percent_versus_reassignment_on"], 20.0)

    def test_geometric_mean_and_change(self):
        self.assertEqual(insights.geometric_mean([100, 400, None]), 200.0)
        self.assertIsNone(insights.change_percent(None, 10))
        self.assertEqual(insights.change_percent(105, 100), 5.0)


if __name__ == "__main__":
    unittest.main()
