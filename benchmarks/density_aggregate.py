#!/usr/bin/env python3
"""Aggregate the density study's replicate fleet searches (design sections 2.3, 3 and 4). Descriptive only.

Reads the search.json and probes.jsonl files under one or more work folders (replicate 0 from the
phase 2 search, replicates 1 and up from density_replicate_run.py) and writes:

  per-replicate table   one row per (level, replicate): K*, cars per request, the seeds and input hashes,
                        the bar values at K*, and the full-run and steady-window density metrics
  per-level table       geometric mean of K* (the mean of log K*) with the min and max across replicates,
                        pooled median and p90 wait over the replicates' K* runs, mean metrics, and the
                        pooled-bar fleet at the levels where it was computed
  noise calibration     the spread of median, p90 and completion at one fixed fleet at 1x
  pooled-bar fleet      at low density, where one request is a big share of the completion bar (125
                        requests: 99.5% allows no cancel at all), every replicate is run at the same cars
                        per request (up to its own master; beyond that it stays at the master and is marked
                        capped), the trips are pooled, and the bar is judged on the pooled trips. A bootstrap
                        over replicates keeps the resamples that never pass: an upper end of ">X, censored"
                        means more than 2.5% of resamples never pass inside the grid

A replicate that never meets the bar within its supply master has no K*: its K* is censored (above the master). It is
listed and counted, its master size in cars per request is reported as the bound, and it is left out of the K* mean, min
and max (which then describe only the replicates that reached the bar, an easier subset). Nothing here claims significance.

    python3 benchmarks/density_aggregate.py --work /workspace/density/search /workspace/density/replicates \\
        --ladder /workspace/density/ladder_all /workspace/density/ladder_reps --out results/density_study
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import shutil
import statistics
from collections import Counter
from pathlib import Path

import density_fleet_search as search
import density_metrics
import steady_state_metrics as ssm

METRIC_KEYS = search.METRIC_NAMES + search.EXTRA_METRIC_NAMES + ["mean_pickup_meters"]
REPLICATE_COLUMNS = (
    ["multiple", "replicate", "status", "requests", "requests_per_hour", "master_cars", "master_cars_per_request", "k_star", "cars_per_request",
     "k_star_share_of_master", "runs", "wall_seconds", "binding_at_k_star", "completion", "median_wait", "p90_wait",
     "build_seed", "request_stream", "supply_stream", "ramp_seed", "requests_sha256", "master_supply_sha256",
     "fleet_order_sha256", "settings_sha256", "binary_sha256"]
    + [f"{window}_{name}" for window in ("full", "steady") for name in METRIC_KEYS])
LEVEL_COLUMNS = (
    ["multiple", "requests_per_hour", "requests_per_square_kilometre_hour", "replicates", "replicates_reached",
     "geometric_mean_k_star", "min_k_star", "max_k_star", "geometric_mean_cars_per_request",
     "min_cars_per_request", "max_cars_per_request", "replicates_censored", "censored_master_cars_per_request_min",
     "censored_master_cars_per_request_max", "pooled_completed_trips", "pooled_median_wait", "pooled_p90_wait",
     "pooled_bar_cars_per_request", "pooled_bar_low", "pooled_bar_high", "pooled_bar_high_censored", "pooled_bar_never_pass_share",
     "pooled_bar_replicates", "pooled_bar_grid_top", "pooled_bar_completed_trips", "pooled_bar_completion", "pooled_bar_median_wait", "pooled_bar_p90_wait"]
    + [f"mean_full_{name}" for name in METRIC_KEYS] + [f"mean_steady_{name}" for name in METRIC_KEYS])


def round_or_none(value, digits=4):
    return None if value is None else round(value, digits)


def find_level(ladders, name):
    for ladder in ladders:
        if (Path(ladder) / name / "build_stats.json").exists():
            return Path(ladder) / name
    raise FileNotFoundError(name)


def load_results(work_dirs):
    results = []
    for work in work_dirs:
        for path in sorted(Path(work).glob("multiple_*_replicate_*/search.json")):
            r = json.loads(path.read_text())
            r["_work"] = str(path.parent)
            results.append(r)
    results.sort(key=lambda r: (r["multiple"], r["replicate"]))
    return results


def refresh_metrics(results, ladders):
    """Recompute each searched level's metrics from its saved K* run (adds the pickup and km-per-trip keys)."""
    for r in results:
        if not r.get("k_star"):
            continue
        output = next(p["output_dir"] for p in r["probes"] if p["k"] == r["k_star"])
        level = find_level(ladders, search.level_name(r["multiple"], r["replicate"]))
        r["metrics"] = density_metrics.level_metrics(output, level / "requests.csv", r["window_start"], r["window_end"])
        (Path(r["_work"]) / "search.json").write_text(json.dumps({k: v for k, v in r.items() if k != "_work"}, indent=2) + "\n")


def probe_log_all(r):
    path = Path(r["_work"]) / "probes.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def star_probe(r):
    return next((p for p in r["probes"] if p["k"] == r["k_star"]), None) if r.get("k_star") else None


def probe_log(r, k):
    path = Path(r["_work"]) / "probes.jsonl"
    if not path.exists():
        return {}
    records = [json.loads(line) for line in path.read_text().splitlines()]
    return next((x for x in records if x["k"] == k), {})


def replicate_row(r, ladders):
    stats = json.loads((find_level(ladders, search.level_name(r["multiple"], r["replicate"])) / "build_stats.json").read_text())
    k, star = r.get("k_star"), star_probe(r)
    log = probe_log(r, k) if k else next(iter(probe_log_all(r)), {})
    row = {"multiple": r["multiple"], "replicate": r["replicate"], "status": r.get("status", "searched"),
           "requests": r["requests"], "requests_per_hour": r["requests_per_hour"], "master_cars": r["master_cars"],
           "master_cars_per_request": round(r["master_cars"] / r["requests"], 4), "k_star": k, "cars_per_request": round_or_none(k / r["requests"]) if k else None,
           "k_star_share_of_master": round_or_none(k / r["master_cars"]) if k else None,
           "runs": r["runs"], "wall_seconds": r["wall_seconds"], "binding_at_k_star": r.get("binding_at_k_star"),
           "build_seed": stats["seed"], "request_stream": f"{stats['seed']}:{r['replicate']}:requests",
           "supply_stream": f"{stats['seed']}:{r['replicate']}:supply", "ramp_seed": stats.get("ramp_seed"),
           "requests_sha256": log.get("requests_sha256_file"), "master_supply_sha256": log.get("master_supply_sha256_file"),
           "fleet_order_sha256": log.get("fleet_order_sha256_file"), "settings_sha256": log.get("settings_sha256_file"),
           "binary_sha256": log.get("binary_sha256")}
    if star:
        row.update({"completion": round(star["completion"], 4), "median_wait": star["median_wait"], "p90_wait": star["p90_wait"]})
    for window in ("full", "steady"):
        for name in METRIC_KEYS:
            row[f"{window}_{name}"] = round_or_none(r.get("metrics", {}).get(window, {}).get(name), 6)
    return row


def completed_waits(trips_csv):
    with open(trips_csv, newline="") as f:
        return [int(t["wait_seconds"]) for t in csv.DictReader(f) if t["status"] == "completed" and t["wait_seconds"]]


def geometric_mean(values):
    return math.exp(statistics.fmean(math.log(v) for v in values))


def level_rows(results, rows, pooled_bar=None, square_kilometres=None):
    """One row per level from the replicate rows. pooled_bar is {multiple: {"cars_per_request", "low", "high"}}."""
    pooled_bar = pooled_bar or {}
    out = []
    for multiple in sorted({r["multiple"] for r in rows if r.get("status") != "stopped_for_runtime"}):
        at = [r for r in rows if r["multiple"] == multiple]
        reached = [r for r in at if r["k_star"]]
        censored = [r for r in at if not r["k_star"]]
        row = {"multiple": multiple, "requests_per_hour": at[0]["requests_per_hour"], "replicates": len(at),
               "replicates_reached": len(reached), "replicates_censored": len(censored)}
        if censored:
            ratios = [r["master_cars_per_request"] for r in censored]
            row.update({"censored_master_cars_per_request_min": min(ratios), "censored_master_cars_per_request_max": max(ratios)})
        if square_kilometres:
            row["requests_per_square_kilometre_hour"] = round(at[0]["requests_per_hour"] / square_kilometres, 4)
        if reached:
            ks = [r["k_star"] for r in reached]
            cs = [r["cars_per_request"] for r in reached]
            row.update({"geometric_mean_k_star": round(geometric_mean(ks), 1), "min_k_star": min(ks), "max_k_star": max(ks),
                        "geometric_mean_cars_per_request": round(geometric_mean(cs), 4),
                        "min_cars_per_request": min(cs), "max_cars_per_request": max(cs)})
            waits = []
            for r in results:
                if r["multiple"] == multiple and r.get("k_star"):
                    star = star_probe(r)
                    trips = Path(star["output_dir"]) / "trips.csv"
                    if trips.exists():
                        waits += completed_waits(trips)
            if waits:
                row.update({"pooled_completed_trips": len(waits), "pooled_median_wait": ssm.nearest_rank(waits, 0.5),
                            "pooled_p90_wait": ssm.nearest_rank(waits, 0.9)})
            for window in ("full", "steady"):
                for name in METRIC_KEYS:
                    values = [r[f"{window}_{name}"] for r in reached if r[f"{window}_{name}"] is not None]
                    row[f"mean_{window}_{name}"] = round(statistics.fmean(values), 6) if values else None
        if multiple in pooled_bar:
            pb = pooled_bar[multiple]
            row.update({"pooled_bar_cars_per_request": pb["cars_per_request"], "pooled_bar_low": pb["low"],
                        "pooled_bar_high": pb["high"], "pooled_bar_high_censored": pb["high_censored"],
                        "pooled_bar_never_pass_share": pb["never_pass_share"], "pooled_bar_replicates": len(pb["replicates"]),
                        "pooled_bar_grid_top": pb.get("grid_top"),
                        **{f"pooled_bar_{k}": v for k, v in (pb.get("at_answer") or {}).items() if k != "capped_replicates"}})
        out.append(row)
    return out


# --- noise calibration at one fixed fleet -----------------------------------------------------------

def noise_calibration(results, multiple=1.0):
    """Every replicate of the level at one fixed fleet: the fleet the later replicates started from, which is
    replicate 0's K* at 1x (318 cars). Replicate 0 started elsewhere but also probed that fleet, so its probe
    there is used. Shows how much median, p90 and completion move between replicates at one fixed fleet, next
    to the size of the bar's slack."""
    later = [r for r in results if r["multiple"] == multiple and r["replicate"] > 0 and r.get("start_k")]
    fixed = later[0]["start_k"] if later else None
    cells = []
    for r in results:
        if r["multiple"] == multiple and r["probes"]:
            at = next((p for p in r["probes"] if fixed is not None and p["k"] == fixed), None)
            if at is None:
                continue
            cells.append({"replicate": r["replicate"], "k": at["k"], "completion": at["completion"],
                          "median_wait": at["median_wait"], "p90_wait": at["p90_wait"], "slack": at["slack"],
                          "binding": at["binding"]})
    spread = {}
    for name in ("completion", "median_wait", "p90_wait", "slack"):
        values = [c[name] for c in cells]
        if values:
            spread[name] = {"min": min(values), "max": max(values), "mean": statistics.fmean(values),
                            "standard_deviation": statistics.stdev(values) if len(values) > 1 else None}
    return {"multiple": multiple, "fixed_fleet": fixed, "cells": cells, "spread": spread}


# --- pooled-bar fleet at low density ---------------------------------------------------------------

def pooled_outcome(cells):
    """Pooled completion, median and p90 over cells [{"requests", "completed", "waits"}]."""
    requests = sum(c["requests"] for c in cells)
    waits = [w for c in cells for w in c["waits"]]
    return search.Outcome(sum(c["completed"] for c in cells) / requests, ssm.nearest_rank(waits, 0.5) if waits else None,
                          ssm.nearest_rank(waits, 0.9) if waits else None)


def pooled_k_star(grid, replicate_ids):
    """Smallest grid cars-per-request from which every larger grid point also meets the pooled bar; None when the
    largest grid point fails. grid is {cars_per_request: {replicate: cell}}, sorted by cars per request."""
    feasible = []
    for c in sorted(grid):
        feasible.append((c, search.slack(pooled_outcome([grid[c][r] for r in replicate_ids]))[0] <= 0))
    answer = None
    for c, ok in reversed(feasible):
        if not ok:
            break
        answer = c
    return answer


def pooled_at(grid, replicate_ids, c):
    """Pooled completion, median and p90 over the replicates at grid point c, with the trips pooled and the replicates
    that were held at their master (capped) listed."""
    cells = [grid[c][r] for r in replicate_ids]
    o = pooled_outcome(cells)
    return {"completed_trips": sum(len(x["waits"]) for x in cells), "completion": round(o.completion, 4),
            "median_wait": o.median_wait, "p90_wait": o.p90_wait, "capped_replicates": [r for r in replicate_ids if grid[c][r].get("capped")]}


def bootstrap_pooled(grid, replicate_ids, draws=1000, seed=20161001):
    """The pooled-bar fleet over resamples of the replicates (with replacement). A resample that never passes inside the
    grid counts as above the grid (infinity), so it stays in the percentiles. Returns (low, high, never_pass_share): the
    2.5 and 97.5 percentiles, with high None when it lies in the never-pass part (censored above the grid top)."""
    rng = random.Random(seed)
    answers = []
    for _ in range(draws):
        pick = [rng.choice(replicate_ids) for _ in replicate_ids]
        a = pooled_k_star({c: {i: grid[c][r] for i, r in enumerate(pick)} for c in grid}, list(range(len(pick))))
        answers.append(math.inf if a is None else a)
    answers.sort()
    low = answers[int(0.025 * (len(answers) - 1))]
    high = answers[int(round(0.975 * (len(answers) - 1)))]
    never = sum(1 for a in answers if a == math.inf) / len(answers)
    return (None if low == math.inf else low), (None if high == math.inf else high), never


def grid_values(low=0.15, high=1.6, factor=1.08):
    values, c = [], low
    while c <= high:
        values.append(round(c, 4))
        c *= factor
    return values


def run_pooled_grid(binary, ladders, work, multiple, replicate_ids, values):
    """Run each replicate at each cars-per-request value (K = round(c x requests)), at most its own master; a replicate
    whose K would pass its master stays at the master and its cell is marked capped. The grid ends at the first value
    where every replicate is capped. Returns {c: {replicate: cell}}; outputs are deleted after the waits are read."""
    evaluators, masters = {}, {}
    for r in replicate_ids:
        level = find_level(ladders, search.level_name(multiple, r))
        folder = Path(work) / f"pooled_{search.level_name(multiple, r)}"
        folder.mkdir(parents=True, exist_ok=True)
        evaluators[r] = search.BarEvaluator(binary, level, folder, folder / "probes.jsonl")
        masters[r] = len(search.read_rows(level / "fleet_order.csv")[1])
    grid = {}
    seen = {}  # replicate -> {K: cell}, so two grid points with the same K share one run
    for c in values:
        wanted = {r: max(1, round(c * evaluators[r].request_count)) for r in replicate_ids}
        ks = {r: min(wanted[r], masters[r]) for r in replicate_ids}
        grid[c] = {}
        for r in replicate_ids:
            if ks[r] in seen.get(r, {}):
                grid[c][r] = {**seen[r][ks[r]], "capped": wanted[r] > masters[r]}
                continue
            outcome = evaluators[r](ks[r])
            output = Path(outcome.extra["output_dir"])
            cell = {"requests": evaluators[r].request_count, "completed": outcome.extra["completed"],
                    "waits": completed_waits(output / "trips.csv"), "k": ks[r]}
            seen.setdefault(r, {})[ks[r]] = cell
            grid[c][r] = {**cell, "capped": wanted[r] > masters[r]}
        if all(wanted[r] > masters[r] for r in replicate_ids):
            break
    for folder in Path(work).glob("pooled_multiple_*/k_*"):
        shutil.rmtree(folder, ignore_errors=True)
    return grid


def save_grid(path, grid):
    Path(path).write_text(json.dumps({str(c): {str(r): cell for r, cell in cells.items()} for c, cells in grid.items()}) + "\n")


def load_grid(path):
    raw = json.loads(Path(path).read_text())
    return {float(c): {int(r): cell for r, cell in cells.items()} for c, cells in raw.items()}


# --- output ----------------------------------------------------------------------------------------

def write_csv(path, columns, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({c: row.get(c) for c in columns})


def markdown_table(level_summary):
    lines = ["| Multiple | Requests/h | Reached | Censored (K* above master) | K* geometric mean, reached only (min–max) | Cars per request, reached only (min–max) | Pooled p90 at the K* runs (s) | Pooled-bar p90 at the pooled-bar fleet (s) | Pooled-bar cars per request (2.5–97.5%) | Mean utilization | Mean cars per 1,000 requests/h |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in level_summary:
        reached = f"{r['replicates_reached']} of {r['replicates']}"
        if r.get("replicates_censored"):
            lo, hi = r["censored_master_cars_per_request_min"], r["censored_master_cars_per_request_max"]
            censored = f"K* above master (>{lo:.2f}–{hi:.2f} cars/request) in {r['replicates_censored']} of {r['replicates']}"
        else:
            censored = "none"
        k = f"{r['geometric_mean_k_star']:g} ({r['min_k_star']}–{r['max_k_star']})" if r.get("geometric_mean_k_star") else "n/a"
        c = f"{r['geometric_mean_cars_per_request']:.3f} ({r['min_cars_per_request']:.3f}–{r['max_cars_per_request']:.3f})" if r.get("geometric_mean_cars_per_request") else "n/a"
        if r.get("pooled_bar_cars_per_request"):
            high = f"{r['pooled_bar_high']:.3f}" if r.get("pooled_bar_high") is not None and not r.get("pooled_bar_high_censored") else (
                f">{r['pooled_bar_grid_top']:.3f}, censored" if r.get("pooled_bar_grid_top") else ">grid top, censored")
            low = f"{r['pooled_bar_low']:.3f}" if r.get("pooled_bar_low") is not None else "n/a"
            pooled = f"{r['pooled_bar_cars_per_request']:.3f} ({low}–{high})"
            bar_p90 = f"{r['pooled_bar_p90_wait']} (all {r['pooled_bar_replicates']} replicates)"
        else:
            pooled, bar_p90 = "n/a", "n/a"
        p90 = r.get("pooled_p90_wait")
        p90 = "n/a" if p90 is None else p90
        u, cars = r.get("mean_full_utilization"), r.get("mean_full_cars_per_1000_requests_per_hour")
        lines.append(f"| {r['multiple']:g}× | {r['requests_per_hour']:g} | {reached} | {censored} | {k} | {c} | {p90} | {bar_p90} | {pooled} | "
                     f"{'n/a' if u is None else f'{u:.3f}'} | {'n/a' if cars is None else f'{cars:.0f}'} |")
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", nargs="+", required=True, help="work folders with search.json files")
    p.add_argument("--ladder", nargs="+", required=True, help="ladder folders (build_stats.json per level)")
    p.add_argument("--out", required=True, help="folder for the CSV and JSON results")
    p.add_argument("--refresh-metrics", action="store_true", help="recompute metrics at K* from the saved runs first")
    p.add_argument("--pooled-grid", nargs="+", metavar="FILE", help="pooled_grid_<multiple>.json files made by --run-pooled")
    p.add_argument("--run-pooled", nargs="+", type=float, metavar="MULTIPLE", help="run the pooled-bar grid at these levels")
    p.add_argument("--binary")
    p.add_argument("--scratch", help="scratch folder for the pooled grid runs and files")
    a = p.parse_args()
    results = load_results(a.work)
    if a.refresh_metrics:
        refresh_metrics(results, a.ladder)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pooled = {}
    for multiple in a.run_pooled or []:
        ids = sorted(r["replicate"] for r in results if r["multiple"] == multiple)
        grid = run_pooled_grid(a.binary, a.ladder, a.scratch, multiple, ids, grid_values())
        save_grid(Path(a.scratch) / f"pooled_grid_{multiple:g}.json", grid)
    grid_files = a.pooled_grid or (sorted(str(x) for x in Path(a.scratch).glob("pooled_grid_*.json")) if a.scratch else [])
    for path in grid_files:
        multiple = float(Path(path).stem.removeprefix("pooled_grid_"))
        grid = load_grid(path)
        ids = sorted(next(iter(grid.values())))
        star = pooled_k_star(grid, ids)
        low, high, never = bootstrap_pooled(grid, ids)
        pooled[multiple] = {"cars_per_request": star, "low": low, "high": high, "high_censored": high is None,
                            "never_pass_share": never, "replicates": ids, "grid_top": max(grid),
                            "at_answer": pooled_at(grid, ids, star) if star is not None else None}
    rows = [replicate_row(r, a.ladder) for r in results]
    levels = level_rows(results, rows, pooled, square_kilometres=json.loads(
        (find_level(a.ladder, search.level_name(results[0]["multiple"], results[0]["replicate"])) / "build_stats.json").read_text())["area_square_kilometres"])
    write_csv(out / "density_replicate_results.csv", REPLICATE_COLUMNS, [r for r in rows if r["status"] != "stopped_for_runtime"])
    write_csv(out / "density_level_summary.csv", LEVEL_COLUMNS, levels)
    (out / "density_noise_calibration.json").write_text(json.dumps(noise_calibration(results), indent=1) + "\n")
    (out / "density_pooled_bar.json").write_text(json.dumps({str(k): v for k, v in pooled.items()}, indent=1) + "\n")
    (out / "density_level_summary.md").write_text(markdown_table(levels))
    print(markdown_table(levels))


if __name__ == "__main__":
    main()
