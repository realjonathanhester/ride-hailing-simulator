#!/usr/bin/env python3
"""Build mid-size OSRM tuning and holdout sets from austin_weekday_10k.

Deterministic, standard library only. Same sampling method as
benchmarks/austin_weekday_100/build.py: a local time window on the
synthetic Wednesday, a request sample without replacement, and a
Bernoulli (or copy-up) draw of overlapping shifts, clipped to
[window_start - lead, window_end + finish buffer].

When supply_scale makes keep_probability > 1, every overlapping shift
is kept and the shortfall is filled with deterministic copies
(supply_id + "_copyN"), because the 10k source has no unused extra
drivers to draw from.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

MIDNIGHT = 1767765600  # 2026-01-07 00:00 America/Chicago
LEAD_SECONDS = 15 * 60
FINISH_BUFFER_SECONDS = 60 * 60

# name, regime, start_hour, end_hour, n_requests, supply_scale, seed, role
SETS = [
    ("peak_under_tune", "undersupplied evening peak", 18, 20, 1000, 0.5, 20161001, "tune"),
    ("midday_balanced_tune", "source-ratio midday", 10, 13, 1000, 1.0, 20161001, "tune"),
    ("morning_over_tune", "oversupplied morning", 7, 10, 1000, 2.0, 20161001, "tune"),
    ("peak_under_hold", "undersupplied evening peak", 18, 20, 1000, 0.5, 20161002, "holdout"),
    ("midday_balanced_hold", "source-ratio midday", 10, 13, 1000, 1.0, 20161002, "holdout"),
    ("morning_over_hold", "oversupplied morning", 7, 10, 1000, 2.0, 20161002, "holdout"),
]


def read(path: Path):
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def write(path: Path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def hour_label(h: float) -> str:
    hh = int(h)
    mm = int(round((h - hh) * 60))
    return f"{hh:02d}:{mm:02d}"


def keep_supply(online, keep_probability, rng):
    """Bernoulli keep, or keep-all plus deterministic copies if probability > 1."""
    if keep_probability <= 1:
        return [dict(s) for s in online if rng.random() < keep_probability], 0
    target = int(round(keep_probability * len(online)))
    kept = [dict(s) for s in online]
    copies = 0
    if target <= len(kept):
        return kept, 0
    needed = target - len(kept)
    order = list(range(len(online)))
    rng.shuffle(order)
    copy_n = 1
    i = 0
    while copies < needed:
        if i == len(order):
            i = 0
            copy_n += 1
        src = dict(online[order[i]])
        src["supply_id"] = f"{src['supply_id']}_copy{copy_n}"
        kept.append(src)
        copies += 1
        i += 1
    return kept, copies


def build_one(source: Path, out_root: Path, spec, request_count_override=None):
    name, regime, start_h, end_h, n_req, scale, seed, role = spec
    if request_count_override is not None:
        n_req = request_count_override
    ws, we = MIDNIGHT + int(start_h * 3600), MIDNIGHT + int(end_h * 3600)
    early, late = ws - LEAD_SECONDS, we + FINISH_BUFFER_SECONDS
    rng = random.Random(seed)

    request_fields, requests = read(source / "requests.csv")
    in_window = [r for r in requests if ws <= int(r["requested_at"]) < we]
    if n_req > len(in_window):
        raise SystemExit(f"{name}: asked for {n_req} requests, window has {len(in_window)}")
    sample = rng.sample(in_window, n_req)
    sample.sort(key=lambda r: (int(r["requested_at"]), r["request_id"]))

    supply_fields, supply = read(source / "supply.csv")
    online = [s for s in supply if int(s["online_at"]) < we and int(s["offline_at"]) > early]
    keep_probability = scale * n_req / len(in_window)
    kept, n_copies = keep_supply(online, keep_probability, rng)
    clipped = []
    for shift in kept:
        shift = dict(shift)
        shift["online_at"] = str(max(int(shift["online_at"]), early))
        shift["offline_at"] = str(min(int(shift["offline_at"]), late))
        clipped.append(shift)
    clipped.sort(key=lambda s: (int(s["online_at"]), s["supply_id"]))

    dest = out_root / name
    write(dest / "requests.csv", request_fields, sample)
    write(dest / "supply.csv", supply_fields, clipped)
    categories = {}
    for r in sample:
        categories[r["vehicle_category"]] = categories.get(r["vehicle_category"], 0) + 1
    stats = {
        "name": name,
        "role": role,
        "regime": regime,
        "seed": seed,
        "source": "benchmarks/austin_weekday_10k",
        "window_local": f"{hour_label(start_h)}-{hour_label(end_h)} America/Chicago",
        "window_start": ws,
        "window_end": we,
        "lead_seconds": LEAD_SECONDS,
        "finish_buffer_seconds": FINISH_BUFFER_SECONDS,
        "source_requests_in_window": len(in_window),
        "source_supply_online_in_window_with_lead": len(online),
        "supply_scale": scale,
        "keep_probability": keep_probability,
        "copied_shifts": n_copies,
        "requests": len(sample),
        "supply": len(clipped),
        "supply_per_request_source": len(online) / len(in_window),
        "supply_per_request": len(clipped) / len(sample),
        "requests_by_category": categories,
    }
    (dest / "build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="path to austin_weekday_10k")
    parser.add_argument("--out", required=True, help="output root (one subfolder per set)")
    parser.add_argument("--requests", type=int, default=None, help="override request count for every set")
    args = parser.parse_args()
    source, out = Path(args.source), Path(args.out)
    summary = []
    for spec in SETS:
        stats = build_one(source, out, spec, args.requests)
        summary.append(stats)
        print(
            f"{stats['name']}: requests={stats['requests']} supply={stats['supply']} "
            f"scale={stats['supply_scale']} keep_p={stats['keep_probability']:.3f} "
            f"copies={stats['copied_shifts']} per_req={stats['supply_per_request']:.3f}"
        )
    (out / "index.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
