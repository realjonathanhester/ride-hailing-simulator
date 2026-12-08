"""Tests for ramp_supply.py and steady_state_metrics.py. Standard library only.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import csv
import json
import os
import random
import tempfile
import unittest
from pathlib import Path

import ramp_supply
import steady_state_metrics

HERE = Path(__file__).resolve().parent
PEAK = HERE / "peak_under_tune"


def rows_of(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def shifts_of(path):
    return {r["supply_id"]: (int(r["online_at"]), int(r["offline_at"])) for r in rows_of(path)}


def online_at(shifts, t):
    return sum(1 for a, b in shifts.values() if a <= t < b)


class RampSupplyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.requests = PEAK / "requests.csv"
        cls.supply = PEAK / "supply.csv"
        cls.canonical = shifts_of(cls.supply)
        times = [int(r["requested_at"]) for r in rows_of(cls.requests)]
        cls.first, cls.last = min(times), max(times)
        cls.stats = ramp_supply.ramp_supply(cls.requests, cls.supply, cls.dir / "a.csv", seed=7,
                                            stats_path=cls.dir / "a.json")
        cls.ramped = shifts_of(cls.dir / "a.csv")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_same_seed_is_byte_identical_and_other_seed_differs(self):
        ramp_supply.ramp_supply(self.requests, self.supply, self.dir / "b.csv", seed=7, stats_path=self.dir / "b.json")
        self.assertEqual((self.dir / "a.csv").read_bytes(), (self.dir / "b.csv").read_bytes())
        self.assertEqual((self.dir / "a.json").read_bytes(), (self.dir / "b.json").read_bytes())
        ramp_supply.ramp_supply(self.requests, self.supply, self.dir / "c.csv", seed=8)
        self.assertNotEqual((self.dir / "a.csv").read_bytes(), (self.dir / "c.csv").read_bytes())

    def test_input_row_order_does_not_matter(self):
        fields, rows = ramp_supply.read_csv(self.supply)
        random.Random(1).shuffle(rows)
        ramp_supply.write_csv(self.dir / "shuffled.csv", fields, rows)
        ramp_supply.ramp_supply(self.requests, self.dir / "shuffled.csv", self.dir / "d.csv", seed=7)
        self.assertEqual((self.dir / "a.csv").read_bytes(), (self.dir / "d.csv").read_bytes())

    def test_rows_ids_and_other_columns_are_preserved(self):
        self.assertEqual(set(self.ramped), set(self.canonical))
        self.assertEqual(len(rows_of(self.dir / "a.csv")), len(rows_of(self.supply)))
        canonical = {r["supply_id"]: r for r in rows_of(self.supply)}
        for r in rows_of(self.dir / "a.csv"):
            for column in r:
                if column not in ("online_at", "offline_at"):
                    self.assertEqual(r[column], canonical[r["supply_id"]][column])

    def test_peak_fleet_size_is_preserved_and_never_exceeded(self):
        self.assertEqual(self.stats["peak_online_in_request_window_ramped"], self.stats["peak_online_in_request_window_canonical"])
        self.assertLessEqual(self.stats["peak_online_ramped"], self.stats["peak_online_canonical"])
        for t in range(self.first - 1800, self.last + 4000, 60):
            self.assertLessEqual(online_at(self.ramped, t), online_at(self.canonical, t), t)

    def test_edge_only_keeps_supply_inside_the_request_window_unchanged(self):
        for supply_id, (a, b) in self.ramped.items():
            ca, cb = self.canonical[supply_id]
            self.assertGreaterEqual(a, ca)
            self.assertLessEqual(b, cb)
            inside = lambda x, y: max(0, min(y, self.last) - max(x, self.first))
            self.assertEqual(inside(a, b), inside(ca, cb), supply_id)
        for t in range(self.first, self.last + 1, 30):
            self.assertEqual(online_at(self.ramped, t), online_at(self.canonical, t), t)
        self.assertEqual(self.stats["car_hours_removed"]["inside_request_window"], 0)

    def test_starts_ramp_up_over_the_lead_instead_of_stepping_at_the_first_request(self):
        at_first = [s for s, (a, b) in self.canonical.items() if a <= self.first < b]
        self.assertEqual(online_at(self.ramped, self.first), online_at(self.canonical, self.first))
        starts = [self.ramped[s][0] for s in at_first]
        self.assertGreaterEqual(min(starts), self.first - 900)
        per_minute = {}
        for s in starts:
            if s < self.first:
                per_minute[s // 60] = per_minute.get(s // 60, 0) + 1
        self.assertLessEqual(max(per_minute.values()), 0.15 * len(at_first))
        self.assertLess(online_at(self.ramped, self.first - 600), online_at(self.ramped, self.first - 60))
        self.assertLess(sum(1 for s in starts if s == self.first), 0.1 * len(at_first))

    def test_tail_is_trimmed_but_never_before_the_last_request_or_below_the_minimum_shift(self):
        self.assertGreater(self.stats["car_hours_removed"]["after_last_request"], 0)
        for supply_id, (a, b) in self.ramped.items():
            ca, cb = self.canonical[supply_id]
            if cb > self.last:
                self.assertGreaterEqual(b, self.last)
            self.assertGreaterEqual(b - a, min(cb - ca, 900))

    def test_stats_are_consistent(self):
        s = self.stats
        removed = sum(s["car_hours_removed"].values())
        self.assertAlmostEqual(removed, s["car_hours_canonical"] - s["car_hours_ramped"], delta=0.01)
        curve = s["fleet_curve"]
        n = len(curve["canonical"])
        self.assertEqual((len(curve["ramped"]), len(curve["target"])), (n, n))
        for k in (0, n // 3, n // 2, n - 2):
            t = curve["start_epoch"] + k * curve["step_seconds"]
            self.assertEqual(curve["ramped"][k], online_at(self.ramped, t))
            self.assertEqual(curve["canonical"][k], online_at(self.canonical, t))
        with open(self.dir / "a.json") as f:
            self.assertEqual(json.load(f)["seed"], 7)

    def test_demand_following_only_trims_and_more_slack_keeps_more_cars(self):
        hours = []
        for slack in (1.0, 1.5, 2.5):
            stats = ramp_supply.ramp_supply(self.requests, self.supply, self.dir / "f.csv", mode="demand_following", slack=slack, seed=7)
            hours.append(stats["car_hours_ramped"])
            self.assertLessEqual(stats["peak_online_ramped"], stats["peak_online_canonical"])
            for supply_id, (a, b) in shifts_of(self.dir / "f.csv").items():
                ca, cb = self.canonical[supply_id]
                self.assertTrue(ca <= a < b <= cb, supply_id)
                self.assertGreaterEqual(b - a, min(cb - ca, 900))
        self.assertLessEqual(hours[0], hours[1])
        self.assertLessEqual(hours[1], hours[2])
        self.assertLess(hours[0], self.stats["car_hours_canonical"])

    def test_bad_arguments_are_rejected(self):
        with self.assertRaises(ValueError):
            ramp_supply.ramp_supply(self.requests, self.supply, self.dir / "x.csv", mode="nonsense")
        with self.assertRaises(ValueError):
            ramp_supply.ramp_supply(self.requests, self.supply, self.dir / "x.csv", slack=0)

    def test_committed_files_regenerate_byte_for_byte_with_their_recorded_seed(self):
        for name in ramp_supply.SIX_SETS:
            folder = HERE / name
            with open(folder / "ramp_stats.json") as f:
                recorded = json.load(f)
            self.assertEqual(recorded["mode"], "edge_only", name)
            self.assertEqual(recorded["seed"], ramp_supply.default_seed(folder), name)
            ramp_supply.ramp_supply(folder / "requests.csv", folder / "supply.csv", self.dir / "r.csv",
                                    seed=recorded["seed"], stats_path=self.dir / "r.json")
            self.assertEqual((self.dir / "r.csv").read_bytes(), (folder / "supply_ramped.csv").read_bytes(), name)
            self.assertEqual((self.dir / "r.json").read_text(), (folder / "ramp_stats.json").read_text(), name)
            self.assertEqual(recorded["peak_online_in_request_window_ramped"], recorded["peak_online_in_request_window_canonical"], name)
            self.assertEqual(recorded["rows"], recorded["rows_ramped"], name)


class SteadyStateMetricsTest(unittest.TestCase):
    """One car, one trip: idle 0-10 s, driving to the pickup 10-20 s (100 m), on trip 20-50 s (300 m), idle 50-60 s."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.dir = Path(cls.tmp.name)
        plan = json.dumps([{"type": "pickup"}, {"type": "dropoff"}])
        log = [("car", 0, "online", "idle", "", 0), ("car", 10, "plan_updated", "en_route", plan, 0),
               ("car", 20, "pickup", "on_trip", "", 100), ("car", 50, "dropoff", "idle", "", 400),
               ("car", 60, "offline", "offline", "", 400)]
        with open(d / "supply_event_log.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["supply_id", "at", "action", "state_after", "plan", "odometer_meters"])
            w.writerows(log)
        with open(d / "supply_summary.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["supply_id", "online_at", "offline_at", "idle_meters", "en_route_meters", "on_trip_meters"])
            w.writerow(["car", 0, 60, 0, 100, 300])
        with open(d / "run_summary.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["fleet_utilization"]); w.writerow(["0.5"])
        with open(d / "trips.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["request_id", "status", "requested_at", "wait_seconds"])
            w.writerow(["early", "completed", 5, 15]); w.writerow(["inside", "completed", 25, 700]); w.writerow(["gone", "canceled", 30, ""])
        with open(d / "requests.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["request_id", "requested_at"]); w.writerows([["early", 5], ["inside", 25], ["gone", 30]])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_full_window_reproduces_the_simulator_summary(self):
        ok, full = steady_state_metrics.verify(self.dir)
        self.assertTrue(ok)
        self.assertAlmostEqual(full["utilization"], 0.5)
        self.assertAlmostEqual(full["empty_share"], 0.25)
        self.assertEqual((full["requests"], full["completed"], full["canceled"]), (3, 2, 1))

    def test_window_counts_car_time_and_distance_inside_the_window_and_the_request_cohort(self):
        m = steady_state_metrics.window_metrics(self.dir, 15, 55)
        self.assertAlmostEqual(m["utilization"], 30 / 40)
        self.assertAlmostEqual(m["empty_share"], 50 / 350)
        self.assertEqual((m["requests"], m["completed"], m["canceled"]), (2, 1, 1))
        self.assertEqual((m["median_wait"], m["p90_wait"], m["waits_over_600"]), (700, 700, 1))

    def test_default_window_starts_after_the_warm_up_and_ends_at_the_last_request(self):
        self.assertEqual(steady_state_metrics.steady_window(self.dir / "requests.csv", 10, 0), (15, 31))
        self.assertEqual(steady_state_metrics.steady_window(self.dir / "requests.csv", 10, 5), (15, 26))

    def test_table_puts_full_and_steady_values_side_by_side(self):
        text = steady_state_metrics.table(self.dir / "requests.csv", [("tiny", self.dir)], warm_up_seconds=10)
        self.assertIn("| tiny | 0.500 / 0.", text)


if __name__ == "__main__":
    unittest.main()
