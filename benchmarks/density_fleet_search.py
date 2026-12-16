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
import shutil
import subprocess
import time
import tomllib
import urllib.request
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


@dataclass(frozen=True)
class Bar:
    """A service bar. completion is a fraction; median_max_seconds None means no median condition."""
    completion_min: float
    p90_max_seconds: float
    median_max_seconds: float | None


DEFAULT_BAR = Bar(BAR_COMPLETION, BAR_P90, BAR_MEDIAN)


def slack_terms(o, bar=DEFAULT_BAR):
    """The terms of the slack; a missing wait (nothing completed) counts as infinitely bad. The median term is left
    out when the bar has no median condition."""
    inf = float("inf")
    terms = {"p90": (o.p90_wait / bar.p90_max_seconds - 1) if o.p90_wait is not None else inf}
    if bar.median_max_seconds is not None:
        terms["median"] = (o.median_wait / bar.median_max_seconds - 1) if o.median_wait is not None else inf
    terms["completion"] = (bar.completion_min - o.completion) / 0.005
    return terms


def slack(o, bar=DEFAULT_BAR):
    terms = slack_terms(o, bar)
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
                      tolerance_cars=TOLERANCE_CARS, tolerance_fraction=TOLERANCE_FRACTION, bar=DEFAULT_BAR):
    """Bracket and bisect on K. evaluate(k) returns an Outcome. Returns the cell's result dictionary."""
    probes = {}  # k -> (outcome, slack, binding)
    order = []

    def probe(k):
        outcome = evaluate(k)
        s, binding = slack(outcome, bar)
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


LEAN_DOWN_FACTORS = (0.9, 0.8, 0.5)
LEAN_UP_FACTORS = (1.1, 1.25)


class SimulationError(RuntimeError):
    """A simulation run of the search failed (for example the OSRM server went down)."""


def tolerance_at(k, tolerance_cars=TOLERANCE_CARS, tolerance_fraction=TOLERANCE_FRACTION):
    return max(tolerance_cars, tolerance_fraction * k)


def search_fleet_size_lean(evaluate, start_k, master_size, *, max_runs=MAX_RUNS, tolerance_cars=TOLERANCE_CARS,
                           tolerance_fraction=TOLERANCE_FRACTION, bar=DEFAULT_BAR):
    """Lean bracket and bisect on K, for a warm start close to K*.

    Probes start_k. While every probe so far is feasible, steps down to 0.9x the lowest probed K, then 0.8x,
    then halves it (0.5x), halving again if needed. While none is feasible, steps up to 1.1x the highest probed
    K, then 1.25x, and 1.25x again if needed. Once one infeasible and one feasible K are known, bisects on whole
    cars until the bracket is within max(tolerance_cars, tolerance_fraction x K), with at most max_runs runs. As in search_fleet_size, K* is the smallest probed K where the isotonic fit of
    the slack is at or below 0, and a feasible K below an infeasible K makes the larger infeasible K the lower
    bound.

    Status:
      searched          bracketed and within the tolerance, or feasible down to K = 1
      run_cap_reached   every probed fleet passed and the cap hit before K = 1 or a failing fleet: no K*
      cap_unconverged   bracketed, but the cap hit before the bracket was within the tolerance; K* is the upper
                        end of the bracket, so the true K* is above lower_infeasible and at most upper_feasible
      supply_starved    the master fleet does not meet the bar
      sim_error         a run failed (evaluate raised SimulationError); no K*
    K* is the smallest probed fleet above the largest failing fleet that meets the bar. After K* is picked,
    K* - tolerance (at least 1) is probed if it has not been probed yet; if it passes, or any smaller fleet
    passed while a larger one failed, non_monotone is true. If evaluate raises SimulationError
    during that check, the check is recorded as not done."""
    probes = {}  # k -> (outcome, slack, binding)
    order = []
    tolerance = lambda k: tolerance_at(k, tolerance_cars, tolerance_fraction)
    error = None

    def probe(k):
        nonlocal error
        if k in probes:
            return
        try:
            outcome = evaluate(k)
        except SimulationError as failure:
            error = str(failure)
            return
        s, binding = slack(outcome, bar)
        probes[k] = (outcome, s, binding)
        order.append(k)

    def bracket():
        infeasible = [k for k, v in probes.items() if v[1] > 0]
        lo = max(infeasible) if infeasible else None
        feasible = [k for k, v in probes.items() if v[1] <= 0 and (lo is None or k > lo)]
        return lo, (min(feasible) if feasible else None)

    probe(max(1, min(int(start_k), master_size)))
    starved = False
    steps = 0
    while error is None and len(order) < max_runs:
        lo, hi = bracket()
        if lo is not None and hi is not None:
            break
        if lo is None:  # everything probed so far is feasible: go down
            low = min(probes)
            if low <= 1:
                break
            factor = LEAN_DOWN_FACTORS[min(steps, len(LEAN_DOWN_FACTORS) - 1)]
            probe(max(1, min(low - 1, math.floor(round(low * factor, 9)))))
        else:           # nothing above lo is feasible: go up
            if lo >= master_size:
                starved = True
                break
            factor = LEAN_UP_FACTORS[min(steps, len(LEAN_UP_FACTORS) - 1)]
            probe(min(master_size, max(lo + 1, math.ceil(round(lo * factor, 9)))))
        steps += 1
    lo, hi = bracket()
    while error is None and lo is not None and hi is not None and hi - lo > tolerance(hi) and len(order) < max_runs:
        middle = (lo + hi) // 2
        if middle in probes:
            break
        probe(middle)
        lo, hi = bracket()
    def fitted_k_star():
        ks = sorted(probes)
        fit = isotonic_nonincreasing([probes[k][1] for k in ks])
        return next((k for k, v in zip(ks, fit) if v <= 0), None)

    bracketed = lo is not None and hi is not None
    check = {"k": None, "feasible": None, "done": False}
    if error is not None:
        status, k_star = "sim_error", None
    elif starved:
        status, k_star = "supply_starved", fitted_k_star()
    elif not bracketed and lo is None and min(probes) == 1 and fitted_k_star() == 1:
        status, k_star = "searched", 1  # feasible down to K = 1
    elif not bracketed:
        # every probed fleet passed, and the cap hit before K = 1 or a failing fleet
        status, k_star = "run_cap_reached", None
    else:
        # K* is the smallest probed fleet above the largest failing fleet that meets the bar
        k_star = hi
        if k_star > 1:
            below = max(1, k_star - int(math.ceil(round(tolerance(k_star), 9))))
            if below < k_star:
                probe(below)
                if below in probes:
                    check = {"k": below, "feasible": probes[below][1] <= 0, "done": True}
        lo, hi = bracket()
        if error is not None:
            status, k_star = "sim_error", None
        elif hi - lo > tolerance(hi):
            status, k_star = "cap_unconverged", hi
        else:
            status, k_star = "searched", hi
    ks = sorted(probes)
    feasible_ks = [k for k in ks if probes[k][1] <= 0]
    infeasible_ks = [k for k in ks if probes[k][1] > 0]
    lo, hi = bracket()
    bracketed = lo is not None and hi is not None
    converged = status == "searched"
    bound = None
    if status == "cap_unconverged":
        bound = f"{lo} < K* <= {hi}"
    elif status == "run_cap_reached":
        bound = f"K* <= {min(probes)}" if probes else None
    elif status == "searched" and bracketed:
        bound = f"{lo} < K* <= {hi}"
    return {
        "status": status,
        "k_star": k_star,
        "k_star_bound": bound,
        "lower_infeasible": lo, "upper_feasible": hi,
        "runs": len(order),
        "converged": converged,
        "supply_starved": starved,
        "run_cap_reached": status == "run_cap_reached",
        "cap_unconverged": status == "cap_unconverged",
        "sim_error": error,
        # the check passes below K*: non-monotone when it is at or below a fleet that failed
        "non_monotone": is_non_monotone(feasible_ks, infeasible_ks)
        or (check["feasible"] is True and lo is not None and check["k"] <= lo),
        "check_below_k_star": check,
        "binding_at_k_star": probes[k_star][2] if k_star is not None and k_star in probes else None,
        "probes": [{"k": k, "slack": probes[k][1], "binding": probes[k][2], "feasible": probes[k][1] <= 0,
                    "completion": probes[k][0].completion, "median_wait": probes[k][0].median_wait,
                    "p90_wait": probes[k][0].p90_wait, **probes[k][0].extra} for k in order],
    }


# --- rate ladder configuration ------------------------------------------------------------------

RATE_LADDER_CONFIG = HERE / "density_ladder_rates_osrm.toml"
OSRM_PROBE_ROUTE = "/route/v1/driving/-97.74,30.27;-97.70,30.30?overview=false"


@dataclass(frozen=True)
class RateLevel:
    requests_per_minute: float
    replicates: int
    warm_start_fleet: int


@dataclass(frozen=True)
class RateLadderConfig:
    path: Path
    window_minutes: float
    levels: tuple
    routing: str
    url: str
    profile: str
    dataset_metadata_path: str
    cache_path: str
    bar: Bar
    tolerance_cars: int
    tolerance_fraction: float
    max_runs_per_level: int

    def multiple(self, requests_per_minute):
        """Ladder multiple of a rate: requests = rate x window minutes, multiple = requests / 1,000."""
        return requests_per_minute * self.window_minutes / 1000

    def level(self, requests_per_minute):
        for level in self.levels:
            if level.requests_per_minute == requests_per_minute:
                return level
        raise KeyError(f"{requests_per_minute:g} requests per minute is not a level of {self.path}")

    def rate_of_multiple(self, multiple):
        return multiple * 1000 / self.window_minutes

    def bar_description(self):
        text = f"completion at least {self.bar.completion_min * 100:g}%, p90 wait at most {self.bar.p90_max_seconds:g} s"
        if self.bar.median_max_seconds is None:
            return text + ", no median condition"
        return text + f", median wait at most {self.bar.median_max_seconds:g} s"


def load_rate_ladder_config(path=RATE_LADDER_CONFIG):
    """Read and check a rate ladder configuration (TOML)."""
    path = Path(path)
    data = tomllib.loads(path.read_text())
    for section in ("ladder", "routing", "bar"):
        if section not in data:
            raise ValueError(f"{path}: missing [{section}]")
    ladder, routing, bar, search = data["ladder"], data["routing"], data["bar"], data.get("search", {})
    levels = tuple(RateLevel(float(level["requests_per_minute"]), int(level.get("replicates", 1)),
                             int(level["warm_start_fleet"])) for level in ladder.get("levels", []))
    if not levels:
        raise ValueError(f"{path}: [ladder] has no [[ladder.levels]]")
    rates = [level.requests_per_minute for level in levels]
    if rates != sorted(set(rates)):
        raise ValueError(f"{path}: levels must be in increasing order of requests_per_minute, without repeats")
    if routing.get("routing") != "osrm":
        raise ValueError(f"{path}: [routing] routing must be \"osrm\"")
    for key in ("url", "dataset_metadata_path", "cache_path"):
        if not routing.get(key):
            raise ValueError(f"{path}: [routing] needs {key}")
    if "completion_min_percent" not in bar or "p90_max_seconds" not in bar:
        raise ValueError(f"{path}: [bar] needs completion_min_percent and p90_max_seconds")
    median = bar.get("median_max_seconds")
    service_bar = Bar(float(bar["completion_min_percent"]) / 100, float(bar["p90_max_seconds"]),
                      None if median is None else float(median))
    return RateLadderConfig(
        path=path, window_minutes=float(ladder.get("window_minutes", 120)), levels=levels,
        routing="osrm", url=str(routing["url"]), profile=str(routing.get("profile", "car")),
        dataset_metadata_path=str(routing["dataset_metadata_path"]), cache_path=str(routing["cache_path"]),
        bar=service_bar, tolerance_cars=int(search.get("tolerance_cars", TOLERANCE_CARS)),
        tolerance_fraction=float(search.get("tolerance_fraction", TOLERANCE_FRACTION)),
        max_runs_per_level=int(search.get("max_runs_per_level", MAX_RUNS)))


def osrm_server_up(url):
    """True when the OSRM server at url answers a route request with code Ok."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + OSRM_PROBE_ROUTE, timeout=10) as response:
            return json.load(response).get("code") == "Ok"
    except Exception:
        return False


def rate_ladder_settings_text(base_settings_text, config, cache_path):
    """density_study_settings.toml with routing switched to osrm and the config's [osrm] block, cache at cache_path."""
    if 'routing = "straight_line"' not in base_settings_text:
        raise ValueError("the base settings are not straight-line")
    text = base_settings_text.replace('routing = "straight_line"', 'routing = "osrm"')
    return text.rstrip("\n") + (f'\n\n[osrm]\nurl = "{config.url}"\nprofile = "{config.profile}"\n'
                                 f'dataset_metadata_path = "{config.dataset_metadata_path}"\ncache_path = "{cache_path}"\n')


def prepare_rate_ladder(config, work_dir, cache_source=None):
    """Check the OSRM server, give the work folder its own private cache copy, and write the OSRM settings there.
    Returns the settings path. Raises SystemExit when the server is down, before anything runs."""
    if not osrm_server_up(config.url):
        raise SystemExit(f"OSRM is not answering at {config.url}; start it first (docs/osrm.md). Nothing was run.")
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    cache = work / "osrm_cache_private.jsonl"
    source = Path(cache_source) if cache_source else Path(config.cache_path)
    if not cache.exists() and source.exists() and source.resolve() != cache.resolve():
        shutil.copyfile(source, cache)
    settings = work / "osrm_settings.toml"
    settings.write_text(rate_ladder_settings_text(SETTINGS.read_text(), config, cache.resolve()))
    return settings


def search_rate_level(binary, ladder_dir, work_dir, config, settings, requests_per_minute, replicate, *,
                      start_k=None, keep_outputs=False):
    """Lean search of one rate level and replicate with the config's bar, tolerance and run cap."""
    level = config.level(requests_per_minute)
    multiple = config.multiple(requests_per_minute)
    level_dir = Path(ladder_dir) / level_name(multiple, replicate)
    work = Path(work_dir) / level_name(multiple, replicate)
    work.mkdir(parents=True, exist_ok=True)
    (work / "probes.jsonl").unlink(missing_ok=True)
    stats = json.loads((level_dir / "build_stats.json").read_text())
    master = len(read_rows(level_dir / "fleet_order.csv")[1])
    start_k = level.warm_start_fleet if start_k is None else start_k
    evaluator = BarEvaluator(binary, level_dir, work, work / "probes.jsonl", settings=settings, keep_outputs=keep_outputs,
                             server_url=config.url)
    began = time.time()
    result = search_fleet_size_lean(evaluator, start_k, master, max_runs=config.max_runs_per_level,
                                    tolerance_cars=config.tolerance_cars, tolerance_fraction=config.tolerance_fraction,
                                    bar=config.bar)
    wall = time.time() - began
    result.update({"requests_per_minute": requests_per_minute, "multiple": multiple, "replicate": replicate,
                   "requests": stats["requests"], "master_cars": master, "start_k": start_k,
                   "warm_start_fleet": level.warm_start_fleet, "wall_seconds": round(wall, 1),
                   "window_start": stats["window_start"], "window_end": stats["window_end"],
                   "requests_per_hour": stats["requests_per_hour"], "routing": config.routing,
                   "bar": asdict(config.bar), "bar_description": config.bar_description(),
                   "config": str(config.path), "config_sha256": sha256_file(config.path),
                   "settings": str(settings), "settings_sha256_file": sha256_file(settings)})
    if result["k_star"] is not None and result["k_star"] in evaluator.output_dirs:
        output = evaluator.output_dirs[result["k_star"]]
        try:
            result["metrics"] = density_metrics.level_metrics(output, level_dir / "requests.csv", stats["window_start"], stats["window_end"])
        except Exception as failure:  # the cell is recorded, not lost to a traceback
            result.update({"status": "sim_error", "k_star": None, "converged": False,
                           "sim_error": f"the metrics at K* could not be computed: {failure!r}"})
    if not keep_outputs:
        for k, output in evaluator.output_dirs.items():
            if k != result["k_star"]:
                for name in ("supply_event_log.csv", "trips.csv", "trip_legs.csv"):
                    (output / name).unlink(missing_ok=True)
    (work / "search.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


# --- real evaluator ----------------------------------------------------------------------------

class BarEvaluator:
    """Runs the simulator for (level, K) and judges the bar. Every probe is appended to log_path as JSON."""

    def __init__(self, binary, level_dir, work_dir, log_path, *, settings=SETTINGS, keep_outputs=False, server_url=None):
        self.binary, self.level_dir, self.work_dir = Path(binary), Path(level_dir), Path(work_dir)
        self.log_path, self.settings, self.keep_outputs = Path(log_path), Path(settings), keep_outputs
        self.server_url = server_url  # when set, the OSRM server is checked before every run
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
        if self.server_url is not None and not osrm_server_up(self.server_url):
            raise SimulationError(f"OSRM is not answering at {self.server_url} before the run at K = {k}")
        try:
            subprocess.run([str(self.binary), "run", "-settings", str(self.settings), "-supply", str(ramped),
                            "-requests", str(self.requests), "-output", str(output), "-progress=false"],
                           check=True, capture_output=True)
        except subprocess.CalledProcessError as failure:
            stderr = failure.stderr.decode(errors="replace") if isinstance(failure.stderr, bytes) else (failure.stderr or "")
            raise SimulationError(f"the run at K = {k} exited with {failure.returncode}: {stderr.strip()[-500:]}") from failure
        except OSError as failure:
            raise SimulationError(f"the run at K = {k} could not start: {failure}") from failure
        wall = time.time() - began
        try:
            return self.read_outcome(k, output, ramped, wall)
        except (OSError, KeyError, ValueError, StopIteration) as failure:
            raise SimulationError(f"the output of the run at K = {k} could not be read: {failure!r}") from failure

    def read_outcome(self, k, output, ramped, wall):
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
    p.add_argument("--config", help="rate ladder configuration (density_ladder_rates_osrm.toml): search its levels on OSRM "
                   "with its bar, tolerance, run cap and warm-start fleets")
    p.add_argument("--rates-per-minute", type=float, nargs="+", help="with --config: the levels to search (default: all)")
    p.add_argument("--cache-source", help="with --config: route cache to copy into the work folder's private cache "
                   "(default: the config's cache_path, when it exists)")
    p.add_argument("--stopped", type=float, nargs="+", metavar="MULTIPLE", help="record these levels as stopped for runtime (needs --reason)")
    p.add_argument("--reason", help="why the --stopped levels were not searched")
    p.add_argument("--summarize", action="store_true", help="only write the results CSV from the search.json files under --work")
    p.add_argument("--csv", help="results CSV path (with --summarize, or after a search)")
    a = p.parse_args()
    if a.config:
        if a.summarize or a.stopped:
            p.error("--config cannot be combined with --summarize or --stopped")
        if not (a.binary and a.ladder):
            p.error("--config needs --binary and --ladder")
        config = load_rate_ladder_config(a.config)
        settings = prepare_rate_ladder(config, a.work, a.cache_source)
        for rate in a.rates_per_minute or [level.requests_per_minute for level in config.levels]:
            result = search_rate_level(a.binary, a.ladder, a.work, config, settings, rate, a.replicate,
                                       keep_outputs=a.keep_outputs)
            star = next((probe for probe in result["probes"] if probe["k"] == result["k_star"]), None)
            rates = "" if star is None else (f", completion {100 * star['completion']:.3f}%, "
                                             f"cancellation {100 * star['canceled'] / result['requests']:.3f}%")
            print(f"{rate:g} requests per minute (multiple {result['multiple']:g}) replicate {a.replicate}: "
                  f"K* {result['k_star']} of {result['master_cars']} cars{rates}, {result['runs']} runs, "
                  f"{result['wall_seconds']} s, converged {result['converged']}, status {result['status']}", flush=True)
        return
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
