"""Tests for phase 3b: censored reporting, the pooled-bar fixes, excluded levels in the fits, the OSRM spot-check helpers and the
edge-effect comparison. The synthetic generator has its own file (test_density_synthetic.py)."""
from __future__ import annotations

import csv
import json
import math
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import density_aggregate as agg
import density_edge_effect as edge
import density_fleet_search as search
import density_osrm_check as osrm
from test_density_replicates import MULTIPLES, synthetic_rows

try:
    import density_fits as fits
except ImportError:  # scipy and numpy are only needed for the fits
    fits = None


def replicate_rows(masters_per_request, reached, requests=125):
    rows = []
    for r, (ratio, ok) in enumerate(zip(masters_per_request, reached)):
        k = round(0.8 * requests) if ok else None
        rows.append({"multiple": 0.125, "replicate": r, "requests_per_hour": 62.5, "k_star": k, "cars_per_request": 0.8 if ok else None,
                     "master_cars": round(ratio * requests), "master_cars_per_request": ratio, "runs": 5}
                    | {f"{w}_{n}": 1.0 for w in ("full", "steady") for n in agg.METRIC_KEYS})
    return rows


class CensoredReportTests(unittest.TestCase):
    def test_censored_replicates_show_the_range_of_their_master_ratios(self):
        rows = replicate_rows([1.312, 0.9, 1.208, 0.9, 0.9, 1.152, 1.28, 0.9], [0, 1, 0, 1, 1, 0, 0, 1])
        level = agg.level_rows([], rows)[0]
        self.assertEqual((level["replicates"], level["replicates_reached"], level["replicates_censored"]), (8, 4, 4))
        self.assertEqual((level["censored_master_cars_per_request_min"], level["censored_master_cars_per_request_max"]), (1.152, 1.312))
        line = agg.markdown_table([level]).splitlines()[2]
        self.assertIn("K* above master (>1.15–1.31 cars/request) in 4 of 8", line)

    def test_a_level_without_censoring_says_none(self):
        level = agg.level_rows([], replicate_rows([1.0, 1.0], [1, 1]))[0]
        self.assertEqual(level["replicates_censored"], 0)
        self.assertIn("| none |", agg.markdown_table([level]))


def cell(requests, completed, waits=None, capped=False):
    return {"requests": requests, "completed": completed, "waits": [100] * completed if waits is None else waits, "capped": capped}


class PooledBarTests(unittest.TestCase):
    def test_resamples_that_never_pass_are_kept_and_the_upper_end_is_censored(self):
        # replicate 0 never completes enough alone, the others pass from 0.4: some resamples hold only replicate 0
        grid = {c: {0: cell(100, 90), **{r: cell(100, 100 if c >= 0.4 else 90) for r in (1, 2)}} for c in (0.3, 0.4, 0.5)}
        low, high, never = agg.bootstrap_pooled(grid, [0, 1, 2], draws=400)
        self.assertGreater(never, 0.0)  # the all-replicate-0 resamples (1 in 27) are counted, not dropped
        self.assertIsNone(high)  # the 97.5th percentile is inside the never-pass part only when its share passes 2.5%

    def test_a_grid_that_always_passes_has_no_never_pass_share(self):
        grid = {c: {r: cell(100, 100) for r in range(3)} for c in (0.3, 0.4)}
        low, high, never = agg.bootstrap_pooled(grid, [0, 1, 2], draws=50)
        self.assertEqual((low, high, never), (0.3, 0.3, 0.0))

    def test_pooled_at_reports_trips_waits_and_the_capped_replicates(self):
        grid = {0.5: {0: cell(100, 100, [100] * 50 + [300] * 50), 1: cell(100, 99, [200] * 99, capped=True)}}
        at = agg.pooled_at(grid, [0, 1], 0.5)
        self.assertEqual((at["completed_trips"], at["completion"]), (199, 0.995))
        self.assertEqual(at["capped_replicates"], [1])
        self.assertEqual(at["p90_wait"], 300)


class LiftedCapTests(unittest.TestCase):
    """Each replicate runs up to its own master, then is held there and flagged capped (it used to stop at the smallest master)."""

    def test_grid_runs_every_replicate_to_its_own_master(self):
        class FakeEvaluator:
            instances = {}

            def __init__(self, binary, level, folder, probe_log):
                self.level = Path(level)
                self.request_count = 10
                self.calls = []
                FakeEvaluator.instances[self.level.name] = self

            def __call__(self, k):
                self.calls.append(k)
                out = self.level / f"out_{k}"
                out.mkdir(exist_ok=True)
                (out / "trips.csv").write_text("status,wait_seconds\n" + "completed,100\n" * 10)
                return search.Outcome(1.0, 100.0, 100.0, extra={"output_dir": str(out), "completed": 10})

        with tempfile.TemporaryDirectory() as d:
            ladders = []
            for r, master in enumerate((12, 20)):
                level = Path(d) / "ladder" / search.level_name(0.5, r)
                level.mkdir(parents=True)
                (level / "fleet_order.csv").write_text("a\n" + "x\n" * master)
                ladders.append(level.parent)
            with mock.patch.object(agg.search, "BarEvaluator", FakeEvaluator), \
                    mock.patch.object(agg.search, "read_rows", lambda p: (["a"], [["x"]] * (12 if "replicate_0" in str(p) else 20))), \
                    mock.patch.object(agg, "completed_waits", lambda p: [100] * 10), \
                    mock.patch.object(agg, "find_level", lambda ladders, name: Path(d) / "ladder" / name):
                grid = agg.run_pooled_grid("rhs", ladders, d, 0.5, [0, 1], [0.5, 1.0, 1.5, 2.0, 2.5, 3.0])
        self.assertEqual(sorted(grid), [0.5, 1.0, 1.5, 2.0, 2.5])  # ends at the first value where every replicate is capped
        self.assertEqual([grid[c][0]["k"] for c in sorted(grid)], [5, 10, 12, 12, 12])  # replicate 0 is held at its master of 12
        self.assertEqual([grid[c][1]["k"] for c in sorted(grid)], [5, 10, 15, 20, 20])  # replicate 1 keeps going to 20
        self.assertEqual([grid[c][0]["capped"] for c in sorted(grid)], [False, False, True, True, True])
        self.assertEqual([grid[c][1]["capped"] for c in sorted(grid)], [False, False, False, False, True])
        self.assertEqual(FakeEvaluator.instances["multiple_0.5_replicate_0"].calls, [5, 10, 12])  # K = 12 ran once for both capped points


@unittest.skipIf(fits is None, "scipy or numpy not installed")
class ExcludedLevelFitTests(unittest.TestCase):
    def test_excluded_level_leaves_the_fit_and_moves_the_reference_point(self):
        rows = synthetic_rows()
        full = fits.summarize(rows, draws=5)
        trimmed = fits.summarize(rows, draws=5, exclude_multiples=(0.125,))
        self.assertEqual(full["points"]["utilization"], 21)
        self.assertEqual(trimmed["points"]["utilization"], 18)
        self.assertEqual(trimmed["excluded_multiples"], [0.125])
        self.assertEqual(trimmed["lowest_multiple_in_fit"], 0.25)
        self.assertEqual(full["lowest_multiple_in_fit"], 0.125)

    def test_noise_free_parameters_survive_dropping_the_lowest_level(self):
        rows = synthetic_rows()
        result = fits.summarize(rows, draws=5, exclude_multiples=(0.125,))
        self.assertAlmostEqual(result["logistic"]["u_hi"]["fit"], 0.6, places=2)
        self.assertAlmostEqual(result["power_floor"]["c_inf"]["fit"], 240.0, delta=2.0)


class OsrmCheckTests(unittest.TestCase):
    BASE = 'name = "x"\nrouting = "straight_line"\nseed = 1\n'

    def test_settings_switch_to_osrm_and_point_at_the_copied_cache(self):
        text = osrm.osrm_settings_text(self.BASE, "http://127.0.0.1:5000", "/m/metadata.json", "/c/cache_copy.jsonl")
        self.assertIn('routing = "osrm"', text)
        self.assertNotIn("straight_line", text)
        self.assertIn('cache_path = "/c/cache_copy.jsonl"', text)
        self.assertIn('url = "http://127.0.0.1:5000"', text)

    def test_settings_refuse_a_base_that_is_not_straight_line(self):
        with self.assertRaises(ValueError):
            osrm.osrm_settings_text('routing = "osrm"\n', "u", "m", "c")

    def test_progress_line_is_read_from_the_last_line(self):
        text = "starting\rsim 10% elapsed 12s\rsim 25.5% elapsed 40s"
        self.assertEqual(osrm.progress_of(text), (25.5, 40))
        self.assertEqual(osrm.progress_of(""), (None, None))

    def test_projection_waits_for_five_percent(self):
        self.assertIsNone(osrm.projected_seconds(2.0, 60))
        self.assertEqual(osrm.projected_seconds(10.0, 60), 600.0)

    def test_stop_when_the_projection_or_the_wall_time_passes_the_limit(self):
        self.assertFalse(osrm.should_stop(50.0, 300, 300, 1800))  # projects 600 s
        self.assertTrue(osrm.should_stop(10.0, 300, 300, 1800))  # projects 3,000 s
        self.assertTrue(osrm.should_stop(None, None, 1801, 1800))
        self.assertFalse(osrm.should_stop(None, None, 100, 1800))

    def test_a_closed_port_is_reported_as_down(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertFalse(osrm.server_up(f"http://127.0.0.1:{port}"))

    def test_guarded_run_reports_finished_stopped_and_failed(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log"
            self.assertEqual(osrm.run_guarded(["true"], log, 60)["status"], "finished")
            self.assertEqual(osrm.run_guarded(["false"], log, 60)["status"], "failed")
            self.assertEqual(osrm.run_guarded(["sleep", "30"], log, 0.2, poll_seconds=0.1)["status"], "stopped")

    def test_straight_line_numbers_come_from_the_k_star_probe(self):
        result = {"k_star": 100, "probes": [{"k": 90, "slack": 0.4}, {"k": 100, "slack": -0.01, "binding": "p90", "completion": 0.996,
                                                                      "median_wait": 200.0, "p90_wait": 540.0}],
                  "metrics": {"full": {"utilization": 0.4, "empty_share": 0.2, "kilometres_per_trip": 7.0, "mean_pickup_meters": 1500.0}}}
        out = osrm.straight_line_numbers(result)
        self.assertEqual((out["slack"], out["p90_wait"], out["utilization"]), (-0.01, 540.0, 0.4))


def level_table(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=sorted({k for r in rows for k in r}))
        w.writeheader()
        w.writerows(rows)


class EdgeEffectTests(unittest.TestCase):
    def levels(self, cars):
        return {m: {"multiple": str(m), "requests_per_square_kilometre_hour": str(m * 0.24), "replicates": "3", "replicates_reached": "3",
                    "geometric_mean_k_star": "100", "geometric_mean_cars_per_request": str(cars(m)), "mean_full_utilization": str(0.1 * m)}
                for m in MULTIPLES}

    def test_ratio_and_utilization_gap_per_level(self):
        rows = edge.comparison_rows(self.levels(lambda m: 0.5 / m), self.levels(lambda m: 1.0 / m))
        self.assertEqual(len(rows), 7)
        self.assertEqual({r["synthetic_over_austin_cars_per_request"] for r in rows}, {2.0})
        self.assertEqual({r["synthetic_minus_austin_utilization"] for r in rows}, {0.0})

    def test_only_levels_in_both_cities_are_compared(self):
        synthetic = self.levels(lambda m: 1.0)
        del synthetic[8.0]
        self.assertEqual(len(edge.comparison_rows(self.levels(lambda m: 1.0), synthetic)), 6)

    def test_a_missing_value_gives_an_empty_ratio(self):
        austin = self.levels(lambda m: 1.0)
        austin[1.0]["geometric_mean_cars_per_request"] = ""
        row = [r for r in edge.comparison_rows(austin, self.levels(lambda m: 1.0)) if r["multiple"] == 1.0][0]
        self.assertIsNone(row["synthetic_over_austin_cars_per_request"])

    @unittest.skipIf(fits is None, "scipy or numpy not installed")
    def test_fit_rows_list_parameters_and_points_for_each_named_fit(self):
        result = fits.summarize(synthetic_rows(noise=0.01), draws=5)
        rows = edge.fit_rows([("a", result), ("b", result)])
        self.assertEqual(len(rows), 2 * (4 + 3 + 4))
        self.assertIn("utilization_knee (multiple)", {r["quantity"] for r in rows})


if __name__ == "__main__":
    unittest.main()
