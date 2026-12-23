#!/usr/bin/env python3
"""Write the comparison table of the current matcher, solve A and solve B.

Completion is shown as a rate; the completed count is the trailing column.
The baseline mean wait is left blank because run_summary does not record it.
"""
import argparse
import csv
import json
import os

BASELINE = {
    "scenario": "current matcher (dispatch, 1,532 shifts)",
    "completion_rate": f"{7543 / 7680:.4f}",
    "median_wait_seconds": 409,
    "mean_wait_seconds": "",
    "p90_wait_seconds": 1014,
    "fleet_utilization": "0.589149",
    "deadhead_ratio": "0.2396",
    "completed_count": 7543,
}


def row(name, metrics):
    return {
        "scenario": name,
        "completion_rate": f"{metrics['completion_rate']:.4f}",
        "median_wait_seconds": metrics["median_wait_seconds"],
        "mean_wait_seconds": f"{metrics['mean_wait_seconds']:.1f}",
        "p90_wait_seconds": metrics["p90_wait_seconds"],
        "fleet_utilization": f"{metrics['fleet_utilization']:.6f}",
        "deadhead_ratio": f"{metrics['deadhead_ratio']:.4f}",
        "completed_count": metrics["completed"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    rows = [dict(BASELINE)]
    for part, name in (("a", "solve A: most completed trips, wait <= 750 s"), ("b", "solve B: most completed trips, wait <= 750 s and p90 <= 600 s")):
        path = os.path.join(args.results, f"solve_{part}_metrics.json")
        if os.path.exists(path):
            with open(path) as f:
                rows.append(row(name, json.load(f)))
    columns = ["scenario", "completion_rate", "median_wait_seconds", "mean_wait_seconds", "p90_wait_seconds", "fleet_utilization", "deadhead_ratio", "completed_count"]
    with open(args.output, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
