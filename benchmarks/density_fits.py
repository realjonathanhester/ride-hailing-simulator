#!/usr/bin/env python3
"""Descriptive curve fits for the density study (design section 4, item B4). No significance claims.

  utilization  u(x) = u_lo + (u_hi - u_lo) / (1 + exp(-(x - x0) / s)),  x = log2 m   (logistic in log2 density)
  cars         c(m) = c_inf + a * m^(-b)       cars per 1,000 requests/h, power plus floor (b near 0.5 is only a prior)

One point per replicate at each level (the replicate's K* run, full-run metrics). Replicates that never met the
bar have no point (their K* is censored above the master). A level where some replicates are censored is a biased
subset of its draws (the easier ones), so the primary fit leaves that whole level out (exclude_multiples; 1/8x in the
study) and a sensitivity fit keeps it. Bootstrap over replicates: at each level the replicates are resampled with replacement, both
curves are refit, and the 2.5 and 97.5 percentiles are reported as a range, not a test.

Two descriptive points on each fitted curve, both flagged "extrapolated" when beyond the 8x data limit:
  knee   utilization: past the steepest doubling, the first density where one more doubling adds under 1 percentage
         point. Cars: the first density where one more doubling saves under 5% of the fitted change from 1x to 8x
         (the design says 1x to 32x; 16x and 32x are not in this phase).
  ninety_percent  the density where the fitted curve has covered 90% of the way from its value at the lowest level
         used in the fit (1/4x when 1/8x is left out) to its asymptote. An asymptote that is not yet 90% reached by 8x is an extrapolation.
"""
from __future__ import annotations

import json
import math
import random
import warnings

import numpy as np
from scipy.optimize import curve_fit

DATA_LIMIT_MULTIPLE = 8.0
UTILIZATION_KNEE = 0.01
CARS_KNEE_FRACTION = 0.05
SCAN = np.arange(-6.0, 20.0, 0.01)  # log2 multiples scanned for knee and ninety percent points


def logistic(x, u_lo, u_hi, x0, s):
    return u_lo + (u_hi - u_lo) / (1.0 + np.exp(-(np.asarray(x, dtype=float) - x0) / s))


def power_floor(m, c_inf, a, b):
    return c_inf + a * np.power(np.asarray(m, dtype=float), -b)


def fit_logistic(x, u):
    x, u = np.asarray(x, float), np.asarray(u, float)
    p0 = [float(u.min()), float(u.max()) + 0.05, float(np.median(x)), 1.0]
    bounds = ([0.0, 0.0, -10.0, 0.05], [1.0, 1.0, 25.0, 10.0])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        params, _ = curve_fit(logistic, x, u, p0=p0, bounds=bounds, maxfev=20000)
    return [float(v) for v in params]


def fit_power_floor(m, c):
    m, c = np.asarray(m, float), np.asarray(c, float)
    p0 = [float(c.min()) * 0.8, float(c.max() - c.min()) + 1.0, 0.5]
    bounds = ([0.0, 0.0, 0.01], [float(c.min()), 1e7, 4.0])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        params, _ = curve_fit(power_floor, m, c, p0=p0, bounds=bounds, maxfev=20000)
    return [float(v) for v in params]


def points(rows, key, exclude_multiples=()):
    """(multiples, values) with one entry per replicate that has a K* and a value for key, leaving out some levels."""
    pairs = [(r["multiple"], r[key]) for r in rows
             if r.get(key) is not None and r.get("k_star") and r["multiple"] not in exclude_multiples]
    return np.array([p[0] for p in pairs]), np.array([p[1] for p in pairs])


def utilization_points(logistic_params, start_multiple=0.125):
    u_lo, u_hi, x0, s = logistic_params
    gain = logistic(SCAN + 1.0, *logistic_params) - logistic(SCAN, *logistic_params)
    steepest = int(np.argmax(gain))
    after = np.nonzero(gain[steepest:] < UTILIZATION_KNEE)[0]
    knee = float(SCAN[steepest + after[0]]) if len(after) else None
    start = float(logistic(math.log2(start_multiple), *logistic_params))
    target = start + 0.9 * (u_hi - start)
    reach = np.nonzero(logistic(SCAN, *logistic_params) >= target)[0]
    return knee, float(SCAN[reach[0]]) if len(reach) else None


def cars_points(power_params, start_multiple=0.125):
    c_inf = power_params[0]
    curve = power_floor(2.0 ** SCAN, *power_params)
    saving = curve - power_floor(2.0 ** (SCAN + 1.0), *power_params)
    total = float(power_floor(1.0, *power_params) - power_floor(DATA_LIMIT_MULTIPLE, *power_params))
    below = np.nonzero(saving < CARS_KNEE_FRACTION * total)[0]
    knee = float(SCAN[below[0]]) if len(below) else None
    start = float(power_floor(start_multiple, *power_params))
    target = c_inf + 0.1 * (start - c_inf)
    reach = np.nonzero(curve <= target)[0]
    return knee, float(SCAN[reach[0]]) if len(reach) else None


def describe(x):
    """Multiple, and the extrapolation flag, for a log2 position (None stays None)."""
    if x is None:
        return {"multiple": None, "log2_multiple": None, "extrapolated_beyond_8x": None}
    return {"multiple": round(2.0 ** x, 3), "log2_multiple": round(x, 3), "extrapolated_beyond_8x": bool(2.0 ** x > DATA_LIMIT_MULTIPLE + 1e-9)}


def fit_all(rows, utilization_key="full_utilization", cars_key="full_cars_per_1000_requests_per_hour", exclude_multiples=()):
    m_u, u = points(rows, utilization_key, exclude_multiples)
    m_c, c = points(rows, cars_key, exclude_multiples)
    lp = fit_logistic(np.log2(m_u), u)
    pp = fit_power_floor(m_c, c)
    u_knee, u_ninety = utilization_points(lp, float(m_u.min()))
    c_knee, c_ninety = cars_points(pp, float(m_c.min()))
    return {"logistic": dict(zip(["u_lo", "u_hi", "x0", "s"], lp)), "power_floor": dict(zip(["c_inf", "a", "b"], pp)),
            "utilization_knee": u_knee, "utilization_ninety": u_ninety, "cars_knee": c_knee, "cars_ninety": c_ninety,
            "points": {"utilization": len(u), "cars": len(c)}, "lowest_multiple": float(m_u.min())}


def percentile_range(values, low=2.5, high=97.5):
    clean = sorted(v for v in values if v is not None)
    if not clean:
        return None
    return [float(np.percentile(clean, low)), float(np.percentile(clean, high))]


def bootstrap(rows, draws=1000, seed=20161001, **keys):
    """Resample replicates within each level, refit, collect parameters and points. Returns summary ranges."""
    rng = random.Random(seed)
    by_level = {}
    for r in rows:
        if r.get("k_star") and r["multiple"] not in keys.get("exclude_multiples", ()):
            by_level.setdefault(r["multiple"], []).append(r)
    collected, failures = [], 0
    for _ in range(draws):
        sample = [rng.choice(group) for group in by_level.values() for _ in group]
        try:
            collected.append(fit_all(sample, **keys))
        except (RuntimeError, ValueError):
            failures += 1
    return collected, failures


def summarize(rows, draws=1000, seed=20161001, **keys):
    """Fit on all points, bootstrap, and return the JSON-ready result with ranges and extrapolation flags."""
    fit = fit_all(rows, **keys)
    boots, failures = bootstrap(rows, draws, seed, **keys)
    result = {"method": "descriptive fits; bootstrap resamples replicates within each level; ranges are 2.5 and 97.5 percentiles, "
                        "not significance tests", "draws": draws, "seed": seed, "failed_refits": failures,
              "data_limit_multiple": DATA_LIMIT_MULTIPLE, "points": fit["points"],
              "excluded_multiples": list(keys.get("exclude_multiples", ())), "lowest_multiple_in_fit": fit["lowest_multiple"]}
    for group, names in (("logistic", ["u_lo", "u_hi", "x0", "s"]), ("power_floor", ["c_inf", "a", "b"])):
        result[group] = {n: {"fit": fit[group][n], "bootstrap_range": percentile_range([b[group][n] for b in boots])} for n in names}
    for key in ("utilization_knee", "utilization_ninety", "cars_knee", "cars_ninety"):
        result[key] = {**describe(fit[key]), "bootstrap_range_log2_multiple": percentile_range([b[key] for b in boots]),
                       "bootstrap_range_multiple": (lambda r: None if r is None else [round(2.0 ** v, 3) for v in r])(
                           percentile_range([b[key] for b in boots])),
                       "bootstrap_draws_without_a_point": sum(1 for b in boots if b[key] is None)}
    lp = [fit["logistic"][n] for n in ("u_lo", "u_hi", "x0", "s")]
    pp = [fit["power_floor"][n] for n in ("c_inf", "a", "b")]

    def covered(value, start, asymptote):
        return float((value - start) / (asymptote - start)) if asymptote != start else None
    start = fit["lowest_multiple"]
    u_start, c_start = float(logistic(math.log2(start), *lp)), float(power_floor(start, *pp))
    result["asymptote_check"] = {
        "utilization_lower_asymptote_u_lo": lp[0], "utilization_at_lowest_multiple": u_start,
        "utilization_upper_asymptote_u_hi": lp[1], "utilization_fit_at_8x": float(logistic(3.0, *lp)),
        "utilization_fraction_of_lowest_to_u_hi_covered_by_8x": covered(float(logistic(3.0, *lp)), u_start, lp[1]),
        "cars_asymptote_c_inf": pp[0], "cars_at_lowest_multiple": c_start, "cars_fit_at_8x": float(power_floor(DATA_LIMIT_MULTIPLE, *pp)),
        "cars_fraction_of_lowest_to_c_inf_covered_by_8x": covered(float(power_floor(DATA_LIMIT_MULTIPLE, *pp)), c_start, pp[0]),
        "note": "u_hi and c_inf are asymptotes beyond any finite density; the fractions say how much of the span from the lowest fitted level to the "
                "asymptote the fitted curve has covered by 8x. A fraction under 0.9 means the 90% point is extrapolated beyond the data"}
    return result


TEXT_COLUMNS = {"status", "binding_at_k_star", "request_stream", "supply_stream"}


def load_replicate_csv(path):
    """The per-replicate CSV as dicts with numbers as floats (k_star None when the replicate never met the bar)."""
    import csv
    with open(path, newline="") as f:
        rows = [{k: (v if k in TEXT_COLUMNS or k.endswith("sha256") or v in ("", None) else float(v)) for k, v in r.items()}
                for r in csv.DictReader(f)]
    for r in rows:
        r["k_star"] = r["k_star"] or None
        for k, v in r.items():
            if v == "":
                r[k] = None
    return rows


def main():
    import argparse
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--replicates-csv", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--draws", type=int, default=1000)
    p.add_argument("--exclude-multiples", type=float, nargs="*", default=[], help="levels left out of the fit")
    a = p.parse_args()
    with open(a.out, "w") as f:
        json.dump(summarize(load_replicate_csv(a.replicates_csv), a.draws, exclude_multiples=tuple(a.exclude_multiples)), f, indent=1)
        f.write("\n")


if __name__ == "__main__":
    main()
