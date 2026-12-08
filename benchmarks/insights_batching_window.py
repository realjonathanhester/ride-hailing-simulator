#!/usr/bin/env python3
"""Insights data for the batching-window sweep with reassignment off. Descriptive only.

Reads the CSV that batching_window_sweep.py wrote for the rerun, each run's own run_metadata.csv (for the run's settings sha256) and
the committed reassignment-on sweep (batching_window_sweep/batching_window_sweep.csv, #61), and writes:

  batching_window_runs.csv     one row per run (set, replicate or seed, window)
  batching_window_levels.csv   one row per (set, window): the mean over replicates or seeds, the change from each replicate's own 0 s
                               run, and the reassignment-on values for comparison

Every row carries the provenance columns: main's commit, the run's settings sha256 (as the simulator wrote it, which differs by window
because the batch interval and the matching config are part of the settings), the settings file sha256 (density_study_settings.toml),
reassignment_enabled, reassignment_mode and routing. Completion and cancellation are percent of requests; counts are the trailing columns.
Matcher timings are the wall-clock CPU seconds the simulator reports; they are valid only because the runs went one at a time.

The reassignment-on comparison lines up by set, replicate or seed, and window. The dense set has the same fleet and seeds in both
studies. The ladder replicates are at each study's own K* (the reassignment-off K* of the density ladder rerun), so those fleets differ
by the K* change (old_k is a column).

    python3 benchmarks/insights_batching_window.py --results SWEEP_OUT/batching_window_sweep.csv --work SWEEP_WORK --commit SHA \\
        --out reports/insights_data/batching_window
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
from pathlib import Path

import batching_window_sweep as sweep

HERE = Path(__file__).resolve().parent
OLD = HERE / "batching_window_sweep" / "batching_window_sweep.csv"
PROVENANCE = ["main_commit", "settings_sha256", "settings_file_sha256", "reassignment_enabled", "reassignment_mode", "routing"]
REASSIGNMENT_MODE = "re_decide_all (default; inactive with reassignment off)"
RATES = ["completion_percent", "cancellation_percent", "median_wait", "p90_wait", "utilization", "empty_share"]
TIMINGS = ["matcher_cpu_seconds", "router_seconds", "routing_calls", "elements_charged", "matcher_calls", "wall_seconds"]
MEANS = ["assignment_median", "assignment_p90", "batch_mean_size", "assignment_cost_per_request", "objective_dollars_per_request"] + TIMINGS
CHANGES = ["full_completion_percent", "full_median_wait", "full_p90_wait", "steady_utilization", "steady_empty_share", "assignment_median",
           "assignment_p90", "assignment_cost_per_request", "matcher_cpu_seconds", "routing_calls"]
OLD_CHANGES = ["full_completion_percent", "full_median_wait", "full_p90_wait", "matcher_cpu_seconds", "routing_calls"]


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def number(value):
    if value in (None, ""):
        return None
    if value in ("True", "False"):
        return value == "True"
    return float(value)


def delta(new, old, digits=4):
    return None if new is None or old is None else round(new - old, digits)


def run_settings_hashes(work):
    """{(set label, replicate or seed, window): settings sha256 the simulator wrote} from every run folder under work."""
    found = {}
    for done in Path(work).glob("runs/*/window_*/metrics.json"):
        metrics = json.loads(done.read_text())
        label, _, tag = metrics["set"].partition("|")
        index = int(tag[1:])
        key_id = sweep.DENSE_SEEDS[index] if tag[0] == "s" else index
        meta = read(done.parent / "output" / "run_metadata.csv")[0]
        found[(label, key_id, int(metrics["window"]))] = meta["settings_sha256"]
    return found


def run_rows(new_rows, old_rows, hashes, provenance):
    old = {(r["set"], int(r["replicate_or_seed"]), int(r["window_seconds"])): r for r in old_rows}
    base = {(r["set"], r["replicate_or_seed"]): r for r in new_rows if int(r["window_seconds"]) == 0}
    old_base = {(r["set"], int(r["replicate_or_seed"])): r for r in old_rows if int(r["window_seconds"]) == 0}
    out = []
    for r in new_rows:
        key = (r["set"], int(r["replicate_or_seed"]), int(r["window_seconds"]))
        before = old.get(key)
        row = dict(provenance)
        row["settings_sha256"] = hashes.get(key)
        row.update({"set": r["set"], "set_kind": r["set_kind"], "replicate_or_seed": int(r["replicate_or_seed"]), "window_seconds": key[2],
                    "reassignment_enabled": r["reassignment_enabled"] == "True", "k": int(r["k"]), "requests": int(r["requests"]),
                    "cars_per_request": number(r["cars_per_request"]), "meets_bar": r["meets_bar"] == "True"})
        for w in ("full", "steady"):
            for m in RATES:
                row[f"{w}_{m}"] = number(r[f"{w}_{m}"])
        for m in ["assignment_median", "assignment_p90", "batch_mean_size", "batch_p90_size", "batch_max_size", "assignment_cost_per_request",
                  "objective_dollars_per_request"] + TIMINGS:
            row[m] = number(r[m])
        zero = base.get((r["set"], r["replicate_or_seed"]))
        for m in CHANGES:
            row[f"{m}_change_from_0_seconds"] = delta(number(r[m]), number(zero[m])) if zero else None
        row.update({"old_k_reassignment_on": int(before["k"]) if before else None,
                    "old_meets_bar_reassignment_on": (before["meets_bar"] == "True") if before else None})
        old_zero = old_base.get((r["set"], key[1]))
        for m in ("full_completion_percent", "full_median_wait", "full_p90_wait", "steady_utilization", "assignment_median", "matcher_cpu_seconds", "routing_calls"):
            row[f"old_{m}_reassignment_on"] = number(before[m]) if before else None
            row[f"{m}_change_versus_reassignment_on"] = delta(number(r[m]), number(before[m])) if before else None
        for m in OLD_CHANGES:
            row[f"old_{m}_change_from_0_seconds_reassignment_on"] = delta(number(before[m]), number(old_zero[m])) if before and old_zero else None
        for w in ("full", "steady"):
            for c in ("requests", "completed", "canceled"):
                row[f"{w}_{c}"] = int(r[f"{w}_{c}"])
        row["assigned_requests"] = int(r["assigned_requests"])
        out.append(row)
    return out


def mean(values):
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), 4) if values else None


def level_rows(runs, provenance):
    out = []
    for label, window in sorted({(r["set"], r["window_seconds"]) for r in runs}, key=lambda t: (t[0], t[1])):
        group = [r for r in runs if r["set"] == label and r["window_seconds"] == window]
        row = dict(provenance)
        row["settings_sha256"] = next((r["settings_sha256"] for r in group if r["settings_sha256"]), None)
        row.update({"set": label, "set_kind": group[0]["set_kind"], "window_seconds": window, "runs": len(group),
                    "mean_k": mean([r["k"] for r in group]), "mean_cars_per_request": mean([r["cars_per_request"] for r in group]),
                    "runs_meeting_bar_percent": round(100 * sum(1 for r in group if r["meets_bar"]) / len(group), 1)})
        for w in ("full", "steady"):
            for m in RATES:
                row[f"mean_{w}_{m}"] = mean([r[f"{w}_{m}"] for r in group])
        for m in MEANS:
            row[f"mean_{m}"] = mean([r[m] for r in group])
        for m in CHANGES:
            row[f"mean_{m}_change_from_0_seconds"] = mean([r[f"{m}_change_from_0_seconds"] for r in group])
        for m in OLD_CHANGES:
            row[f"old_mean_{m}_change_from_0_seconds_reassignment_on"] = mean([r[f"old_{m}_change_from_0_seconds_reassignment_on"] for r in group])
        for m in ("full_completion_percent", "full_median_wait", "full_p90_wait", "matcher_cpu_seconds", "routing_calls"):
            row[f"mean_{m}_change_versus_reassignment_on"] = mean([r[f"{m}_change_versus_reassignment_on"] for r in group])
        row["old_runs_meeting_bar_percent_reassignment_on"] = (
            round(100 * sum(1 for r in group if r["old_meets_bar_reassignment_on"]) / len(group), 1)
            if all(r["old_meets_bar_reassignment_on"] is not None for r in group) else None)
        row["runs_meeting_bar"] = sum(1 for r in group if r["meets_bar"])
        for w in ("full", "steady"):
            for c in ("requests", "completed", "canceled"):
                row[f"{w}_{c}"] = sum(r[f"{w}_{c}"] for r in group)
        out.append(row)
    return out


def write(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results", required=True, help="batching_window_sweep.csv of the rerun")
    p.add_argument("--work", required=True, help="the rerun's work folder (runs/*/window_*/)")
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(sweep.SETTINGS))
    p.add_argument("--old", default=str(OLD))
    a = p.parse_args()
    text = Path(a.settings).read_bytes()
    lines = text.decode().splitlines()
    value = lambda name: next(l.split("=", 1)[1].strip().strip('"') for l in lines if l.split("=")[0].strip() == name)
    provenance = {"main_commit": a.commit, "settings_sha256": None, "settings_file_sha256": hashlib.sha256(text).hexdigest(),
                  "reassignment_enabled": value("reassignment_enabled") == "true", "reassignment_mode": REASSIGNMENT_MODE,
                  "routing": value("routing")}
    runs = run_rows(read(a.results), read(a.old), run_settings_hashes(a.work), provenance)
    levels = level_rows(runs, provenance)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "batching_window_runs.csv", runs)
    write(out / "batching_window_levels.csv", levels)
    print(f"{len(runs)} run rows, {len(levels)} level rows")


if __name__ == "__main__":
    main()
