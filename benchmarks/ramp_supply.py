#!/usr/bin/env python3
"""Demand-following supply shifts: write an opt-in supply_ramped.csv beside a set.

The tuning and holdout sets clip every driver shift to [window start - 15 min,
window end + 60 min], so most cars are online from the first minute and a long tail
of cars idles after the last request. This tool reads a set's requests.csv and
supply.csv and writes supply_ramped.csv and ramp_stats.json next to them. The
canonical supply.csv is never modified, so existing baselines stay valid.

Deterministic and standard library only. The same inputs and seed give byte-identical
files. Run `python3 benchmarks/ramp_supply.py --help`, or call ramp_supply() from Python.

Required cars (Little's law, looking backward). A request keeps one car busy for
S_r = straight-line trip time + pickup allowance + dwells after it is made, and may
need a car pre_position_seconds before it is made:

    n(t) = number of requests r with requested_at(r) - pre_position <= t < requested_at(r) + S_r

Target fleet:

    T(t) = min(peak, slack * level_scale * n(t) + edge_cars)

where `peak` is the largest number of cars online at once inside [first request, last
request] in the canonical supply, and level_scale = peak / median(n(t)) over the middle
half of the request window, so the plateau of the target is today's peak and each set
keeps its own supply-to-demand ratio. slack > 1 keeps more cars than the curve needs.

Modes:

  edge_only (default). Supply inside [first request, last request] is exactly the
    canonical supply. Only the two edges change.
    - Start edge: every shift that is online at the first request keeps being online
      then, but its start is spread over the ramp_lead_seconds before the first request
      (15 min), following the shape of n(t) there, so the fleet grows gradually instead
      of stepping up at the first request. A start is never moved earlier than the
      canonical start. A shift that ends before the first request serves nobody and is
      cut to its last min_shift_seconds. A start is also never moved so late that the
      shift becomes shorter than min_shift_seconds (or than its canonical length).
    - End edge: after the last request, shift ends are pulled back while the fleet is
      above T(t), never before the last request and never below min_shift_seconds.
  demand_following. Starts and ends may be trimmed anywhere while the fleet is above
    T(t), so the fleet follows the demand curve inside the window too, with slack.

Every row is kept. The ramped fleet never has more cars online than the canonical fleet
at any time, so the peak fleet size is never exceeded.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import random
import re
import statistics
from pathlib import Path

STEP_SECONDS = 60
MODES = ("edge_only", "demand_following")
SIX_SETS = ("peak_under_tune", "midday_balanced_tune", "morning_over_tune",
            "peak_under_hold", "midday_balanced_hold", "morning_over_hold")


def haversine_meters(lat1, lng1, lat2, lng2):
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def read_csv(path):
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def write_csv(path, fields, rows):
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def peak_between(shifts, low, high):
    """Largest number of cars online at once at any time in [low, high]."""
    online = sum(1 for a, b in shifts if a <= low < b)
    peak = online
    events = sorted([(a, 1) for a, b in shifts if low < a <= high] + [(b, -1) for a, b in shifts if low < b <= high])
    for _, delta in events:
        online += delta
        peak = max(peak, online)
    return peak


def online_counts(shifts, grid):
    starts, ends = sorted(a for a, _ in shifts), sorted(b for _, b in shifts)
    return [bisect.bisect_right(starts, t) - bisect.bisect_right(ends, t) for t in grid]


def required_curve(requests, grid, speed, pickup_allowance, dwell, pre_position):
    starts, ends = [], []
    for r in requests:
        trip = haversine_meters(float(r["origin_lat"]), float(r["origin_lng"]),
                                float(r["destination_lat"]), float(r["destination_lng"])) / speed
        t = int(r["requested_at"])
        starts.append(t - pre_position)
        ends.append(t + trip + pickup_allowance + dwell)
    starts.sort(); ends.sort()
    return [bisect.bisect_right(starts, t) - bisect.bisect_right(ends, t) for t in grid]


def overlap(a, b, low, high):
    return max(0, min(b, high) - max(a, low))


def format_stats(stats):
    """JSON with indentation, but every list of numbers on one line."""
    text = json.dumps(stats, indent=2)
    return re.sub(r"\[\s+([-\d.,\s]+?)\s+\]", lambda m: "[" + " ".join(m.group(1).split()) + "]", text) + "\n"


def ramp_supply(requests_csv, supply_csv, out_csv, *, mode="edge_only", slack=1.0, edge_cars=0.0,
                pre_position_seconds=900, ramp_lead_seconds=900, min_shift_seconds=900, seed=1,
                speed=8.0, pickup_allowance_seconds=120.0, dwell_seconds=45.0, stats_path=None):
    """Write the ramped supply CSV to out_csv and return the stats dictionary."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if slack <= 0:
        raise ValueError("slack must be above 0")
    _, requests = read_csv(requests_csv)
    fields, supply = read_csv(supply_csv)
    request_times = sorted(int(r["requested_at"]) for r in requests)
    first, last = request_times[0], request_times[-1]
    shifts = [(int(s["online_at"]), int(s["offline_at"])) for s in supply]
    peak_all_time = peak_between(shifts, -10**12, 10**12)
    peak = peak_between(shifts, first, last)
    low = min(a for a, _ in shifts) // STEP_SECONDS * STEP_SECONDS
    high = max(b for _, b in shifts)
    grid = list(range(low, high + STEP_SECONDS, STEP_SECONDS))
    need = required_curve(requests, grid, speed, pickup_allowance_seconds, dwell_seconds, pre_position_seconds)
    middle = [x for t, x in zip(grid, need) if first + 0.25 * (last - first) <= t <= first + 0.75 * (last - first)]
    level_scale = peak / statistics.median(middle)
    target = [min(peak, slack * level_scale * x + edge_cars) for x in need]

    rng = random.Random(seed)
    index_of = {i: k for k, i in enumerate(sorted(range(len(supply)), key=lambda i: supply[i]["supply_id"]))}
    keys = [rng.random() for _ in supply]  # one draw per row in supply_id order, so row order does not matter
    keys = [keys[index_of[i]] for i in range(len(supply))]
    order = sorted(range(len(supply)), key=lambda i: (keys[i], supply[i]["supply_id"]))
    count = online_counts(shifts, grid)

    def cell(t):
        return (t - low) // STEP_SECONDS

    def over(a, b):
        return all(count[k] > target[k] + 0.5 for k in range(cell(a), cell(max(a, b - 1)) + 1))

    def remove(a, b):
        for k in range(cell(a), cell(max(a, b - 1)) + 1):
            count[k] -= 1

    placed = list(shifts)
    # trim the ends of shifts, in seeded order
    for i in order:
        a, b = placed[i]
        floor_end = last if mode == "edge_only" else a
        while b - a > min_shift_seconds and b - STEP_SECONDS >= floor_end:
            new_b = max(b - STEP_SECONDS, a + min_shift_seconds, floor_end)
            if new_b >= b or not over(new_b, b):
                break
            remove(new_b, b); b = new_b
        placed[i] = (a, b)

    if mode == "demand_following":
        for i in order:
            a, b = placed[i]
            while b - a > min_shift_seconds:
                new_a = min(a + STEP_SECONDS, b - min_shift_seconds)
                if new_a <= a or not over(a, new_a):
                    break
                remove(a, new_a); a = new_a
            placed[i] = (a, b)
    else:
        # spread the starts of cars that are online at the first request over the lead before it
        ramp_start = first - ramp_lead_seconds
        online_at_first = [i for i in order if shifts[i][0] <= first < placed[i][1]]
        ramp_cells = [t for t in range(ramp_start, first + 1, STEP_SECONDS)]
        need_at = dict(zip(grid, need))
        weights = [need_at.get(low + (t - low) // STEP_SECONDS * STEP_SECONDS, 0) for t in ramp_cells]
        top = max(weights) or 1
        n = len(online_at_first)
        slot = 0
        for rank, i in enumerate(online_at_first):
            # smallest cell whose share of the ramp covers this car's rank
            while slot < len(ramp_cells) - 1 and n * weights[slot] / top < rank + 1:
                slot += 1
            start_time = ramp_cells[slot]
            if start_time < first:
                start_time += int(rng.random() * STEP_SECONDS)
            a0, b = shifts[i][0], placed[i][1]
            latest = min(first, b - min(b - a0, min_shift_seconds))  # keep the shift at least min_shift_seconds long
            placed[i] = (max(a0, min(start_time, latest)), b)
        for i, (a, b) in enumerate(placed):
            if b <= first:  # serves nobody: keep only the last min_shift_seconds
                placed[i] = (max(a, b - min_shift_seconds), b)

    rows = []
    for i, s in enumerate(supply):
        row = dict(s)
        row["online_at"], row["offline_at"] = str(placed[i][0]), str(placed[i][1])
        rows.append(row)
    rows.sort(key=lambda r: (int(r["online_at"]), r["supply_id"]))
    write_csv(out_csv, fields, rows)

    def hours(items, low_t, high_t):
        return sum(overlap(a, b, low_t, high_t) for a, b in items) / 3600
    big = 10**12
    removed = {
        "before_first_request": round(hours(shifts, -big, first) - hours(placed, -big, first), 3),
        "inside_request_window": round(hours(shifts, first, last) - hours(placed, first, last), 3),
        "after_last_request": round(hours(shifts, last, big) - hours(placed, last, big), 3),
    }
    stats = {
        "set": Path(supply_csv).parent.name, "tool": "benchmarks/ramp_supply.py", "mode": mode, "seed": seed,
        "slack": slack, "edge_cars": edge_cars, "pre_position_seconds": pre_position_seconds,
        "ramp_lead_seconds": ramp_lead_seconds, "min_shift_seconds": min_shift_seconds,
        "speed_meters_per_second": speed, "pickup_allowance_seconds": pickup_allowance_seconds,
        "dwell_seconds": dwell_seconds, "level_scale": round(level_scale, 4),
        "first_request": first, "last_request": last, "rows": len(supply), "rows_ramped": len(rows),
        "peak_online_canonical": peak_all_time, "peak_online_ramped": peak_between(placed, -big, big),
        "peak_online_in_request_window_canonical": peak,
        "peak_online_in_request_window_ramped": peak_between(placed, first, last),
        "car_hours_canonical": round(hours(shifts, -big, big), 2), "car_hours_ramped": round(hours(placed, -big, big), 2),
        "car_hours_removed": removed, "shifts_changed": sum(1 for x, y in zip(shifts, placed) if x != y),
        "fleet_curve": {"start_epoch": low, "step_seconds": STEP_SECONDS,
                        "canonical": online_counts(shifts, grid), "ramped": online_counts(placed, grid),
                        "target": [round(x, 1) for x in target]},
    }
    if stats_path:
        Path(stats_path).write_text(format_stats(stats))
    return stats


def default_seed(set_dir):
    try:
        with open(Path(set_dir) / "build_stats.json") as f:
            return int(json.load(f)["seed"])
    except (OSError, KeyError, ValueError):
        return 1


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--set", help="set folder with requests.csv and supply.csv, e.g. benchmarks/peak_under_tune")
    p.add_argument("--all", metavar="BENCHMARKS_DIR", help="build the six tune and hold sets under this folder")
    p.add_argument("--out", help="output supply CSV (default: <set>/supply_ramped.csv)")
    p.add_argument("--stats", help="output stats JSON (default: <set>/ramp_stats.json)")
    p.add_argument("--mode", choices=MODES, default="edge_only")
    p.add_argument("--slack", type=float, default=1.0)
    p.add_argument("--edge-cars", type=float, default=0.0)
    p.add_argument("--pre-position-seconds", type=int, default=900)
    p.add_argument("--ramp-lead-seconds", type=int, default=900)
    p.add_argument("--min-shift-seconds", type=int, default=900)
    p.add_argument("--seed", type=int, default=None, help="default: the set's build seed from build_stats.json")
    a = p.parse_args()
    if bool(a.set) == bool(a.all):
        p.error("give exactly one of --set and --all")
    sets = [Path(a.set)] if a.set else [Path(a.all) / name for name in SIX_SETS]
    for folder in sets:
        stats = ramp_supply(
            folder / "requests.csv", folder / "supply.csv", a.out or folder / "supply_ramped.csv",
            mode=a.mode, slack=a.slack, edge_cars=a.edge_cars, pre_position_seconds=a.pre_position_seconds,
            ramp_lead_seconds=a.ramp_lead_seconds, min_shift_seconds=a.min_shift_seconds,
            seed=default_seed(folder) if a.seed is None else a.seed, stats_path=a.stats or folder / "ramp_stats.json")
        print(f"{folder.name}: {stats['mode']} seed {stats['seed']} rows {stats['rows_ramped']} "
              f"peak {stats['peak_online_in_request_window_canonical']} -> {stats['peak_online_in_request_window_ramped']} "
              f"car-hours {stats['car_hours_canonical']} -> {stats['car_hours_ramped']}")


if __name__ == "__main__":
    main()
