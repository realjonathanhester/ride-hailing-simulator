"""Tests for insights_reassignment_mode.py. Standard library only; no simulator runs.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import unittest

import insights_reassignment_mode as insights

PROVENANCE = {"main_commit": "3cfeec3", "settings_sha256": None, "matching_config_sha256": None, "settings_file_sha256": "file",
              "reassignment_enabled": None, "reassignment_mode": None, "routing": "straight_line"}


def row(multiple, replicate, mode, cpu, wall, completion=99.6):
    r = dict(PROVENANCE)
    r.update({"multiple": multiple, "replicate": replicate, "mode": mode, "k": 300, "cars_per_request": 0.3,
              "meets_bar": completion >= 99.5, "reassignments": 0, "matcher_cpu_seconds": cpu, "wall_seconds": wall,
              "matcher_cpu_speedup_versus_re_decide_all": None, "wall_speedup_versus_re_decide_all": None,
              "requests_completed": 996, "requests_canceled": 4})
    for w in ("full", "steady"):
        for m in insights.RATES:
            r[f"{w}_{m}"] = 100.0
        r[f"{w}_completion_percent"] = completion
    return r


class ModeInsightsTests(unittest.TestCase):
    def test_mode_label(self):
        self.assertEqual(insights.mode_of(False, {"reassignment_mode": "new_car_only"}), "off")
        self.assertEqual(insights.mode_of(True, {}), "re_decide_all")
        self.assertEqual(insights.mode_of(True, {"reassignment_mode": "new_car_only"}), "new_car_only")

    def test_speedup_is_relative_to_the_same_replicates_re_decide_all_run(self):
        rows = insights.add_speedups([row(1.0, 0, "re_decide_all", 0.6, 0.9), row(1.0, 0, "off", 0.3, 0.5),
                                      row(1.0, 1, "re_decide_all", 0.5, 0.8), row(1.0, 1, "off", 0.25, 0.6)])
        self.assertEqual(rows[0]["matcher_cpu_speedup_versus_re_decide_all"], 1.0)
        self.assertEqual(rows[1]["matcher_cpu_speedup_versus_re_decide_all"], 2.0)
        self.assertEqual(rows[1]["wall_speedup_versus_re_decide_all"], 1.8)
        self.assertEqual(rows[3]["matcher_cpu_speedup_versus_re_decide_all"], 2.0)

    def test_level_rows_average_replicates_and_count_runs_meeting_the_bar(self):
        rows = insights.add_speedups([row(4.0, 0, "re_decide_all", 12, 16), row(4.0, 1, "re_decide_all", 14, 18),
                                      row(4.0, 0, "off", 3, 6), row(4.0, 1, "off", 3.5, 7, completion=99.0)])
        levels = insights.level_rows(rows, PROVENANCE)
        off = next(l for l in levels if l["mode"] == "off")
        self.assertEqual(off["replicates"], 2)
        self.assertEqual(off["replicates_meeting_bar"], 1)
        self.assertEqual(off["mean_matcher_cpu_seconds"], 3.25)
        self.assertEqual(off["mean_matcher_cpu_speedup_versus_re_decide_all"], 4.0)


if __name__ == "__main__":
    unittest.main()
