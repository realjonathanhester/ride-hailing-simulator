#!/usr/bin/env python3
"""Plots of the supply-response curves (density_supply_response.csv). Descriptive only.

One PNG per metric and horizontal axis, in two sets:

  against_k_over_k_star      the grid K / K*, each replicate's own K*
  against_cars_per_request   K / requests

Each panel is one demand level (1/4x, 1x, 4x): the line is the mean over the 3 replicates at each grid point and the
band is the replicate min-max. Completion and cancellation are shown as rates (% of requests), never as counts. The
service bar (completion >= 99.5%, median wait <= 224 s, p90 wait <= 550 s) is a dashed line on the panels it applies
to, and K / K* = 1 is a dotted vertical line. Each PNG is kept small (under 120 KB).

    python3 benchmarks/density_supply_response_plots.py --csv density_supply_response.csv --out plots
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

METRICS = [("completion_percent", "completion %"), ("cancellation_percent", "cancellation %"),
           ("median_wait", "median wait (s)"), ("p90_wait", "p90 wait (s)"),
           ("utilization", "time utilization"), ("empty_share", "empty share of distance"),
           ("kilometres_per_trip", "kilometres per trip"), ("trips_per_vehicle_hour", "trips per vehicle-hour")]
BARS = {("full", "completion_percent"): (99.5, "bar 99.5%"), ("steady", "completion_percent"): (99.5, "bar 99.5%"),
        ("full", "median_wait"): (224.0, "bar 224 s"), ("steady", "median_wait"): (224.0, "bar 224 s"),
        ("full", "p90_wait"): (550.0, "bar 550 s"), ("steady", "p90_wait"): (550.0, "bar 550 s")}
AXES = {"against_k_over_k_star": ("k_over_k_star", "K / K* (K* = the replicate's own smallest fleet at the bar)"),
        "against_cars_per_request": ("cars_per_request", "cars per request")}
LEVEL_LABELS = {0.25: "1/4×", 1.0: "1×", 4.0: "4×"}
COLORS = {0.25: "tab:green", 1.0: "tab:blue", 4.0: "tab:red"}
DPI = 80


def load_csv(path):
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            out = {}
            for k, v in r.items():
                if v in ("", None):
                    out[k] = None
                elif v in ("True", "False"):
                    out[k] = v == "True"
                else:
                    try:
                        out[k] = float(v)
                    except ValueError:
                        out[k] = v
            rows.append(out)
    return rows


def summarize(rows, multiple, grid_ratio, x_key, y_key):
    """(x, mean, low, high) over the replicates of one level at one grid point; None when no replicate has a value."""
    at = [r for r in rows if r["multiple"] == multiple and r["grid_ratio"] == grid_ratio and r.get(y_key) is not None]
    if not at:
        return None
    ys = [r[y_key] for r in at]
    return sum(r[x_key] for r in at) / len(at), sum(ys) / len(ys), min(ys), max(ys)


def plot_metric(rows, window, metric, label, axis_name, out):
    x_key, x_label = AXES[axis_name]
    y_key = f"{window}_{metric}"
    levels = sorted({r["multiple"] for r in rows})
    fig, axes = plt.subplots(1, len(levels), figsize=(3.0 * len(levels), 3.0), squeeze=False)
    for index, (ax, m) in enumerate(zip(axes[0], levels)):
        points = []
        for g in sorted({r["grid_ratio"] for r in rows}):
            s = summarize(rows, m, g, x_key, y_key)
            if s:
                points.append(s)
        color = COLORS.get(m, "black")
        ax.fill_between([p[0] for p in points], [p[2] for p in points], [p[3] for p in points], color=color, alpha=0.2, lw=0,
                        label="replicate min–max")
        ax.plot([p[0] for p in points], [p[1] for p in points], color=color, marker="o", ms=3, lw=1.2, label="mean of replicates")
        bar = BARS.get((window, metric))
        if bar:
            ax.axhline(bar[0], color="black", ls="--", lw=0.8, label=bar[1])
        if axis_name == "against_k_over_k_star":
            ax.axvline(1.0, color="grey", ls=":", lw=0.8)
        ax.set_title(f"demand {LEVEL_LABELS.get(m, f'{m:g}×')}", fontsize=9)
        if index == len(levels) // 2:
            ax.set_xlabel(x_label, fontsize=7)
        ax.grid(alpha=0.25)
    axes[0][0].set_ylabel(f"{label}, {window} window", fontsize=8)
    axes[0][-1].legend(fontsize=6)
    fig.tight_layout()
    path = Path(out) / f"{window}_{metric}_{axis_name}.png"
    Path(out).mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path


def make_all(rows, out):
    return [plot_metric(rows, w, metric, label, axis, out)
            for w in ("full", "steady") for metric, label in METRICS for axis in AXES]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--csv", required=True)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    paths = make_all(load_csv(a.csv), a.out)
    print(f"{len(paths)} plots; largest {max(x.stat().st_size for x in paths)} bytes")


if __name__ == "__main__":
    main()
