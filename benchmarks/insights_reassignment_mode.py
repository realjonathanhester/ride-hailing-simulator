#!/usr/bin/env python3
"""Insights data for the reassignment-mode table. Descriptive only.

For each ladder level (1/4x, 1x, 4x) and replicate (0-2), at that replicate's own reassignment-off K* from the density ladder rerun
(#64), the simulator runs three ways: reassignment on with the mode re_decide_all, reassignment on with new_car_only, and reassignment
off. Runs go one at a time. This script reads the run folders (one folder per set, replicate and mode, with run_info.json and the
simulator's output) and writes:

  reassignment_mode_replicates.csv   one row per (level, replicate, mode)
  reassignment_mode_levels.csv       one row per (level, mode): the mean over the replicates, with min and max

Every row carries the provenance columns: main's commit (short, as in #64's CSVs), the run's settings sha256 (as the simulator wrote
it), the sha256 of the matching configuration the run used (dispatch_config.json; this is where the mode is recorded, since the core
settings do not hold it), the settings file sha256 (density_study_settings.toml), reassignment_enabled, reassignment_mode and routing.
Completion and cancellation are percent of requests; counts are the trailing columns. Matcher CPU is the simulator's own timing column
and is valid only because the runs went one at a time; the speedup is the re_decide_all value over the mode's value for the same
replicate (ratio of means in the level table).

    python3 benchmarks/insights_reassignment_mode.py --work MODE_WORK --ladder LADDER --commit SHA \\
        --out reports/insights_data/reassignment_mode
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
from pathlib import Path

import batching_window_sweep as sweep
import density_metrics

HERE = Path(__file__).resolve().parent
PROVENANCE = ["main_commit", "settings_sha256", "matching_config_sha256", "settings_file_sha256", "reassignment_enabled",
              "reassignment_mode", "routing"]
MODES = ("re_decide_all", "new_car_only", "off")
RATES = ["completion_percent", "cancellation_percent", "median_wait", "p90_wait", "utilization", "empty_share",
         "kilometres_per_trip", "trips_per_vehicle_hour"]
BAR = {"completion_percent": 99.5, "median_wait": 224.0, "p90_wait": 550.0}


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def mode_of(reassignment_on, config):
    """The mode label: 'off' when reassignment is off, else the configured mode (default re_decide_all)."""
    if not reassignment_on:
        return "off"
    return config.get("reassignment_mode", "re_decide_all")


def run_row(folder, requests_csv, provenance, window_start, window_end):
    info = json.loads((Path(folder) / "run_info.json").read_text())
    output = Path(folder) / "output"
    metrics = sweep.run_metrics(output, requests_csv, window_start, window_end, 0)
    meta = read(output / "run_metadata.csv")[0]
    settings = json.loads(meta["settings"])
    config = json.loads((output / "dispatch_config.json").read_text())
    matcher = json.loads((output / "matcher_summary.json").read_text())
    on = bool(settings.get("reassignment_enabled"))
    row = dict(provenance)
    row.update({"settings_sha256": meta["settings_sha256"], "matching_config_sha256": meta.get("matcher_config_sha256"),
                "reassignment_enabled": on, "reassignment_mode": "re_decide_all (default; inactive with reassignment off)" if not on
                else config.get("reassignment_mode", "re_decide_all (default)")})
    full = metrics["full"]
    row.update({"multiple": info["multiple"], "replicate": info["replicate"], "mode": mode_of(on, config), "k": info["k"],
                "requests": info["requests"], "cars_per_request": round(info["k"] / info["requests"], 4),
                "meets_bar": bool(full["completion_percent"] >= BAR["completion_percent"] and full["median_wait"] <= BAR["median_wait"]
                                  and full["p90_wait"] <= BAR["p90_wait"]),
                "reassignments": int(matcher.get("reassignments", 0)),
                "matcher_cpu_seconds": metrics["matcher_cpu_seconds"], "router_seconds": metrics["router_seconds"],
                "wall_seconds": info["wall_seconds"]})
    level = density_metrics.level_metrics(output, requests_csv, window_start, window_end)
    for w in ("full", "steady"):
        for m in RATES:
            v = metrics[w][m] if m in metrics[w] else level[w][m]
            row[f"{w}_{m}"] = round(v, 4) if isinstance(v, float) else v
    row.update({"matcher_cpu_speedup_versus_re_decide_all": None, "wall_speedup_versus_re_decide_all": None})
    row.update({"requests_completed": full["completed"], "requests_canceled": full["canceled"]})
    return row


def ratio(top, bottom):
    return None if top is None or bottom in (None, 0) else round(top / bottom, 3)


def add_speedups(rows):
    base = {(r["multiple"], r["replicate"]): r for r in rows if r["mode"] == "re_decide_all"}
    for r in rows:
        b = base.get((r["multiple"], r["replicate"]))
        if b:
            r["matcher_cpu_speedup_versus_re_decide_all"] = ratio(b["matcher_cpu_seconds"], r["matcher_cpu_seconds"])
            r["wall_speedup_versus_re_decide_all"] = ratio(b["wall_seconds"], r["wall_seconds"])
    return rows


def mean(values):
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), 4) if values else None


def level_rows(runs, provenance):
    out = []
    for multiple in sorted({r["multiple"] for r in runs}):
        for mode in MODES:
            group = [r for r in runs if r["multiple"] == multiple and r["mode"] == mode]
            if not group:
                continue
            row = dict(provenance)
            row.update({k: group[0][k] for k in PROVENANCE[1:]})
            row.update({"multiple": multiple, "mode": mode, "replicates": len(group),
                        "replicates_meeting_bar": sum(1 for r in group if r["meets_bar"]),
                        "mean_k": mean([r["k"] for r in group]), "mean_cars_per_request": mean([r["cars_per_request"] for r in group])})
            for w in ("full", "steady"):
                for m in RATES:
                    row[f"mean_{w}_{m}"] = mean([r[f"{w}_{m}"] for r in group])
            for m in ("full_completion_percent", "full_median_wait", "full_p90_wait", "matcher_cpu_seconds"):
                values = [r[m] for r in group]
                row[f"min_{m}"], row[f"max_{m}"] = min(values), max(values)
            row.update({"mean_reassignments": mean([r["reassignments"] for r in group]),
                        "mean_matcher_cpu_seconds": mean([r["matcher_cpu_seconds"] for r in group]),
                        "mean_wall_seconds": mean([r["wall_seconds"] for r in group]),
                        "mean_matcher_cpu_speedup_versus_re_decide_all": mean([r["matcher_cpu_speedup_versus_re_decide_all"] for r in group]),
                        "mean_wall_speedup_versus_re_decide_all": mean([r["wall_speedup_versus_re_decide_all"] for r in group])})
            row.update({"requests_completed": sum(r["requests_completed"] for r in group),
                        "requests_canceled": sum(r["requests_canceled"] for r in group)})
            out.append(row)
    return out


def write(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", required=True, help="work folder with the run folders (one per set, replicate and mode)")
    p.add_argument("--ladder", required=True, help="the ladder folder with the level inputs (requests.csv, build_stats.json)")
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(sweep.SETTINGS))
    a = p.parse_args()
    text = Path(a.settings).read_bytes()
    provenance = {"main_commit": a.commit[:7], "settings_sha256": None, "matching_config_sha256": None,
                  "settings_file_sha256": hashlib.sha256(text).hexdigest(), "reassignment_enabled": None, "reassignment_mode": None,
                  "routing": "straight_line"}
    rows = []
    for info_path in sorted(Path(a.work).rglob("run_info.json")):
        info = json.loads(info_path.read_text())
        name = sweep.search.level_name(info["multiple"], info["replicate"])
        level = Path(a.ladder) / name
        stats = json.loads((level / "build_stats.json").read_text())
        rows.append(run_row(info_path.parent, level / "requests.csv", provenance, stats["window_start"], stats["window_end"]))
    rows.sort(key=lambda r: (r["multiple"], r["replicate"], MODES.index(r["mode"])))
    add_speedups(rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "reassignment_mode_replicates.csv", rows)
    write(out / "reassignment_mode_levels.csv", level_rows(rows, provenance))
    print(f"{len(rows)} replicate rows")


if __name__ == "__main__":
    main()
