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

With --config (a rate ladder configuration such as density_ladder_rates_osrm.toml) it instead reads the search.json files
written by density_fleet_search.py --config or density_replicate_run.py --config, and writes:

  density_ladder_osrm_rates_runs.csv     one row per run (probe) of every level and replicate
  density_ladder_osrm_rates_levels.csv   one row per level, with K* and the replicate spread

Rows are labelled by requests per minute. Every row carries the bar (completion_min_percent, p90_max_seconds, median_max_seconds
when the bar has a median condition, and the bar in words) and the OSRM provenance (routing, the OSRM version, the road network
dataset name, date and sha256).

    python3 benchmarks/insights_density_ladder.py --config benchmarks/density_ladder_rates_osrm.toml --work SEARCH_WORK \
        --commit SHA --out reports/insights_data/density_ladder_osrm_rates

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


# --- rate ladder on real roads ------------------------------------------------------------------

RATE_PROVENANCE = ["main_commit", "settings_sha256", "settings_file_sha256", "config_sha256", "reassignment_enabled",
                   "reassignment_mode", "routing", "osrm_version", "osrm_dataset_name", "osrm_dataset_date",
                   "osrm_dataset_sha256", "bar_completion_min_percent", "bar_p90_max_seconds", "bar_median_max_seconds",
                   "bar_description"]


def run_metadata_of(output_dir):
    if not output_dir or not (Path(output_dir) / "run_metadata.csv").exists():
        return {}
    with open(Path(output_dir) / "run_metadata.csv", newline="") as f:
        return next(csv.DictReader(f))


def rate_provenance(config, commit, search_results):
    """Provenance shared by every row: commit, settings and config hashes, the bar, and the OSRM data and version."""
    import density_fleet_search as search
    provenance = {name: None for name in RATE_PROVENANCE}
    provenance["main_commit"] = commit
    provenance["config_sha256"] = search.sha256_file(config.path)
    base = (HERE / "density_study_settings.toml").read_text().splitlines()
    value = lambda name: next((l.split("=", 1)[1].strip().strip('"') for l in base if l.split("=")[0].strip() == name), None)
    provenance["reassignment_enabled"] = value("reassignment_enabled") == "true"
    provenance["reassignment_mode"] = "re_decide_all (default; inactive with reassignment off)"
    provenance["routing"] = config.routing
    metadata = Path(config.dataset_metadata_path)
    if metadata.exists():
        data = json.loads(metadata.read_text())
        provenance.update({"osrm_version": data.get("osrm_version"), "osrm_dataset_name": data.get("name"),
                           "osrm_dataset_date": data.get("download_date"), "osrm_dataset_sha256": data.get("sha256")})
    for result in search_results:
        provenance["settings_file_sha256"] = result.get("settings_sha256_file") or provenance["settings_file_sha256"]
        for probe in result["probes"]:
            meta = run_metadata_of(probe.get("output_dir"))
            if meta:
                provenance["settings_sha256"] = meta["settings_sha256"]
                router = json.loads(meta["settings"]).get("router") or {}
                provenance["osrm_version"] = router.get("engine_version") or provenance["osrm_version"]
                provenance["osrm_dataset_sha256"] = router.get("dataset_sha256") or provenance["osrm_dataset_sha256"]
                break
        if provenance["settings_sha256"]:
            break
    provenance["bar_completion_min_percent"] = round(config.bar.completion_min * 100, 6)
    provenance["bar_p90_max_seconds"] = config.bar.p90_max_seconds
    provenance["bar_median_max_seconds"] = config.bar.median_max_seconds
    provenance["bar_description"] = config.bar_description()
    return provenance


def rate_search_results(work):
    results = [json.loads(path.read_text()) for path in Path(work).glob("multiple_*_replicate_*/search.json")]
    return sorted(results, key=lambda r: (float(r["multiple"]), int(r["replicate"])))


def rate_run_rows(results, config, provenance):
    rows = []
    for result in results:
        rate = result.get("requests_per_minute", config.rate_of_multiple(float(result["multiple"])))
        requests = int(result["requests"])
        for index, probe in enumerate(result["probes"], start=1):
            completed, canceled = probe.get("completed"), probe.get("canceled")
            row = dict(provenance)
            row.update({"requests_per_minute": rate, "multiple": float(result["multiple"]), "replicate": int(result["replicate"]),
                        "replicate_status": result.get("status", "searched"), "replicate_converged": bool(result.get("converged")),
                        "replicate_k_star": result.get("k_star") if result.get("status", "searched") in ("searched", "cap_unconverged") else None,
                        "replicate_k_star_bound": result.get("k_star_bound"),
                        "replicate_non_monotone": bool(result.get("non_monotone")),
                        "run": index, "k": probe["k"], "is_k_star": result.get("k_star") is not None and probe["k"] == result["k_star"],
                        "is_warm_start": index == 1, "meets_bar": probe["feasible"], "binding": probe["binding"],
                        "slack": round(probe["slack"], 6) if probe["slack"] is not None and math.isfinite(probe["slack"]) else probe["slack"],
                        "completion_percent": round(100 * completed / requests, 3) if completed is not None else None,
                        "cancellation_percent": round(100 * canceled / requests, 3) if canceled is not None else None,
                        "median_wait_seconds": probe.get("median_wait"), "p90_wait_seconds": probe.get("p90_wait"),
                        "requests": requests, "completed": completed, "canceled": canceled,
                        "run_wall_seconds": probe.get("wall_seconds")})
            rows.append(row)
    return rows


def replicate_label(result):
    """"<replicate>:<K*>" for a searched and converged replicate, otherwise "<replicate>:<status>"."""
    if result.get("k_star") and result.get("status", "searched") == "searched" and result.get("converged", True):
        return f"{result['replicate']}:{result['k_star']}"
    status = result.get("status", "searched")
    if result.get("k_star") and status == "cap_unconverged":
        return f"{result['replicate']}:cap_unconverged({result['k_star']})"
    return f"{result['replicate']}:{status}"


def rate_level_rows(results, config, provenance):
    rows = []
    for level in config.levels:
        multiple = config.multiple(level.requests_per_minute)
        cells = [r for r in results if abs(float(r["multiple"]) - multiple) < 1e-9]
        if not cells:
            continue
        # only replicates that searched and converged count toward K*; the others are listed by status
        stars = [r for r in cells if r.get("k_star") and r.get("status", "searched") == "searched" and r.get("converged", True)]
        ks = [r["k_star"] for r in stars]
        at_star = [next((p for p in r["probes"] if p["k"] == r["k_star"]), None) for r in stars]
        at_star = [p for p in at_star if p]
        requests = [int(r["requests"]) for r in stars]
        completion = [100 * p["completed"] / n for p, n in zip(at_star, requests) if p.get("completed") is not None]
        cancellation = [100 * p["canceled"] / n for p, n in zip(at_star, requests) if p.get("canceled") is not None]
        mean = lambda values: round(sum(values) / len(values), 3) if values else None
        row = dict(provenance)
        row.update({"requests_per_minute": level.requests_per_minute, "multiple": multiple,
                    "replicates_planned": level.replicates, "replicates": len(cells), "replicates_with_k_star": len(stars),
                    "warm_start_fleet": level.warm_start_fleet,
                    "k_star_geometric_mean": geometric_mean(ks), "k_star_min": min(ks) if ks else None,
                    "k_star_max": max(ks) if ks else None,
                    "k_star_spread_percent": round(100 * (max(ks) - min(ks)) / geometric_mean(ks), 2) if len(ks) > 1 else None,
                    "k_star_by_replicate": " ".join(replicate_label(r) for r in cells),
                    "converged_by_replicate": " ".join(f"{r['replicate']}:{'true' if r.get('converged') else 'false'}" for r in cells),
                    "status_by_replicate": " ".join(f"{r['replicate']}:{r.get('status', 'searched')}" for r in cells),
                    "k_star_bound_by_replicate": " ".join(f"{r['replicate']}:{r['k_star_bound']}" for r in cells if r.get("k_star_bound")),
                    "non_monotone_by_replicate": " ".join(f"{r['replicate']}:{'true' if r.get('non_monotone') else 'false'}" for r in cells),
                    "mean_completion_percent_at_k_star": mean(completion), "mean_cancellation_percent_at_k_star": mean(cancellation),
                    "mean_median_wait_seconds_at_k_star": mean([p["median_wait"] for p in at_star if p.get("median_wait") is not None]),
                    "mean_p90_wait_seconds_at_k_star": mean([p["p90_wait"] for p in at_star if p.get("p90_wait") is not None]),
                    "binding_at_k_star": " ".join(sorted({p["binding"] for p in at_star})),
                    "search_runs": sum(int(r["runs"]) for r in cells),
                    "search_wall_seconds": round(sum(float(r["wall_seconds"] or 0) for r in cells), 1),
                    "all_converged": all(bool(r.get("converged")) for r in cells),
                    "requests": sum(int(r["requests"]) for r in cells)})
        rows.append(row)
    return rows


def rate_ladder_main(a):
    import density_fleet_search as search
    config = search.load_rate_ladder_config(a.config)
    results = rate_search_results(a.work)
    provenance = rate_provenance(config, a.commit, results)
    name = a.name if a.name != "density_ladder" else "density_ladder_osrm_rates"
    runs = rate_run_rows(results, config, provenance)
    levels = rate_level_rows(results, config, provenance)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if runs:
        write(out / f"{name}_runs.csv", runs)
    if levels:
        write(out / f"{name}_levels.csv", levels)
    print(f"{len(runs)} run rows, {len(levels)} level rows; bar: {config.bar_description()}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", help="rate ladder configuration: write the rate ladder tables from the search.json files in --work")
    p.add_argument("--aggregate", help="density_aggregate.py output folder for the rerun")
    p.add_argument("--work", required=True, help="the rerun's search work folder")
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--settings", default=str(HERE / "density_study_settings.toml"))
    p.add_argument("--old", default=str(OLD))
    p.add_argument("--name", default="density_ladder", help="file prefix: NAME_replicates.csv and NAME_levels.csv")
    a = p.parse_args()
    if a.config:
        rate_ladder_main(a)
        return
    if not a.aggregate:
        p.error("--aggregate is required without --config")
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
