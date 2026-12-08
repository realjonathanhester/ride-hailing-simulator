#!/usr/bin/env python3
"""OSRM spot-checks for the density study (phase 3b, part 2). Not a search.

For chosen levels of replicate 0, run the straight-line K* fleet once on real roads (OSRM) and report whether the
service bar is still met, the slack, the waits, completion and utilization next to the straight-line numbers.

  * The OSRM server must already be up (default http://127.0.0.1:5000); this script only checks it and stops with a
    message if it is not. It never starts one.
  * The settings are density_study_settings.toml with routing switched to osrm and an [osrm] block added. The cache is a
    copy, so the shared cache file is not changed.
  * One run at a time. Each run is watched through the simulator's progress line; if the projected total passes the
    limit (default 1,800 s) or the elapsed time does, the run is stopped and recorded as stopped. With --fallback, a
    stopped level is replaced by a cheaper one (for example 8 by 2).

    python3 benchmarks/density_osrm_check.py --binary rhs --ladder LADDER --search SEARCH_WORK --work WORK \\
        --multiples 1 4 8 --fallback 8:2 --metadata METADATA.json --cache CACHE_COPY.jsonl --csv osrm_spot_checks.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import time
import urllib.request
from pathlib import Path

import density_fleet_search as search
import density_metrics

PROBE_ROUTE = "/route/v1/driving/-97.74,30.27;-97.70,30.30?overview=false"
PERCENT = re.compile(r"(\d+(?:\.\d+)?)%")
ELAPSED = re.compile(r"elapsed (\d+)s")
COLUMNS = ["multiple", "k_star", "status", "osrm_elapsed_seconds", "osrm_progress_percent_when_stopped", "meets_bar", "osrm_slack",
           "osrm_binding", "osrm_completion", "osrm_median_wait", "osrm_p90_wait", "osrm_utilization", "osrm_empty_share",
           "osrm_kilometres_per_trip", "osrm_mean_pickup_meters", "straight_line_slack", "straight_line_binding",
           "straight_line_completion", "straight_line_median_wait", "straight_line_p90_wait", "straight_line_utilization",
           "straight_line_empty_share", "straight_line_kilometres_per_trip", "straight_line_mean_pickup_meters", "note"]


def server_up(url):
    try:
        with urllib.request.urlopen(url.rstrip("/") + PROBE_ROUTE, timeout=10) as response:
            return json.load(response).get("code") == "Ok"
    except Exception:
        return False


def osrm_settings_text(base_settings_text, url, metadata_path, cache_path):
    if 'routing = "straight_line"' not in base_settings_text:
        raise ValueError("the base settings are not straight-line")
    text = base_settings_text.replace('routing = "straight_line"', 'routing = "osrm"')
    return text.rstrip("\n") + (f'\n\n[osrm]\nurl = "{url}"\nprofile = "car"\n'
                                 f'dataset_metadata_path = "{metadata_path}"\ncache_path = "{cache_path}"\n')


def progress_of(text):
    """(percent, elapsed seconds) from the last progress line of the simulator's stderr, or (None, None). For a finished run the
    last line is the end-of-run summary, whose percent is fleet utilization, not progress, so callers keep it only for stopped runs."""
    last = text.replace("\r", "\n").strip().splitlines()[-1:] or [""]
    percent, elapsed = PERCENT.search(last[0]), ELAPSED.search(last[0])
    return (float(percent.group(1)) if percent else None, int(elapsed.group(1)) if elapsed else None)


def projected_seconds(percent, elapsed, minimum_percent=5.0):
    """Elapsed over the fraction done; None until minimum_percent is done."""
    if percent is None or elapsed is None or percent < minimum_percent:
        return None
    return elapsed / (percent / 100.0)


def should_stop(percent, elapsed, wall_elapsed, limit_seconds):
    """Stop when the wall time passed the limit or the projection does."""
    projection = projected_seconds(percent, elapsed)
    return wall_elapsed > limit_seconds or (projection is not None and projection > limit_seconds)


def run_guarded(command, log_path, limit_seconds, poll_seconds=5.0):
    """Run command with stderr to log_path. Returns {"status", "wall_seconds", "percent"}; status is finished,
    stopped (the guard ended it) or failed (non-zero exit)."""
    began = time.time()
    with open(log_path, "w") as log:
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=log)
        status = None
        while status is None:
            try:
                code = process.wait(timeout=poll_seconds)
                status = "finished" if code == 0 else "failed"
            except subprocess.TimeoutExpired:
                percent, elapsed = progress_of(Path(log_path).read_text(errors="replace")[-4000:])
                if should_stop(percent, elapsed, time.time() - began, limit_seconds):
                    process.terminate()
                    try:
                        process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    status = "stopped"
    percent, _ = progress_of(Path(log_path).read_text(errors="replace")[-4000:])
    return {"status": status, "wall_seconds": round(time.time() - began, 1), "percent": percent}


def straight_line_numbers(search_result):
    star = next(p for p in search_result["probes"] if p["k"] == search_result["k_star"])
    full = search_result["metrics"]["full"]
    return {"slack": star["slack"], "binding": star["binding"], "completion": star["completion"], "median_wait": star["median_wait"],
            "p90_wait": star["p90_wait"], "utilization": full["utilization"], "empty_share": full["empty_share"],
            "kilometres_per_trip": full["kilometres_per_trip"], "mean_pickup_meters": full["mean_pickup_meters"]}


def spot_check(binary, ladder, work, search_work, multiple, settings_path, limit_seconds):
    name = search.level_name(multiple, 0)
    reference = json.loads((Path(search_work) / name / "search.json").read_text())
    k = reference["k_star"]
    level = Path(ladder) / name
    folder = Path(work) / name
    folder.mkdir(parents=True, exist_ok=True)
    _, ramped = search.first_k_fleet(level, k, folder / f"k_{k}")
    output = folder / f"k_{k}" / "output"
    command = [str(binary), "run", "-settings", str(settings_path), "-supply", str(ramped),
               "-requests", str(level / "requests.csv"), "-output", str(output)]
    run = run_guarded(command, folder / "progress.log", limit_seconds)
    straight = straight_line_numbers(reference)
    row = {"multiple": multiple, "k_star": k, "status": run["status"], "osrm_elapsed_seconds": run["wall_seconds"],
           "osrm_progress_percent_when_stopped": None if run["status"] == "finished" else run["percent"], **{f"straight_line_{key}": value for key, value in straight.items()}}
    if run["status"] == "finished":
        with open(output / "run_summary.csv", newline="") as f:
            summary = next(csv.DictReader(f))
        requests = reference["requests"]
        outcome = search.Outcome(int(summary["requests_completed"]) / requests,
                                 float(summary["median_wait_seconds"]) if summary["median_wait_seconds"] else None,
                                 float(summary["p90_wait_seconds"]) if summary["p90_wait_seconds"] else None)
        slack, binding = search.slack(outcome)
        metrics = density_metrics.level_metrics(output, level / "requests.csv", reference["window_start"], reference["window_end"])["full"]
        row.update({"meets_bar": slack <= 0, "osrm_slack": slack, "osrm_binding": binding, "osrm_completion": outcome.completion,
                    "osrm_median_wait": outcome.median_wait, "osrm_p90_wait": outcome.p90_wait,
                    "osrm_utilization": metrics["utilization"], "osrm_empty_share": metrics["empty_share"],
                    "osrm_kilometres_per_trip": metrics["kilometres_per_trip"], "osrm_mean_pickup_meters": metrics["mean_pickup_meters"]})
    else:
        row["note"] = f"{run['status']} after {run['wall_seconds']} s at {run['percent']}% (limit {limit_seconds} s)"
    (folder / "osrm_spot_check.json").write_text(json.dumps(row, indent=2) + "\n")
    return row


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({c: (round(row[c], 4) if isinstance(row.get(c), float) else row.get(c)) for c in COLUMNS})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--binary", required=True)
    p.add_argument("--ladder", required=True)
    p.add_argument("--search", required=True, help="the replicate-0 search work folder (search.json per level)")
    p.add_argument("--work", required=True)
    p.add_argument("--multiples", type=float, nargs="+", default=[1, 4, 8])
    p.add_argument("--fallback", nargs="*", default=["8:2"], help="HIGH:LOW pairs: run LOW when HIGH was stopped")
    p.add_argument("--url", default="http://127.0.0.1:5000")
    p.add_argument("--metadata", required=True, help="the OSRM dataset metadata.json")
    p.add_argument("--cache", required=True, help="a copy of the OSRM cache file (it is appended to)")
    p.add_argument("--limit-seconds", type=float, default=1800)
    p.add_argument("--csv", required=True)
    a = p.parse_args()
    if not server_up(a.url):
        raise SystemExit(f"OSRM is not answering at {a.url}; start it first (docs/osrm.md). Nothing was run.")
    Path(a.work).mkdir(parents=True, exist_ok=True)
    settings = Path(a.work) / "osrm_settings.toml"
    settings.write_text(osrm_settings_text(search.SETTINGS.read_text(), a.url, a.metadata, a.cache))
    fallback = {float(x.split(":")[0]): float(x.split(":")[1]) for x in a.fallback}
    queue, rows = list(a.multiples), []
    while queue:
        multiple = queue.pop(0)
        row = spot_check(a.binary, a.ladder, a.work, a.search, multiple, settings, a.limit_seconds)
        rows.append(row)
        print(json.dumps({k: row.get(k) for k in ("multiple", "k_star", "status", "meets_bar", "osrm_slack", "osrm_median_wait",
                                                  "osrm_p90_wait", "osrm_elapsed_seconds", "note")}), flush=True)
        if row["status"] == "stopped" and multiple in fallback and fallback[multiple] not in a.multiples:
            queue.append(fallback[multiple])
        write_csv(a.csv, rows)


if __name__ == "__main__":
    main()
