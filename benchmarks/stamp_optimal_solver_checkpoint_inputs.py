#!/usr/bin/env python3
"""Record the input files of an older optimal solver checkpoint.

Checkpoints written before input fingerprints were added do not record which
requests, supply, settings, and travel-time files they came from, so the solver
refuses to resume from them. This script checks that the checkpoint matches the
given inputs (request and shift counts, and the initial columns file in the
checkpoint directory when it is present) and then records the input paths and
sha256 hashes, so the solver can resume from it.
"""
import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import optimal_solver_64_master as master  # noqa: E402


def count_rows(path):
    with open(path) as f:
        return sum(1 for _ in csv.DictReader(f))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--requests", required=True)
    parser.add_argument("--supply", required=True)
    parser.add_argument("--settings", required=True)
    parser.add_argument("--travel", required=True)
    parser.add_argument("--wait-cap", default="750")
    parser.add_argument("--p90-limit", default="600")
    parser.add_argument("--initial-columns", default=None,
                        help="initial columns file to compare with the checkpoint (default <checkpoint dir>/initial_columns.json)")
    args = parser.parse_args()

    with open(args.checkpoint) as f:
        data = json.load(f)
    if data.get("inputs"):
        print("checkpoint already records its inputs; nothing written")
        return 0
    n = count_rows(args.requests)
    m = count_rows(args.supply)
    if data.get("n") != n or data.get("m") != m:
        print(f"refusing to stamp: checkpoint has n={data.get('n')} m={data.get('m')}, inputs have n={n} m={m}")
        return 1
    initial = args.initial_columns or os.path.join(os.path.dirname(os.path.abspath(args.checkpoint)), "initial_columns.json")
    if os.path.exists(initial):
        with open(initial) as f:
            initial_columns = json.load(f)["columns"] or []
        saved = data["columns"][:int(data.get("initial_count", 0))]
        expected = [[c["shift"], c["trips"], c["long"]] for c in initial_columns]
        if len(saved) != len(expected) or any(
                a[0] != b[0] or list(a[1]) != list(b[1]) for a, b in zip(saved, expected)):
            print(f"refusing to stamp: the initial columns in {initial} differ from the checkpoint")
            return 1
        print(f"initial columns match: {len(expected)} columns from {initial}")
    else:
        print(f"initial columns file {initial} not found; checked request and shift counts only")
    data["inputs"] = master.input_fingerprint(args.requests, args.supply, args.settings, args.travel,
                                              args.wait_cap, args.p90_limit, None)
    data["version"] = 2
    tmp = args.checkpoint + ".stamp.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, args.checkpoint)
    master.sync_directory(os.path.dirname(os.path.abspath(args.checkpoint)))
    print(f"stamped {args.checkpoint} with input hashes: " + ", ".join(
        f"{k} {v['sha256'][:12]}" for k, v in data["inputs"].items() if isinstance(v, dict)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
