"""Tests for density_synthetic.py (the synthetic city). Standard library only; a small made-up profile, no raw data.

Run from the repository root:  python3 -m unittest discover -s benchmarks -p 'test_*.py'
"""
import csv
import json
import math
import random
import statistics
import tempfile
import unittest
from pathlib import Path

import density_synthetic as syn

WINDOW_START = 1767830400
WINDOW_END = WINDOW_START + 7200


def profile(bins=None, lengths=None):
    return {"window_start": WINDOW_START, "window_end": WINDOW_END, "area_square_kilometres": 2088.0,
            "source_cars_per_request": 0.58,
            "arrival_bin_counts": bins or [1] * 24,
            "trip_length_meters_quantiles": lengths or [500.0 + 100 * i for i in range(101)],
            "shift_seconds_quantiles": [600 + 60 * i for i in range(101)]}


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


class QuantileTests(unittest.TestCase):
    def test_draw_hits_the_ends_and_interpolates(self):
        table = [0.0, 10.0, 30.0]
        self.assertEqual(syn.quantile_draw(table, 0.0), 0.0)
        self.assertEqual(syn.quantile_draw(table, 1.0), 30.0)
        self.assertEqual(syn.quantile_draw(table, 0.25), 5.0)
        self.assertEqual(syn.quantile_draw(table, 0.75), 20.0)

    def test_table_from_values_has_the_minimum_and_maximum(self):
        t = syn.quantile_table(list(range(1000)))
        self.assertEqual((len(t), t[0], t[-1]), (101, 0, 999))


class ArrivalTests(unittest.TestCase):
    def test_count_is_poisson_with_the_expected_mean_and_variance(self):
        counts = [len(syn.arrival_times(random.Random(i), 125, [1] * 24, 7200)) for i in range(400)]
        self.assertAlmostEqual(statistics.fmean(counts), 125, delta=3 * math.sqrt(125 / 400) * 1.5)
        self.assertAlmostEqual(statistics.variance(counts), 125, delta=35)

    def test_times_are_sorted_and_inside_the_window(self):
        t = syn.arrival_times(random.Random(1), 2000, [1] * 24, 7200)
        self.assertEqual(t, sorted(t))
        self.assertTrue(all(0 <= x < 7200 for x in t))

    def test_times_follow_the_profile(self):
        weights = [3] * 12 + [1] * 12  # three times the rate in the first hour
        t = syn.arrival_times(random.Random(2), 20000, weights, 7200)
        first_hour = sum(1 for x in t if x < 3600) / len(t)
        self.assertAlmostEqual(first_hour, 0.75, delta=0.02)

    def test_an_empty_bin_gets_no_arrivals(self):
        t = syn.arrival_times(random.Random(3), 5000, [1, 0, 1, 1], 4000)
        self.assertFalse(any(1000 <= x < 2000 for x in t))


class GeometryTests(unittest.TestCase):
    def test_square_has_the_requested_area(self):
        sq = syn.Square(2088.0)
        self.assertAlmostEqual(sq.side ** 2 / 1e6, 2088.0, places=6)

    def test_lat_lng_distances_match_metres(self):
        sq = syn.Square(2088.0)
        a, b = sq.to_lat_lng(0, 0), sq.to_lat_lng(5000, 0)
        self.assertAlmostEqual(syn.haversine_meters(*a, *b), 5000, delta=15)
        c = sq.to_lat_lng(0, 5000)
        self.assertAlmostEqual(syn.haversine_meters(*a, *c), 5000, delta=15)

    def test_every_request_and_shift_is_inside_the_square(self):
        sq = syn.Square(2088.0)
        rng = random.Random(4)
        rows = syn.make_requests(rng, sq, 3000, profile(), WINDOW_START, 7200)
        half_lat = sq.half / syn.METERS_PER_DEGREE + 1e-6
        half_lng = sq.half / sq.lng_scale + 1e-6
        for r in rows:
            for lat, lng in ((r["origin_lat"], r["origin_lng"]), (r["destination_lat"], r["destination_lng"])):
                self.assertLessEqual(abs(lat - syn.CENTER[0]), half_lat)
                self.assertLessEqual(abs(lng - syn.CENTER[1]), half_lng)

    def test_trip_lengths_match_the_table_away_from_the_edge(self):
        lengths = [3000.0 + 40 * i for i in range(101)]  # 3 to 7 km, mean 5 km
        sq = syn.Square(2088.0)
        rng = random.Random(5)
        rows = syn.make_requests(rng, sq, 6000, profile(lengths=lengths), WINDOW_START, 7200)
        d = [syn.haversine_meters(r["origin_lat"], r["origin_lng"], r["destination_lat"], r["destination_lng"]) for r in rows]
        self.assertAlmostEqual(statistics.fmean(d), 5000, delta=100)
        self.assertGreater(min(d), 2900)
        self.assertLess(max(d), 7100)

    def test_a_small_square_shortens_trips_through_the_redraw(self):
        lengths = [3000.0 + 40 * i for i in range(101)]
        small = syn.Square(100.0)  # 10 km side: the redraw matters
        rng = random.Random(6)
        rows = syn.make_requests(rng, small, 4000, profile(lengths=lengths), WINDOW_START, 7200)
        d = [syn.haversine_meters(r["origin_lat"], r["origin_lng"], r["destination_lat"], r["destination_lng"]) for r in rows]
        self.assertLess(statistics.fmean(d), 4900)

    def test_directions_are_uniform(self):
        sq = syn.Square(2088.0)
        rng = random.Random(7)
        east = sum(1 for _ in range(4000) if syn.destination(rng, sq, 0.0, 0.0, [1000.0, 1000.0])[0] > 0)
        self.assertAlmostEqual(east / 4000, 0.5, delta=0.03)


class SupplyTests(unittest.TestCase):
    def test_shifts_overlap_the_window_and_are_clipped(self):
        sq = syn.Square(2088.0)
        rows = syn.make_supply(random.Random(8), sq, 2000, profile(), WINDOW_START, WINDOW_END)
        for r in rows:
            self.assertGreaterEqual(r["online_at"], WINDOW_START - syn.LEAD_SECONDS)
            self.assertLessEqual(r["offline_at"], WINDOW_END + syn.FINISH_BUFFER_SECONDS)
            self.assertGreater(r["offline_at"], r["online_at"])
            self.assertGreater(min(r["offline_at"], WINDOW_END) - max(r["online_at"], WINDOW_START), 0)
        self.assertEqual(len({r["supply_id"] for r in rows}), 2000)
        self.assertEqual([r["online_at"] for r in rows], sorted(r["online_at"] for r in rows))


class BuildTests(unittest.TestCase):
    def build(self, directory, multiple=1, replicate=0, **kwargs):
        return syn.build_level(profile(), multiple, replicate, directory, **kwargs)

    def test_files_stats_and_master_size(self):
        with tempfile.TemporaryDirectory() as d:
            s = self.build(d)
            folder = Path(d) / "multiple_1_replicate_0"
            for name in ("requests.csv", "supply.csv", "fleet_order.csv", "supply_ramped.csv", "ramp_stats.json", "build_stats.json"):
                self.assertTrue((folder / name).exists(), name)
            requests, supply = read(folder / "requests.csv"), read(folder / "supply.csv")
            self.assertEqual(s["requests"], len(requests))
            self.assertEqual(len(supply), round(2.0 * 0.58 * len(requests)))
            self.assertEqual(sorted(r["supply_id"] for r in read(folder / "fleet_order.csv")), sorted(r["supply_id"] for r in supply))
            self.assertEqual(sorted(int(r["fleet_rank"]) for r in read(folder / "fleet_order.csv")), list(range(len(supply))))
            for key in ("requests", "requests_per_hour", "window_start", "window_end", "seed", "ramp_seed", "area_square_kilometres"):
                self.assertIn(key, s)
            self.assertEqual(json.loads((folder / "build_stats.json").read_text())["synthetic"], True)
            self.assertAlmostEqual(s["requests_per_square_kilometre_hour"], s["requests_per_hour"] / 2088.0)

    def test_same_seed_same_bytes_and_replicates_differ(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self.build(a)
            self.build(b)
            self.build(a, replicate=1)
            for name in ("requests.csv", "supply.csv", "fleet_order.csv", "supply_ramped.csv"):
                self.assertEqual((Path(a) / "multiple_1_replicate_0" / name).read_bytes(), (Path(b) / "multiple_1_replicate_0" / name).read_bytes())
            self.assertNotEqual((Path(a) / "multiple_1_replicate_0" / "requests.csv").read_bytes(),
                                (Path(a) / "multiple_1_replicate_1" / "requests.csv").read_bytes())

    def test_levels_scale_with_the_multiple_and_keep_the_rate_per_square_kilometre(self):
        with tempfile.TemporaryDirectory() as d:
            low, high = self.build(d, multiple=0.5), self.build(d, multiple=4)
            self.assertAlmostEqual(high["requests"] / low["requests"], 8, delta=1.5)
            self.assertAlmostEqual(high["requests_per_square_kilometre_hour"], 4 * 500 / 2088.0, delta=0.03)

    def test_requests_are_in_the_window_and_sorted(self):
        with tempfile.TemporaryDirectory() as d:
            self.build(d, multiple=2)
            times = [int(r["requested_at"]) for r in read(Path(d) / "multiple_2_replicate_0" / "requests.csv")]
            self.assertEqual(times, sorted(times))
            self.assertTrue(all(WINDOW_START <= t < WINDOW_END for t in times))

    def test_the_committed_profile_has_the_expected_shape(self):
        if not syn.PROFILE_PATH.exists():
            self.skipTest("profile not extracted")
        p = syn.load_profile()
        self.assertEqual(len(p["arrival_bin_counts"]), 24)
        self.assertEqual(len(p["trip_length_meters_quantiles"]), 101)
        self.assertEqual(len(p["shift_seconds_quantiles"]), 101)
        self.assertEqual(p["trip_length_meters_quantiles"], sorted(p["trip_length_meters_quantiles"]))
        self.assertAlmostEqual(p["trip_length_mean_meters"], 5300, delta=600)
        self.assertGreater(p["area_square_kilometres"], 1000)


if __name__ == "__main__":
    unittest.main()
