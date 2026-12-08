#!/usr/bin/env python3
"""Supply-response curves at fixed demand for the density study (research layer; descriptive only).

For the demand levels 1/4x, 1x and 4x and replicates 0-2, the fleet is varied over a grid of
K / K* = 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0, where K* is that replicate's own
smallest fleet that meets the service bar (straight-line routing, ramped supply, first-K scaler that re-calls
ramp_supply). K is rounded to the nearest car and capped at the replicate's supply master (flagged `capped`).

Reuse first: every existing probe of the phase 2 and 3a searches (probes.jsonl plus the saved run outputs) is
collected. A grid point snaps to an existing probe when its K is within +-1% of the grid point's K, the input
hashes (settings, requests, master supply, fleet order) match the ladder files, the ramped supply rebuilt for
that K matches the probe's ramped-supply hash, and the saved output still has the files the metrics need
(trips.csv and supply_event_log.csv; the search deleted them for probes other than K*). Only the missing K
values are run, one at a time. Before running, the new-run wall time is projected from the probe wall times.

Metrics per run, full window and steady-state window: completion % and cancellation % of requests (headline; raw counts
are extra CSV columns at the end only), median and
p90 wait, utilization, empty share, kilometres per trip, trips per vehicle-hour. The full window comes from
density_metrics and the steady window from steady_state_metrics (imported, not edited).

    python3 benchmarks/density_supply_response.py --binary rhs --ladder LADDER0 LADDER_REPS \\
        --existing SEARCH_WORK REPLICATES_WORK --work WORK --out OUT [--budget-seconds 3600] [--plan-only]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import time
from pathlib import Path

import density_fleet_search as search
import density_metrics
import steady_state_metrics as ssm

LEVELS = (0.25, 1.0, 4.0)
REPLICATES = (0, 1, 2)
GRID = (0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0)
SNAP_TOLERANCE = 0.01
NEEDED_OUTPUTS = ("trips.csv", "supply_event_log.csv", "supply_summary.csv", "run_summary.csv")
INPUT_HASHES = {"settings_sha256_file": None, "requests_sha256_file": "requests.csv",
                "master_supply_sha256_file": "supply.csv", "fleet_order_sha256_file": "fleet_order.csv"}


def round_half_up(x):
    """Nearest integer, halves go up (Python's round is half to even)."""
    return int(math.floor(x + 0.5))


def grid_points(k_star, master, grid=GRID):
    """[{"grid_ratio", "grid_k", "k", "capped"}]: grid_k = round(ratio * K*), k = min(grid_k, master)."""
    points = []
    for ratio in grid:
        grid_k = round_half_up(ratio * k_star)
        points.append({"grid_ratio": ratio, "grid_k": grid_k, "k": min(grid_k, master), "capped": grid_k > master})
    return points


def snap(k, candidates, tolerance=SNAP_TOLERANCE):
    """The candidate K nearest to k within +-tolerance of k (relative), or None. Ties go to the smaller K."""
    near = [(abs(c - k) / k, c) for c in candidates if abs(c - k) / k <= tolerance + 1e-12]
    return min(near)[1] if near else None


def find_level(ladders, name):
    for ladder in ladders:
        if (Path(ladder) / name).is_dir():
            return Path(ladder) / name
    raise FileNotFoundError(name)


def collect_probes(existing_dirs):
    """{level name: {k: probe}} from every probes.jsonl under the existing work folders (later files win)."""
    probes = {}
    for folder in existing_dirs:
        for log in sorted(Path(folder).glob("*/probes.jsonl")):
            for line in log.read_text().splitlines():
                if line.strip():
                    record = json.loads(line)
                    record["probe_log"] = str(log)
                    probes.setdefault(record["level"], {})[record["k"]] = record
    return probes


def input_hash_problems(probe, level_dir, settings):
    """Names of the input hashes in the probe that differ from the ladder files and settings (empty when all match)."""
    problems = []
    for key, file in INPUT_HASHES.items():
        path = settings if file is None else level_dir / file
        if probe.get(key) != search.sha256_file(path):
            problems.append(key)
    return problems


def ramped_supply_matches(probe, level_dir, k, scratch):
    """Rebuild the ramped first-k supply and compare its hash with the probe's."""
    _, ramped = search.first_k_fleet(level_dir, k, scratch)
    return search.sha256_file(ramped) == probe.get("supply_ramped_sha256_file")


def outputs_complete(output_dir):
    return all((Path(output_dir) / name).exists() for name in NEEDED_OUTPUTS)


# --- metrics -------------------------------------------------------------------------------------------

def window_row(trips, start, end):
    """Completion, cancellation, waits and car metrics over trips requested in [start, end)."""
    inside = [t for t in trips if start <= int(t["requested_at"]) < end]
    completed = [t for t in inside if t["status"] == "completed"]
    canceled = [t for t in inside if t["status"] == "canceled"]
    waits = [int(t["wait_seconds"]) for t in completed if t["wait_seconds"]]
    n = len(inside)
    return {"requests": n, "completed": len(completed), "completion_percent": 100 * len(completed) / n if n else None,
            "canceled": len(canceled), "cancellation_percent": 100 * len(canceled) / n if n else None,
            "median_wait": ssm.nearest_rank(waits, 0.5) if waits else None,
            "p90_wait": ssm.nearest_rank(waits, 0.9) if waits else None}


def run_metrics(output_dir, requests_csv, window_start, window_end):
    """{"full": {...}, "steady": {...}} for one finished run."""
    with open(Path(output_dir) / "trips.csv", newline="") as f:
        trips = list(csv.DictReader(f))
    level = density_metrics.level_metrics(output_dir, requests_csv, window_start, window_end)
    full = window_row(trips, -ssm.BIG, ssm.BIG)
    a, b = ssm.steady_window(requests_csv)
    steady = window_row(trips, a, b)
    # Dropoffs inside the steady window (a flow, as in density_metrics) over the requests made inside it. Not a completion rate:
    # a dropoff can belong to a request made before the window, so this can pass 100% when the fleet is large.
    dropoffs = level["steady"]["completed"]
    steady_requests = level["steady"]["requests"]
    steady["dropoffs_percent_of_requests_made"] = 100 * dropoffs / steady_requests if steady_requests else None
    for window, source in (("full", level["full"]), ("steady", level["steady"])):
        row = full if window == "full" else steady
        for key in ("utilization", "empty_share", "kilometres_per_trip", "trips_per_vehicle_hour"):
            row[key] = source[key]
    return {"full": full, "steady": steady}


COLUMNS_BASE = ["multiple", "replicate", "k_star", "master_cars", "grid_ratio", "grid_k", "k", "capped", "k_over_k_star",
                "cars_per_request", "requests", "source", "reused_probe_k", "snap_relative_difference", "wall_seconds"]
# Headline metrics are rates: completion % and cancellation % of the requests in the window (standing rule).
METRIC_COLUMNS = ["completion_percent", "cancellation_percent", "median_wait", "p90_wait",
                  "utilization", "empty_share", "kilometres_per_trip", "trips_per_vehicle_hour"]
COUNT_COLUMNS = ["requests", "completed", "canceled"]  # extra CSV columns at the end, never in tables or plots
COLUMNS = (COLUMNS_BASE + [f"{w}_{m}" for w in ("full", "steady") for m in METRIC_COLUMNS] + ["steady_dropoffs_percent_of_requests_made"]
           + [f"{w}_{c}" for w in ("full", "steady") for c in COUNT_COLUMNS])


def cell_plan(ladders, probes, settings, scratch):
    """One entry per (level, replicate): K*, master, and per grid point the reuse decision."""
    cells = []
    for multiple in LEVELS:
        for replicate in REPLICATES:
            name = search.level_name(multiple, replicate)
            level_dir = find_level(ladders, name)
            found = probes.get(name, {})
            search_json = None
            for probe in found.values():
                candidate = Path(probe["probe_log"]).parent / "search.json"
                if candidate.exists():
                    search_json = json.loads(candidate.read_text())
            if search_json is None or search_json.get("k_star") is None:
                raise RuntimeError(f"{name}: no search.json with a K*")
            stats = json.loads((level_dir / "build_stats.json").read_text())
            master = len(search.read_rows(level_dir / "fleet_order.csv")[1])
            usable, rejected = {}, []
            for k, probe in found.items():
                problems = input_hash_problems(probe, level_dir, settings)
                if problems:
                    rejected.append({"k": k, "reason": "input hashes differ: " + ", ".join(problems)})
                elif not outputs_complete(probe["output_dir"]):
                    rejected.append({"k": k, "reason": "saved output lacks trips.csv or supply_event_log.csv"})
                elif not ramped_supply_matches(probe, level_dir, k, Path(scratch) / "hash_check" / name / f"k_{k}"):
                    rejected.append({"k": k, "reason": "rebuilt ramped supply hash differs"})
                else:
                    usable[k] = probe
            points = grid_points(search_json["k_star"], master)
            for p in points:
                s = snap(p["k"], list(usable))
                p["reused_k"] = s
                p["snap_relative_difference"] = round((s - p["k"]) / p["k"], 5) if s is not None else None
            cells.append({"multiple": multiple, "replicate": replicate, "name": name, "level_dir": level_dir,
                          "k_star": search_json["k_star"], "master_cars": master, "requests": stats["requests"],
                          "window_start": stats["window_start"], "window_end": stats["window_end"], "points": points,
                          "rejected_probes": rejected,
                          "probe_wall_seconds": statistics.fmean([p["wall_seconds"] for p in found.values()]) if found else None})
    return cells


def projection(cells):
    """Projected new-run seconds: for each new run the cell's mean probe wall time, scaled by K / mean probe K when larger fleets."""
    total, count = 0.0, 0
    for cell in cells:
        if cell["probe_wall_seconds"] is None:
            continue
        for p in cell["points"]:
            if p["reused_k"] is None:
                total += cell["probe_wall_seconds"] * max(1.0, p["k"] / cell["k_star"])
                count += 1
    return total, count


def execute(cells, binary, work, log=print):
    """Run the new grid points only (reused points already have saved outputs); skip a K that was already run."""
    for cell in cells:
        evaluator = None
        for p in cell["points"]:
            if p["reused_k"] is not None:
                log(f"{cell['name']}: grid {p['grid_ratio']} K {p['k']} -> reused {p['reused_k']}")
                continue
            folder = Path(work) / cell["name"]
            if (folder / f"k_{p['k']}" / "output" / "trips.csv").exists():
                log(f"{cell['name']}: grid {p['grid_ratio']} K {p['k']} -> already run")
                continue
            began = time.time()
            if evaluator is None:
                folder.mkdir(parents=True, exist_ok=True)
                evaluator = search.BarEvaluator(binary, cell["level_dir"], folder, folder / "probes.jsonl")
            evaluator(p["k"])
            log(f"{cell['name']}: grid {p['grid_ratio']} K {p['k']} -> new {time.time() - began:.2f} s")


def existing_output(cell, k, probes):
    return Path(probes[cell["name"]][k]["output_dir"])


def build_rows(cells, probes, work):
    out = []
    for cell in cells:
        for p in cell["points"]:
            reused = p["reused_k"] is not None
            run_k = p["reused_k"] if reused else p["k"]
            output = Path(probes[cell["name"]][run_k]["output_dir"]) if reused else Path(work) / cell["name"] / f"k_{p['k']}" / "output"
            metrics = run_metrics(output, cell["level_dir"] / "requests.csv", cell["window_start"], cell["window_end"])
            row = {"multiple": cell["multiple"], "replicate": cell["replicate"], "k_star": cell["k_star"], "master_cars": cell["master_cars"],
                   "grid_ratio": p["grid_ratio"], "grid_k": p["grid_k"], "k": run_k, "capped": p["capped"],
                   "k_over_k_star": round(run_k / cell["k_star"], 4), "cars_per_request": round(run_k / cell["requests"], 4),
                   "requests": cell["requests"], "source": "reused" if reused else "new",
                   "reused_probe_k": run_k if reused else None,
                   "snap_relative_difference": p["snap_relative_difference"], "wall_seconds": None}
            for w in ("full", "steady"):
                for m in METRIC_COLUMNS:
                    v = metrics[w][m]
                    row[f"{w}_{m}"] = round(v, 4) if isinstance(v, float) else v
            v = metrics["steady"]["dropoffs_percent_of_requests_made"]
            row["steady_dropoffs_percent_of_requests_made"] = round(v, 4) if v is not None else None
            for w in ("full", "steady"):
                for c in COUNT_COLUMNS:
                    row[f"{w}_{c}"] = metrics[w][c]
            out.append(row)
    return out


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--binary", required=True)
    p.add_argument("--ladder", nargs="+", required=True)
    p.add_argument("--existing", nargs="+", required=True, help="work folders of the phase 2 and 3a searches")
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(search.SETTINGS))
    p.add_argument("--budget-seconds", type=float, default=3600)
    p.add_argument("--plan-only", action="store_true", help="show the reuse and new-run plan, run nothing")
    p.add_argument("--csv-only", action="store_true", help="rebuild the CSV from saved outputs, run nothing")
    a = p.parse_args()
    Path(a.work).mkdir(parents=True, exist_ok=True)
    probes = collect_probes(a.existing)
    cells = cell_plan(a.ladder, probes, Path(a.settings), a.work)
    seconds, count = projection(cells)
    reused = sum(1 for c in cells for q in c["points"] if q["reused_k"] is not None)
    capped = sum(1 for c in cells for q in c["points"] if q["capped"])
    print(f"{len(cells)} cells, {sum(len(c['points']) for c in cells)} grid points: {reused} reused, {count} new; capped {capped}; "
          f"projected new-run time {seconds:.0f} s of {a.budget_seconds:.0f} s")
    for c in cells:
        print(c["name"], "K*", c["k_star"], "master", c["master_cars"],
              [(q["grid_ratio"], q["k"], "reuse" if q["reused_k"] is not None else "new") for q in c["points"]],
              "rejected", c["rejected_probes"])
    if a.plan_only:
        return
    if a.csv_only:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        write_csv(out / "density_supply_response.csv", build_rows(cells, probes, a.work))
        print("csv rebuilt from saved outputs")
        return
    if seconds > a.budget_seconds:
        print("STOP: projected new-run time passes the budget; nothing run")
        return
    execute(cells, a.binary, a.work)
    rows = build_rows(cells, probes, a.work)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "density_supply_response.csv", rows)
    print(f"wrote {len(rows)} rows")


if __name__ == "__main__":
    main()
