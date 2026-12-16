#!/usr/bin/env python3
"""Run the replicate fleet searches of the density study (design section 2.3) one cell at a time, with a runtime guard.

A cell is one (multiple, replicate) pair. Replicate 0 already exists, so this runs replicates 1 and up:
8 replicates at 1/8x, 4 at 1/4x and 3 at 1/2x and above (replicates 0 to 7, 0 to 3, 0 to 2).

  * Cells run strictly one after another, cheapest level first, so the 4x and 8x cells never overlap
    with each other or with anything else this script starts.
  * Each replicate starts from the replicate-0 K* per request of its level, times its own request count. With
    --first-replicate 0 and --replicates-per-level 3 the same plan runs a fresh ladder (the synthetic city), using the
    reference folder only for the start fleets and the expected times. At 1x on Austin that is K = 318, so the first
    probe of every 1x replicate is also the noise calibration (the spread of median, p90 and completion at one fixed
    fleet, see density_aggregate.py).
  * Before each cell the guard projects the total: elapsed time, plus the replicate-0 wall time of every
    cell not yet run, scaled by the observed ratio of actual to expected time so far (never below 1, and used only
    after 60 s of expected work are done).
    If the projection passes the budget, the script stops and lists what is done and what is left.

    python3 benchmarks/density_replicate_run.py --binary rhs --ladder LADDER --work WORK --reference REPLICATE0_WORK \\
        --budget-seconds 7200
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import density_fleet_search as search

REPLICATES_BY_MULTIPLE = {0.125: 8, 0.25: 4, 0.5: 3, 1.0: 3, 2.0: 3, 4.0: 3, 8.0: 3}


def plan_cells(replicates_by_multiple=None, first_replicate=1):
    """[(multiple, replicate)] from first_replicate up to the level's count, cheapest level first, replicate order inside a level."""
    counts = replicates_by_multiple or REPLICATES_BY_MULTIPLE
    return [(m, r) for m in sorted(counts) for r in range(first_replicate, counts[m])]


MINIMUM_EXPECTED_SECONDS = 60.0


def projected_total(elapsed, expected_remaining, expected_done=0.0, actual_done=0.0):
    """Elapsed seconds plus the expected remaining seconds, scaled by actual / expected so far (at least 1). The ratio is
    used only once at least MINIMUM_EXPECTED_SECONDS of expected work are done, because a ratio from sub-second cells is noise."""
    ratio = max(1.0, actual_done / expected_done) if expected_done >= MINIMUM_EXPECTED_SECONDS else 1.0
    return elapsed + expected_remaining * ratio


def run_plan(cells, expected_seconds, run_cell, budget_seconds, clock=time.time, log=print):
    """Run cells in order. expected_seconds[(m, r)] is the cell's expected wall time. Returns (done, left, projections)."""
    began = clock()
    done, projections = [], []
    expected_done = actual_done = 0.0
    for index, cell in enumerate(cells):
        elapsed = clock() - began
        remaining = sum(expected_seconds[c] for c in cells[index:])
        projection = projected_total(elapsed, remaining, expected_done, actual_done)
        projections.append(round(projection, 1))
        log(f"projected total {projection:.0f} s of {budget_seconds:.0f} s before multiple {cell[0]:g} replicate {cell[1]}")
        if projection > budget_seconds:
            log(f"STOP: projected total passes the budget; {len(cells) - index} cells left")
            return done, cells[index:], projections
        cell_began = clock()
        run_cell(*cell)
        actual_done += clock() - cell_began
        expected_done += expected_seconds[cell]
        done.append(cell)
    return done, [], projections


def reference_wall_seconds(reference_work):
    """{multiple: replicate-0 wall seconds} and {multiple: replicate-0 K* per request} from the replicate-0 search.json files."""
    walls, per_request = {}, {}
    for path in Path(reference_work).glob("multiple_*_replicate_0/search.json"):
        r = json.loads(path.read_text())
        if r.get("k_star"):
            walls[float(r["multiple"])] = float(r["wall_seconds"])
            per_request[float(r["multiple"])] = r["k_star"] / r["requests"]
    return walls, per_request


def rate_ladder_cells(config, rates=None):
    """[(requests_per_minute, replicate)] for the config's levels and replicate counts, lowest rate first."""
    chosen = set(rates) if rates else None
    return [(level.requests_per_minute, replicate) for level in config.levels
            if chosen is None or level.requests_per_minute in chosen for replicate in range(level.replicates)]


def run_rate_ladder(a, parser):
    """Run the config's cells one after another; each level and replicate starts from its level's warm-start fleet."""
    if not (a.binary and a.ladder):
        parser.error("--config needs --binary and --ladder")
    config = search.load_rate_ladder_config(a.config)
    settings = search.prepare_rate_ladder(config, a.work, a.cache_source)
    cells = rate_ladder_cells(config, a.rates_per_minute)
    print(f"{len(cells)} cells on OSRM; bar: {config.bar_description()}", flush=True)

    def run_cell(rate, replicate):
        result = search.search_rate_level(a.binary, a.ladder, a.work, config, settings, rate, replicate,
                                          keep_outputs=a.keep_outputs)
        star = next((probe for probe in result["probes"] if probe["k"] == result["k_star"]), None)
        rates = "" if star is None else (f", completion {100 * star['completion']:.3f}%, "
                                         f"cancellation {100 * star['canceled'] / result['requests']:.3f}%")
        print(f"{rate:g} requests per minute replicate {replicate}: K* {result['k_star']} of {result['master_cars']}{rates}, "
              f"{result['runs']} runs, {result['wall_seconds']} s, converged {result['converged']}, status {result['status']}",
              flush=True)

    expected = {cell: 0.0 for cell in cells}
    done, left, projections = run_plan(cells, expected, run_cell, a.budget_seconds, log=lambda m: print(m, flush=True))
    Path(a.work, "run_plan.json").write_text(json.dumps({"config": a.config, "done": done, "left": left,
                                                         "projections": projections, "budget_seconds": a.budget_seconds},
                                                        indent=1) + "\n")
    print(f"done {len(done)} cells, left {len(left)}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--binary")
    p.add_argument("--ladder", required=True, help="folder of replicate levels from build_density_ladder.py")
    p.add_argument("--work", required=True)
    p.add_argument("--reference", help="the replicate-0 work folder (search.json per level)")
    p.add_argument("--budget-seconds", type=float, default=7200)
    p.add_argument("--keep-outputs", action="store_true")
    p.add_argument("--replicates-per-level", type=int, help="the same replicate count at every level (default: the design counts 8, 4, 3, ...)")
    p.add_argument("--first-replicate", type=int, default=1, help="1 skips replicate 0 (already searched); 0 runs it too")
    p.add_argument("--multiples", type=float, nargs="+", help="levels to run (default: all seven, 1/8x to 8x)")
    p.add_argument("--start-cars-per-request", nargs="*", default=[], metavar="MULTIPLE=VALUE",
                   help="start fleet per request for a level, instead of the reference level's K* per request")
    p.add_argument("--expected-scale", type=float, default=1.0, help="multiply the expected seconds per cell (reference wall times)")
    p.add_argument("--config", help="rate ladder configuration (density_ladder_rates_osrm.toml): run its levels and replicates on "
                   "OSRM with its bar, tolerance, run cap and warm-start fleets; --reference is not needed")
    p.add_argument("--rates-per-minute", type=float, nargs="+", help="with --config: the levels to run (default: all)")
    p.add_argument("--cache-source", help="with --config: route cache to copy into the work folder's private cache")
    a = p.parse_args()
    if a.config:
        run_rate_ladder(a, p)
        return
    if not (a.binary and a.ladder and a.reference):
        p.error("--binary, --ladder and --reference are required without --config")
    walls, per_request = reference_wall_seconds(a.reference)
    counts = dict(REPLICATES_BY_MULTIPLE)
    if a.replicates_per_level:
        counts = {m: a.replicates_per_level for m in counts}
    if a.multiples:
        counts = {m: n for m, n in counts.items() if m in set(a.multiples)}
    cells = plan_cells(counts, a.first_replicate)
    per_request.update({float(x.split("=")[0]): float(x.split("=")[1]) for x in a.start_cars_per_request})
    expected = {c: walls[c[0]] * a.expected_scale for c in cells}
    print(f"{len(cells)} cells, expected {sum(expected.values()):.0f} s of search from the replicate-0 wall times", flush=True)

    def run_cell(multiple, replicate):
        level = Path(a.ladder) / search.level_name(multiple, replicate)
        requests = len(search.read_rows(level / "requests.csv")[1])
        result = search.search_level(a.binary, a.ladder, a.work, multiple, replicate, max(1, round(per_request[multiple] * requests)),
                                     keep_outputs=a.keep_outputs)
        print(f"multiple {multiple:g} replicate {replicate}: K* {result['k_star']} of {result['master_cars']}, {result['runs']} runs, "
              f"{result['wall_seconds']} s, converged {result['converged']}, starved {result['supply_starved']}", flush=True)

    done, left, projections = run_plan(cells, expected, run_cell, a.budget_seconds, log=lambda m: print(m, flush=True))
    Path(a.work, "run_plan.json").write_text(json.dumps({"done": done, "left": left, "projections": projections,
                                                         "budget_seconds": a.budget_seconds}, indent=1) + "\n")
    print(f"done {len(done)} cells, left {len(left)}", flush=True)


if __name__ == "__main__":
    main()
