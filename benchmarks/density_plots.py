#!/usr/bin/env python3
"""The six density-study plots (design section 3), as small PNGs. x is the demand multiple on a log2 axis.

  1 utilization_vs_density            utilization at the bar, one dot per replicate, line = level mean, fitted logistic
  2 empty_share_vs_density            empty-distance share and its pickup part
  3 cars_per_1000_requests_per_hour   log-log, fitted power plus floor, flat reference "fleet scaled in proportion to demand"
  4 marginal_benefit_per_doubling     utilization gain and cars saved per doubling, from the fitted curves
  5 kilometres_and_trips              kilometres per trip (empty and occupied, stacked) and trips per vehicle-hour
  6 diagnostics                       K* as a share of the supply master, and which bar term bound at K*

Fitted curves are dashed and shaded beyond 8x, where the data end. A level the fit leaves out (1/8x, where K* is
censored in some replicates) is drawn hollow and is not in the line. Descriptive only; no significance claims.

    python3 benchmarks/density_plots.py --replicates-csv density_replicate_results.csv --fits density_fits.json --out plots
"""
from __future__ import annotations

import argparse
import math
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

import density_fits as fits  # noqa: E402

SIZE, DPI = (5.2, 3.4), 80
NAMES = ["utilization_vs_density", "empty_share_vs_density", "cars_per_1000_requests_per_hour", "marginal_benefit_per_doubling",
         "kilometres_and_trips", "diagnostics"]
LIMIT = fits.DATA_LIMIT_MULTIPLE
LEVEL_LABELS = {0.125: "1/8×", 0.25: "1/4×", 0.5: "1/2×"}


def label(m):
    return LEVEL_LABELS.get(m, f"{m:g}×")


def in_scope(rows):
    """Drop levels that were never searched (16x and 32x, stopped for runtime in phase 2)."""
    searched = {r["multiple"] for r in rows if r.get("k_star") or r.get("status") != "stopped_for_runtime"}
    return [r for r in rows if r["multiple"] in searched]


def reached(rows):
    return [r for r in rows if r.get("k_star")]


def levels_of(rows):
    return sorted({r["multiple"] for r in rows})


def level_means(rows, key, excluded=()):
    rows = [r for r in rows if r["multiple"] not in excluded]
    xs, ys = [], []
    for m in levels_of(rows):
        v = [r[key] for r in reached(rows) if r["multiple"] == m and r.get(key) is not None]
        if v:
            xs.append(m)
            ys.append(float(np.mean(v)))
    return xs, ys


def level_mean(rows, key, multiple):
    v = [r[key] for r in reached(rows) if r["multiple"] == multiple and r.get(key) is not None]
    return float(np.mean(v)) if v else 0.0


def style(ax, rows, title, ylabel, extra=2):
    ax.set_xscale("log", base=2)
    ms = levels_of(rows)
    ax.set_xticks(ms)
    ax.set_xticklabels([label(m) for m in ms])
    ax.minorticks_off()
    ax.set_xlabel("demand multiple (1× = 500 requests/h)")
    ax.set_ylabel(ylabel)
    ax.set_title(title, fontsize=9)
    ax.grid(alpha=0.25)


def shade_extrapolated(ax, upper):
    ax.axvspan(LIMIT, upper, color="grey", alpha=0.12, lw=0, label="beyond the data (past 8×)")


def scatter_and_mean(ax, rows, key, color, name, excluded=()):
    r = [x for x in reached(rows) if x.get(key) is not None]
    used = [x for x in r if x["multiple"] not in excluded]
    left_out = [x for x in r if x["multiple"] in excluded]
    ax.scatter([x["multiple"] for x in used], [x[key] for x in used], s=14, alpha=0.55, color=color, label=f"{name} (one dot per replicate)")
    if left_out:
        ax.scatter([x["multiple"] for x in left_out], [x[key] for x in left_out], s=16, facecolors="none", edgecolors=color,
                   label="censored level, left out of fit and line")
    xs, ys = level_means(rows, key, excluded)
    ax.plot(xs, ys, color=color, lw=1.2)


def save(fig, out, name):
    fig.tight_layout()
    path = Path(out) / f"{name}.png"
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path


def extended(rows, upper=32.0, excluded=()):
    return np.geomspace(min(m for m in levels_of(rows) if m not in excluded), upper, 200)


def plot_utilization(rows, result, out, excluded=()):
    fig, ax = plt.subplots(figsize=SIZE)
    scatter_and_mean(ax, rows, "full_utilization", "tab:blue", "utilization", excluded)
    p = result["logistic"]
    m = extended(rows, excluded=excluded)
    ax.plot(m, fits.logistic(np.log2(m), *[p[n]["fit"] for n in ("u_lo", "u_hi", "x0", "s")]), "--", color="black", lw=1, label="logistic fit (shaded past 8×)")
    shade_extrapolated(ax, 32)
    style(ax, rows, "Utilization at the service bar", "time utilization")
    ax.legend(fontsize=6, loc="upper left")
    return save(fig, out, NAMES[0])


def plot_empty(rows, out, excluded=()):
    fig, ax = plt.subplots(figsize=SIZE)
    scatter_and_mean(ax, rows, "full_empty_share", "tab:red", "empty-distance share", excluded)
    scatter_and_mean(ax, rows, "full_pickup_share", "tab:orange", "pickup part", excluded)
    style(ax, rows, "Empty distance share and its pickup part", "share of vehicle distance")
    ax.legend(fontsize=6)
    return save(fig, out, NAMES[1])


def plot_cars(rows, result, out, excluded=()):
    fig, ax = plt.subplots(figsize=SIZE)
    scatter_and_mean(ax, rows, "full_cars_per_1000_requests_per_hour", "tab:green", "cars per 1,000 requests/h", excluded)
    p = result["power_floor"]
    m = extended(rows, excluded=excluded)
    ax.plot(m, fits.power_floor(m, *[p[n]["fit"] for n in ("c_inf", "a", "b")]), "--", color="black", lw=1, label="c_inf + a·m^-b fit")
    xs, ys = level_means(rows, "full_cars_per_1000_requests_per_hour", excluded)
    ax.axhline(ys[xs.index(1.0)] if 1.0 in xs else ys[0], color="grey", ls=":", lw=1, label="flat: fleet scaled in proportion to demand (level at 1×)")
    ax.set_yscale("log")
    shade_extrapolated(ax, 32)
    style(ax, rows, "Cars needed per 1,000 requests/h", "cars per 1,000 requests/h (log)")
    ax.legend(fontsize=6)
    return save(fig, out, NAMES[2])


def plot_marginal(rows, result, out):
    fig, (a, b) = plt.subplots(1, 2, figsize=(SIZE[0] * 1.5, SIZE[1]))
    x = np.linspace(math.log2(result.get("lowest_multiple_in_fit", 0.125)), 5, 200)
    lp = result["logistic"]
    params = [lp[n]["fit"] for n in ("u_lo", "u_hi", "x0", "s")]
    a.plot(2.0 ** x, 100 * (fits.logistic(x + 1, *params) - fits.logistic(x, *params)), color="tab:blue")
    a.axhline(100 * fits.UTILIZATION_KNEE, color="grey", ls=":", lw=1, label="knee threshold: 1 percentage point")
    a.legend(fontsize=6)
    pp = result["power_floor"]
    cp = [pp[n]["fit"] for n in ("c_inf", "a", "b")]
    saved = fits.power_floor(2.0 ** x, *cp) - fits.power_floor(2.0 ** (x + 1), *cp)
    b.plot(2.0 ** x, saved, color="tab:green")
    b.axhline(fits.CARS_KNEE_FRACTION * (fits.power_floor(1.0, *cp) - fits.power_floor(LIMIT, *cp)), color="grey", ls=":", lw=1,
              label="knee threshold: 5% of the 1× to 8× change")
    b.legend(fontsize=6)
    for ax, title, ylabel in ((a, "Utilization gain per doubling", "percentage points"), (b, "Cars saved per doubling", "cars per 1,000 requests/h")):
        shade_extrapolated(ax, 2.0 ** 5)
        style(ax, rows + [{"multiple": 16.0}, {"multiple": 32.0}], title, ylabel)
    return save(fig, out, NAMES[3])


def plot_kilometres(rows, out, excluded=()):
    fig, (a, b) = plt.subplots(1, 2, figsize=(SIZE[0] * 1.5, SIZE[1]))
    ms = [m for m in levels_of(rows) if m not in excluded]
    empty = [level_mean(rows, "full_empty_kilometres_per_trip", m) for m in ms]
    occupied = [level_mean(rows, "full_occupied_kilometres_per_trip", m) for m in ms]
    pos = np.arange(len(ms))
    a.bar(pos, occupied, color="tab:blue", label="occupied")
    a.bar(pos, empty, bottom=occupied, color="tab:red", label="empty")
    a.set_xticks(pos)
    a.set_xticklabels([label(m) for m in ms])
    a.set_xlabel("demand multiple")
    a.set_ylabel("kilometres per completed trip")
    a.set_title("Vehicle kilometres per trip", fontsize=9)
    a.legend(fontsize=6)
    scatter_and_mean(b, rows, "full_trips_per_vehicle_hour", "tab:purple", "trips per vehicle-hour", excluded)
    style(b, rows, "Trips per vehicle-hour", "trips per vehicle-hour")
    return save(fig, out, NAMES[4])


def plot_diagnostics(rows, out, excluded=()):
    fig, (a, b) = plt.subplots(1, 2, figsize=(SIZE[0] * 1.5, SIZE[1]))
    scatter_and_mean(a, rows, "k_star_share_of_master", "tab:brown", "K* / master", ())
    a.set_ylim(0, 1)
    style(a, rows, "K* as a share of the supply master", "share")
    ms = levels_of(rows)
    terms = ["p90", "median", "completion"]
    colors = {"p90": "tab:blue", "median": "tab:orange", "completion": "tab:red", "not reached": "lightgrey"}
    bottoms = np.zeros(len(ms))
    for term in terms + ["not reached"]:
        counts = []
        for m in ms:
            at = [r for r in rows if r["multiple"] == m]
            counts.append(sum(1 for r in at if (r["binding_at_k_star"] if r.get("k_star") else "not reached") == term))
        a2 = np.array(counts, float)
        b.bar(np.arange(len(ms)), a2, bottom=bottoms, color=colors[term], label=term)
        bottoms += a2
    b.set_xticks(np.arange(len(ms)))
    b.set_xticklabels([label(m) for m in ms])
    b.set_xlim(-0.6, max(1, len(ms)) - 0.4)
    b.set_xlabel("demand multiple")
    b.set_ylabel("replicates")
    b.set_title("Bar term binding at K*", fontsize=9)
    b.legend(fontsize=6)
    return save(fig, out, NAMES[5])


def make_all(rows, result, out):
    Path(out).mkdir(parents=True, exist_ok=True)
    rows = in_scope(rows)
    excluded = tuple(result.get("excluded_multiples", ()))
    return [plot_utilization(rows, result, out, excluded), plot_empty(rows, out, excluded), plot_cars(rows, result, out, excluded),
            plot_marginal(rows, result, out), plot_kilometres(rows, out, excluded), plot_diagnostics(rows, out)]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--replicates-csv", required=True)
    p.add_argument("--fits", required=True)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    rows = fits.load_replicate_csv(a.replicates_csv)
    for path in make_all(rows, json.loads(Path(a.fits).read_text()), a.out):
        print(path)


if __name__ == "__main__":
    main()
