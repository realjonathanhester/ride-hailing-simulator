#!/usr/bin/env python3
"""Plots and the change-versus-0-seconds table for the batching-window sweep (descriptive only).

Reads batching_window_sweep.csv (written by batching_window_sweep.py) and writes

  change_versus_immediate.csv / .md    per set and window, the mean over replicates (or seeds) of each metric's change from the
                                       same replicate's 0 s run (percentage points for rates, seconds for waits, and so on)
  plots/<metric>.png                   one small figure per metric against window length: a line per set (mean over
                                       replicates or seeds) with a min-max band; the service bar is marked where it applies

Completion and cancellation are percent of requests everywhere; counts are only extra CSV columns.

    python3 benchmarks/batching_window_sweep_report.py --csv batching_window_sweep.csv --out folder
"""
from __future__ import annotations

import argparse
import csv
import statistics
from pathlib import Path

# (column, plot title, y-axis label, unit used in the change table, decimals, bar line or None)
METRICS = [
    ("full_completion_percent", "Completion", "completed, % of requests", "pp", 2, 99.5),
    ("full_cancellation_percent", "Cancellation", "canceled, % of requests", "pp", 2, None),
    ("full_median_wait", "Median wait", "seconds", "s", 0, 224.0),
    ("full_p90_wait", "p90 wait", "seconds", "s", 0, 550.0),
    ("assignment_median", "Median time to assignment", "seconds", "s", 1, None),
    ("assignment_p90", "p90 time to assignment", "seconds", "s", 1, None),
    ("full_utilization", "Utilization, full window", "% of online car time on a trip", "pp", 2, None),
    ("steady_utilization", "Utilization, steady state", "% of online car time on a trip", "pp", 2, None),
    ("full_empty_share", "Empty share, full window", "% of metres driven empty", "pp", 2, None),
    ("steady_empty_share", "Empty share, steady state", "% of metres driven empty", "pp", 2, None),
    ("batch_mean_size", "Mean batch size", "requests per batch", "", 2, None),
    ("batch_p90_size", "p90 batch size", "requests per batch", "", 1, None),
    ("assignment_cost_per_request", "Assignment cost per request", "dollars (wait cost + deadhead cost)", "$", 3, None),
    ("assignment_cost_per_batch_mean", "Assignment cost per batch", "dollars per batch", "$", 3, None),
    ("matcher_cpu_seconds", "Matcher CPU time", "seconds", "s", 2, None),
    ("routing_calls", "Routing calls", "calls", "", 0, None),
]
FRACTION_COLUMNS = {"full_utilization", "steady_utilization", "full_empty_share", "steady_empty_share"}
TABLE_COLUMNS = ["full_completion_percent", "full_cancellation_percent", "full_median_wait", "full_p90_wait", "assignment_median",
                 "assignment_p90", "steady_utilization", "steady_empty_share", "matcher_cpu_seconds", "routing_calls",
                 "assignment_cost_per_request"]
SHORT = {"full_completion_percent": "completion (pp)", "full_cancellation_percent": "cancellation (pp)",
         "full_median_wait": "median wait (s)", "full_p90_wait": "p90 wait (s)", "assignment_median": "median to assignment (s)",
         "assignment_p90": "p90 to assignment (s)", "steady_utilization": "steady utilization (pp)",
         "steady_empty_share": "steady empty share (pp)", "matcher_cpu_seconds": "matcher CPU (s)", "routing_calls": "routing calls",
         "assignment_cost_per_request": "cost per request ($)"}


def read_rows(path):
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            for k, v in list(r.items()):
                if k in ("set", "set_kind", "meets_bar", "reassignment_enabled"):
                    continue
                r[k] = float(v) if v not in ("", None) else None
            rows.append(r)
    return rows


def scale(column, value):
    """Shares are stored as fractions; the report shows them as percent."""
    return None if value is None else (100 * value if column in FRACTION_COLUMNS else value)


def by_set(rows):
    """{set: {window: {replicate: row}}}, sets in first-seen order."""
    out = {}
    for r in rows:
        out.setdefault(r["set"], {}).setdefault(int(r["window_seconds"]), {})[r["replicate_or_seed"]] = r
    return out


def summarize(rows, column):
    """{set: [(window, mean, low, high, n)]} over the replicates (or seeds) that have the metric."""
    out = {}
    for name, windows in by_set(rows).items():
        series = []
        for window in sorted(windows):
            values = [scale(column, r[column]) for r in windows[window].values() if r.get(column) is not None]
            if values:
                series.append((window, statistics.fmean(values), min(values), max(values), len(values)))
        out[name] = series
    return out


def changes(rows, column):
    """{set: [(window, mean change from the same replicate's 0 s run, n)]}. Replicates without a 0 s run are skipped."""
    out = {}
    for name, windows in by_set(rows).items():
        series = []
        for window in sorted(w for w in windows if w != 0):
            deltas = []
            for rep, r in windows[window].items():
                base = windows.get(0, {}).get(rep)
                if base and r.get(column) is not None and base.get(column) is not None:
                    deltas.append(scale(column, r[column]) - scale(column, base[column]))
            if deltas:
                series.append((window, statistics.fmean(deltas), len(deltas)))
        out[name] = series
    return out


def change_rows(rows):
    """Long-form rows: set, window, n, then each table column's mean change from 0 s."""
    per_column = {c: changes(rows, c) for c in TABLE_COLUMNS}
    out = []
    for name in by_set(rows):
        for window in sorted(w for w in by_set(rows)[name] if w != 0):
            row = {"set": name, "window_seconds": window}
            for c in TABLE_COLUMNS:
                hit = [v for w, v, n in per_column[c][name] if w == window]
                row[c] = hit[0] if hit else None
            ns = [n for c in TABLE_COLUMNS for w, v, n in per_column[c][name] if w == window]
            row["runs_averaged"] = min(ns) if ns else 0
            out.append(row)
    return out


def format_change(column, value):
    if value is None:
        return "n/a"
    digits = {"routing_calls": 0, "matcher_cpu_seconds": 2, "assignment_cost_per_request": 3,
              "full_median_wait": 0, "full_p90_wait": 0, "assignment_median": 1, "assignment_p90": 1}.get(column, 2)
    return f"{value:+.{digits}f}"


def write_change_table(rows, out_dir):
    out_dir = Path(out_dir)
    table = change_rows(rows)
    with open(out_dir / "change_versus_immediate.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["set", "window_seconds", "runs_averaged"] + TABLE_COLUMNS, lineterminator="\n")
        w.writeheader()
        for r in table:
            w.writerow({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
    lines = ["| set | window (s) | runs | " + " | ".join(SHORT[c] for c in TABLE_COLUMNS) + " |",
             "|---|---:|---:|" + "---:|" * len(TABLE_COLUMNS)]
    for r in table:
        lines.append(f"| {r['set']} | {r['window_seconds']} | {r['runs_averaged']} | "
                     + " | ".join(format_change(c, r[c]) for c in TABLE_COLUMNS) + " |")
    text = "\n".join(lines) + "\n"
    (out_dir / "change_versus_immediate.md").write_text(text)
    return text


def plot_metric(rows, column, title, ylabel, bar, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(4.4, 3.0), dpi=100)
    for name, series in summarize(rows, column).items():
        if not series:
            continue
        x = [s[0] for s in series]
        line, = ax.plot(x, [s[1] for s in series], marker="o", markersize=3, linewidth=1.3, label=name)
        ax.fill_between(x, [s[2] for s in series], [s[3] for s in series], color=line.get_color(), alpha=0.18, linewidth=0)
    if bar is not None:
        ax.axhline(bar, color="0.35", linestyle="--", linewidth=0.8)
        ax.annotate("bar", (1, bar), xycoords=("axes fraction", "data"), xytext=(-2, 2), textcoords="offset points", ha="right", fontsize=7, color="0.35")
    ax.set_xticks([0, 5, 10, 20, 30, 60])
    ax.set_xlabel("batch window (s); 0 = immediate", fontsize=8)
    ax.set_ylabel(ylabel, fontsize=7)
    ax.set_title(title, fontsize=9)
    fig.text(0.99, 0.005, "reassignment on; line = mean, band = min-max over replicates or seeds", ha="right", va="bottom", fontsize=5, color="0.4")
    ax.tick_params(labelsize=7)
    ax.grid(alpha=0.25)
    ax.legend(fontsize=6, frameon=False)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def write_plots(rows, out_dir):
    plots = Path(out_dir) / "plots"
    plots.mkdir(parents=True, exist_ok=True)
    paths = []
    for column, title, ylabel, _, _, bar in METRICS:
        path = plots / f"{column}.png"
        plot_metric(rows, column, title, ylabel, bar, path)
        paths.append(path)
    return paths


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--csv", required=True)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    rows = read_rows(a.csv)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    print(write_change_table(rows, a.out))
    print(f"{len(write_plots(rows, a.out))} plots")


if __name__ == "__main__":
    main()
