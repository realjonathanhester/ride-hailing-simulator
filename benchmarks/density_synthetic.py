#!/usr/bin/env python3
"""Synthetic city for the density study (design item B5, section 2.4): demand and supply on a uniform square.

Why: Austin's trips cluster downtown and thin out toward the edge, so "density" changes with where you look. A uniform
square of the same area removes that clustering and every geographic edge except the square's own boundary. Running the
same ladder here and comparing with Austin shows how much of the Austin curve comes from its geography (edge effects).

What a level is (the same files as build_density_ladder.py writes, so the same search, metrics and aggregation run on it):

  * Square. Side = sqrt(A), A the Austin area measure (2,088 km2: the 2 km x 2 km cells holding an origin or a
    destination of any window trip), centred on Austin. Requests per km2 per hour match the Austin ladder level for level.
  * Arrivals. An inhomogeneous Poisson process over the 18:00-20:00 window. Its rate at multiple m is m x 1,000 requests
    per two hours, shaped by the Austin window's arrival profile (24 bins of five minutes, in the profile file). The count
    is Poisson, so a level has about m x 1,000 requests, not exactly that many. Arrivals come from unit-rate exponential
    gaps mapped through the inverse of the cumulative profile (an exact time change).
  * Origins uniform on the square. Destinations: a uniform direction and a length drawn from the Austin direct-distance
    distribution (101 quantiles of the window trips, linear in between; mean 5.3 km), redrawn until the destination is
    inside the square. The redraw shortens trips near the boundary slightly; that is the square's own edge effect.
  * Supply master. round(supply_multiple x source_cars_per_request x requests) shifts (the Austin ladder's rule, 2 x 0.5816
    cars per request). Durations come from the Austin shift durations (101 quantiles); the start is uniform among starts that
    overlap the window by at least five minutes; the online location is uniform on the square. Shifts are clipped to
    [window start - 15 min, window end + 60 min] as the Austin ladder does. fleet_order.csv is a seeded shuffle.
  * Ramp. supply_ramped.csv and ramp_stats.json come from ramp_supply() (seed = build seed + replicate), as in the ladder.

Draws are independent between levels and replicates: the streams are named "<seed>:<replicate>:<multiple>:synthetic-requests"
and "...:synthetic-supply". The profile file (density_synthetic_profile.json) is extracted once from the raw RideAustin
data with --extract-profile (needs pandas); generating levels needs only the standard library.

    python3 benchmarks/density_synthetic.py --extract-profile --raw /workspace/data/rideaustin
    python3 benchmarks/density_synthetic.py --out LADDER --multiples 0.125 0.25 0.5 1 2 4 8 --replicates 0 1 2
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import random
from pathlib import Path

from ramp_supply import ramp_supply

HERE = Path(__file__).resolve().parent
PROFILE_PATH = HERE / "density_synthetic_profile.json"
DEFAULT_SEED = 20161001
BASE_REQUESTS = 1000
SUPPLY_MULTIPLE = 2.0
LEAD_SECONDS = 15 * 60
FINISH_BUFFER_SECONDS = 60 * 60
MINIMUM_OVERLAP_SECONDS = 5 * 60
BIN_SECONDS = 300
EARTH_RADIUS_METERS = 6371008.8
METERS_PER_DEGREE = math.pi / 180 * EARTH_RADIUS_METERS
CENTER = (30.27, -97.74)
REQUEST_COLUMNS = ["request_id", "requested_at", "origin_lat", "origin_lng", "destination_lat", "destination_lng",
                   "num_requested_seats", "max_request_to_assignment_seconds", "max_request_to_pickup_seconds",
                   "vehicle_category", "source_requested_at_local", "source_driver_id"]
SUPPLY_COLUMNS = ["supply_id", "online_at", "online_lat", "online_lng", "offline_at", "num_available_seats",
                  "vehicle_categories", "source_driver_id", "source_trips_in_shift"]


def load_profile(path=PROFILE_PATH):
    return json.loads(Path(path).read_text())


def level_name(multiple, replicate):
    return f"multiple_{multiple:g}_replicate_{replicate}"


def quantile_draw(table, u):
    """Value at probability u from a table of evenly spaced quantiles (table[0] is the minimum, table[-1] the maximum)."""
    position = u * (len(table) - 1)
    i = min(int(position), len(table) - 2)
    return table[i] + (table[i + 1] - table[i]) * (position - i)


def arrival_times(rng, expected_count, bin_weights, window_seconds):
    """Offsets in [0, window_seconds) of an inhomogeneous Poisson process whose expected count is expected_count and
    whose rate is proportional to bin_weights (equal-length bins). Exact: unit-rate exponential gaps in operational time,
    mapped back through the inverse cumulative rate."""
    total = float(sum(bin_weights))
    cumulative = [0.0]
    for w in bin_weights:
        cumulative.append(cumulative[-1] + w / total)
    width = window_seconds / len(bin_weights)
    times, operational = [], 0.0
    while True:
        operational += rng.expovariate(1.0)
        if operational > expected_count:
            return times
        share = operational / expected_count
        i = min(max(bisect.bisect_right(cumulative, share) - 1, 0), len(bin_weights) - 1)
        within = (share - cumulative[i]) / (cumulative[i + 1] - cumulative[i]) if cumulative[i + 1] > cumulative[i] else 0.0
        times.append((i + within) * width)


class Square:
    """Axis-aligned square in metres around a centre, with conversion to latitude and longitude."""

    def __init__(self, area_square_kilometres, center=CENTER):
        self.side = math.sqrt(area_square_kilometres) * 1000.0
        self.half = self.side / 2
        self.center = center
        self.lng_scale = METERS_PER_DEGREE * math.cos(math.radians(center[0]))

    def inside(self, x, y):
        return abs(x) <= self.half and abs(y) <= self.half

    def uniform_point(self, rng):
        return rng.uniform(-self.half, self.half), rng.uniform(-self.half, self.half)

    def to_lat_lng(self, x, y):
        return round(self.center[0] + y / METERS_PER_DEGREE, 6), round(self.center[1] + x / self.lng_scale, 6)


def destination(rng, square, x, y, lengths):
    """A destination at a drawn length and uniform direction from (x, y), redrawn until it is inside the square."""
    while True:
        length = quantile_draw(lengths, rng.random())
        theta = rng.uniform(0, 2 * math.pi)
        x2, y2 = x + length * math.cos(theta), y + length * math.sin(theta)
        if square.inside(x2, y2):
            return x2, y2


def make_requests(rng, square, expected_count, profile, window_start, window_seconds):
    rows = []
    for i, offset in enumerate(arrival_times(rng, expected_count, profile["arrival_bin_counts"], window_seconds)):
        x, y = square.uniform_point(rng)
        x2, y2 = destination(rng, square, x, y, profile["trip_length_meters_quantiles"])
        olat, olng = square.to_lat_lng(x, y)
        dlat, dlng = square.to_lat_lng(x2, y2)
        rows.append({"request_id": f"syn_{i}", "requested_at": window_start + int(offset), "origin_lat": olat, "origin_lng": olng,
                     "destination_lat": dlat, "destination_lng": dlng, "num_requested_seats": 1,
                     "max_request_to_assignment_seconds": "", "max_request_to_pickup_seconds": "", "vehicle_category": "REGULAR",
                     "source_requested_at_local": "", "source_driver_id": ""})
    return rows


def make_supply(rng, square, count, profile, window_start, window_end):
    early, late = window_start - LEAD_SECONDS, window_end + FINISH_BUFFER_SECONDS
    rows = []
    for i in range(count):
        duration = max(MINIMUM_OVERLAP_SECONDS, quantile_draw(profile["shift_seconds_quantiles"], rng.random()))
        start = rng.uniform(window_start - duration + MINIMUM_OVERLAP_SECONDS, window_end - MINIMUM_OVERLAP_SECONDS)
        online, offline = max(early, int(start)), min(late, int(start + duration))
        x, y = square.uniform_point(rng)
        lat, lng = square.to_lat_lng(x, y)
        rows.append({"supply_id": f"syn_driver_{i}", "online_at": online, "online_lat": lat, "online_lng": lng, "offline_at": offline,
                     "num_available_seats": 4, "vehicle_categories": "REGULAR", "source_driver_id": "", "source_trips_in_shift": ""})
    rows.sort(key=lambda r: (r["online_at"], r["supply_id"]))
    return rows


def write_rows(path, columns, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def build_level(profile, multiple, replicate, out_root, *, seed=DEFAULT_SEED, base_requests=BASE_REQUESTS,
                supply_multiple=SUPPLY_MULTIPLE, ramp=True):
    """Write one synthetic level under out_root/<level name>/ and return its build stats."""
    window_start, window_end = profile["window_start"], profile["window_end"]
    window_seconds = window_end - window_start
    square = Square(profile["area_square_kilometres"])
    stream = f"{seed}:{replicate}:{multiple:g}"
    requests = make_requests(random.Random(f"{stream}:synthetic-requests"), square, multiple * base_requests, profile,
                             window_start, window_seconds)
    if not requests:
        raise ValueError(f"multiple {multiple} drew no requests")
    count = round(supply_multiple * profile["source_cars_per_request"] * len(requests))
    supply_rng = random.Random(f"{stream}:synthetic-supply")
    supply = make_supply(supply_rng, square, count, profile, window_start, window_end)
    order = list(range(len(supply)))
    supply_rng.shuffle(order)
    folder = Path(out_root) / level_name(multiple, replicate)
    folder.mkdir(parents=True, exist_ok=True)
    write_rows(folder / "requests.csv", REQUEST_COLUMNS, requests)
    write_rows(folder / "supply.csv", SUPPLY_COLUMNS, supply)
    write_rows(folder / "fleet_order.csv", ["supply_id", "fleet_rank"],
               [{"supply_id": supply[i]["supply_id"], "fleet_rank": rank} for rank, i in enumerate(order)])
    hours = window_seconds / 3600
    stats = {"synthetic": True, "multiple": multiple, "replicate": replicate, "seed": seed, "anchored_on_peak_under_tune": False,
             "window_start": window_start, "window_end": window_end, "lead_seconds": LEAD_SECONDS,
             "finish_buffer_seconds": FINISH_BUFFER_SECONDS, "expected_requests": multiple * base_requests,
             "requests": len(requests), "requests_per_hour": len(requests) / hours,
             "area_square_kilometres": profile["area_square_kilometres"], "square_side_kilometres": square.side / 1000,
             "requests_per_square_kilometre_hour": len(requests) / hours / profile["area_square_kilometres"],
             "source_cars_per_request": profile["source_cars_per_request"], "supply_multiple": supply_multiple,
             "supply": len(supply), "supply_per_request": len(supply) / len(requests),
             "request_stream": f"{stream}:synthetic-requests", "supply_stream": f"{stream}:synthetic-supply"}
    if ramp:
        ramp_stats = ramp_supply(folder / "requests.csv", folder / "supply.csv", folder / "supply_ramped.csv",
                                 seed=seed + replicate, stats_path=folder / "ramp_stats.json")
        stats["ramp_seed"] = ramp_stats["seed"]
        stats["ramp_mode"] = ramp_stats["mode"]
    (folder / "build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


# --- profile extraction from the raw Austin data (needs pandas) -------------------------------------

def haversine_meters(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_METERS * math.asin(math.sqrt(a))


def quantile_table(values, points=101):
    ordered = sorted(values)
    return [ordered[min(len(ordered) - 1, round(i / (points - 1) * (len(ordered) - 1)))] for i in range(points)]


def extract_profile(pool):
    """The profile dictionary from a build_density_ladder.Pool of Austin window trips and overlapping shifts."""
    trips, shifts = pool.trips, pool.shifts
    lengths = [haversine_meters(r.origin_lat, r.origin_lng, r.destination_lat, r.destination_lng) for r in trips.itertuples()]
    window = pool.window_end - pool.window_start
    bins = [0] * (window // BIN_SECONDS)
    for t in trips.requested_at:
        bins[min(len(bins) - 1, int((t - pool.window_start) // BIN_SECONDS))] += 1
    durations = (shifts.offline_at - shifts.online_at).tolist()
    return {"source": "RideAustin weekday pool, 18:00-20:00 local (build_density_ladder.load_pool)",
            "window_start": int(pool.window_start), "window_end": int(pool.window_end), "bin_seconds": BIN_SECONDS,
            "window_trips": len(trips), "overlapping_shifts": len(shifts),
            "area_square_kilometres": float(pool.area_square_kilometres),
            "source_cars_per_request": len(shifts) / len(trips),
            "arrival_bin_counts": bins,
            "trip_length_meters_quantiles": [round(v, 1) for v in quantile_table(lengths)],
            "trip_length_mean_meters": sum(lengths) / len(lengths),
            "shift_seconds_quantiles": [int(v) for v in quantile_table(durations)],
            "shift_seconds_mean": sum(durations) / len(durations)}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--extract-profile", action="store_true", help="write the profile file from the raw Austin data (needs pandas)")
    p.add_argument("--raw", help="folder with Rides_DataA.csv and Rides_DataB.csv (for --extract-profile)")
    p.add_argument("--profile", default=str(PROFILE_PATH))
    p.add_argument("--out", help="output root; one folder per multiple and replicate")
    p.add_argument("--multiples", type=float, nargs="+", default=[0.125, 0.25, 0.5, 1, 2, 4, 8])
    p.add_argument("--replicates", type=int, nargs="+", default=[0, 1, 2])
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--supply-multiple", type=float, default=SUPPLY_MULTIPLE)
    p.add_argument("--no-ramp", action="store_true")
    a = p.parse_args()
    if a.extract_profile:
        import build_density_ladder
        if not a.raw:
            p.error("--extract-profile needs --raw")
        profile = extract_profile(build_density_ladder.load_pool(a.raw))
        Path(a.profile).write_text(json.dumps(profile, indent=1) + "\n")
        print(f"wrote {a.profile}: {profile['window_trips']} trips, mean length {profile['trip_length_mean_meters']:.0f} m, "
              f"{profile['overlapping_shifts']} shifts, mean shift {profile['shift_seconds_mean']:.0f} s")
        return
    if not a.out:
        p.error("--out is required")
    profile = load_profile(a.profile)
    for replicate in a.replicates:
        for multiple in a.multiples:
            s = build_level(profile, multiple, replicate, a.out, seed=a.seed, supply_multiple=a.supply_multiple, ramp=not a.no_ramp)
            print(f"{level_name(multiple, replicate)}: requests {s['requests']} supply {s['supply']} ({s['supply_per_request']:.3f} per request)")


if __name__ == "__main__":
    main()
