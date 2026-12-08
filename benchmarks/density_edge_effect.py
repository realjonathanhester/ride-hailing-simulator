#!/usr/bin/env python3
"""Edge-effect comparison: the Austin ladder next to the synthetic uniform square (design item B5). Descriptive only.

Reads the level summary CSVs and the fit JSON files that density_aggregate.py and density_fits.py wrote for each city and
writes, side by side:

  levels table   per level: replicates that reached the bar, K* (geometric mean, min, max), cars per request, mean utilization,
                 cars per 1,000 requests/h, empty share and trips per vehicle-hour, with the synthetic-to-Austin ratio of
                 cars per request
  fits table     the fit parameters, knee and 90% points of both cities on the same levels
  plot           utilization and cars per 1,000 requests/h against density for both cities

Same requests per square kilometre per hour at each level, same bar, same search and same settings. What differs: Austin's
trips cluster (downtown dense, outskirts sparse), the square's are uniform. A gap between the curves at equal density is the
share of the Austin curve that comes from its geography. It is not a significance test.

    python3 benchmarks/density_edge_effect.py --austin-levels A/density_level_summary.csv --synthetic-levels S/density_level_summary.csv \\
        --austin-fits A/density_fits.json --synthetic-fits S/density_fits.json --synthetic-all-fits S/density_fits_all_levels.json --out OUT
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

LEVEL_FIELDS = [("replicates_reached", "reached"), ("replicates", "replicates"), ("geometric_mean_k_star", "k_star"),
                ("min_k_star", "k_star_min"), ("max_k_star", "k_star_max"), ("geometric_mean_cars_per_request", "cars_per_request"),
                ("mean_full_utilization", "utilization"), ("mean_full_cars_per_1000_requests_per_hour", "cars_per_1000_requests_per_hour"),
                ("mean_full_empty_share", "empty_share"), ("mean_full_trips_per_vehicle_hour", "trips_per_vehicle_hour"),
                ("mean_full_mean_pickup_meters", "mean_pickup_meters")]
COLUMNS = (["multiple", "requests_per_square_kilometre_hour"] + [f"{city}_{short}" for city in ("austin", "synthetic") for _, short in LEVEL_FIELDS]
           + ["synthetic_over_austin_cars_per_request", "synthetic_minus_austin_utilization"])
POINTS = ("utilization_knee", "utilization_ninety", "cars_knee", "cars_ninety")
FIT_PARAMETERS = (("logistic", ("u_lo", "u_hi", "x0", "s")), ("power_floor", ("c_inf", "a", "b")))


def read_levels(path):
    with open(path, newline="") as f:
        return {float(r["multiple"]): r for r in csv.DictReader(f)}


def number(value):
    return None if value in (None, "") else float(value)


def comparison_rows(austin, synthetic):
    """One row per level present in both tables."""
    rows = []
    for m in sorted(set(austin) & set(synthetic)):
        row = {"multiple": m, "requests_per_square_kilometre_hour": number(austin[m].get("requests_per_square_kilometre_hour"))}
        for city, table in (("austin", austin), ("synthetic", synthetic)):
            for field, short in LEVEL_FIELDS:
                row[f"{city}_{short}"] = number(table[m].get(field))
        a, s = row["austin_cars_per_request"], row["synthetic_cars_per_request"]
        row["synthetic_over_austin_cars_per_request"] = round(s / a, 3) if a and s else None
        au, su = row["austin_utilization"], row["synthetic_utilization"]
        row["synthetic_minus_austin_utilization"] = round(su - au, 4) if au is not None and su is not None else None
        rows.append(row)
    return rows


def fit_rows(named_fits):
    """[(label, fit_result)] to rows of parameter and point values with their bootstrap ranges."""
    rows = []
    for label, result in named_fits:
        for group, names in FIT_PARAMETERS:
            for n in names:
                v = result[group][n]
                rows.append({"fit": label, "quantity": f"{group}.{n}", "value": v["fit"], "range_low": v["bootstrap_range"][0],
                             "range_high": v["bootstrap_range"][1], "extrapolated_beyond_8x": ""})
        for p in POINTS:
            v = result[p]
            r = v.get("bootstrap_range_multiple") or [None, None]
            rows.append({"fit": label, "quantity": f"{p} (multiple)", "value": v["multiple"], "range_low": r[0], "range_high": r[1],
                         "extrapolated_beyond_8x": v["extrapolated_beyond_8x"]})
    return rows


def write_csv(path, columns, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({c: (round(row[c], 4) if isinstance(row.get(c), float) else row.get(c)) for c in columns})


def plot_comparison(austin_rows, synthetic_rows, out):
    """Utilization and cars per 1,000 requests/h for both cities, one dot per replicate, line = level mean."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(7.8, 3.4))
    for ax, key, title, ylabel in ((axes[0], "full_utilization", "Utilization at the service bar", "time utilization"),
                                   (axes[1], "full_cars_per_1000_requests_per_hour", "Cars per 1,000 requests/h", "cars per 1,000 requests/h (log)")):
        for rows, color, name in ((austin_rows, "tab:blue", "Austin"), (synthetic_rows, "tab:orange", "synthetic square")):
            r = [x for x in rows if x.get("k_star") and x.get(key) is not None]
            ax.scatter([x["multiple"] for x in r], [x[key] for x in r], s=12, alpha=0.5, color=color)
            levels = sorted({x["multiple"] for x in r})
            ax.plot(levels, [sum(x[key] for x in r if x["multiple"] == m) / sum(1 for x in r if x["multiple"] == m) for m in levels],
                    color=color, lw=1.3, label=name)
        ax.set_xscale("log", base=2)
        ticks = sorted({x["multiple"] for x in austin_rows + synthetic_rows})
        ax.set_xticks(ticks)
        ax.set_xticklabels([{0.125: "1/8×", 0.25: "1/4×", 0.5: "1/2×"}.get(m, f"{m:g}×") for m in ticks])
        ax.minorticks_off()
        ax.set_xlabel("demand multiple (1× = 500 requests/h)")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=9)
        ax.grid(alpha=0.25)
    axes[1].set_yscale("log")
    axes[0].legend(fontsize=6, title="1/8× Austin: reached replicates only", title_fontsize=6)
    fig.tight_layout()
    fig.savefig(out, dpi=80)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--austin-levels", required=True)
    p.add_argument("--synthetic-levels", required=True)
    p.add_argument("--austin-fits", required=True, help="Austin fit on the levels the comparison uses")
    p.add_argument("--synthetic-fits", required=True, help="synthetic fit on the same levels")
    p.add_argument("--synthetic-all-fits", help="synthetic fit on every level")
    p.add_argument("--austin-replicates-csv")
    p.add_argument("--synthetic-replicates-csv")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = comparison_rows(read_levels(a.austin_levels), read_levels(a.synthetic_levels))
    write_csv(out / "density_edge_effect_levels.csv", COLUMNS, rows)
    named = [("austin, same levels", json.loads(Path(a.austin_fits).read_text())),
             ("synthetic, same levels", json.loads(Path(a.synthetic_fits).read_text()))]
    if a.synthetic_all_fits:
        named.append(("synthetic, all levels", json.loads(Path(a.synthetic_all_fits).read_text())))
    write_csv(out / "density_edge_effect_fits.csv", ["fit", "quantity", "value", "range_low", "range_high", "extrapolated_beyond_8x"], fit_rows(named))
    if a.austin_replicates_csv and a.synthetic_replicates_csv:
        import density_fits as fits
        plot_comparison(fits.load_replicate_csv(a.austin_replicates_csv), fits.load_replicate_csv(a.synthetic_replicates_csv),
                        out / "edge_effect_comparison.png")
    for r in rows:
        print({k: r[k] for k in ("multiple", "austin_cars_per_request", "synthetic_cars_per_request", "synthetic_over_austin_cars_per_request",
                                 "austin_utilization", "synthetic_utilization")})


if __name__ == "__main__":
    main()
