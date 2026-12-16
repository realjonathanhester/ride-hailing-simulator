"""Tests for the rate-based density ladder configuration: the configurable service bar, the lean bracketing,
the config file, the server check and the rate ladder tables. Standard library only; no simulator runs.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import json
import tempfile
import unittest
from pathlib import Path

import density_fleet_search as search
import density_replicate_run as replicate_run
import insights_density_ladder as insights

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "density_ladder_rates_osrm.toml"
NEW_BAR = search.Bar(0.98, 600.0, None)


def step(threshold, calls=None):
    """Evaluator under the new bar: feasible when K >= threshold (completion and p90 both step there)."""
    def evaluate(k):
        if calls is not None:
            calls.append(k)
        feasible = k >= threshold
        return search.Outcome(0.99 if feasible else 0.95, 300.0, 500.0 if feasible else 700.0)
    return evaluate


class BarTests(unittest.TestCase):
    def test_default_bar_is_unchanged(self):
        self.assertEqual(search.slack(search.Outcome(0.997, 224, 550))[0], 0.0)
        self.assertEqual(search.slack(search.Outcome(0.997, 224, 605))[1], "p90")
        self.assertEqual(search.slack(search.Outcome(0.985, 100, 100))[1], "completion")

    def test_bar_without_median_ignores_the_median(self):
        self.assertNotIn("median", search.slack_terms(search.Outcome(0.99, 900.0, 500.0), NEW_BAR))
        s, binding = search.slack(search.Outcome(0.99, 900.0, 500.0), NEW_BAR)
        self.assertLessEqual(s, 0)
        self.assertEqual(binding, "p90")

    def test_bar_without_median_completion_and_p90(self):
        s, binding = search.slack(search.Outcome(0.979, 100.0, 500.0), NEW_BAR)
        self.assertGreater(s, 0)
        self.assertEqual(binding, "completion")
        s, binding = search.slack(search.Outcome(0.999, 100.0, 601.0), NEW_BAR)
        self.assertGreater(s, 0)
        self.assertEqual(binding, "p90")
        self.assertLessEqual(search.slack(search.Outcome(0.98, 5000.0, 600.0), NEW_BAR)[0], 0)

    def test_bar_with_median(self):
        bar = search.Bar(0.98, 600.0, 224.0)
        self.assertIn("median", search.slack_terms(search.Outcome(0.99, 200.0, 500.0), bar))
        s, binding = search.slack(search.Outcome(0.99, 300.0, 500.0), bar)
        self.assertGreater(s, 0)
        self.assertEqual(binding, "median")
        self.assertLessEqual(search.slack(search.Outcome(0.99, 224.0, 600.0), bar)[0], 0)
        self.assertEqual(search.slack(search.Outcome(0.0, None, None), bar)[0], float("inf"))

    def test_missing_median_fails_only_when_the_bar_has_one(self):
        self.assertLessEqual(search.slack(search.Outcome(0.99, None, 500.0), NEW_BAR)[0], 0)
        self.assertEqual(search.slack(search.Outcome(0.99, None, 500.0), search.Bar(0.98, 600.0, 224.0))[0], float("inf"))


class LeanBracketingTests(unittest.TestCase):
    def test_feasible_warm_start_steps_down_by_0_9_then_0_8(self):
        calls = []
        result = search.search_fleet_size_lean(step(50, calls), 100, 1000, bar=NEW_BAR)
        self.assertEqual(calls[:3], [100, 90, 72])
        self.assertLessEqual(result["lower_infeasible"], 50)
        self.assertGreaterEqual(result["upper_feasible"], 50)
        self.assertTrue(result["converged"])
        self.assertLessEqual(result["runs"], 8)

    def test_infeasible_warm_start_steps_up_by_1_1_then_1_25(self):
        calls = []
        result = search.search_fleet_size_lean(step(200, calls), 100, 1000, bar=NEW_BAR)
        self.assertEqual(calls[:3], [100, 110, 138])  # 110 x 1.25 = 137.5, rounded up
        self.assertLessEqual(result["lower_infeasible"], 200)
        self.assertGreaterEqual(result["upper_feasible"], 200)

    def test_warm_start_near_k_star_needs_few_runs(self):
        calls = []
        search.search_fleet_size_lean(step(95, calls), 100, 1000, bar=NEW_BAR)
        self.assertEqual(calls[:2], [100, 90])
        self.assertLessEqual(len(calls), 5)

    def test_stops_at_the_run_cap(self):
        calls = []
        result = search.search_fleet_size_lean(step(900, calls), 10, 5000, bar=NEW_BAR, max_runs=8)
        self.assertEqual(len(calls), 8)
        self.assertEqual(result["runs"], 8)

    def test_supply_starved_at_the_top_of_the_master(self):
        result = search.search_fleet_size_lean(step(500, ), 100, 200, bar=NEW_BAR)
        self.assertTrue(result["supply_starved"])
        self.assertIsNone(result["k_star"])

    def test_tolerance_uses_two_cars_or_two_percent(self):
        result = search.search_fleet_size_lean(step(1000), 1050, 5000, bar=NEW_BAR)
        self.assertTrue(result["converged"])
        self.assertLessEqual(result["upper_feasible"] - result["lower_infeasible"], max(2, 0.02 * result["upper_feasible"]))
        self.assertLess(result["lower_infeasible"], 1000)
        self.assertGreaterEqual(result["upper_feasible"], 1000)
        self.assertLessEqual(result["k_star"] - 1000, max(2, 0.02 * 1000))

    def test_bar_with_median_changes_feasibility(self):
        def evaluate(k):  # median 300 s everywhere: fails a 224 s median condition, passes without one
            return search.Outcome(0.99 if k >= 50 else 0.95, 300.0, 500.0)
        without = search.search_fleet_size_lean(evaluate, 100, 1000, bar=NEW_BAR)
        self.assertLessEqual(without["lower_infeasible"], 50)
        self.assertGreaterEqual(without["upper_feasible"], 50)
        with_median = search.search_fleet_size_lean(evaluate, 100, 1000, bar=search.Bar(0.98, 600.0, 224.0))
        self.assertIsNone(with_median["k_star"])


class ConfigTests(unittest.TestCase):
    def test_committed_config(self):
        config = search.load_rate_ladder_config(CONFIG)
        self.assertEqual([l.requests_per_minute for l in config.levels], [1, 2, 4, 8, 16, 32, 64, 128])
        self.assertEqual([l.replicates for l in config.levels], [3, 3, 1, 1, 1, 1, 1, 1])
        self.assertEqual([l.warm_start_fleet for l in config.levels], [62, 93, 167, 288, 505, 949, 1893, 3799])
        self.assertEqual(config.routing, "osrm")
        self.assertTrue(config.cache_path)
        self.assertEqual(config.bar, NEW_BAR)
        self.assertEqual((config.tolerance_cars, config.tolerance_fraction, config.max_runs_per_level), (2, 0.02, 8))
        self.assertEqual([config.multiple(l.requests_per_minute) for l in config.levels],
                         [0.12, 0.24, 0.48, 0.96, 1.92, 3.84, 7.68, 15.36])
        self.assertEqual(config.bar_description(), "completion at least 98%, p90 wait at most 600 s, no median condition")

    def test_median_in_the_config_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            text = CONFIG.read_text().replace("# median_max_seconds = 224.0", "median_max_seconds = 224.0")
            path = Path(d) / "config.toml"
            path.write_text(text)
            self.assertEqual(search.load_rate_ladder_config(path).bar.median_max_seconds, 224.0)

    def test_routing_must_be_osrm(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.toml"
            path.write_text(CONFIG.read_text().replace('routing = "osrm"', 'routing = "straight_line"'))
            with self.assertRaises(ValueError):
                search.load_rate_ladder_config(path)

    def test_settings_switch_to_osrm_with_the_private_cache(self):
        config = search.load_rate_ladder_config(CONFIG)
        text = search.rate_ladder_settings_text(search.SETTINGS.read_text(), config, "/private/cache.jsonl")
        self.assertIn('routing = "osrm"', text)
        self.assertNotIn('routing = "straight_line"', text)
        self.assertIn('cache_path = "/private/cache.jsonl"', text)
        self.assertIn("reassignment_enabled = false", text)

    def test_down_server_stops_before_anything_runs(self):
        config = search.load_rate_ladder_config(CONFIG)
        down = search.RateLadderConfig(**{**config.__dict__, "url": "http://127.0.0.1:5999"})
        self.assertFalse(search.osrm_server_up(down.url))
        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / "work"
            with self.assertRaises(SystemExit):
                search.prepare_rate_ladder(down, work)
            self.assertFalse(work.exists())

    def test_replicate_cells_follow_the_config(self):
        config = search.load_rate_ladder_config(CONFIG)
        self.assertEqual(replicate_run.rate_ladder_cells(config),
                         [(1.0, 0), (1.0, 1), (1.0, 2), (2.0, 0), (2.0, 1), (2.0, 2)]
                         + [(r, 0) for r in (4.0, 8.0, 16.0, 32.0, 64.0, 128.0)])
        self.assertEqual(replicate_run.rate_ladder_cells(config, [4.0]), [(4.0, 0)])


def fake_result(rate, replicate, probes, k_star, requests):
    return {"requests_per_minute": rate, "multiple": rate * 0.12, "replicate": replicate, "requests": requests,
            "k_star": k_star, "runs": len(probes), "wall_seconds": 1.0, "converged": True, "status": "searched",
            "warm_start_fleet": 62, "settings_sha256_file": "abc",
            "probes": [{"k": k, "slack": -0.1 if k >= k_star else 0.5, "binding": "p90", "feasible": k >= k_star,
                        "completion": c / requests, "median_wait": 250.0, "p90_wait": 500.0,
                        "completed": c, "canceled": requests - c, "wall_seconds": 0.5} for k, c in probes]}


class InsightsTests(unittest.TestCase):
    def test_rows_are_labelled_by_rate_and_carry_the_bar_and_osrm_provenance(self):
        config = search.load_rate_ladder_config(CONFIG)
        results = [fake_result(1.0, 0, [(62, 119), (60, 118)], 60, 120),
                   fake_result(1.0, 1, [(62, 115)], 66, 120),
                   fake_result(4.0, 0, [(167, 475)], 167, 480)]
        provenance = insights.rate_provenance(config, "abc1234", results)
        self.assertEqual(provenance["bar_completion_min_percent"], 98.0)
        self.assertEqual(provenance["bar_p90_max_seconds"], 600.0)
        self.assertIsNone(provenance["bar_median_max_seconds"])
        self.assertEqual(provenance["routing"], "osrm")
        self.assertIn("no median condition", provenance["bar_description"])
        runs = insights.rate_run_rows(results, config, provenance)
        self.assertEqual(len(runs), 4)
        self.assertEqual(runs[0]["requests_per_minute"], 1.0)
        self.assertEqual(runs[0]["completion_percent"], round(100 * 119 / 120, 3))
        self.assertEqual(runs[0]["cancellation_percent"], round(100 * 1 / 120, 3))
        columns = list(runs[0])
        self.assertGreater(columns.index("completed"), columns.index("completion_percent"))
        self.assertGreater(columns.index("canceled"), columns.index("cancellation_percent"))
        levels = insights.rate_level_rows(results, config, provenance)
        self.assertEqual([r["requests_per_minute"] for r in levels], [1.0, 4.0])
        self.assertEqual(levels[0]["replicates"], 2)
        self.assertEqual(levels[0]["k_star_min"], 60)
        self.assertEqual(levels[0]["k_star_max"], 66)
        self.assertEqual(levels[0]["k_star_by_replicate"], "0:60 1:66")
        self.assertIsNotNone(levels[0]["k_star_spread_percent"])
        self.assertIsNone(levels[1]["k_star_spread_percent"])


if __name__ == "__main__":
    unittest.main()
