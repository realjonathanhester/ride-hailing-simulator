#!/usr/bin/env python3
"""Insights data for the density ladder rerun (reassignment off). Descriptive only.

Reads the per-replicate and per-level tables written by density_aggregate.py for the rerun, the probes of the rerun's searches
(for the completed and canceled counts at K*), and the committed reassignment-on results of the earlier study
(density_study_replicates/density_replicate_results.csv), and writes two tidy CSVs:

  density_ladder_replicates.csv   one row per (level, replicate)
  density_ladder_levels.csv       one row per level

Every row carries the provenance columns: main's commit, the run settings sha256 (the dispatch_simple family, as written by the
simulator), the settings file sha256 (density_study_settings.toml), reassignment_enabled and reassignment_mode. Completion and
cancellation are percent of requests; counts are the trailing columns.

    python3 benchmarks/insights_density_ladder.py --aggregate AGGREGATE_OUT --work SEARCH_WORK --commit SHA \\
        --out reports/insights_data/density_ladder

The same generator writes the synthetic city's tables. Pass the synthetic city's old results and another file prefix:

    python3 benchmarks/insights_density_ladder.py --aggregate AGGREGATE_OUT --work SEARCH_WORK --commit SHA \\
        --old benchmarks/density_study_synthetic/density_replicate_results.csv --name density_synthetic_city \\
        --out reports/insights_data/density_synthetic_city

The level table also carries the new K* geometric mean over only the replicates the old study has, with its change, because the old
synthetic study has one replicate at 8x where the rerun has three.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE / "density_study_replicates" / "density_replicate_results.csv"
METRICS = ["utilization", "empty_share", "kilometres_per_trip", "trips_per_vehicle_hour"]
PROVENANCE = ["main_commit", "settings_sha256", "settings_file_sha256", "reassignment_enabled", "reassignment_mode", "routing"]


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def number(value):
    if value in (None, ""):
        return None
    return float(value)


def key(row):
    return (float(row["multiple"]), int(row["replicate"]))


def probe_at(work, multiple, replicate, k):
    """The last probe of a search at fleet k (completed and canceled counts)."""
    name = f"multiple_{multiple:g}_replicate_{replicate}"
    found = None
    with open(Path(work) / name / "probes.jsonl") as f:
        for line in f:
            probe = json.loads(line)
            if probe.get("k") == k:
                found = probe
    return found


def change_percent(new, old):
    return None if new is None or old in (None, 0) else round(100 * (new - old) / old, 2)


def geometric_mean(values):
    values = [v for v in values if v]
    return round(math.exp(sum(math.log(v) for v in values) / len(values)), 1) if values else None


def replicate_rows(aggregate_rows, old_rows, work, provenance):
    old = {key(r): r for r in old_rows}
    out = []
    for r in aggregate_rows:
        multiple, replicate = key(r)
        k = number(r["k_star"])
        requests = int(r["requests"])
        probe = probe_at(work, multiple, replicate, int(k)) if k else None
        completed = probe.get("completed") if probe else None
        canceled = probe.get("canceled") if probe else None
        before = old.get((multiple, replicate))
        old_k = number(before["k_star"]) if before else None
        row = dict(provenance)
        row["settings_sha256"] = probe.get("settings_sha256_run") if probe else None
        row["settings_file_sha256"] = r["settings_sha256"] or provenance["settings_file_sha256"]
        row.update({"multiple": multiple, "replicate": replicate, "status": r["status"], "requests": requests,
                    "requests_per_hour": number(r["requests_per_hour"]), "master_cars": int(r["master_cars"]),
                    "k_star": int(k) if k else None, "k_star_per_request": number(r["cars_per_request"]),
                    "completion_percent": round(100 * completed / requests, 3) if completed is not None else None,
                    "cancellation_percent": round(100 * canceled / requests, 3) if canceled is not None else None,
                    "median_wait_seconds": number(r["median_wait"]), "p90_wait_seconds": number(r["p90_wait"]),
                    "binding_at_k_star": r["binding_at_k_star"]})
        for window in ("steady", "full"):
            for m in METRICS:
                row[f"{window}_{m}"] = number(r[f"{window}_{m}"])
        row.update({"old_status_reassignment_on": before["status"] if before else None,
                    "old_k_star_reassignment_on": int(old_k) if old_k else None,
                    "k_star_change_percent_versus_reassignment_on": change_percent(k, old_k),
                    "search_runs": int(r["runs"]), "search_wall_seconds": number(r["wall_seconds"]),
                    "build_seed": r["build_seed"], "ramp_seed": r["ramp_seed"], "requests_sha256": r["requests_sha256"],
                    "master_supply_sha256": r["master_supply_sha256"], "binary_sha256": r["binary_sha256"],
                    "completed": completed, "canceled": canceled})
        out.append(row)
    return out


def level_rows(level_summary, replicates, old_rows, provenance):
    old_by_level = {}
    old_replicates = {}
    for r in old_rows:
        if int(r["replicate"]) <= 2:
            old_by_level.setdefault(float(r["multiple"]), []).append(number(r["k_star"]))
            if number(r["k_star"]):
                old_replicates.setdefault(float(r["multiple"]), set()).add(int(r["replicate"]))
    out = []
    for s in level_summary:
        multiple = float(s["multiple"])
        reps = [r for r in replicates if r["multiple"] == multiple]
        reached = [r for r in reps if r["k_star"]]
        row = dict(provenance)
        row.update({"multiple": multiple, "requests_per_hour": number(s["requests_per_hour"]), "replicates": len(reps),
                    "replicates_reached": len(reached), "replicates_censored": len(reps) - len(reached),
                    "k_star_geometric_mean": number(s["geometric_mean_k_star"]), "k_star_min": number(s["min_k_star"]),
                    "k_star_max": number(s["max_k_star"]),
                    "k_star_per_request_geometric_mean": number(s["geometric_mean_cars_per_request"]),
                    "k_star_per_request_min": number(s["min_cars_per_request"]), "k_star_per_request_max": number(s["max_cars_per_request"]),
                    "mean_completion_percent": round(sum(r["completion_percent"] for r in reached) / len(reached), 3) if reached else None,
                    "mean_cancellation_percent": round(sum(r["cancellation_percent"] for r in reached) / len(reached), 3) if reached else None,
                    "pooled_median_wait_seconds_at_k_star": number(s["pooled_median_wait"]),
                    "pooled_p90_wait_seconds_at_k_star": number(s["pooled_p90_wait"]),
                    "pooled_bar_k_star_per_request": number(s.get("pooled_bar_cars_per_request")),
                    "pooled_bar_low": number(s.get("pooled_bar_low")), "pooled_bar_high": number(s.get("pooled_bar_high")),
                    "pooled_bar_high_censored": s.get("pooled_bar_high_censored") or None})
        for window in ("steady", "full"):
            for m in METRICS:
                row[f"mean_{window}_{m}"] = number(s[f"mean_{window}_{m}"])
        old = old_by_level.get(multiple, [])
        old_mean = geometric_mean(old)
        row.update({"old_k_star_geometric_mean_reassignment_on": old_mean,
                    "old_replicates_reached_reassignment_on": sum(1 for v in old if v),
                    "k_star_change_percent_versus_reassignment_on": change_percent(row["k_star_geometric_mean"], old_mean)})
        same = geometric_mean([r["k_star"] for r in reached if r["replicate"] in old_replicates.get(multiple, set())])
        row.update({"k_star_geometric_mean_over_old_replicates": same,
                    "k_star_change_percent_over_old_replicates": change_percent(same, old_mean)})
        out.append(row)
    return out


def write(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aggregate", required=True, help="density_aggregate.py output folder for the rerun")
    p.add_argument("--work", required=True, help="the rerun's search work folder")
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(HERE / "density_study_settings.toml"))
    p.add_argument("--old", default=str(OLD))
    p.add_argument("--name", default="density_ladder", help="file prefix: NAME_replicates.csv and NAME_levels.csv")
    a = p.parse_args()
    import hashlib
    text = Path(a.settings).read_bytes()
    lines = text.decode().splitlines()
    value = lambda name: next(l.split("=", 1)[1].strip().strip('"') for l in lines if l.split("=")[0].strip() == name)
    provenance = {"main_commit": a.commit, "settings_sha256": None, "settings_file_sha256": hashlib.sha256(text).hexdigest(),
                  "reassignment_enabled": value("reassignment_enabled") == "true",
                  "reassignment_mode": "re_decide_all (default; inactive with reassignment off)", "routing": value("routing")}
    aggregate = Path(a.aggregate)
    replicates = replicate_rows(read(aggregate / "density_replicate_results.csv"), read(a.old), a.work, provenance)
    levels = level_rows(read(aggregate / "density_level_summary.csv"), replicates, read(a.old), provenance)
    for row in levels:
        row["settings_sha256"] = next((r["settings_sha256"] for r in replicates if r["settings_sha256"]), None)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write(out / f"{a.name}_replicates.csv", replicates)
    write(out / f"{a.name}_levels.csv", levels)
    print(f"{len(replicates)} replicate rows, {len(levels)} level rows")


if __name__ == "__main__":
    main()
