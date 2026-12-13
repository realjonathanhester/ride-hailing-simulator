"""Tests for density_replicate_run.py, density_aggregate.py, density_fits.py and density_plots.py.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
Everything uses small synthetic inputs, so no simulator runs.
"""
import math
import random
import tempfile
import unittest
from pathlib import Path

import density_aggregate as agg
import density_fleet_search as search
import density_replicate_run as runner

try:
    import numpy as np
    import density_fits as fits
    import density_plots as plots
except ImportError:  # scipy, numpy and matplotlib are only needed for the fits and plots
    np = fits = plots = None

MULTIPLES = [0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0]


def synthetic_rows(replicates=3, noise=0.0, seed=1, starved=()):
    """Rows shaped like the per-replicate CSV, following a logistic utilization and a power-plus-floor car curve."""
    rng = random.Random(seed)
    rows = []
    for m in MULTIPLES:
        for r in range(replicates):
            x = math.log2(m)
            u = float(fits.logistic(x, 0.2, 0.6, 0.0, 1.2)) + rng.gauss(0, noise)
            c = float(fits.power_floor(m, 240.0, 380.0, 0.6)) * (1 + rng.gauss(0, noise))
            reached = (m, r) not in starved
            rows.append({"multiple": m, "replicate": r, "k_star": 100 if reached else None, "master_cars": 200,
                         "k_star_share_of_master": 0.5 if reached else None, "binding_at_k_star": "p90" if reached else None,
                         "full_utilization": u if reached else None, "full_cars_per_1000_requests_per_hour": c if reached else None,
                         "full_empty_share": 0.4, "full_pickup_share": 0.3, "full_empty_kilometres_per_trip": 2.0,
                         "full_occupied_kilometres_per_trip": 5.0, "full_trips_per_vehicle_hour": 2.5})
    return rows


class RunnerTests(unittest.TestCase):
    def test_plan_counts_and_order(self):
        cells = runner.plan_cells()
        self.assertEqual(len(cells), 7 + 3 + 2 * 5)
        self.assertEqual(sum(1 for m, _ in cells if m == 0.125), 7)
        self.assertTrue(all(r >= 1 for _, r in cells))
        self.assertEqual([m for m, _ in cells], sorted(m for m, _ in cells))

    def test_projection_scales_by_the_observed_ratio_but_never_below_one(self):
        self.assertEqual(runner.projected_total(10, 100), 110)
        self.assertEqual(runner.projected_total(10, 100, expected_done=100, actual_done=200), 210)
        self.assertEqual(runner.projected_total(10, 100, expected_done=100, actual_done=50), 110)

    def test_projection_ignores_the_ratio_until_enough_work_is_done(self):
        self.assertEqual(runner.projected_total(10, 100, expected_done=0.3, actual_done=1.7), 110)
        self.assertEqual(runner.projected_total(10, 100, expected_done=59, actual_done=590), 110)

    def run_budget(self, budget, actual_factor=1.0):
        cells = [(1.0, 1), (1.0, 2), (4.0, 1), (4.0, 2)]
        expected = {c: 100.0 for c in cells}
        now = [0.0]
        order = []

        def run_cell(m, r):
            order.append((m, r))
            now[0] += 100.0 * actual_factor
        done, left, projections = runner.run_plan(cells, expected, run_cell, budget, clock=lambda: now[0], log=lambda m: None)
        return done, left, projections, order

    def test_runs_everything_inside_the_budget_strictly_in_order(self):
        done, left, projections, order = self.run_budget(500)
        self.assertEqual(done, order)
        self.assertEqual(left, [])
        self.assertEqual(projections, [400.0] * 4)

    def test_stops_when_the_projection_passes_the_budget(self):
        done, left, projections, order = self.run_budget(500, actual_factor=1.5)  # runs take 1.5x as long as expected
        self.assertEqual(done, [(1.0, 1)])
        self.assertEqual(left, [(1.0, 2), (4.0, 1), (4.0, 2)])
        self.assertEqual(order, [(1.0, 1)])

    def test_stops_before_the_first_cell_when_the_estimate_alone_is_too_big(self):
        done, left, _, order = self.run_budget(399)
        self.assertEqual((done, order), ([], []))
        self.assertEqual(len(left), 4)


@unittest.skipIf(fits is None, "scipy, numpy or matplotlib not installed")
class FitTests(unittest.TestCase):
    def test_recovers_noise_free_parameters(self):
        result = fits.fit_all(synthetic_rows())
        self.assertAlmostEqual(result["logistic"]["x0"], 0.0, places=2)
        self.assertAlmostEqual(result["power_floor"]["b"], 0.6, places=2)
        self.assertAlmostEqual(result["power_floor"]["c_inf"], 240.0, delta=1.0)

    def test_extrapolation_flags(self):
        result = fits.summarize(synthetic_rows(noise=0.01), draws=40)
        for key in ("utilization_knee", "utilization_ninety", "cars_knee", "cars_ninety"):
            point = result[key]
            if point["multiple"] is not None:
                self.assertEqual(point["extrapolated_beyond_8x"], point["multiple"] > 8.0)
        self.assertTrue(fits.describe(math.log2(16))["extrapolated_beyond_8x"])
        self.assertFalse(fits.describe(math.log2(8))["extrapolated_beyond_8x"])
        self.assertIsNone(fits.describe(None)["multiple"])

    def test_bootstrap_is_deterministic_for_a_seed_and_ranges_contain_the_fit_for_clean_data(self):
        rows = synthetic_rows(noise=0.01)
        a = fits.summarize(rows, draws=30, seed=5)
        b = fits.summarize(rows, draws=30, seed=5)
        self.assertEqual(a, b)
        low, high = a["power_floor"]["b"]["bootstrap_range"]
        self.assertLessEqual(low, a["power_floor"]["b"]["fit"] + 0.2)
        self.assertGreaterEqual(high, a["power_floor"]["b"]["fit"] - 0.2)

    def test_replicates_that_never_met_the_bar_are_left_out(self):
        rows = synthetic_rows(starved={(0.125, 0), (0.125, 1)})
        self.assertEqual(fits.fit_all(rows)["points"]["utilization"], 7 * 3 - 2)
        m, _ = fits.points(rows, "full_utilization")
        self.assertEqual(sum(1 for v in m if v == 0.125), 1)

    def test_utilization_knee_is_past_the_steepest_doubling(self):
        params = [0.2, 0.6, 0.0, 1.0]
        knee, ninety = fits.utilization_points(params)
        self.assertGreater(knee, 0.0)
        self.assertGreater(ninety, -3.0)


class AggregateTests(unittest.TestCase):
    def test_geometric_mean_is_the_mean_of_logs(self):
        self.assertAlmostEqual(agg.geometric_mean([100, 400]), 200.0)

    def test_noise_calibration_uses_the_fixed_fleet_probe_of_every_replicate(self):
        def result(rep, median, start):
            probe = {"completion": 0.996, "p90_wait": 500.0, "slack": 0.0, "binding": "median"}
            return {"multiple": 1.0, "replicate": rep, "start_k": start,
                    "probes": [{"k": 300, "median_wait": 999.0, **probe}, {"k": 318, "median_wait": median, **probe}]}
        out = agg.noise_calibration([result(0, 214.0, 300), result(1, 240.0, 318), result(2, 230.0, 318)])
        self.assertEqual(out["fixed_fleet"], 318)
        self.assertEqual([c["k"] for c in out["cells"]], [318, 318, 318])
        self.assertEqual(out["spread"]["median_wait"]["min"], 214.0)
        self.assertEqual(out["spread"]["median_wait"]["max"], 240.0)

    def test_pooled_bar_allows_a_cancel_that_a_single_small_replicate_cannot(self):
        def cell(completed, requests=125):
            return {"requests": requests, "completed": completed, "waits": [100] * completed}
        single = search.slack(agg.pooled_outcome([cell(124)]))[0]
        pooled = search.slack(agg.pooled_outcome([cell(124)] + [cell(125)] * 7))[0]
        self.assertGreater(single, 0)  # 124 of 125 is 99.2%, under the 99.5% bar
        self.assertLessEqual(pooled, 0)  # 999 of 1,000 passes

    def test_pooled_k_star_needs_every_larger_grid_point_to_pass(self):
        def cells(completed):
            return {0: {"requests": 1000, "completed": completed, "waits": [100] * completed}}
        grid = {0.2: cells(900), 0.3: cells(1000), 0.4: cells(990), 0.5: cells(1000)}
        self.assertEqual(agg.pooled_k_star(grid, [0]), 0.5)
        grid[0.4] = cells(1000)
        self.assertEqual(agg.pooled_k_star(grid, [0]), 0.3)
        grid[0.5] = cells(900)
        self.assertIsNone(agg.pooled_k_star(grid, [0]))

    def test_pooled_bootstrap_is_deterministic(self):
        grid = {c: {r: {"requests": 125, "completed": 125 if c >= 0.4 else 120, "waits": [100] * 120} for r in range(4)} for c in (0.3, 0.4, 0.5)}
        self.assertEqual(agg.bootstrap_pooled(grid, [0, 1, 2, 3], draws=50), agg.bootstrap_pooled(grid, [0, 1, 2, 3], draws=50))

    def test_level_rows_count_reached_replicates_and_leave_out_the_rest(self):
        rows = [{"multiple": 1.0, "replicate": r, "requests_per_hour": 500.0, "k_star": k, "cars_per_request": (k or 0) / 1000, "master_cars_per_request": 1.0}
                | {"runs": 5} | {f"{w}_{n}": None for w in ("full", "steady") for n in agg.METRIC_KEYS} for r, k in enumerate([300, 330, None])]
        level = agg.level_rows([], rows)[0]
        self.assertEqual((level["replicates"], level["replicates_reached"]), (3, 2))
        self.assertEqual((level["min_k_star"], level["max_k_star"]), (300, 330))
        self.assertAlmostEqual(level["geometric_mean_k_star"], math.sqrt(300 * 330), places=1)

    @unittest.skipIf(fits is None, "scipy, numpy or matplotlib not installed")
    def test_markdown_table_has_one_line_per_level(self):
        rows = synthetic_rows()
        for r in rows:
            r["requests_per_hour"] = 500.0 * r["multiple"]
            r["cars_per_request"] = 0.3
            r.update({f"{w}_{n}": 1.0 for w in ("full", "steady") for n in agg.METRIC_KEYS})
        table = agg.markdown_table(agg.level_rows([], rows))
        self.assertEqual(len(table.strip().splitlines()), 2 + 7)

    def test_replicate_columns_record_seeds_and_input_hashes(self):
        for name in ("build_seed", "request_stream", "supply_stream", "ramp_seed", "requests_sha256", "master_supply_sha256", "fleet_order_sha256"):
            self.assertIn(name, agg.REPLICATE_COLUMNS)


@unittest.skipIf(fits is None, "scipy, numpy or matplotlib not installed")
class PlotTests(unittest.TestCase):
    def test_six_small_pngs(self):
        rows = synthetic_rows(noise=0.01, starved={(0.125, 1)})
        result = fits.summarize(rows, draws=10)
        with tempfile.TemporaryDirectory() as d:
            paths = plots.make_all(rows, result, d)
            self.assertEqual([p.stem for p in paths], plots.NAMES)
            for p in paths:
                self.assertEqual(p.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                self.assertLess(p.stat().st_size, 120_000)


if __name__ == "__main__":
    unittest.main()
