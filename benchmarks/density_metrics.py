#!/usr/bin/env python3
"""Density study metrics for one finished run, over the full window and a steady-state window.

Reuses steady_state_metrics.window_metrics (car time and metres rebuilt from supply_event_log.csv,
cohort wait numbers from trips.csv). Standard library only.

For each window the numbers are:

  utilization              on-trip car seconds / online car seconds
  empty_share              (idle + en-route + repositioning metres) / all metres
  kilometres_per_trip      all metres / completed trips, divided by 1,000
  trips_per_vehicle_hour   completed trips / online car hours
  cars_per_1000_requests_per_hour
                           mean cars online in the window / (requests per hour in the window / 1,000)

Full window: the whole run for utilization, empty share, kilometres per trip and trips per vehicle-hour
(these equal run_summary.csv), and the demand window [window_start, window_end) of the level for
cars per 1,000 requests per hour, with all requests counted.

Steady-state window: [first request + warm-up, last request + 1 s), as in steady_state_metrics.py.
Utilization and empty share use car time and metres inside it. Trips are the completed trips whose dropoff
is inside it (a flow, so it matches the car time and metres of the same window); requests per hour use the
requests made inside it.

    python3 benchmarks/density_metrics.py --run RUN_DIR --requests REQUESTS_CSV --window-start T --window-end T
"""
from __future__ import annotations

import argparse
import csv
import json

import steady_state_metrics as ssm


def online_seconds_in(run_dir, start, end):
    """Sum over cars of the seconds the car was online inside [start, end), from supply_summary.csv."""
    total = 0
    with open(f"{run_dir}/supply_summary.csv", newline="") as f:
        for row in csv.DictReader(f):
            if row["online_at"] and row["offline_at"]:
                total += max(0, min(int(row["offline_at"]), end) - max(int(row["online_at"]), start))
    return total


def request_times(requests_csv):
    with open(requests_csv, newline="") as f:
        return sorted(int(r["requested_at"]) for r in csv.DictReader(f))


def rates(window_metrics_row, completed, online_seconds, concurrent_seconds, requests_in_window, seconds):
    meters = window_metrics_row["empty_meters"] + window_metrics_row["on_trip_meters"]
    hours = seconds / 3600
    per_hour = requests_in_window / hours if hours else None
    cars = online_seconds_to_cars(concurrent_seconds, seconds)
    return {
        "requests": requests_in_window, "requests_per_hour": per_hour, "completed": completed,
        "utilization": window_metrics_row["utilization"], "empty_share": window_metrics_row["empty_share"],
        "kilometres_per_trip": meters / completed / 1000 if completed else None,
        "empty_kilometres_per_trip": window_metrics_row["empty_meters"] / completed / 1000 if completed else None,
        "occupied_kilometres_per_trip": window_metrics_row["on_trip_meters"] / completed / 1000 if completed else None,
        "pickup_share": window_metrics_row["en_route_meters"] / meters if meters else None,
        "trips_per_vehicle_hour": completed / (online_seconds / 3600) if online_seconds else None,
        "mean_cars_online": cars,
        "cars_per_1000_requests_per_hour": cars / (per_hour / 1000) if per_hour else None,
        "mean_pickup_meters": window_metrics_row["mean_pickup_meters"],
    }


def online_seconds_to_cars(seconds_sum, seconds):
    return seconds_sum / seconds if seconds else None


def level_metrics(run_dir, requests_csv, window_start, window_end, warm_up_seconds=1200, cool_down_seconds=0):
    """{"full": {...}, "steady": {...}} for one run."""
    times = request_times(requests_csv)
    full = ssm.window_metrics(run_dir)
    demand_seconds = online_seconds_in(run_dir, window_start, window_end)
    full_row = rates(full, full["completed"], full["online_seconds"], demand_seconds, len(times), window_end - window_start)
    a, b = ssm.steady_window(requests_csv, warm_up_seconds, cool_down_seconds)
    steady = ssm.window_metrics(run_dir, a, b)
    inside = online_seconds_in(run_dir, a, b)
    steady_row = rates(steady, steady["completed_by_dropoff"], steady["online_seconds"], inside, steady["requests"], b - a)
    steady_row["window_start"], steady_row["window_end"] = a, b
    full_row["window_start"], full_row["window_end"] = window_start, window_end
    return {"full": full_row, "steady": steady_row}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", required=True, help="a finished run's output folder")
    p.add_argument("--requests", required=True)
    p.add_argument("--window-start", type=int, required=True, help="start of the level's demand window (epoch seconds)")
    p.add_argument("--window-end", type=int, required=True)
    p.add_argument("--warm-up-seconds", type=int, default=1200)
    a = p.parse_args()
    print(json.dumps(level_metrics(a.run, a.requests, a.window_start, a.window_end, a.warm_up_seconds), indent=2))


if __name__ == "__main__":
    main()
