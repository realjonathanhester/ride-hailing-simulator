"""Tests for density_fleet_search.py and density_metrics.py. Standard library only.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
The driver tests use a fake evaluator (a step function of K), so no simulator runs.
"""
import csv
import json
import random
import tempfile
import unittest
from pathlib import Path

import density_fleet_search as search
import ramp_supply

WS = 1767830400
WE = WS + 7200


def fake(threshold, calls=None, medians=None, noisy=()):
    """Evaluator: feasible when K >= threshold. Slack is driven by p90 so it falls as K grows."""
    def evaluate(k):
        if calls is not None:
            calls.append(k)
        feasible = (k >= threshold) != (k in noisy)
        p90 = 500.0 if feasible else 550.0 * (1 + 0.5 * (threshold - k) / threshold + 0.01)
        return search.Outcome(1.0 if feasible else 0.99, 100.0, p90)
    return evaluate


def make_level(directory, requests=60, cars=40, seed=3):
    rng = random.Random(seed)
    directory.mkdir(parents=True)
    with open(directory / "requests.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["request_id", "requested_at", "origin_lat", "origin_lng", "destination_lat", "destination_lng",
                    "num_requested_seats", "max_request_to_assignment_seconds", "max_request_to_pickup_seconds"])
        for i in range(requests):
            w.writerow([f"r{i}", WS + i * 100, 30.25 + rng.random() * 0.05, -97.75 + rng.random() * 0.05,
                        30.25 + rng.random() * 0.05, -97.75 + rng.random() * 0.05, 1, "", ""])
    shifts = []
    for i in range(cars):
        start = WS - 900 + rng.randrange(0, 3000)
        shifts.append([f"c{i:03d}", start, 30.27, -97.73, start + rng.randrange(3600, 9000), 4])
    shifts.sort(key=lambda r: (r[1], r[0]))
    with open(directory / "supply.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["supply_id", "online_at", "online_lat", "online_lng", "offline_at", "num_available_seats"])
        w.writerows(shifts)
    order = [r[0] for r in shifts]
    rng.shuffle(order)
    with open(directory / "fleet_order.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["supply_id", "fleet_rank"])
        w.writerows((sid, rank) for rank, sid in enumerate(order))
    (directory / "build_stats.json").write_text(json.dumps({"ramp_seed": 17, "window_start": WS, "window_end": WE}))
    return order


def ids_of(path):
    with open(path, newline="") as f:
        return [r["supply_id"] for r in csv.DictReader(f)]


class FleetScalerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.level = cls.dir / "level"
        cls.order = make_level(cls.level)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_first_k_cars_by_fleet_order(self):
        supply, ramped = search.first_k_fleet(self.level, 12, self.dir / "k12")
        self.assertEqual(set(ids_of(supply)), set(self.order[:12]))
        self.assertEqual(len(ids_of(ramped)), 12)

    def test_fleets_are_nested(self):
        previous = set()
        for k in (1, 5, 13, 40):
            supply, _ = search.first_k_fleet(self.level, k, self.dir / f"nest_{k}")
            current = set(ids_of(supply))
            self.assertEqual(len(current), k)
            self.assertTrue(previous <= current)
            previous = current

    def test_ramp_is_a_call_of_ramp_supply_on_the_k_cars(self):
        supply, ramped = search.first_k_fleet(self.level, 25, self.dir / "ramp25")
        direct = self.dir / "direct.csv"
        stats = ramp_supply.ramp_supply(self.level / "requests.csv", supply, direct, seed=17)
        self.assertEqual(direct.read_bytes(), ramped.read_bytes())
        self.assertEqual(stats["rows"], 25)  # ramped from the 25 cars, not from the 40-car master
        self.assertIs(search.ramp_supply, ramp_supply.ramp_supply)

    def test_deterministic(self):
        a = search.first_k_fleet(self.level, 20, self.dir / "det_a")
        b = search.first_k_fleet(self.level, 20, self.dir / "det_b")
        for x, y in zip(a, b):
            self.assertEqual(x.read_bytes(), y.read_bytes())

    def test_bad_sizes(self):
        for k in (0, 41):
            with self.assertRaises(ValueError):
                search.first_k_fleet(self.level, k, self.dir / "bad")


class SlackTest(unittest.TestCase):
    def test_slack_and_binding(self):
        s, binding = search.slack(search.Outcome(0.997, 224, 550))
        self.assertLessEqual(s, 0)
        s, binding = search.slack(search.Outcome(0.997, 224, 605))
        self.assertAlmostEqual(s, 0.1)
        self.assertEqual(binding, "p90")
        s, binding = search.slack(search.Outcome(0.985, 100, 100))
        self.assertAlmostEqual(s, 2.0)
        self.assertEqual(binding, "completion")
        self.assertEqual(search.slack(search.Outcome(0.0, None, None))[0], float("inf"))

    def test_isotonic_fit_is_non_increasing_in_k(self):
        self.assertEqual(search.isotonic_nonincreasing([3, 2, 1, 0]), [3, 2, 1, 0])
        fit = search.isotonic_nonincreasing([3, -1, 1, -2])  # one noisy dip at K index 1
        self.assertTrue(all(a >= b for a, b in zip(fit, fit[1:])))
        self.assertAlmostEqual(sum(fit), 1.0)


class SearchLogicTest(unittest.TestCase):
    def run_search(self, threshold, start, master=1000, **kw):
        calls = []
        result = search.search_fleet_size(fake(threshold, calls, **kw), start, master)
        return result, calls

    def test_brackets_up_by_1_25_then_bisects_to_tolerance(self):
        result, calls = self.run_search(300, 200)
        self.assertEqual(calls[:3], [200, 250, 313])  # x1.25, rounded up
        self.assertTrue(result["converged"])
        self.assertLessEqual(result["upper_feasible"] - result["lower_infeasible"], max(2, 0.02 * result["upper_feasible"]))
        self.assertGreaterEqual(result["k_star"], 300)
        self.assertLessEqual(result["k_star"], 300 + max(2, 0.02 * 300))
        self.assertLessEqual(result["runs"], 8)

    def test_brackets_down_by_1_25(self):
        result, calls = self.run_search(120, 150)
        self.assertEqual(calls[:3], [150, 120, 96])
        self.assertTrue(result["converged"])
        self.assertLessEqual(abs(result["k_star"] - 120), max(2, 0.02 * 120) + 1)

    def test_stops_at_eight_runs(self):
        result, calls = self.run_search(1000, 10, master=2000)
        self.assertEqual(len(calls), 8)
        self.assertEqual(result["runs"], 8)
        self.assertFalse(result["converged"])

    def test_never_probes_twice_and_logs_every_probe(self):
        result, calls = self.run_search(777, 500)
        self.assertEqual(len(calls), len(set(calls)))
        self.assertEqual([p["k"] for p in result["probes"]], calls)
        self.assertTrue(all("slack" in p and "binding" in p for p in result["probes"]))

    def test_supply_starved_when_the_master_is_not_enough(self):
        result, calls = self.run_search(500, 100, master=200)
        self.assertTrue(result["supply_starved"])
        self.assertIsNone(result["k_star"])
        self.assertEqual(max(calls), 200)

    def test_feasible_at_one_car_stops(self):
        result, calls = self.run_search(1, 5)
        self.assertEqual(result["k_star"], 1)
        self.assertEqual(calls[-1], 1)

    def test_start_is_clamped_to_the_master(self):
        _, calls = self.run_search(10, 5000, master=300)
        self.assertEqual(calls[0], 300)

    def test_non_monotone_flag(self):
        self.assertTrue(search.is_non_monotone([100, 300], [200]))
        self.assertFalse(search.is_non_monotone([300, 400], [100, 200]))
        self.assertFalse(search.is_non_monotone([], [100]))

    def test_a_noisy_probe_still_gives_a_bracket_with_the_larger_infeasible_k_as_lower_bound(self):
        result = search.search_fleet_size(fake(300, noisy=(360,)), 400, 1000)  # 360 is wrongly infeasible
        infeasible = [p["k"] for p in result["probes"] if not p["feasible"]]
        self.assertEqual(result["lower_infeasible"], max(infeasible))
        self.assertGreater(result["upper_feasible"], result["lower_infeasible"])

    def test_k_star_uses_the_isotonic_fit(self):
        # 100 infeasible, 150 feasible, 125 (noisy) infeasible: fit pools nothing above 125; K* from the fit
        result = search.search_fleet_size(fake(140), 150, 1000)
        feasible = [p["k"] for p in result["probes"] if p["feasible"]]
        self.assertIn(result["k_star"], [p["k"] for p in result["probes"]])
        self.assertEqual(result["k_star"], min(feasible))


class StoppedLevelTest(unittest.TestCase):
    def test_a_level_stopped_for_runtime_is_recorded_without_a_k_star(self):
        with tempfile.TemporaryDirectory() as tmp:
            ladder, work = Path(tmp) / "ladder", Path(tmp) / "work"
            make_level(ladder / search.level_name(16))
            (ladder / search.level_name(16) / "build_stats.json").write_text(
                json.dumps({"ramp_seed": 1, "requests": 60, "requests_per_hour": 30.0, "window_start": WS, "window_end": WE}))
            folder = work / search.level_name(16)
            folder.mkdir(parents=True)
            (folder / "probes.jsonl").write_text(json.dumps(
                {"k": 30, "completion": 0.999, "median_wait": 100, "p90_wait": 560, "wall_seconds": 617.7}) + "\n")
            result = search.mark_stopped(work, ladder, 16, 0, "one run took 617 s")
            self.assertIsNone(result["k_star"])
            self.assertEqual(result["probes"][0]["binding"], "p90")
            self.assertFalse(result["probes"][0]["feasible"])
            row = search.result_row(result)
            self.assertEqual((row["status"], row["note"], row["k_star"], row["cars_per_request"]), ("stopped_for_runtime", "one run took 617 s", None, None))


class RunCapStatusTest(unittest.TestCase):
    def test_missing_k_star_because_runs_ran_out_is_not_supply_starved(self):
        result = search.search_fleet_size(fake(1000), 10, 2000)
        self.assertEqual(result["runs"], 8)
        self.assertIsNone(result["k_star"])
        self.assertFalse(result["supply_starved"])
        self.assertTrue(result["run_cap_reached"])
        self.assertEqual(result["status"], "run_cap_reached")

    def test_missing_k_star_at_the_top_of_the_master_is_supply_starved(self):
        result = search.search_fleet_size(fake(500), 100, 200)
        self.assertIsNone(result["k_star"])
        self.assertTrue(result["supply_starved"])
        self.assertFalse(result["run_cap_reached"])
        self.assertEqual(result["status"], "supply_starved")

    def test_a_found_k_star_has_status_searched(self):
        result = search.search_fleet_size(fake(60), 50, 400)
        self.assertEqual(result["status"], "searched")


class ResultRowTest(unittest.TestCase):
    def test_result_row_and_summary_csv(self):
        result = search.search_fleet_size(fake(60), 50, 400)
        result.update({"multiple": 1, "replicate": 0, "requests": 1000, "requests_per_hour": 500.0, "master_cars": 400,
                       "wall_seconds": 1.0})
        row = search.result_row(result)
        self.assertEqual(row["k_star"], result["k_star"])
        self.assertAlmostEqual(row["cars_per_request"], round(result["k_star"] / 1000, 4))
        self.assertAlmostEqual(row["shifts_per_1000_requests_per_hour"], round(result["k_star"] / 0.5, 1))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "multiple_1_replicate_0"
            folder.mkdir()
            (folder / "search.json").write_text(json.dumps(result))
            search.summarize(tmp, Path(tmp) / "out.csv")
            with open(Path(tmp) / "out.csv", newline="") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(list(rows[0]), search.RESULT_COLUMNS)


class DensityMetricsTest(unittest.TestCase):
    """One car online 0-60 s: idle 0-10, en route 10-20 (100 m), on trip 20-50 (300 m), idle 50-60."""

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
            w.writerow(["supply_id", "online_at", "offline_at"])
            w.writerow(["car", 0, 60])
        with open(d / "trips.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["request_id", "status", "requested_at", "wait_seconds", "dropoff_at", "pickup_distance_meters"])
            w.writerow(["early", "completed", 5, 15, 50, 100]); w.writerow(["inside", "completed", 25, 7, 30, 300]); w.writerow(["gone", "canceled", 30, "", "", ""])
        with open(d / "requests.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["request_id", "requested_at"]); w.writerows([["early", 5], ["inside", 25], ["gone", 30]])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_full_and_steady_windows(self):
        import density_metrics
        m = density_metrics.level_metrics(self.dir, self.dir / "requests.csv", 0, 60, warm_up_seconds=10)
        full, steady = m["full"], m["steady"]
        self.assertAlmostEqual(full["utilization"], 0.5)
        self.assertAlmostEqual(full["empty_share"], 0.25)
        self.assertAlmostEqual(full["kilometres_per_trip"], 0.2)           # 400 m over 2 completed trips
        self.assertAlmostEqual(full["trips_per_vehicle_hour"], 120.0)      # 2 trips over 60 s of one car
        self.assertAlmostEqual(full["cars_per_1000_requests_per_hour"], 1 / 0.18)  # 1 car, 3 requests in 60 s = 180 per hour
        self.assertEqual((steady["window_start"], steady["window_end"]), (15, 31))
        self.assertAlmostEqual(steady["utilization"], 11 / 16)
        self.assertAlmostEqual(steady["empty_share"], 50 / 160)
        self.assertAlmostEqual(steady["kilometres_per_trip"], 0.16)        # 160 m inside the window, 1 trip dropped off inside
        self.assertAlmostEqual(steady["trips_per_vehicle_hour"], 225.0)
        self.assertAlmostEqual(steady["cars_per_1000_requests_per_hour"], 1 / 0.45)  # 2 requests in 16 s = 450 per hour

    def test_steady_window_counts_trips_requested_before_it_but_dropped_off_inside_it(self):
        import density_metrics
        with open(self.dir / "trips.csv", "a", newline="") as f:
            f.write("\n" if not open(self.dir / "trips.csv").read().endswith("\n") else "")
            csv.writer(f, lineterminator="\n").writerow(["before_window", "completed", 6, 9, 22, 50])
        with open(self.dir / "requests.csv", "a", newline="") as f:
            csv.writer(f, lineterminator="\n").writerow(["before_window", 6])
        m = density_metrics.level_metrics(self.dir, self.dir / "requests.csv", 0, 60, warm_up_seconds=10)
        full, steady = m["full"], m["steady"]
        # window (15, 31): "inside" (dropoff 30) and "before_window" (requested 6, dropoff 22) both count
        self.assertEqual(steady["completed"], 2)               # dropoff-time flow, both trips
        self.assertEqual(steady["requests"], 2)                # request-time cohort: "inside" and "gone"
        self.assertAlmostEqual(steady["kilometres_per_trip"], 0.16 / 2)     # 160 m inside the window over 2 trips
        self.assertAlmostEqual(steady["trips_per_vehicle_hour"], 450.0)
        self.assertAlmostEqual(full["kilometres_per_trip"], 0.4 / 3)
        # the shared window tool itself now counts the earlier-requested trip
        import steady_state_metrics
        self.assertEqual(steady_state_metrics.window_metrics(self.dir, 15, 31)["completed_by_dropoff"], 2)


if __name__ == "__main__":
    unittest.main()
