#!/usr/bin/env python3
"""Smallest fleet that meets the service bar at each ladder level (density study, design items 3 and 4).

Three parts, all straight-line and standard library only:

  first_k_fleet(level_dir, k, out_dir)
      Nested fleet scaler. Takes the first K cars of the level's supply master by fleet_order.csv, writes
      them as supply.csv, and calls ramp_supply() from ramp_supply.py on those K cars to write
      supply_ramped.csv. Fleets are nested (the first K cars are inside the first K+1) and deterministic.

  search_fleet_size(evaluate, start_k, master_size)
      Bracket-and-bisect driver. Runs start_k, then multiplies or divides K by 1.25 until one infeasible
      and one feasible K are known, then bisects on whole cars until the bracket is within
      max(2 cars, 2% of K), with at most 8 runs per cell. K* is the smallest probed K where the isotonic
      fit of the bar slack against K is at or below 0. It takes any evaluate(k) -> Outcome, so tests use a fake.

  BarEvaluator / the CLI
      Runs the rhs binary on the level's requests and the K-car ramped supply with the fixed dispatch
      settings (density_study_settings.toml, a byte copy of the baseline dispatch_simple.toml), judges the
      bar, and logs every probe as a JSON line with the hashes of the settings, requests, supply and binary.
      After each level it computes the density metrics (density_metrics.py) at K*.

The bar (re-baselined on peak_under_tune, full window): completion at least 99.5%, median wait at most 224 s,
p90 wait at most 550 s. Slack s(K) = max(p90/550 - 1, median/224 - 1, (0.995 - completion)/0.005); s <= 0 is feasible.

    python3 benchmarks/density_fleet_search.py --binary rhs --ladder LADDER_DIR --work WORK_DIR \\
        --multiples 1 2 4 8 16 32 --initial-cars-per-request 0.3
    python3 benchmarks/density_fleet_search.py --work WORK_DIR --summarize --csv ladder_results.csv
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import subprocess
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

import density_metrics
from ramp_supply import ramp_supply

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "density_study_settings.toml"
BAR_COMPLETION, BAR_MEDIAN, BAR_P90 = 0.995, 224.0, 550.0
BRACKET_FACTOR = 1.25
MAX_RUNS = 8
TOLERANCE_CARS, TOLERANCE_FRACTION = 2, 0.02


def level_name(multiple, replicate=0):
    return f"multiple_{multiple:g}_replicate_{replicate}"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_rows(path):
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


# --- nested fleet scaler -----------------------------------------------------------------------

def ramp_seed(level_dir):
    """The level's recorded ramp seed (build seed plus replicate); 1 when the level does not record one."""
    return int(json.loads((Path(level_dir) / "build_stats.json").read_text()).get("ramp_seed", 1))


def fleet_order(level_dir):
    _, rows = read_rows(Path(level_dir) / "fleet_order.csv")
    return [r["supply_id"] for r in sorted(rows, key=lambda r: int(r["fleet_rank"]))]


def first_k_fleet(level_dir, k, out_dir, *, ramp=True):
    """Write supply.csv and supply_ramped.csv for the first k cars of the level's master into out_dir.

    Rows keep the master's order (online_at, supply_id). The ramp seed is the level's recorded ramp seed, so
    the same level and K always give the same bytes. Returns (supply_csv, supply_ramped_csv)."""
    level_dir, out_dir = Path(level_dir), Path(out_dir)
    order = fleet_order(level_dir)
    if not 1 <= k <= len(order):
        raise ValueError(f"fleet size {k} is outside 1..{len(order)}")
    chosen = set(order[:k])
    fields, rows = read_rows(level_dir / "supply.csv")
    kept = [r for r in rows if r["supply_id"] in chosen]
    out_dir.mkdir(parents=True, exist_ok=True)
    supply_csv, ramped_csv = out_dir / "supply.csv", out_dir / "supply_ramped.csv"
    with open(supply_csv, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(kept)
    if ramp:
        seed = ramp_seed(level_dir)
        ramp_supply(level_dir / "requests.csv", supply_csv, ramped_csv, seed=seed, stats_path=out_dir / "ramp_stats.json")
    return supply_csv, ramped_csv


# --- bar and search ----------------------------------------------------------------------------

@dataclass
class Outcome:
    completion: float
    median_wait: float | None
    p90_wait: float | None
    extra: dict = field(default_factory=dict)  # anything the evaluator wants logged (hashes, wall time, ...)


def slack_terms(o):
    """The three terms of the slack; a missing wait (nothing completed) counts as infinitely bad."""
    inf = float("inf")
    return {"p90": (o.p90_wait / BAR_P90 - 1) if o.p90_wait is not None else inf,
            "median": (o.median_wait / BAR_MEDIAN - 1) if o.median_wait is not None else inf,
            "completion": (BAR_COMPLETION - o.completion) / 0.005}


def slack(o):
    terms = slack_terms(o)
    binding = max(terms, key=lambda name: terms[name])
    return terms[binding], binding


def isotonic_nonincreasing(values):
    """Pool-adjacent-violators fit of a non-increasing sequence to values (ordered by increasing K)."""
    blocks = []  # [sum, count]
    for v in reversed(values):  # as K falls the slack must not fall: non-decreasing in reverse order
        blocks.append([v, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, c = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += c
    fit = []
    for s, c in blocks:
        fit.extend([s / c] * c)
    return list(reversed(fit))


def is_non_monotone(feasible_ks, infeasible_ks):
    """True when some feasible K is smaller than some infeasible K (noise in the dispatch). The driver
    then treats the larger infeasible K as the lower bound and the cell is flagged."""
    return bool(feasible_ks and infeasible_ks and min(feasible_ks) < max(infeasible_ks))


def search_fleet_size(evaluate, start_k, master_size, *, bracket_factor=BRACKET_FACTOR, max_runs=MAX_RUNS,
                      tolerance_cars=TOLERANCE_CARS, tolerance_fraction=TOLERANCE_FRACTION):
    """Bracket and bisect on K. evaluate(k) returns an Outcome. Returns the cell's result dictionary."""
    probes = {}  # k -> (outcome, slack, binding)
    order = []

    def probe(k):
        outcome = evaluate(k)
        s, binding = slack(outcome)
        probes[k] = (outcome, s, binding)
        order.append(k)

    def bracket():
        infeasible = [k for k, v in probes.items() if v[1] > 0]
        lo = max(infeasible) if infeasible else None
        feasible = [k for k, v in probes.items() if v[1] <= 0 and (lo is None or k > lo)]
        return lo, (min(feasible) if feasible else None)

    probe(max(1, min(int(start_k), master_size)))
    starved = False
    while len(order) < max_runs:
        lo, hi = bracket()
        if lo is not None and hi is not None:
            break
        if lo is None:  # everything probed so far is feasible: go down
            low = min(probes)
            if low <= 1:
                break
            probe(max(1, min(low - 1, math.floor(low / bracket_factor))))
        else:           # nothing above lo is feasible: go up
            if lo >= master_size:
                starved = True
                break
            probe(min(master_size, max(lo + 1, math.ceil(lo * bracket_factor))))
    lo, hi = bracket()
    tolerance = lambda k: max(tolerance_cars, tolerance_fraction * k)
    while lo is not None and hi is not None and hi - lo > tolerance(hi) and len(order) < max_runs:
        probe((lo + hi) // 2)
        lo, hi = bracket()
    ks = sorted(probes)
    fit = isotonic_nonincreasing([probes[k][1] for k in ks])
    k_star = next((k for k, v in zip(ks, fit) if v <= 0), None)
    feasible_ks = [k for k in ks if probes[k][1] <= 0]
    infeasible_ks = [k for k in ks if probes[k][1] > 0]
    run_cap_reached = k_star is None and not starved
    return {
        "status": "supply_starved" if starved else ("run_cap_reached" if run_cap_reached else "searched"),
        "k_star": k_star,
        "lower_infeasible": lo, "upper_feasible": hi,
        "runs": len(order),
        "converged": bool(lo is not None and hi is not None and hi - lo <= tolerance(hi)) or (lo is None and min(probes) == 1 and k_star == 1),
        "supply_starved": starved,
        "run_cap_reached": run_cap_reached,
        "non_monotone": is_non_monotone(feasible_ks, infeasible_ks),
        "binding_at_k_star": probes[k_star][2] if k_star is not None else None,
        "probes": [{"k": k, "slack": probes[k][1], "binding": probes[k][2], "feasible": probes[k][1] <= 0,
                    "completion": probes[k][0].completion, "median_wait": probes[k][0].median_wait,
                    "p90_wait": probes[k][0].p90_wait, **probes[k][0].extra} for k in order],
    }


# --- real evaluator ----------------------------------------------------------------------------

class BarEvaluator:
    """Runs the simulator for (level, K) and judges the bar. Every probe is appended to log_path as JSON."""

    def __init__(self, binary, level_dir, work_dir, log_path, *, settings=SETTINGS, keep_outputs=False):
        self.binary, self.level_dir, self.work_dir = Path(binary), Path(level_dir), Path(work_dir)
        self.log_path, self.settings, self.keep_outputs = Path(log_path), Path(settings), keep_outputs
        self.requests = self.level_dir / "requests.csv"
        self.hashes = {"binary_sha256": sha256_file(self.binary), "settings_sha256_file": sha256_file(self.settings),
                       "requests_sha256_file": sha256_file(self.requests),
                       "master_supply_sha256_file": sha256_file(self.level_dir / "supply.csv"),
                       "fleet_order_sha256_file": sha256_file(self.level_dir / "fleet_order.csv")}
        self.request_count = len(read_rows(self.requests)[1])
        self.output_dirs = {}

    def __call__(self, k):
        folder = self.work_dir / f"k_{k}"
        _, ramped = first_k_fleet(self.level_dir, k, folder)
        output = folder / "output"
        began = time.time()
        subprocess.run([str(self.binary), "run", "-settings", str(self.settings), "-supply", str(ramped),
                        "-requests", str(self.requests), "-output", str(output), "-progress=false"],
                       check=True, capture_output=True)
        wall = time.time() - began
        with open(output / "run_summary.csv", newline="") as f:
            summary = next(csv.DictReader(f))
        completed = int(summary["requests_completed"])
        outcome = Outcome(
            completed / self.request_count,
            float(summary["median_wait_seconds"]) if summary["median_wait_seconds"] else None,
            float(summary["p90_wait_seconds"]) if summary["p90_wait_seconds"] else None,
            {"completed": completed, "canceled": int(summary["requests_canceled"]),
             "wall_seconds": round(wall, 2), "ramp_seed": ramp_seed(self.level_dir), "supply_ramped_sha256_file": sha256_file(ramped),
             "output_dir": str(output)})
        with open(output / "run_metadata.csv", newline="") as f:
            meta = next(csv.DictReader(f))
        record = {"level": self.level_dir.name, "k": k, "requests": self.request_count, "settings": str(self.settings),
                  "settings_sha256_run": meta["settings_sha256"], "requests_sha256_run": meta["requests_sha256"],
                  "supply_sha256_run": meta["supply_sha256"], **self.hashes,
                  "completion": outcome.completion, "median_wait": outcome.median_wait, "p90_wait": outcome.p90_wait,
                  **outcome.extra, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        with open(self.log_path, "a") as f:
            f.write(json.dumps(record) + "\n")
        self.output_dirs[k] = output
        return outcome


def search_level(binary, ladder_dir, work_dir, multiple, replicate, start_k, *, keep_outputs=False):
    """Search one level, compute the metrics at K*, write search.json in the level's work folder."""
    level_dir = Path(ladder_dir) / level_name(multiple, replicate)
    work = Path(work_dir) / level_name(multiple, replicate)
    work.mkdir(parents=True, exist_ok=True)
    (work / "probes.jsonl").unlink(missing_ok=True)  # a rerun of the level starts a fresh probe log
    stats = json.loads((level_dir / "build_stats.json").read_text())
    master = len(read_rows(level_dir / "fleet_order.csv")[1])
    evaluator = BarEvaluator(binary, level_dir, work, work / "probes.jsonl", keep_outputs=keep_outputs)
    began = time.time()
    result = search_fleet_size(evaluator, start_k, master)
    wall = time.time() - began
    result.update({"multiple": multiple, "replicate": replicate, "requests": stats["requests"], "master_cars": master,
                   "start_k": start_k, "wall_seconds": round(wall, 1), "window_start": stats["window_start"],
                   "window_end": stats["window_end"], "requests_per_hour": stats["requests_per_hour"]})
    if result["k_star"] is not None:
        output = evaluator.output_dirs[result["k_star"]]
        result["metrics"] = density_metrics.level_metrics(output, level_dir / "requests.csv", stats["window_start"], stats["window_end"])
    if not keep_outputs:
        for k, output in evaluator.output_dirs.items():
            if k != result["k_star"]:
                for name in ("supply_event_log.csv", "trips.csv", "trip_legs.csv"):
                    (output / name).unlink(missing_ok=True)
    (work / "search.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


RESULT_COLUMNS = [
    "multiple", "replicate", "status", "requests", "requests_per_hour", "master_cars", "k_star", "cars_per_request",
    "shifts_per_1000_requests_per_hour", "runs", "wall_seconds", "converged", "supply_starved", "run_cap_reached", "non_monotone",
    "binding_at_k_star", "lower_infeasible", "upper_feasible", "completion", "median_wait", "p90_wait", "note"]
METRIC_NAMES = ["utilization", "empty_share", "kilometres_per_trip", "trips_per_vehicle_hour", "cars_per_1000_requests_per_hour"]
EXTRA_METRIC_NAMES = ["pickup_share", "empty_kilometres_per_trip", "occupied_kilometres_per_trip"]
RESULT_COLUMNS += [f"{window}_{name}" for window in ("full", "steady") for name in METRIC_NAMES]


def result_row(result):
    k, n = result["k_star"], result["requests"]
    if not k:
        k = None
    row = {name: result.get(name) for name in RESULT_COLUMNS if name in result}
    row["status"] = result.get("status", "searched")
    row.setdefault("run_cap_reached", False)
    row["cars_per_request"] = round(k / n, 4) if k else None
    row["shifts_per_1000_requests_per_hour"] = round(k / (result["requests_per_hour"] / 1000), 1) if k else None
    star = next((p for p in result["probes"] if p["k"] == k), None)
    if star:
        row.update({"completion": round(star["completion"], 4), "median_wait": star["median_wait"], "p90_wait": star["p90_wait"]})
    for window in ("full", "steady"):
        for name in METRIC_NAMES:
            value = result.get("metrics", {}).get(window, {}).get(name)
            row[f"{window}_{name}"] = None if value is None else round(value, 4)
    return row


def mark_stopped(work_dir, ladder_dir, multiple, replicate, reason, wall_seconds=None):
    """Record a level that was stopped for runtime: its logged probes, no K*, and the reason."""
    level_dir = Path(ladder_dir) / level_name(multiple, replicate)
    work = Path(work_dir) / level_name(multiple, replicate)
    work.mkdir(parents=True, exist_ok=True)
    stats = json.loads((level_dir / "build_stats.json").read_text())
    probes = []
    log = work / "probes.jsonl"
    if log.exists():
        for line in log.read_text().splitlines():
            r = json.loads(line)
            s, binding = slack(Outcome(r["completion"], r["median_wait"], r["p90_wait"]))
            probes.append({"k": r["k"], "slack": s, "binding": binding, "feasible": s <= 0, "completion": r["completion"],
                           "median_wait": r["median_wait"], "p90_wait": r["p90_wait"], "wall_seconds": r["wall_seconds"]})
    result = {"multiple": multiple, "replicate": replicate, "status": "stopped_for_runtime", "note": reason,
              "requests": stats["requests"], "requests_per_hour": stats["requests_per_hour"],
              "master_cars": len(read_rows(level_dir / "fleet_order.csv")[1]), "k_star": None, "runs": len(probes),
              "wall_seconds": wall_seconds, "converged": False, "supply_starved": False, "run_cap_reached": False, "non_monotone": False, "probes": probes}
    (work / "search.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def summarize(work_dir, csv_path):
    results = [json.loads(p.read_text()) for p in Path(work_dir).glob("multiple_*/search.json")]
    results.sort(key=lambda r: (r["replicate"], r["multiple"]))
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for r in results:
            writer.writerow(result_row(r))
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--binary", help="the rhs binary")
    p.add_argument("--ladder", help="folder of ladder levels built by build_density_ladder.py")
    p.add_argument("--work", required=True, help="folder for probes, logs and search.json per level")
    p.add_argument("--multiples", type=float, nargs="+", help="levels to search, in order; each starts from the previous result")
    p.add_argument("--replicate", type=int, default=0)
    p.add_argument("--initial-cars-per-request", type=float, default=0.3, help="starting fleet per request for the first level")
    p.add_argument("--keep-outputs", action="store_true")
    p.add_argument("--stopped", type=float, nargs="+", metavar="MULTIPLE", help="record these levels as stopped for runtime (needs --reason)")
    p.add_argument("--reason", help="why the --stopped levels were not searched")
    p.add_argument("--summarize", action="store_true", help="only write the results CSV from the search.json files under --work")
    p.add_argument("--csv", help="results CSV path (with --summarize, or after a search)")
    a = p.parse_args()
    if a.stopped:
        if not (a.ladder and a.reason):
            p.error("--stopped needs --ladder and --reason")
        for multiple in a.stopped:
            mark_stopped(a.work, a.ladder, multiple, a.replicate, a.reason)
    elif not a.summarize:
        if not (a.binary and a.ladder and a.multiples):
            p.error("--binary, --ladder and --multiples are required unless --summarize")
        per_request = a.initial_cars_per_request
        for multiple in a.multiples:
            requests = len(read_rows(Path(a.ladder) / level_name(multiple, a.replicate) / "requests.csv")[1])
            result = search_level(a.binary, a.ladder, a.work, multiple, a.replicate, max(1, round(per_request * requests)),
                                  keep_outputs=a.keep_outputs)
            print(f"multiple {multiple:g}: K* {result['k_star']} of {result['master_cars']} cars, {result['runs']} runs, "
                  f"{result['wall_seconds']} s, converged {result['converged']}, starved {result['supply_starved']}, "
                  f"non-monotone {result['non_monotone']}", flush=True)
            if result["k_star"]:
                per_request = result["k_star"] / requests
    if a.csv:
        summarize(a.work, a.csv)


if __name__ == "__main__":
    main()
