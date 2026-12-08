"""Tests for the supply-response curves: grid, rounding, capping, snapping, probe reuse checks and the percent-rate columns."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import density_supply_response as sr
import density_supply_response_plots as plots


class GridTests(unittest.TestCase):
    def test_grid_has_the_ten_ratios(self):
        self.assertEqual(sr.GRID, (0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0))
        self.assertEqual([p["grid_ratio"] for p in sr.grid_points(100, 1000)], list(sr.GRID))

    def test_nearest_car_with_halves_rounded_up(self):
        self.assertEqual(sr.round_half_up(132.5), 133)
        self.assertEqual(sr.round_half_up(132.4), 132)
        self.assertEqual(sr.round_half_up(132.6), 133)
        points = {p["grid_ratio"]: p for p in sr.grid_points(106, 299)}
        self.assertEqual(points[1.25]["k"], 133)  # 132.5
        points = {p["grid_ratio"]: p for p in sr.grid_points(318, 1185)}
        self.assertEqual((points[0.5]["k"], points[1.1]["k"], points[2.0]["k"]), (159, 350, 636))

    def test_cap_at_the_master_is_flagged(self):
        points = {p["grid_ratio"]: p for p in sr.grid_points(200, 250)}
        self.assertEqual((points[1.5]["k"], points[1.5]["capped"]), (250, True))
        self.assertEqual((points[1.25]["grid_k"], points[1.25]["capped"]), (250, False))  # exactly the master is not capped
        self.assertEqual((points[2.0]["grid_k"], points[2.0]["k"]), (400, 250))
        self.assertEqual(points[1.0]["capped"], False)

    def test_one_grid_point_per_ratio_even_when_capped_points_coincide(self):
        self.assertEqual(len(sr.grid_points(200, 250)), len(sr.GRID))


class SnapTests(unittest.TestCase):
    def test_within_one_percent(self):
        self.assertEqual(sr.snap(100, [101, 150]), 101)
        self.assertEqual(sr.snap(100, [99]), 99)
        self.assertIsNone(sr.snap(100, [101.5, 98]))
        self.assertEqual(sr.snap(100, [101]), 101)  # exactly 1% is inside

    def test_nearest_wins_and_ties_go_to_the_smaller(self):
        self.assertEqual(sr.snap(100, [101, 100]), 100)
        self.assertEqual(sr.snap(100, [99, 101]), 99)

    def test_no_candidates(self):
        self.assertIsNone(sr.snap(100, []))


class ReuseCheckTests(unittest.TestCase):
    def test_probes_are_collected_by_level_and_k(self):
        with tempfile.TemporaryDirectory() as d:
            for folder, k in (("a", 10), ("b", 20)):
                p = Path(d) / folder
                p.mkdir()
                (p / "probes.jsonl").write_text(json.dumps({"level": "L", "k": k}) + "\n\n")
            probes = sr.collect_probes([d])
            self.assertEqual(sorted(probes["L"]), [10, 20])
            self.assertEqual(probes["L"][10]["probe_log"], str(Path(d) / "a" / "probes.jsonl"))

    def test_outputs_need_trips_and_event_log(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("trips.csv", "supply_summary.csv", "run_summary.csv"):
                (Path(d) / name).write_text("")
            self.assertFalse(sr.outputs_complete(d))  # the search deleted trips.csv and the event log of probes other than K*
            (Path(d) / "supply_event_log.csv").write_text("")
            self.assertTrue(sr.outputs_complete(d))

    def test_input_hash_problems_names_the_mismatches(self):
        with tempfile.TemporaryDirectory() as d:
            level = Path(d) / "level"
            level.mkdir()
            for name in ("requests.csv", "supply.csv", "fleet_order.csv"):
                (level / name).write_text(name)
            settings = Path(d) / "settings.toml"
            settings.write_text("s")
            good = {"settings_sha256_file": sr.search.sha256_file(settings), "requests_sha256_file": sr.search.sha256_file(level / "requests.csv"),
                    "master_supply_sha256_file": sr.search.sha256_file(level / "supply.csv"),
                    "fleet_order_sha256_file": sr.search.sha256_file(level / "fleet_order.csv")}
            self.assertEqual(sr.input_hash_problems(good, level, settings), [])
            bad = dict(good, requests_sha256_file="0" * 64)
            self.assertEqual(sr.input_hash_problems(bad, level, settings), ["requests_sha256_file"])


class RateColumnTests(unittest.TestCase):
    def test_headline_columns_are_percent_rates_and_counts_come_last(self):
        headline = [c for c in sr.COLUMNS if "complet" in c or "cancel" in c]
        percent = [c for c in headline if c.endswith("_percent")]
        counts = [c for c in headline if c not in percent]
        self.assertTrue(percent)
        self.assertEqual(counts, ["full_completed", "full_canceled", "steady_completed", "steady_canceled"])
        self.assertGreater(min(sr.COLUMNS.index(c) for c in counts), max(sr.COLUMNS.index(c) for c in percent))

    def test_window_row_rates_are_percent_of_requests(self):
        trips = [{"requested_at": "10", "status": "completed", "wait_seconds": "100"},
                 {"requested_at": "20", "status": "completed", "wait_seconds": "300"},
                 {"requested_at": "30", "status": "canceled", "wait_seconds": ""},
                 {"requested_at": "40", "status": "completed", "wait_seconds": "200"},
                 {"requested_at": "500", "status": "canceled", "wait_seconds": ""}]
        row = sr.window_row(trips, None, 0, 100)
        self.assertEqual((row["requests"], row["completed"], row["canceled"]), (4, 3, 1))
        self.assertAlmostEqual(row["completion_percent"], 75.0)
        self.assertAlmostEqual(row["cancellation_percent"], 25.0)
        self.assertEqual((row["median_wait"], row["p90_wait"]), (200, 300))

    def test_empty_window_has_no_rate(self):
        self.assertIsNone(sr.window_row([], None, 0, 10)["completion_percent"])


class PlotTests(unittest.TestCase):
    def rows(self):
        rows = []
        for m in (0.25, 1.0, 4.0):
            for r in range(3):
                for g in sr.GRID:
                    rows.append({"multiple": m, "replicate": r, "grid_ratio": g, "k_over_k_star": g, "cars_per_request": g * 0.3,
                                 **{f"{w}_{k}": 50.0 + 10 * g + r for w in ("full", "steady")
                                    for k, _ in plots.METRICS}})
        return rows

    def test_thirty_two_small_pngs(self):
        with tempfile.TemporaryDirectory() as d:
            paths = plots.make_all(self.rows(), d)
            self.assertEqual(len(paths), 2 * len(plots.METRICS) * len(plots.AXES))
            for p in paths:
                self.assertEqual(p.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                self.assertLess(p.stat().st_size, 120_000)

    def test_summary_is_mean_and_min_max_over_replicates(self):
        s = plots.summarize(self.rows(), 1.0, 1.0, "k_over_k_star", "full_utilization")
        self.assertEqual(s, (1.0, 61.0, 60.0, 62.0))

    def test_plot_metrics_use_percent_for_completion_and_cancellation(self):
        names = [k for k, _ in plots.METRICS]
        self.assertIn("completion_percent", names)
        self.assertIn("cancellation_percent", names)
        self.assertFalse([n for n in names if n in ("completed", "canceled")])


if __name__ == "__main__":
    unittest.main()
