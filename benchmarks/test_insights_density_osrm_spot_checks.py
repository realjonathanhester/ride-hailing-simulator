"""Tests for insights_density_osrm_spot_checks.py. Standard library only; no simulator runs.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import csv
import json
import tempfile
import unittest
from pathlib import Path

import insights_density_osrm_spot_checks as insights

PROVENANCE = {"main_commit": "abc", "settings_sha256": None, "straight_line_settings_sha256": None, "settings_file_sha256": "file",
              "reassignment_enabled": False, "reassignment_mode": "re_decide_all", "routing": "osrm", "osrm_dataset_sha256": None}
WINDOW = {m: 0.5 for m in insights.METRICS}
WINDOW["mean_pickup_meters"] = 1500.0


def fake_metrics(output, requests, start, end):
    return {"full": dict(WINDOW), "steady": dict(WINDOW)}


def build(root, status="finished"):
    work, search = Path(root) / "work" / "multiple_1_replicate_0", Path(root) / "search" / "multiple_1_replicate_0"
    output = work / "k_300" / "output"
    output.mkdir(parents=True)
    search.mkdir(parents=True)
    check = {"multiple": 1.0, "k_star": 300, "status": status, "osrm_elapsed_seconds": 12.0, "meets_bar": False, "osrm_slack": 0.1,
             "osrm_binding": "median"}
    (work / "osrm_spot_check.json").write_text(json.dumps(check))
    (output / "run_summary.csv").write_text("requests_completed,requests_canceled,median_wait_seconds,p90_wait_seconds\n990,10,250,500\n")
    settings = json.dumps({"router": {"dataset_sha256": "data"}})
    with open(output / "run_metadata.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["settings_sha256", "settings"])
        w.writerow(["roadsha", settings])
    (output / "matcher_summary.json").write_text(json.dumps({"router_calls": "100", "cache_hits": "40"}))
    (search / "search.json").write_text(json.dumps({"requests": 1000, "requests_per_hour": 500, "window_start": 0, "window_end": 7200,
                                                    "metrics": {"full": dict(WINDOW), "steady": dict(WINDOW)}}))
    (search / "probes.jsonl").write_text(json.dumps({"k": 300, "completed": 996, "canceled": 4, "completion": 0.996, "median_wait": 214, "p90_wait": 498,
                                                      "settings_sha256_run": "line"}) + "\n")
    return work, search


class OsrmInsightsTests(unittest.TestCase):
    def test_rates_gaps_and_old_comparison(self):
        old = {1.0: {"k_star": "318", "meets_bar": "False", "osrm_median_wait": "247", "osrm_p90_wait": "496", "osrm_completion": "0.998",
                     "straight_line_median_wait": "214", "straight_line_p90_wait": "498", "osrm_elapsed_seconds": "9.1"}}
        with tempfile.TemporaryDirectory() as d:
            work, search = build(d)
            row = insights.level_row(work, search, d, old, PROVENANCE, fake_metrics)
        self.assertEqual(row["osrm_completion_percent"], 99.0)
        self.assertEqual(row["straight_line_completion_percent"], 99.6)
        self.assertEqual(row["median_wait_gap_seconds_osrm_minus_straight_line"], 36.0)
        self.assertEqual(row["p90_wait_gap_seconds_osrm_minus_straight_line"], 2.0)
        self.assertEqual(row["old_median_wait_gap_seconds_reassignment_on"], 33.0)
        self.assertEqual(row["old_osrm_completion_percent_reassignment_on"], 99.8)
        self.assertEqual(row["straight_line_binding"], "median")
        self.assertAlmostEqual(row["straight_line_slack"], -0.0446, places=3)
        self.assertEqual(row["settings_sha256"], "roadsha")
        self.assertEqual(row["straight_line_settings_sha256"], "line")
        self.assertEqual(row["osrm_dataset_sha256"], "data")
        self.assertEqual(list(row)[-6:-2], ["requests_completed", "requests_canceled", "straight_line_requests_completed", "straight_line_requests_canceled"])

    def test_stopped_run_has_blank_road_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            work, search = build(d, "stopped")
            row = insights.level_row(work, search, d, {}, PROVENANCE, fake_metrics)
        self.assertIsNone(row["osrm_completion_percent"])
        self.assertIsNone(row["median_wait_gap_seconds_osrm_minus_straight_line"])
        self.assertEqual(row["straight_line_completion_percent"], 99.6)


if __name__ == "__main__":
    unittest.main()
