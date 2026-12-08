#!/usr/bin/env python3
"""Insights data for the supply-response curves with reassignment off. Descriptive only.

Reads the CSV that density_supply_response.py wrote for the rerun, the probe logs of the rerun's runs (for each run's own settings
sha256 and wall time) and the committed reassignment-on curves (density_supply_response/density_supply_response.csv), and writes:

  supply_response_replicates.csv   one row per (level, replicate, grid point)
  supply_response_levels.csv       one row per (level, grid point): the mean over the replicates, with min and max for completion and p90

Every row carries the provenance columns: main's commit, the run settings sha256 (as the simulator wrote it), the settings file sha256
(density_study_settings.toml), reassignment_enabled, reassignment_mode and routing. Completion and cancellation are percent of requests;
counts are the trailing columns.

The reassignment-on comparison lines up by level, replicate and grid ratio (K / K*): each study scales its own K* of the replicate, so the
two fleets differ by the change in K* (a few percent at most from 1x up). Old columns are named old_..._reassignment_on.

    python3 benchmarks/insights_supply_response.py --results RESPONSE_OUT/density_supply_response.csv --probes SEARCH_WORK WORK \\
        --commit SHA --out reports/insights_data/supply_response
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE / "density_supply_response" / "density_supply_response.csv"
RATE_METRICS = ["completion_percent", "cancellation_percent", "median_wait", "p90_wait", "utilization", "empty_share",
                "kilometres_per_trip", "trips_per_vehicle_hour"]
PROVENANCE = ["main_commit", "settings_sha256", "settings_file_sha256", "reassignment_enabled", "reassignment_mode", "routing"]
OLD_COLUMNS = ["completion_percent", "median_wait", "p90_wait", "utilization"]
REASSIGNMENT_MODE = "re_decide_all (default; inactive with reassignment off)"


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def number(value):
    return None if value in (None, "") else float(value)


def level_name(multiple, replicate):
    return f"multiple_{float(multiple):g}_replicate_{int(replicate)}"


def probe_index(folders):
    """{(level name, k): probe} from every probes.jsonl under the folders (later wins)."""
    found = {}
    for folder in folders:
        for log in sorted(Path(folder).glob("*/probes.jsonl")):
            for line in log.read_text().splitlines():
                if line.strip():
                    probe = json.loads(line)
                    found[(probe["level"], probe["k"])] = probe
    return found


def delta(new, old, digits=4):
    return None if new is None or old is None else round(new - old, digits)


def replicate_rows(rows, old_rows, probes, provenance):
    old = {(float(r["multiple"]), int(r["replicate"]), float(r["grid_ratio"])): r for r in old_rows}
    out = []
    for r in rows:
        multiple, replicate, ratio = float(r["multiple"]), int(r["replicate"]), float(r["grid_ratio"])
        probe = probes.get((level_name(multiple, replicate), int(r["k"])))
        before = old.get((multiple, replicate, ratio))
        row = dict(provenance)
        row["settings_sha256"] = probe.get("settings_sha256_run") if probe else None
        row.update({"multiple": multiple, "replicate": replicate, "grid_ratio": ratio, "k_star": int(r["k_star"]), "master_cars": int(r["master_cars"]),
                    "grid_k": int(r["grid_k"]), "k": int(r["k"]), "capped": r["capped"] == "True", "k_over_k_star": number(r["k_over_k_star"]),
                    "cars_per_request": number(r["cars_per_request"]), "source": r["source"],
                    "run_wall_seconds": probe.get("wall_seconds") if probe else None})
        for window in ("full", "steady"):
            for m in RATE_METRICS:
                row[f"{window}_{m}"] = number(r[f"{window}_{m}"])
        row["steady_dropoffs_percent_of_requests_made"] = number(r["steady_dropoffs_percent_of_requests_made"])
        row.update({"old_k_star_reassignment_on": int(before["k_star"]) if before else None, "old_k_reassignment_on": int(before["k"]) if before else None})
        for m in OLD_COLUMNS:
            old_value = number(before[f"full_{m}"]) if before else None
            row[f"old_full_{m}_reassignment_on"] = old_value
            row[f"full_{m}_change_versus_reassignment_on"] = delta(row[f"full_{m}"], old_value)
        for window in ("full", "steady"):
            for c in ("requests", "completed", "canceled"):
                row[f"{window}_{c}"] = int(r[f"{window}_{c}"])
        out.append(row)
    return out


def mean(values):
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), 4) if values else None


def level_rows(replicates, provenance):
    out = []
    keys = sorted({(r["multiple"], r["grid_ratio"]) for r in replicates})
    for multiple, ratio in keys:
        group = [r for r in replicates if r["multiple"] == multiple and r["grid_ratio"] == ratio]
        row = dict(provenance)
        row["settings_sha256"] = next((r["settings_sha256"] for r in group if r["settings_sha256"]), None)
        row.update({"multiple": multiple, "grid_ratio": ratio, "replicates": len(group), "replicates_capped": sum(1 for r in group if r["capped"]),
                    "mean_k_over_k_star": mean([r["k_over_k_star"] for r in group]), "mean_k": mean([r["k"] for r in group]),
                    "mean_cars_per_request": mean([r["cars_per_request"] for r in group])})
        for window in ("full", "steady"):
            for m in RATE_METRICS:
                row[f"mean_{window}_{m}"] = mean([r[f"{window}_{m}"] for r in group])
        for m in ("completion_percent", "p90_wait"):
            values = [r[f"full_{m}"] for r in group if r[f"full_{m}"] is not None]
            row[f"min_full_{m}"], row[f"max_full_{m}"] = (min(values), max(values)) if values else (None, None)
        row["mean_steady_dropoffs_percent_of_requests_made"] = mean([r["steady_dropoffs_percent_of_requests_made"] for r in group])
        for m in OLD_COLUMNS:
            old = mean([r[f"old_full_{m}_reassignment_on"] for r in group])
            row[f"old_mean_full_{m}_reassignment_on"] = old
            row[f"mean_full_{m}_change_versus_reassignment_on"] = delta(row[f"mean_full_{m}"], old)
        for window in ("full", "steady"):
            for c in ("requests", "completed", "canceled"):
                row[f"{window}_{c}"] = sum(r[f"{window}_{c}"] for r in group)
        out.append(row)
    return out


def write(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results", required=True, help="density_supply_response.csv of the rerun")
    p.add_argument("--probes", nargs="+", required=True, help="work folders with probes.jsonl (the searches and the new runs)")
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(HERE / "density_study_settings.toml"))
    p.add_argument("--old", default=str(OLD))
    a = p.parse_args()
    text = Path(a.settings).read_bytes()
    lines = text.decode().splitlines()
    value = lambda name: next(l.split("=", 1)[1].strip().strip('"') for l in lines if l.split("=")[0].strip() == name)
    provenance = {"main_commit": a.commit, "settings_sha256": None, "settings_file_sha256": hashlib.sha256(text).hexdigest(),
                  "reassignment_enabled": value("reassignment_enabled") == "true", "reassignment_mode": REASSIGNMENT_MODE,
                  "routing": value("routing")}
    replicates = replicate_rows(read(a.results), read(a.old), probe_index(a.probes), provenance)
    levels = level_rows(replicates, provenance)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "supply_response_replicates.csv", replicates)
    write(out / "supply_response_levels.csv", levels)
    print(f"{len(replicates)} replicate rows, {len(levels)} level rows")


if __name__ == "__main__":
    main()
