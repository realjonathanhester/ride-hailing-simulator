#!/usr/bin/env python3
"""Insights data for the real-road (OSRM) spot-checks of the density study, reassignment off. Descriptive only.

density_osrm_check.py runs the straight-line K* fleet of replicate 0 once on real roads at chosen levels. This script turns the
runs it leaves behind (one folder per level with osrm_spot_check.json and the run's output) into one tidy CSV, with the
straight-line numbers of the same fleet from the search, the road-minus-straight-line gaps, both windows' metrics, and the committed
reassignment-on spot-checks (density_study_osrm/osrm_spot_checks.csv) for comparison.

Completion and cancellation are percent of requests; counts are the trailing columns. Every row carries the provenance columns: main's
commit, the road run's own settings sha256 (as the simulator wrote it to run_metadata.csv, so it differs from the straight-line run's),
the straight-line run's settings sha256, the settings file sha256 (density_study_settings.toml, before the routing switch),
reassignment_enabled, reassignment_mode, routing and the road network dataset sha256.

    python3 benchmarks/insights_density_osrm_spot_checks.py --work OSRM_WORK --search STRAIGHT_LINE_SEARCH_WORK --ladder LADDER \\
        --commit SHA --out reports/insights_data/density_osrm_spot_checks
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

import density_fleet_search as search
import density_metrics

HERE = Path(__file__).resolve().parent
OLD = HERE / "density_study_osrm" / "osrm_spot_checks.csv"
METRICS = ["utilization", "empty_share", "kilometres_per_trip", "trips_per_vehicle_hour"]
REASSIGNMENT_MODE = "re_decide_all (default; inactive with reassignment off)"


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def number(value):
    return None if value in (None, "") else float(value)


def gap(a, b):
    return None if a is None or b is None else round(a - b, 4)


def percent(count, requests):
    return None if count is None or not requests else round(100 * count / requests, 3)


def straight_line_probe(search, k):
    """The last probe of the straight-line search at fleet k (counts and waits)."""
    found = None
    with open(Path(search["folder"]) / "probes.jsonl") as f:
        for line in f:
            probe = json.loads(line)
            if probe.get("k") == k:
                found = probe
    return found


def level_row(folder, search_folder, ladder_folder, old_by_multiple, provenance, metrics_fn=density_metrics.level_metrics):
    check = json.loads((Path(folder) / "osrm_spot_check.json").read_text())
    k = check["k_star"]
    reference = json.loads((Path(search_folder) / "search.json").read_text())
    reference["folder"] = str(search_folder)
    probe = straight_line_probe(reference, k) or {}
    requests = reference["requests"]
    row = dict(provenance)
    row.update({"multiple": check["multiple"], "replicate": 0, "status": check["status"], "requests": requests,
                "requests_per_hour": reference["requests_per_hour"], "k_star_straight_line": k,
                "k_star_per_request": round(k / requests, 4), "meets_bar_on_roads": check.get("meets_bar"),
                "osrm_elapsed_seconds": check["osrm_elapsed_seconds"],
                "osrm_progress_percent_when_stopped": check.get("osrm_progress_percent_when_stopped"), "note": check.get("note")})
    run = None
    output = next(iter(sorted(Path(folder).glob("k_*/output"))), None)
    if check["status"] == "finished" and output is not None:
        with open(output / "run_summary.csv", newline="") as f:
            run = next(csv.DictReader(f))
        meta = read(output / "run_metadata.csv")[0]
        row["settings_sha256"] = meta["settings_sha256"]
        row["osrm_dataset_sha256"] = json.loads(meta["settings"]).get("router", {}).get("dataset_sha256")
        matcher = json.loads((output / "matcher_summary.json").read_text())
    row["straight_line_settings_sha256"] = probe.get("settings_sha256_run")
    completed = int(run["requests_completed"]) if run else None
    canceled = int(run["requests_canceled"]) if run else None
    window = None
    if run:
        window = metrics_fn(output, Path(ladder_folder) / "requests.csv", reference["window_start"], reference["window_end"])
    star = reference["metrics"]
    osrm = {"completion_percent": percent(completed, requests), "cancellation_percent": percent(canceled, requests),
            "median_wait_seconds": number(run["median_wait_seconds"]) if run else None,
            "p90_wait_seconds": number(run["p90_wait_seconds"]) if run else None, "slack": check.get("osrm_slack"),
            "binding": check.get("osrm_binding")}
    straight_slack, straight_binding = (search.slack(search.Outcome(probe["completion"], probe["median_wait"], probe["p90_wait"]))
                                        if probe else (None, None))
    straight = {"completion_percent": percent(probe.get("completed"), requests), "cancellation_percent": percent(probe.get("canceled"), requests),
                "median_wait_seconds": probe.get("median_wait"), "p90_wait_seconds": probe.get("p90_wait"), "slack": straight_slack,
                "binding": straight_binding}
    for name, values in (("osrm", osrm), ("straight_line", straight)):
        for key, value in values.items():
            row[f"{name}_{key}"] = value
            if name == "osrm" and key == "binding" and run:
                row["osrm_bar_outcome"] = "meets the bar on roads" if check.get("meets_bar") else "misses the bar on roads"
    row.update({"median_wait_gap_seconds_osrm_minus_straight_line": gap(osrm["median_wait_seconds"], straight["median_wait_seconds"]),
                "p90_wait_gap_seconds_osrm_minus_straight_line": gap(osrm["p90_wait_seconds"], straight["p90_wait_seconds"]),
                "completion_gap_percentage_points": gap(osrm["completion_percent"], straight["completion_percent"])})
    for name, windows in (("osrm", window), ("straight_line", star)):
        for w in ("steady", "full"):
            for m in METRICS:
                row[f"{name}_{w}_{m}"] = round(windows[w][m], 4) if windows else None
        row[f"{name}_full_mean_pickup_meters"] = round(windows["full"]["mean_pickup_meters"], 1) if windows else None
    before = old_by_multiple.get(check["multiple"])
    row.update({"old_k_star_straight_line_reassignment_on": int(float(before["k_star"])) if before else None,
                "old_meets_bar_on_roads_reassignment_on": before["meets_bar"] == "True" if before else None,
                "old_osrm_median_wait_seconds_reassignment_on": number(before["osrm_median_wait"]) if before else None,
                "old_osrm_p90_wait_seconds_reassignment_on": number(before["osrm_p90_wait"]) if before else None,
                "old_osrm_completion_percent_reassignment_on": round(100 * number(before["osrm_completion"]), 3) if before else None,
                "old_median_wait_gap_seconds_reassignment_on": gap(number(before["osrm_median_wait"]), number(before["straight_line_median_wait"])) if before else None,
                "old_p90_wait_gap_seconds_reassignment_on": gap(number(before["osrm_p90_wait"]), number(before["straight_line_p90_wait"])) if before else None,
                "old_osrm_elapsed_seconds_reassignment_on": number(before["osrm_elapsed_seconds"]) if before else None})
    row.update({"requests_completed": completed, "requests_canceled": canceled,
                "straight_line_requests_completed": probe.get("completed"), "straight_line_requests_canceled": probe.get("canceled"),
                "osrm_router_calls": int(matcher["router_calls"]) if run else None,
                "osrm_cache_hits": int(matcher["cache_hits"]) if run else None})
    return row


def write(path, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", required=True, help="the density_osrm_check.py work folder (one folder per level)")
    p.add_argument("--search", required=True, help="the replicate-0 straight-line search work folder")
    p.add_argument("--ladder", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(HERE / "density_study_settings.toml"))
    p.add_argument("--old", default=str(OLD))
    a = p.parse_args()
    text = Path(a.settings).read_bytes()
    lines = text.decode().splitlines()
    value = lambda name: next(l.split("=", 1)[1].strip().strip('"') for l in lines if l.split("=")[0].strip() == name)
    provenance = {"main_commit": a.commit[:7], "settings_sha256": None, "straight_line_settings_sha256": None,
                  "settings_file_sha256": hashlib.sha256(text).hexdigest(), "reassignment_enabled": value("reassignment_enabled") == "true",
                  "reassignment_mode": REASSIGNMENT_MODE, "routing": "osrm", "osrm_dataset_sha256": None}
    old = {float(r["multiple"]): r for r in read(a.old)}
    rows = []
    for folder in sorted(Path(a.work).glob("multiple_*_replicate_0"), key=lambda f: float(f.name.split("_")[1])):
        multiple = f"{float(folder.name.split('_')[1]):g}"
        rows.append(level_row(folder, Path(a.search) / folder.name, Path(a.ladder) / folder.name, old, provenance))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "density_osrm_spot_checks.csv", rows)
    print(f"{len(rows)} spot-check rows")


if __name__ == "__main__":
    main()
