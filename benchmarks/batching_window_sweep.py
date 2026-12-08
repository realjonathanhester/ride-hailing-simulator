#!/usr/bin/env python3
"""Batching-window sweep (research layer; descriptive only, no Go change).

How do the service, efficiency and matcher-cost numbers move with the batch window of the dispatch matcher's batch
assignment? Windows: 0 s (immediate matching, batching off) and 5, 10, 20, 30, 60 s (`batch_assignment_enabled = true` in a
matching config plus the core setting `batch_matching_interval_seconds`). Everything else is density_study_settings.toml
(straight-line routing, dispatch defaults).

Sets, each at the bar fleet of its replicate on ramped supply:

  ladder 1/4x, 1x, 4x   replicates 0-2 at the K* the fleet search found (first-K scaler, ramp re-called)
  dense_1rps_tune       the dense 1 request/s set at a fleet of 1,035 with its ramped supply. Its requests are one fixed
                        chunk and the simulator is deterministic, but the supply placement is seeded (and so is the ramp),
                        so there are 3 seeds: 20161001 (the committed set), 20161002 and 20161003.

Nothing is reused from earlier runs. Runs go one at a time; each finished run is saved as metrics.json in its work
folder, so a rerun resumes. Before every run the total is projected from the finished runs and the run stops when the
projection passes the limit.

Every number comes from files the simulator already writes: run_summary.csv (matcher CPU, router time), matcher_summary.json
(routing calls, elements charged), batch_ticks.csv (batch sizes), dispatch_decisions.csv (assignment cost) and trips.csv.
Definitions:

  completion % / cancellation %   percent of the requests made in the window (counts are extra columns at the end)
  time to assignment              first_assigned_at - requested_at over requests that were ever assigned
  batch size                      requests waiting at a tick, over ticks that had requests (0 s: every request is alone, size 1)
  assignment cost                 sum of the decision cost J (wait cost + deadhead cost, dollars) over each request's
                                  first assignment (decision rows with a car and no previous car). Per batch it is the sum
                                  over the tick's assignments; per request it is that total over the requests assigned. J
                                  uses the wait estimated when the decision is made, so it does not include the time a
                                  request waited for the tick.

    python3 benchmarks/batching_window_sweep.py --binary rhs --ladder LADDER0 LADDER_REPS --search SEARCH0 SEARCH_REPS \\
        --work WORK --out OUT [--limit-seconds 5400] [--plan-only] [--timing-first]
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import subprocess
import time
from pathlib import Path

import build_dense_set
import density_fleet_search as search
import density_metrics
import ramp_supply
import steady_state_metrics as ssm

WINDOWS = (0, 5, 10, 20, 30, 60)
LADDER_LEVELS = (0.25, 1.0, 4.0)
REPLICATES = (0, 1, 2)
DENSE_FLEET = 1035
DENSE_SEEDS = (20161001, 20161002, 20161003)
BAR = {"completion_percent": 99.5, "median_wait": 224.0, "p90_wait": 550.0}
SETTINGS = search.SETTINGS
LEVEL_LABELS = {0.25: "ladder 1/4x", 1.0: "ladder 1x", 4.0: "ladder 4x"}
DENSE_LABEL = "dense 1 req/s"


# --- plan --------------------------------------------------------------------------------------------

def plan_runs(sets, windows=WINDOWS, timing_first=False):
    """[(set, window)] for every set and window. With timing_first the runs are ordered so that the first replicate of every set
    runs its 0 s and 60 s windows first (a timing pass), then the rest in set order."""
    runs = [(s, w) for s in sets for w in windows]
    if not timing_first:
        return runs
    first = {}
    for s in sets:
        first.setdefault(s["label"], s["name"])
    timing = [(s, w) for s in sets if first[s["label"]] == s["name"] for w in (min(windows), max(windows))]
    rest = [r for r in runs if r not in timing]
    return timing + rest


def settings_text(base_text, window, matching_config_path):
    """The study settings for one window. Window 0 is the settings unchanged (immediate matching)."""
    if window == 0:
        return base_text
    if "[simulation]\n" not in base_text or "[hooks]\n" not in base_text:
        raise ValueError("unexpected base settings")
    text = base_text.replace("[simulation]\n", f"[simulation]\nbatch_matching_interval_seconds = {window}\n", 1)
    return text.replace("[hooks]\n", f'[hooks]\nmatching_config = "{matching_config_path}"\n', 1)


MATCHING_CONFIG_TEXT = "[dispatch]\nbatch_assignment_enabled = true\n"


def projection(elapsed, remaining, durations):
    """Elapsed seconds plus the expected seconds of the remaining runs. A remaining run is expected to take the mean of
    the finished runs of its set and window kind (immediate or batched), else of its set, else seconds per request of
    everything finished times its requests, else 0."""
    total = elapsed
    for s, w in remaining:
        same = [d for (name, window), d in durations.items() if name == s["name"] and (window == 0) == (w == 0)]
        same_set = [d for (name, window), d in durations.items() if name == s["name"]]
        label_set = [d for (name, window), d in durations.items() if name.startswith(s["label"] + "|")]
        if same:
            total += statistics.fmean(same)
        elif label_set:
            total += statistics.fmean(label_set)
        elif same_set:
            total += statistics.fmean(same_set)
        elif durations:
            per_request = [d / s_requests(name) for (name, _), d in durations.items() if s_requests(name)]
            total += (statistics.fmean(per_request) * s["requests"]) if per_request else 0
    return total


_REQUESTS = {}


def s_requests(name):
    return _REQUESTS.get(name)


# --- metrics -----------------------------------------------------------------------------------------

def read_csv_rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def window_row(trips, start, end):
    """Completion and cancellation as percent of the requests made in [start, end), waits of the completed trips."""
    inside = [t for t in trips if start <= int(t["requested_at"]) < end]
    completed = [t for t in inside if t["status"] == "completed"]
    canceled = [t for t in inside if t["status"] == "canceled"]
    waits = [int(t["wait_seconds"]) for t in completed if t["wait_seconds"]]
    n = len(inside)
    return {"requests": n, "completed": len(completed), "canceled": len(canceled),
            "completion_percent": 100 * len(completed) / n if n else None,
            "cancellation_percent": 100 * len(canceled) / n if n else None,
            "median_wait": ssm.nearest_rank(waits, 0.5) if waits else None,
            "p90_wait": ssm.nearest_rank(waits, 0.9) if waits else None}


def assignment_delays(trips):
    """Seconds from the request to its first assignment, for requests that were assigned."""
    return [int(t["first_assigned_at"]) - int(t["requested_at"]) for t in trips if t.get("first_assigned_at")]


def batch_stats(output_dir, window):
    """Batch size statistics. 0 s: every request is its own batch of size 1."""
    path = Path(output_dir) / "batch_ticks.csv"
    if window == 0 or not path.exists():
        return {"batch_mean_size": 1.0, "batch_p90_size": 1, "batch_max_size": 1, "batches_with_requests": None, "batch_ticks": None}
    rows = read_csv_rows(path)
    sizes = [int(r["requests"]) for r in rows if int(r["requests"]) > 0]
    return {"batch_mean_size": statistics.fmean(sizes) if sizes else None, "batch_p90_size": ssm.nearest_rank(sizes, 0.9) if sizes else None,
            "batch_max_size": max(sizes) if sizes else None, "batches_with_requests": len(sizes), "batch_ticks": len(rows)}


def assignment_cost(output_dir, window):
    """Total decision cost of the first assignments, per batch (mean over batches with an assignment) and per request."""
    rows = read_csv_rows(Path(output_dir) / "dispatch_decisions.csv")
    first = [r for r in rows if r["supply_id"] and not r["previous_supply_id"]]
    total = sum(float(r["cost"]) for r in first)
    if window == 0:
        batches = {r["request_id"] for r in first}
        per_batch = total / len(batches) if batches else None
    else:
        by_tick = {}
        for r in first:
            by_tick[r["decided_at"]] = by_tick.get(r["decided_at"], 0.0) + float(r["cost"])
        per_batch = statistics.fmean(by_tick.values()) if by_tick else None
    assigned = len({r["request_id"] for r in first})
    return {"assignment_cost_total": total, "assigned_requests": assigned,
            "assignment_cost_per_request": total / assigned if assigned else None, "assignment_cost_per_batch_mean": per_batch}


def run_metrics(output_dir, requests_csv, window_start, window_end, window):
    out_dir = Path(output_dir)
    trips = read_csv_rows(out_dir / "trips.csv")
    level = density_metrics.level_metrics(out_dir, requests_csv, window_start, window_end)
    a, b = ssm.steady_window(requests_csv)
    full = window_row(trips, -ssm.BIG, ssm.BIG)
    steady = window_row(trips, a, b)
    for name, row, source in (("full", full, level["full"]), ("steady", steady, level["steady"])):
        row["utilization"], row["empty_share"] = source["utilization"], source["empty_share"]
    delays = assignment_delays(trips)
    summary = read_csv_rows(out_dir / "run_summary.csv")[0]
    matcher = json.loads((out_dir / "matcher_summary.json").read_text())
    out = {"full": full, "steady": steady,
           "assignment_median": ssm.nearest_rank(delays, 0.5) if delays else None,
           "assignment_p90": ssm.nearest_rank(delays, 0.9) if delays else None,
           "matcher_cpu_seconds": int(summary["matcher_duration_microseconds"]) / 1e6,
           "router_seconds": int(summary["router_duration_microseconds"]) / 1e6,
           "routing_calls": int(matcher["router_calls"]), "elements_charged": int(matcher["elements_charged"]),
           "matcher_calls": int(summary["matcher_calls_request"]) + int(summary["matcher_calls_supply_online"])
           + int(summary["matcher_calls_supply_offline"]) + int(summary["matcher_calls_batch_tick"]),
           "objective_dollars_per_request": float(matcher["objective_dollars"]) / full["requests"] if full["requests"] else None}
    out.update(batch_stats(out_dir, window))
    out.update(assignment_cost(out_dir, window))
    return out


def meets_bar(full):
    return bool(full["completion_percent"] >= BAR["completion_percent"] and full["median_wait"] <= BAR["median_wait"]
                and full["p90_wait"] <= BAR["p90_wait"])


# --- sets --------------------------------------------------------------------------------------------

def find_level(ladders, name):
    for ladder in ladders:
        if (Path(ladder) / name).is_dir():
            return Path(ladder) / name
    raise FileNotFoundError(name)


def ladder_sets(ladders, searches, work):
    """One set per ladder level and replicate: ramped first-K supply at the replicate's K*."""
    sets = []
    for multiple in LADDER_LEVELS:
        for replicate in REPLICATES:
            name = search.level_name(multiple, replicate)
            level = find_level(ladders, name)
            result = None
            for folder in searches:
                candidate = Path(folder) / name / "search.json"
                if candidate.exists():
                    result = json.loads(candidate.read_text())
            if result is None or result.get("k_star") is None:
                raise RuntimeError(f"{name}: no K* found")
            stats = json.loads((level / "build_stats.json").read_text())
            folder = Path(work) / "supply" / name
            _, ramped = search.first_k_fleet(level, result["k_star"], folder)
            sets.append({"name": f"{LEVEL_LABELS[multiple]}|r{replicate}", "label": LEVEL_LABELS[multiple], "kind": "ladder",
                         "multiple": multiple, "replicate": replicate, "k": result["k_star"], "requests_csv": level / "requests.csv",
                         "supply_csv": ramped, "window_start": stats["window_start"], "window_end": stats["window_end"],
                         "requests": stats["requests"]})
    return sets


def dense_sets(dense_dir, work, seeds=DENSE_SEEDS, fleet=DENSE_FLEET):
    """The dense set at the given fleet: seeded car placement, then the edge-only ramp with the same seed."""
    dense_dir = Path(dense_dir)
    stats = json.loads((dense_dir / "build_stats.json").read_text())
    requests = read_csv_rows(dense_dir / "requests.csv")
    sets = []
    for index, seed in enumerate(seeds):
        folder = Path(work) / "supply" / f"dense_seed_{seed}"
        folder.mkdir(parents=True, exist_ok=True)
        supply = folder / "supply.csv"
        build_dense_set.write(supply, build_dense_set.SUPPLY_FIELDS, build_dense_set.make_supply(requests, fleet, seed))
        ramped = folder / "supply_ramped.csv"
        ramp_supply.ramp_supply(dense_dir / "requests.csv", supply, ramped, seed=seed, stats_path=folder / "ramp_stats.json")
        sets.append({"name": f"{DENSE_LABEL}|s{index}", "label": DENSE_LABEL, "kind": "dense", "multiple": None, "replicate": index,
                     "seed": seed, "k": fleet, "requests_csv": dense_dir / "requests.csv", "supply_csv": ramped,
                     "window_start": stats["window_start"], "window_end": stats["window_end"], "requests": stats["requests"]})
    return sets


# --- running -----------------------------------------------------------------------------------------

def run_folder(work, s, window):
    return Path(work) / "runs" / s["name"].replace("|", "_").replace(" ", "_").replace("/", "_") / f"window_{window}"


def run_one(binary, s, window, work, base_settings_text, keep_event_log=False):
    folder = run_folder(work, s, window)
    done = folder / "metrics.json"
    if done.exists():
        return json.loads(done.read_text())
    folder.mkdir(parents=True, exist_ok=True)
    config = folder / "matching_config.toml"
    config.write_text(MATCHING_CONFIG_TEXT)
    settings = folder / "settings.toml"
    settings.write_text(settings_text(base_settings_text, window, config))
    output = folder / "output"
    began = time.time()
    subprocess.run([str(binary), "run", "-settings", str(settings), "-supply", str(s["supply_csv"]), "-requests", str(s["requests_csv"]),
                    "-output", str(output), "-progress=false"], check=True, capture_output=True)
    wall = time.time() - began
    metrics = run_metrics(output, s["requests_csv"], s["window_start"], s["window_end"], window)
    metrics.update({"wall_seconds": round(wall, 2), "set": s["name"], "window": window})
    done.write_text(json.dumps(metrics, indent=1) + "\n")
    if not keep_event_log:
        (output / "supply_event_log.csv").unlink(missing_ok=True)
    return metrics


def execute(runs, binary, work, limit_seconds, base_settings_text, log=print, clock=time.time, runner=run_one):
    """Run in order, one at a time, stopping before a run whose projected total passes limit_seconds."""
    for s in runs_sets(runs):
        _REQUESTS[s["name"]] = s["requests"]
    began = clock()
    durations, results = {}, []
    for index, (s, w) in enumerate(runs):
        done = run_folder(work, s, w) / "metrics.json"
        if not done.exists():
            projected = projection(clock() - began, runs[index:], durations)
            if projected > limit_seconds:
                log(f"STOP: projected total {projected:.0f} s passes the limit of {limit_seconds:.0f} s before {s['name']} window {w}; {len(runs) - index} runs left")
                return results, False
        started = clock()
        metrics = runner(binary, s, w, work, base_settings_text)
        if not done.exists() or metrics.get("wall_seconds") is None:
            pass
        durations[(s["name"], w)] = metrics.get("wall_seconds") or (clock() - started)
        results.append(metrics)
        log(f"{s['name']} window {w}: {durations[(s['name'], w)]:.1f} s, completion {metrics['full']['completion_percent']:.2f}%")
    return results, True


def runs_sets(runs):
    seen, out = set(), []
    for s, _ in runs:
        if s["name"] not in seen:
            seen.add(s["name"])
            out.append(s)
    return out


# --- output ------------------------------------------------------------------------------------------

METRIC_FIELDS = ["completion_percent", "cancellation_percent", "median_wait", "p90_wait", "utilization", "empty_share"]
COLUMNS = (["set", "set_kind", "replicate_or_seed", "window_seconds", "reassignment_enabled", "k", "requests", "cars_per_request"]
           + [f"{w}_{m}" for w in ("full", "steady") for m in METRIC_FIELDS]
           + ["meets_bar", "assignment_median", "assignment_p90", "batch_mean_size", "batch_p90_size", "batch_max_size",
              "batches_with_requests", "assignment_cost_per_request", "assignment_cost_per_batch_mean", "assignment_cost_total",
              "objective_dollars_per_request", "matcher_cpu_seconds", "router_seconds", "routing_calls", "elements_charged",
              "matcher_calls", "wall_seconds"]
           + [f"{w}_{c}" for w in ("full", "steady") for c in ("requests", "completed", "canceled")] + ["assigned_requests"])


def csv_row(s, metrics):
    row = {"set": s["label"], "set_kind": s["kind"], "replicate_or_seed": s.get("seed", s["replicate"]), "window_seconds": metrics["window"],
           "reassignment_enabled": metrics.get("reassignment_enabled"), "k": s["k"], "requests": s["requests"], "cars_per_request": round(s["k"] / s["requests"], 4),
           "meets_bar": meets_bar(metrics["full"])}
    for w in ("full", "steady"):
        for m in METRIC_FIELDS:
            row[f"{w}_{m}"] = metrics[w][m]
        for c in ("requests", "completed", "canceled"):
            row[f"{w}_{c}"] = metrics[w][c]
    for key in ("assignment_median", "assignment_p90", "batch_mean_size", "batch_p90_size", "batch_max_size", "batches_with_requests",
                "assignment_cost_per_request", "assignment_cost_per_batch_mean", "assignment_cost_total", "objective_dollars_per_request",
                "matcher_cpu_seconds", "router_seconds", "routing_calls", "elements_charged", "matcher_calls", "wall_seconds",
                "assigned_requests"):
        row[key] = metrics.get(key)
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items()}


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def reassignment_enabled(settings_path):
    """The reassignment_enabled value a run's settings file actually used (None when the key is absent)."""
    for line in Path(settings_path).read_text().splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "reassignment_enabled":
            return value.strip().lower() == "true"
    return None


def collect_rows(runs, work):
    rows = []
    for s, w in runs:
        done = run_folder(work, s, w) / "metrics.json"
        if done.exists():
            metrics = json.loads(done.read_text())
            metrics["reassignment_enabled"] = reassignment_enabled(done.parent / "settings.toml")
            rows.append(csv_row(s, metrics))
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--binary", required=True)
    p.add_argument("--ladder", nargs="+", required=True)
    p.add_argument("--search", nargs="+", required=True, help="work folders with the fleet searches (search.json per level)")
    p.add_argument("--dense", default=str(Path(__file__).parent / "dense_1rps_tune"))
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(SETTINGS))
    p.add_argument("--limit-seconds", type=float, default=5400)
    p.add_argument("--plan-only", action="store_true")
    p.add_argument("--csv-only", action="store_true", help="rebuild the CSV from the saved run folders")
    p.add_argument("--timing-first", action="store_true", help="run the 0 s and 60 s windows of the first replicate of each set first")
    a = p.parse_args()
    Path(a.work).mkdir(parents=True, exist_ok=True)
    sets = ladder_sets(a.ladder, a.search, a.work) + dense_sets(a.dense, a.work)
    runs = plan_runs(sets, timing_first=a.timing_first)
    print(f"{len(sets)} sets x {len(WINDOWS)} windows = {len(runs)} runs")
    for s in sets:
        print(f"  {s['name']}: K {s['k']}, requests {s['requests']}")
    if a.plan_only:
        return
    if not a.csv_only:
        _, finished = execute(runs, a.binary, a.work, a.limit_seconds, Path(a.settings).read_text())
        print("finished" if finished else "stopped early")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "batching_window_sweep.csv", collect_rows(runs, a.work))


if __name__ == "__main__":
    main()
