#!/usr/bin/env python3
"""Steady-state measurement window, computed offline from a finished run's outputs.

The simulator's run_summary.csv covers the whole run, including the idle lead before the
first request, the warm-up while the fleet fills and the drain after the last request.
This tool reports the same metrics a second time over a steady-state window, next to the
full-window numbers. It is for reporting only: nothing is fed back to the simulator.

Window: [first request + warm-up, last request + 1 s - cool-down), default warm-up
20 min and cool-down 0 s (the end is the last request, not the end of the run).

  - utilization and empty-driving share use car time and distance inside the window,
    rebuilt from supply_event_log.csv;
  - completed, canceled and wait metrics use the requests whose requested_at is inside
    the window (a cohort, so a request that is made inside the window and finishes after
    it still counts).
  - completed_by_dropoff counts completed trips by their dropoff time inside the window,
    over all trips in trips.csv, whether or not the request was made inside the window
    (a flow).

Over the full window the rebuilt utilization and empty share equal run_summary.csv and
supply_summary.csv exactly (--verify checks this).

Standard library only. Example:
  python3 benchmarks/steady_state_metrics.py --requests benchmarks/peak_under_tune/requests.csv \\
      --run canonical=out/peak_under_tune --run ramped=out/peak_under_tune_ramped --verify
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict

BIG = 10**12


def nearest_rank(values, p):
    values = sorted(values)
    return values[max(0, math.ceil(p * len(values)) - 1)] if values else None


def load_intervals(event_log):
    """Per car: [(start, end, class)] with class idle, en_route, on_trip or repositioning.
    Mirrors the simulator: on_trip if a rider is aboard, en_route if the next stop is a
    pickup, otherwise idle (repositioning when the log says so)."""
    cars = defaultdict(list)
    with open(event_log, newline="") as f:
        for order, row in enumerate(csv.DictReader(f)):
            cars[row["supply_id"]].append((int(row["at"]), order, row))
    out = {}
    for car, events in cars.items():
        events.sort(key=lambda e: (e[0], e[1]))
        intervals, stops, aboard, repositioning = [], [], 0, False
        state = previous = None
        for at, _, row in events:
            action = row["action"]
            if action == "plan_updated":
                stops = [s["type"] for s in json.loads(row["plan"])] if row["plan"] else []
                repositioning = row["state_after"] == "repositioning"
            elif action in ("pickup", "dropoff"):
                if stops and stops[0] == action:
                    stops = stops[1:]
                aboard += 1 if action == "pickup" else -1
            if action == "offline":
                if previous is not None and at > previous:
                    intervals.append((previous, at, state))
                previous = at
                continue
            if action == "online":
                new = "idle"
            elif aboard > 0:
                new = "on_trip"
            elif stops and stops[0] == "pickup":
                new = "en_route"
            elif repositioning and not stops:
                new = "repositioning"
            else:
                new = "idle"
            if previous is not None and at > previous:
                intervals.append((previous, at, state))
            state, previous = new, at
        out[car] = intervals
    return out


def steady_window(requests_csv, warm_up_seconds=1200, cool_down_seconds=0):
    with open(requests_csv, newline="") as f:
        times = sorted(int(r["requested_at"]) for r in csv.DictReader(f))
    return times[0] + warm_up_seconds, times[-1] + 1 - cool_down_seconds


def window_metrics(run_dir, window_start=-BIG, window_end=BIG):
    """Metrics of one run over [window_start, window_end). Defaults to the full run."""
    intervals = load_intervals(f"{run_dir}/supply_event_log.csv")
    seconds = defaultdict(float)
    for car in intervals.values():
        for a, b, state in car:
            seconds[state] += max(0, min(b, window_end) - max(a, window_start))
    online = 0
    with open(f"{run_dir}/supply_summary.csv", newline="") as f:
        for row in csv.DictReader(f):
            if row["online_at"] and row["offline_at"]:
                online += max(0, min(int(row["offline_at"]), window_end) - max(int(row["online_at"]), window_start))
    meters = defaultdict(float)
    with open(f"{run_dir}/supply_event_log.csv", newline="") as f:
        by_car = defaultdict(list)
        for order, row in enumerate(csv.DictReader(f)):
            by_car[row["supply_id"]].append((int(row["at"]), order, int(row["odometer_meters"])))
    for car, events in by_car.items():
        events.sort()
        for (t1, _, o1), (t2, _, o2) in zip(events, events[1:]):
            if t2 <= t1 or o2 == o1:
                continue
            state = next((s for a, b, s in intervals[car] if a <= t1 < b), None)
            share = max(0, min(t2, window_end) - max(t1, window_start))
            if state and share:
                meters[state] += (o2 - o1) * share / (t2 - t1)
    empty = meters["idle"] + meters["en_route"] + meters["repositioning"]
    total = empty + meters["on_trip"]
    with open(f"{run_dir}/trips.csv", newline="") as f:
        all_trips = list(csv.DictReader(f))
    trips = [t for t in all_trips if window_start <= int(t["requested_at"]) < window_end]
    completed = [t for t in trips if t["status"] == "completed"]
    waits = [int(t["wait_seconds"]) for t in completed if t["wait_seconds"]]
    pickups = [int(t["pickup_distance_meters"]) for t in completed if t.get("pickup_distance_meters")]
    return {"requests": len(trips), "completed": len(completed),
            "completed_by_dropoff": sum(1 for t in all_trips if t["status"] == "completed" and t.get("dropoff_at")
                                                    and window_start <= int(t["dropoff_at"]) < window_end),
            "mean_pickup_meters": sum(pickups) / len(pickups) if pickups else None,
            "empty_meters": empty, "on_trip_meters": meters["on_trip"],
            "idle_meters": meters["idle"], "en_route_meters": meters["en_route"], "repositioning_meters": meters["repositioning"],
            "on_trip_seconds": seconds["on_trip"],
            "online_seconds": online,
            "canceled": sum(1 for t in trips if t["status"] == "canceled"),
            "median_wait": nearest_rank(waits, 0.5), "p90_wait": nearest_rank(waits, 0.9),
            "waits_over_600": sum(w > 600 for w in waits),
            "utilization": seconds["on_trip"] / online if online else None,
            "empty_share": empty / total if total else None,
            "online_car_hours": online / 3600}


def verify(run_dir):
    """The rebuilt full-window utilization and empty share must equal the simulator's."""
    full = window_metrics(run_dir)
    with open(f"{run_dir}/run_summary.csv", newline="") as f:
        summary = next(csv.DictReader(f))
    with open(f"{run_dir}/supply_summary.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    empty = sum(int(r["idle_meters"]) + int(r["en_route_meters"]) for r in rows)
    total = empty + sum(int(r["on_trip_meters"]) for r in rows)
    ok = abs(full["utilization"] - float(summary["fleet_utilization"])) < 1e-6 and abs(full["empty_share"] - empty / total) < 1e-6
    return ok, full


def table(requests_csv, runs, warm_up_seconds=1200, cool_down_seconds=0):
    start, end = steady_window(requests_csv, warm_up_seconds, cool_down_seconds)
    lines = ["| run | utilization (full / steady) | empty share (full / steady) | median wait s (full / steady) | "
             "p90 wait s (full / steady) | waits over 600 s (full / steady) | completed (full / steady) | canceled (full / steady) |",
             "|---|---|---|---|---|---|---|---|"]
    for label, run_dir in runs:
        f, s = window_metrics(run_dir), window_metrics(run_dir, start, end)
        pair = lambda key, fmt="{}": f"{fmt.format(f[key])} / {fmt.format(s[key])}"
        lines.append(f"| {label} | {pair('utilization', '{:.3f}')} | {pair('empty_share', '{:.3f}')} | {pair('median_wait')} | "
                     f"{pair('p90_wait')} | {pair('waits_over_600')} | {pair('completed')} | {pair('canceled')} |")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--requests", required=True, help="the run's requests.csv, to place the window")
    p.add_argument("--run", action="append", required=True, metavar="LABEL=DIR", help="a finished run's output folder")
    p.add_argument("--warm-up-seconds", type=int, default=1200)
    p.add_argument("--cool-down-seconds", type=int, default=0)
    p.add_argument("--verify", action="store_true", help="check the full-window numbers against run_summary.csv")
    a = p.parse_args()
    runs = [tuple(r.split("=", 1)) for r in a.run]
    if a.verify:
        for label, run_dir in runs:
            ok, _ = verify(run_dir)
            if not ok:
                sys.exit(f"{label}: rebuilt full-window metrics differ from run_summary.csv")
    print(table(a.requests, runs, a.warm_up_seconds, a.cool_down_seconds))


if __name__ == "__main__":
    main()
