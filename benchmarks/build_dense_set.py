#!/usr/bin/env python3
"""Build benchmarks/dense_1rps_tune: about one request per second.

Deterministic, standard library only.

Requests. Take a contiguous chunk of 3,600 trips, in time order, from
austin_weekday_10k, so the time-of-day spatial pattern of that part of the
day is kept. The default chunk is the densest one: the 3,600 consecutive
trips with the shortest span between the first and the last requested_at
(ties go to the earliest). Its timestamps are rescaled linearly into a
3,600 s window, keeping order and relative gaps:

    new = base + floor((old - first) * 3600 / (last - first + 1))

so the first request is at base and the last is at most base + 3599. Origins,
destinations, seats and request ids are unchanged. The request deadline
columns stay empty, as in every other set; the core settings supply the same
300 s assignment and 1,200 s pickup deadlines as for peak_under_tune.
`source_requested_at_local` keeps each trip's original local time.

`base` is 2026-01-07 18:00 America/Chicago (1767830400), the window start of
peak_under_tune, so the set sits on the same synthetic day.

Supply. Cars are online from `base` (the start of the window) to
`base + window + finish buffer`, with no ramp, so utilization is diluted at
the edges. Each car starts at the origin of a distinct trip of the chunk,
drawn with a seeded generator, so the starting spread follows the demand.
Different seeds give different placements of the same fleet size.

Usage:
  build_dense_set.py --source benchmarks/austin_weekday_10k --out benchmarks \
      [--fleet 1500] [--seed 20161001]
  build_dense_set.py --source ... --supply-only FILE --fleet N --seed S
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

NAME = "dense_1rps_tune"
MIDNIGHT = 1767765600  # 2026-01-07 00:00 America/Chicago
BASE = MIDNIGHT + 18 * 3600  # same window start as peak_under_tune
REQUESTS = 3600
WINDOW_SECONDS = 3600
FINISH_BUFFER_SECONDS = 60 * 60
DEFAULT_SEED = 20161001
SUPPLY_FIELDS = ["supply_id", "online_at", "online_lat", "online_lng", "offline_at", "num_available_seats", "source_request_id"]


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


def densest_chunk(requests, count):
    """Index of the first trip of the contiguous chunk with the smallest span."""
    times = [int(r["requested_at"]) for r in requests]
    assert times == sorted(times)
    return min(range(len(times) - count + 1), key=lambda i: (times[i + count - 1] - times[i], i))


def rescale(chunk):
    first, last = int(chunk[0]["requested_at"]), int(chunk[-1]["requested_at"])
    span = last - first + 1
    out = []
    for r in chunk:
        r = dict(r)
        r["requested_at"] = str(BASE + (int(r["requested_at"]) - first) * WINDOW_SECONDS // span)
        out.append(r)
    return out


def make_supply(requests, fleet, seed):
    """Fleet cars online for the whole window, one per distinct trip origin."""
    if fleet > len(requests):
        raise SystemExit(f"fleet {fleet} is larger than the {len(requests)} trips to place cars at")
    rng = random.Random(seed)
    picked = rng.sample(requests, fleet)
    picked.sort(key=lambda r: r["request_id"])
    end = BASE + WINDOW_SECONDS + FINISH_BUFFER_SECONDS
    return [{"supply_id": f"dense_car_{i + 1:04d}", "online_at": str(BASE), "online_lat": r["origin_lat"], "online_lng": r["origin_lng"],
             "offline_at": str(end), "num_available_seats": "4", "source_request_id": r["request_id"]} for i, r in enumerate(picked)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="path to austin_weekday_10k")
    parser.add_argument("--out", help="output root; writes <out>/dense_1rps_tune")
    parser.add_argument("--fleet", type=int, default=None, help="fleet size for supply.csv (omit for requests only)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--supply-only", help="write only a supply CSV with --fleet and --seed to this path")
    args = parser.parse_args()
    source = Path(args.source)
    fields, requests = read(source / "requests.csv")
    start = densest_chunk(requests, REQUESTS)
    chunk = rescale(requests[start:start + REQUESTS])
    if args.supply_only:
        write(Path(args.supply_only), SUPPLY_FIELDS, make_supply(chunk, args.fleet, args.seed))
        return
    dest = Path(args.out) / NAME
    write(dest / "requests.csv", fields, chunk)
    original = requests[start:start + REQUESTS]
    stats = {
        "name": NAME, "role": "tune", "regime": "dense, about one request per second",
        "source": "benchmarks/austin_weekday_10k", "selection": "densest contiguous chunk of 3,600 trips (shortest span between first and last requested_at; ties to the earliest)",
        "chunk_first_index": start, "chunk_last_index": start + REQUESTS - 1,
        "chunk_first_request_id": original[0]["request_id"], "chunk_last_request_id": original[-1]["request_id"],
        "chunk_first_requested_at": int(original[0]["requested_at"]), "chunk_last_requested_at": int(original[-1]["requested_at"]),
        "chunk_span_seconds": int(original[-1]["requested_at"]) - int(original[0]["requested_at"]),
        "chunk_local_first": original[0]["source_requested_at_local"], "chunk_local_last": original[-1]["source_requested_at_local"],
        "rescale": "base + floor((old - first) * 3600 / (last - first + 1))", "window_start": BASE, "window_end": BASE + WINDOW_SECONDS,
        "requests": len(chunk), "finish_buffer_seconds": FINISH_BUFFER_SECONDS,
        "deadlines": "request columns empty; core settings give 300 s assignment and 1200 s pickup, as for peak_under_tune",
    }
    if args.fleet is not None:
        supply = make_supply(chunk, args.fleet, args.seed)
        write(dest / "supply.csv", SUPPLY_FIELDS, supply)
        stats.update({"seed": args.seed, "supply": len(supply), "supply_style": "all cars online at window_start until window_end + finish buffer; start at distinct trip origins"})
    (dest / "build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
