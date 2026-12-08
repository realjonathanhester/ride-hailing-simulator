"""Tests for build_density_ladder.py. Needs pandas (skipped without it).

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
Most tests use a small synthetic pool; the anchor test needs the raw RideAustin files and is skipped without them.
"""
import csv
import os
import random
import tempfile
import unittest
from pathlib import Path

try:
    import pandas as pd
    import build_density_ladder as ladder
    import ramp_supply
except ImportError:  # pragma: no cover
    pd = None

HERE = Path(__file__).resolve().parent
RAW = Path(os.environ.get("RIDEAUSTIN_RAW", "/workspace/data/rideaustin"))
WINDOW_START = ladder.MIDNIGHT + 18 * 3600 if pd else 0
WINDOW_END = ladder.MIDNIGHT + 20 * 3600 if pd else 0


def synthetic_pool(trip_count=400, shift_count=260, seed=7):
    rng = random.Random(seed)
    trips = pd.DataFrame({
        "request_id": [f"ra_{1000 + i}" for i in range(trip_count)],
        "requested_at": sorted(rng.randrange(WINDOW_START, WINDOW_END) for _ in range(trip_count)),
        "origin_lat": [round(30.2 + rng.random() * 0.2, 6) for _ in range(trip_count)],
        "origin_lng": [round(-97.9 + rng.random() * 0.2, 6) for _ in range(trip_count)],
        "destination_lat": [round(30.2 + rng.random() * 0.2, 6) for _ in range(trip_count)],
        "destination_lng": [round(-97.9 + rng.random() * 0.2, 6) for _ in range(trip_count)],
        "num_requested_seats": 1, "max_request_to_assignment_seconds": "", "max_request_to_pickup_seconds": "",
        "vehicle_category": "REGULAR", "source_requested_at_local": "2016-10-03T18:00:00-0500",
        "source_driver_id": list(range(trip_count)),
    })
    starts = [rng.randrange(WINDOW_START - 7200, WINDOW_END) for _ in range(shift_count)]
    shifts = pd.DataFrame({
        "supply_id": [f"ra_driver_{i}_20161003_s{i}" for i in range(shift_count)],
        "online_at": starts, "online_lat": 30.3, "online_lng": -97.8,
        "offline_at": [s + rng.randrange(3600, 6 * 3600) for s in starts],
        "num_available_seats": 4, "vehicle_categories": "REGULAR", "source_driver_id": list(range(shift_count)),
        "source_trips_in_shift": 5,
    })
    shifts = shifts[shifts.offline_at > WINDOW_START - 900].reset_index(drop=True)
    return ladder.Pool(trips, shifts, WINDOW_START, WINDOW_END, 400.0)


def rows_of(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


@unittest.skipIf(pd is None, "pandas is not installed")
class DensityLadderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.pool = synthetic_pool()
        cls.anchor = list(cls.pool.trips.request_id.sample(40, random_state=3))
        cls.multiples = (0.25, 0.5, 1, 2)  # base_requests 40: 10, 20, 40, 80 requests
        cls.stats = {}
        for replicate in (0, 1):
            for m in cls.multiples:
                cls.stats[(m, replicate)] = ladder.build_level(
                    cls.pool, m, replicate, cls.dir / "a", seed=11, anchor_ids=cls.anchor, base_requests=40)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def folder(self, m, replicate, root="a"):
        return self.dir / root / ladder.level_name(m, replicate)

    def ids(self, m, replicate):
        return [r["request_id"] for r in rows_of(self.folder(m, replicate) / "requests.csv")]

    def test_request_counts_and_no_duplicate_ids(self):
        for (m, replicate), stats in self.stats.items():
            ids = self.ids(m, replicate)
            self.assertEqual(len(ids), round(m * 40))
            self.assertEqual(len(ids), len(set(ids)))
            supply_ids = [r["supply_id"] for r in rows_of(self.folder(m, replicate) / "supply.csv")]
            self.assertEqual(len(supply_ids), len(set(supply_ids)))
            self.assertEqual(stats["requests"], len(ids))

    def test_requests_are_nested_across_levels(self):
        for replicate in (0, 1):
            previous = set()
            for m in self.multiples:
                current = set(self.ids(m, replicate))
                self.assertTrue(previous <= current, f"replicate {replicate} multiple {m} is not a superset")
                previous = current

    def test_supply_master_is_nested_across_levels(self):
        for replicate in (0, 1):
            previous = set()
            for m in self.multiples:
                current = {r["supply_id"] for r in rows_of(self.folder(m, replicate) / "supply.csv")}
                self.assertTrue(previous <= current)
                previous = current

    def test_anchor_replicate_reproduces_the_anchor_at_multiple_one(self):
        self.assertEqual(set(self.ids(1, 0)), set(self.anchor))
        self.assertEqual(rows_of(self.folder(1, 0) / "requests.csv"),
                         sorted(rows_of(self.folder(1, 0) / "requests.csv"), key=lambda r: (int(r["requested_at"]), r["request_id"])))
        self.assertTrue(set(self.ids(0.5, 0)) <= set(self.anchor))   # thinning
        self.assertTrue(set(self.anchor) <= set(self.ids(2, 0)))     # top-up keeps the anchor
        self.assertTrue(self.stats[(1, 0)]["anchored_on_peak_under_tune"])
        self.assertFalse(self.stats[(1, 1)]["anchored_on_peak_under_tune"])

    def test_fresh_replicates_differ_from_the_anchor_and_each_other(self):
        self.assertNotEqual(set(self.ids(1, 1)), set(self.anchor))
        other = ladder.build_level(self.pool, 1, 2, self.dir / "a", seed=11, anchor_ids=self.anchor, base_requests=40)
        self.assertNotEqual(set(self.ids(1, 1)), {r["request_id"] for r in rows_of(self.folder(1, 2) / "requests.csv")})
        self.assertEqual(other["requests"], 40)

    def test_deterministic_and_seed_sensitive(self):
        again = ladder.build_level(self.pool, 2, 1, self.dir / "b", seed=11, anchor_ids=self.anchor, base_requests=40)
        for name in ("requests.csv", "supply.csv", "fleet_order.csv", "supply_ramped.csv", "ramp_stats.json", "build_stats.json"):
            self.assertEqual((self.folder(2, 1) / name).read_bytes(), (self.folder(2, 1, "b") / name).read_bytes(), name)
        ladder.build_level(self.pool, 2, 1, self.dir / "c", seed=12, anchor_ids=self.anchor, base_requests=40)
        self.assertNotEqual(self.ids(2, 1), [r["request_id"] for r in rows_of(self.folder(2, 1, "c") / "requests.csv")])
        self.assertEqual(again["supply"], self.stats[(2, 1)]["supply"])

    def test_supply_is_clipped_and_about_the_stated_multiple_of_the_source_ratio(self):
        for (m, replicate), stats in self.stats.items():
            for r in rows_of(self.folder(m, replicate) / "supply.csv"):
                self.assertGreaterEqual(int(r["online_at"]), WINDOW_START - ladder.LEAD_SECONDS)
                self.assertLessEqual(int(r["offline_at"]), WINDOW_END + ladder.FINISH_BUFFER_SECONDS)
                self.assertLess(int(r["online_at"]), int(r["offline_at"]))
        stats = self.stats[(2, 0)]
        expected = stats["source_cars_per_request"] * ladder.SUPPLY_MULTIPLE
        self.assertAlmostEqual(stats["supply_per_request"], expected, delta=0.35 * expected)

    def test_fleet_order_is_a_permutation_of_the_master(self):
        order = rows_of(self.folder(2, 0) / "fleet_order.csv")
        master = [r["supply_id"] for r in rows_of(self.folder(2, 0) / "supply.csv")]
        self.assertEqual(sorted(r["supply_id"] for r in order), sorted(master))
        self.assertEqual([int(r["fleet_rank"]) for r in order], list(range(len(master))))

    def test_ramped_supply_is_what_ramp_supply_writes(self):
        self.assertIs(ladder.ramp_supply, ramp_supply.ramp_supply)  # reused, not copied
        folder = self.folder(2, 1)
        direct = self.dir / "direct_ramped.csv"
        ramp_supply.ramp_supply(folder / "requests.csv", folder / "supply.csv", direct, seed=11 + 1)
        self.assertEqual(direct.read_bytes(), (folder / "supply_ramped.csv").read_bytes())
        canonical, ramped = rows_of(folder / "supply.csv"), rows_of(folder / "supply_ramped.csv")
        self.assertEqual(len(canonical), len(ramped))
        self.assertEqual({r["supply_id"] for r in canonical}, {r["supply_id"] for r in ramped})
        stats = self.stats[(2, 1)]
        self.assertEqual(stats["ramp_seed"], 12)
        self.assertEqual(stats["ramp_mode"], "edge_only")

    def test_density_measures(self):
        for (m, _), stats in self.stats.items():
            self.assertAlmostEqual(stats["requests_per_hour"], round(m * 40) / 2)
            self.assertAlmostEqual(stats["requests_per_square_kilometre_hour"], stats["requests_per_hour"] / 400.0)

    def test_too_many_requests_is_an_error(self):
        with self.assertRaises(ValueError):
            ladder.build_level(self.pool, 100, 0, self.dir / "d", seed=1, base_requests=40)
        with self.assertRaises(ValueError):
            ladder.build_level(self.pool, 1, 0, self.dir / "d", seed=1, anchor_ids=["ra_missing"], base_requests=40)

    def test_area_counts_fixed_grid_cells(self):
        trips = pd.DataFrame({"origin_lat": [30.2, 30.2001], "origin_lng": [-97.8, -97.8001],
                              "destination_lat": [30.2, 30.5], "destination_lng": [-97.8, -97.5]})
        self.assertEqual(ladder.area_square_kilometres(trips), 2 * 4.0)  # two distinct 2 km x 2 km cells


@unittest.skipIf(pd is None, "pandas is not installed")
@unittest.skipUnless((RAW / "Rides_DataA.csv").exists(), "raw RideAustin files not found (set RIDEAUSTIN_RAW)")
class AnchorOnRawDataTest(unittest.TestCase):
    def test_multiple_one_replicate_zero_equals_peak_under_tune_requests(self):
        pool = ladder.load_pool(RAW)
        anchor = ladder.read_anchor_ids(HERE / "peak_under_tune" / "requests.csv")
        with tempfile.TemporaryDirectory() as tmp:
            ladder.build_level(pool, 1, 0, tmp, anchor_ids=anchor, ramp=False)
            built = (Path(tmp) / ladder.level_name(1, 0) / "requests.csv").read_bytes()
        self.assertEqual(built, (HERE / "peak_under_tune" / "requests.csv").read_bytes())
        self.assertGreater(len(pool.trips), 10 * len(anchor))


if __name__ == "__main__":
    unittest.main()
