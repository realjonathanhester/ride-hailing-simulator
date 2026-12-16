#!/usr/bin/env python3
"""Build a ladder of Austin evening-peak demand densities, for the supply efficiency vs density study.

Each ladder level is a folder with the standard benchmark files:

  requests.csv      m x 1,000 requests drawn from the in-window RideAustin weekday pool
  supply.csv        the supply master: a large pool of real driver shifts, about 2x the source
                    cars-per-request ratio, clipped to [window start - 15 min, window end + 60 min]
  fleet_order.csv   supply_id and fleet_rank: the seeded order a later nested fleet-size search uses
                    (first K by rank). Nothing here searches fleet sizes.
  supply_ramped.csv the master with demand-following shifts, written by calling ramp_supply() from
                    ramp_supply.py (the same shift logic as the benchmark sets, not a copy)
  ramp_stats.json   the ramp's stats (seed, car-hours removed at each edge, fleet curve)
  build_stats.json  level, replicate, seed, counts and three density measures

Method (docs/benchmark_spec.md, Density ladder):

  * Window and area are fixed (18:00-20:00 local, the Austin metro box of austin_weekday_10k/build.py).
    Density varies only through the request rate: multiple m means m x 1,000 requests in the window.
  * Nested sampling. Every pool trip in the window gets a seeded random key; multiple m takes the
    m x 1,000 lowest keys, so each level contains the one below it (common random numbers).
  * Replicate r uses its own key stream (seed and r). Replicate 0 is anchored on the committed
    peak_under_tune requests: those 1,000 trips come first in the order, so multiple 1 reproduces
    that benchmark's requests.csv exactly, multiples below 1 thin it, and multiples above 1 add trips
    from the rest of the pool. Replicates 1 and up are fresh independent draws.
  * Supply master. Every real shift in the pool that overlaps the window gets a seeded key u; a shift
    is in the master of level m when u < supply_multiple x m x 1,000 / (trips in the window pool).
    That is the Horvitz-Thompson rate of austin_weekday_10k/build.py at supply_multiple times the
    source cars-per-request ratio, and it nests across levels. Nothing is copied (no _copyN ids).
  * Density measures: m, requests per hour, and requests per square kilometre per hour over one fixed
    area (the 2 km x 2 km cells holding an origin or a destination of any window pool trip).

Deterministic: the same raw files, seed and arguments give byte-identical files.

  python3 benchmarks/build_density_ladder.py --raw /workspace/data/rideaustin --out OUTDIR \\
      --multiples 0.125 1 32 --replicates 0

Rates. --rates-per-minute names levels by the request rate instead: a rate of r requests per minute over the
window is multiple r x window minutes / 1,000 (r x 0.12 for the 2-hour window), so 1 to 128 requests per minute
are multiples 0.12 to 15.36. The level folders keep the multiple_<multiple>_replicate_<r> names.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ramp_supply import ramp_supply

HERE = Path(__file__).resolve().parent
MIDNIGHT = 1767765600  # 2026-01-07 00:00 America/Chicago, as in build_osrm_sets.py
LEAD_SECONDS = 15 * 60
FINISH_BUFFER_SECONDS = 60 * 60
DEFAULT_SEED = 20161001
DEFAULT_MULTIPLES = (0.125, 0.25, 0.5, 1, 2, 4, 8, 16, 32)
BASE_REQUESTS = 1000
SUPPLY_MULTIPLE = 2.0


def multiple_for_rate(rate_per_minute, window_minutes):
    """The ladder multiple of a request rate: requests = rate x window minutes, multiple = requests / 1,000."""
    return rate_per_minute * window_minutes / BASE_REQUESTS
CELL_KILOMETRES = 2.0
REQUEST_COLUMNS = ["request_id", "requested_at", "origin_lat", "origin_lng", "destination_lat", "destination_lng",
                   "num_requested_seats", "max_request_to_assignment_seconds", "max_request_to_pickup_seconds",
                   "vehicle_category", "source_requested_at_local", "source_driver_id"]
SUPPLY_COLUMNS = ["supply_id", "online_at", "online_lat", "online_lng", "offline_at", "num_available_seats",
                  "vehicle_categories", "source_driver_id", "source_trips_in_shift"]


@dataclass
class Pool:
    """Window trips (request columns plus ride_id) and every real shift overlapping the window."""
    trips: pd.DataFrame
    shifts: pd.DataFrame
    window_start: int
    window_end: int
    area_square_kilometres: float


def multiple_label(multiple):
    return f"{multiple:g}"


def level_name(multiple, replicate):
    return f"multiple_{multiple_label(multiple)}_replicate_{replicate}"


def load_build_module():
    spec = importlib.util.spec_from_file_location("austin_weekday_10k_build", HERE / "austin_weekday_10k" / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def area_square_kilometres(trips):
    """Area of the fixed grid cells that hold an origin or a destination of any trip."""
    lat0 = float(trips.origin_lat.mean())
    dlat = CELL_KILOMETRES / 111.32
    dlng = CELL_KILOMETRES / (111.32 * math.cos(math.radians(lat0)))
    cells = set()
    for lat_col, lng_col in (("origin_lat", "origin_lng"), ("destination_lat", "destination_lng")):
        cells.update(zip((trips[lat_col] // dlat).astype(int), (trips[lng_col] // dlng).astype(int)))
    return len(cells) * CELL_KILOMETRES ** 2


def load_pool(raw_dir, window_start_hour=18, window_end_hour=20):
    """Read the raw RideAustin files with the austin_weekday_10k builder's own functions."""
    b = load_build_module()
    d = b.shifts(b.load(raw_dir))
    pool = b.weekday_pool(d)
    pool["tod"] = (pool.req - pool.req.dt.normalize()).dt.total_seconds().astype(int)
    ws, we = int(window_start_hour * 3600), int(window_end_hour * 3600)
    window = pool[(pool.tod >= ws) & (pool.tod < we)].sort_values(["tod", "RIDE_ID"])
    trips = pd.DataFrame({
        "request_id": "ra_" + window.RIDE_ID.astype(str),
        "requested_at": MIDNIGHT + window.tod,
        "origin_lat": window.start_location_lat.round(6), "origin_lng": window.start_location_long.round(6),
        "destination_lat": window.end_location_lat.round(6), "destination_lng": window.end_location_long.round(6),
        "num_requested_seats": 1, "max_request_to_assignment_seconds": "", "max_request_to_pickup_seconds": "",
        "vehicle_category": window.category,
        "source_requested_at_local": window.req.dt.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source_driver_id": window.driver_id.astype(int),
    }).reset_index(drop=True)

    # Shifts that hold at least one pool trip, anchored on the day of their first pool trip (as build.py does).
    sh = d.groupby("shift_id").agg(driver_id=("driver_id", "first"), n=("RIDE_ID", "size"), t0=("req", "min"),
                                   t1=("done", "max"), bitmask=("car_categories_bitmask", "max"))
    first_trip = d.sort_values("req").groupby("shift_id").first()
    anchor = pool.sort_values("req").groupby("shift_id").req.first().dt.normalize()
    k = sh.loc[anchor.index].copy()
    k["lat"], k["lng"] = first_trip.loc[anchor.index, "start_location_lat"], first_trip.loc[anchor.index, "start_location_long"]
    k["online_rel"] = (k.t0 - anchor).dt.total_seconds().astype(int) - b.ONLINE_LEAD_SECONDS
    k["offline_rel"] = (k.t1 - anchor).dt.total_seconds().astype(int)

    def categories(mask):
        mask = int(mask) if pd.notna(mask) else 1
        return "|".join(v for bit, v in b.BITS.items() if mask & bit) or "REGULAR"

    k["cats"] = k.bitmask.map(categories)
    early, late = ws - LEAD_SECONDS, we + FINISH_BUFFER_SECONDS
    overlapping = k[(k.online_rel < we) & (k.offline_rel > early)]
    shift_table = pd.DataFrame({
        "supply_id": ["ra_driver_%d_%s" % (int(r.driver_id), anchor[i].strftime("%Y%m%d")) + ("_s%d" % i)
                      for i, r in overlapping.iterrows()],
        "online_at": MIDNIGHT + overlapping.online_rel.values, "online_lat": overlapping.lat.round(6).values,
        "online_lng": overlapping.lng.round(6).values, "offline_at": MIDNIGHT + overlapping.offline_rel.values,
        "num_available_seats": overlapping.cats.map(lambda c: 6 if "SUV" in c else 4).values,
        "vehicle_categories": overlapping.cats.values, "source_driver_id": overlapping.driver_id.astype(int).values,
        "source_trips_in_shift": overlapping.n.values,
    }).sort_values("supply_id").reset_index(drop=True)
    return Pool(trips, shift_table, MIDNIGHT + ws, MIDNIGHT + we, area_square_kilometres(trips))


def trip_ranking(request_ids, anchor_ids, seed, replicate):
    """Request ids in nesting order: anchor trips first (replicate 0 only), then by seeded random key."""
    rng = random.Random(f"{seed}:{replicate}:requests")
    anchored = set(anchor_ids) if replicate == 0 else set()
    keyed = [(0 if rid in anchored else 1, rng.random(), rid) for rid in sorted(request_ids)]
    keyed.sort()
    return [rid for _, _, rid in keyed]


def supply_keys(supply_ids, seed, replicate):
    """Two seeded draws per shift, in supply_id order: the selection key u and the fleet-order key v."""
    rng = random.Random(f"{seed}:{replicate}:supply")
    return {sid: (rng.random(), rng.random()) for sid in sorted(supply_ids)}


def write_csv(frame, path, columns):
    frame[columns].to_csv(path, index=False, lineterminator="\n")


def build_level(pool, multiple, replicate, out_root, *, seed=DEFAULT_SEED, anchor_ids=(), base_requests=BASE_REQUESTS,
                supply_multiple=SUPPLY_MULTIPLE, ramp=True):
    """Write one ladder level under out_root/<level name>/ and return its build stats."""
    count = int(round(multiple * base_requests))
    in_window = len(pool.trips)
    if count < 1 or count > in_window:
        raise ValueError(f"multiple {multiple} asks for {count} requests; the window pool has {in_window}")
    if replicate == 0 and anchor_ids:
        missing = set(anchor_ids) - set(pool.trips.request_id)
        if missing:
            raise ValueError(f"{len(missing)} anchor requests are not in the window pool")
    ranking = trip_ranking(pool.trips.request_id, anchor_ids, seed, replicate)
    chosen = set(ranking[:count])
    requests = pool.trips[pool.trips.request_id.isin(chosen)].sort_values(["requested_at", "request_id"])

    keep_probability = min(1.0, supply_multiple * count / in_window)
    keys = supply_keys(pool.shifts.supply_id, seed, replicate)
    selected = pool.shifts[pool.shifts.supply_id.map(lambda s: keys[s][0] < keep_probability)].copy()
    selected["online_at"] = selected.online_at.clip(lower=pool.window_start - LEAD_SECONDS)
    selected["offline_at"] = selected.offline_at.clip(upper=pool.window_end + FINISH_BUFFER_SECONDS)
    selected = selected.sort_values(["online_at", "supply_id"])
    order = selected.assign(order_key=selected.supply_id.map(lambda s: keys[s][1])).sort_values(["order_key", "supply_id"])
    order = pd.DataFrame({"supply_id": order.supply_id.values, "fleet_rank": range(len(order))})

    folder = Path(out_root) / level_name(multiple, replicate)
    folder.mkdir(parents=True, exist_ok=True)
    write_csv(requests, folder / "requests.csv", REQUEST_COLUMNS)
    write_csv(selected, folder / "supply.csv", SUPPLY_COLUMNS)
    order.to_csv(folder / "fleet_order.csv", index=False, lineterminator="\n")
    hours = (pool.window_end - pool.window_start) / 3600
    stats = {
        "multiple": multiple, "replicate": replicate, "seed": seed, "anchored_on_peak_under_tune": bool(replicate == 0 and anchor_ids),
        "window_start": pool.window_start, "window_end": pool.window_end, "lead_seconds": LEAD_SECONDS,
        "finish_buffer_seconds": FINISH_BUFFER_SECONDS, "window_pool_requests": in_window,
        "requests": len(requests), "requests_per_hour": len(requests) / hours,
        "area_square_kilometres": pool.area_square_kilometres,
        "requests_per_square_kilometre_hour": len(requests) / hours / pool.area_square_kilometres,
        "shifts_overlapping_window_in_pool": len(pool.shifts),
        "source_cars_per_request": len(pool.shifts) / in_window,
        "supply_multiple": supply_multiple, "keep_probability": keep_probability,
        "supply": len(selected), "supply_per_request": len(selected) / len(requests),
    }
    if ramp:
        # The ladder's fleet supply uses ramp_supply.py's shift logic; the seed is the build seed plus the replicate.
        ramp_stats = ramp_supply(folder / "requests.csv", folder / "supply.csv", folder / "supply_ramped.csv",
                                 seed=seed + replicate, stats_path=folder / "ramp_stats.json")
        stats["ramp_seed"] = ramp_stats["seed"]
        stats["ramp_mode"] = ramp_stats["mode"]
    (folder / "build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


def read_anchor_ids(path):
    frame = pd.read_csv(path, usecols=["request_id"])
    return list(frame.request_id)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw", required=True, help="folder with Rides_DataA.csv and Rides_DataB.csv")
    p.add_argument("--out", required=True, help="output root; one folder per multiple and replicate")
    p.add_argument("--multiples", type=float, nargs="+", help="levels as multiples of 1,000 requests (default: "
                   + " ".join(f"{m:g}" for m in DEFAULT_MULTIPLES) + ")")
    p.add_argument("--rates-per-minute", type=float, nargs="+",
                   help="levels as request rates per minute instead of --multiples (multiple = rate x window minutes / 1,000)")
    p.add_argument("--replicates", type=int, nargs="+", default=[0])
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--window-start-hour", type=float, default=18)
    p.add_argument("--window-end-hour", type=float, default=20)
    p.add_argument("--anchor", default=str(HERE / "peak_under_tune" / "requests.csv"),
                   help="requests.csv that replicate 0 reproduces at multiple 1")
    p.add_argument("--base-requests", type=int, default=BASE_REQUESTS)
    p.add_argument("--supply-multiple", type=float, default=SUPPLY_MULTIPLE)
    p.add_argument("--no-ramp", action="store_true", help="skip supply_ramped.csv and ramp_stats.json")
    a = p.parse_args()
    if a.multiples and a.rates_per_minute:
        p.error("give --multiples or --rates-per-minute, not both")
    window_minutes = (a.window_end_hour - a.window_start_hour) * 60
    if a.rates_per_minute:
        multiples = [multiple_for_rate(r, window_minutes) for r in a.rates_per_minute]
    else:
        multiples = a.multiples or list(DEFAULT_MULTIPLES)
    pool = load_pool(a.raw, a.window_start_hour, a.window_end_hour)
    anchor_ids = read_anchor_ids(a.anchor) if 0 in a.replicates else []
    print(f"window pool: {len(pool.trips)} trips, {len(pool.shifts)} shifts, area {pool.area_square_kilometres:.0f} square kilometres")
    for replicate in a.replicates:
        for multiple in multiples:
            s = build_level(pool, multiple, replicate, a.out, seed=a.seed, anchor_ids=anchor_ids,
                            base_requests=a.base_requests, supply_multiple=a.supply_multiple, ramp=not a.no_ramp)
            print(f"{level_name(multiple, replicate)}: requests {s['requests']} supply {s['supply']} "
                  f"({s['supply_per_request']:.3f} per request)")


if __name__ == "__main__":
    main()
