# Dispatch matcher OSRM tuning sets (internal)

Six mid-size slices of `benchmarks/austin_weekday_10k`, built for default-threshold
tuning of `matchers/dispatch`. They are internal simulation fixtures, not a
public benchmark, and results from them are not for public claims.

Rebuild from the repo root (standard library only, deterministic):

```sh
python3 benchmarks/build_osrm_sets.py \
  --source benchmarks/austin_weekday_10k \
  --out benchmarks
```

| name | regime | window (America/Chicago) | requests | supply_scale | seed | role |
|---|---|---|---:|---:|---:|---|
| peak_under_tune | undersupplied evening peak | 18:00–20:00 | 1000 | 0.5 | 20161001 | tune |
| midday_balanced_tune | source-ratio midday | 10:00–13:00 | 1000 | 1.0 | 20161001 | tune |
| morning_over_tune | oversupplied morning | 07:00–10:00 | 1000 | 2.0 | 20161001 | tune |
| peak_under_hold | same peak window, new draw | 18:00–20:00 | 1000 | 0.5 | 20161002 | holdout |
| midday_balanced_hold | same midday window, new draw | 10:00–13:00 | 1000 | 1.0 | 20161002 | holdout |
| morning_over_hold | same morning window, new draw | 07:00–10:00 | 1000 | 2.0 | 20161002 | holdout |

`supply_scale` is relative to the 10k cars-per-request ratio in that window, as in
`benchmarks/austin_weekday_100/build.py`. When the keep probability is greater than 1
(morning, scale 2.0), every overlapping shift is kept and the shortfall is filled
with deterministic copies (`supply_id` + `_copyN`). Shifts are clipped to
`[window_start − 15 min, window_end + 60 min]`. Counts and keep probabilities are
in each folder's `build_stats.json`.

## Ramped supply (opt-in)

In every set above, most cars are online from the first minute (shifts are clipped to
`window_start − 15 min`) and a long tail of cars idles after the last request, which dilutes
utilization and, with a driver behavior that moves idle cars, empty-driving share. Each of the six sets
therefore has two extra files beside its canonical `supply.csv`:

- `supply_ramped.csv`: the same cars with demand-following shift edges.
- `ramp_stats.json`: the parameters, the seed, the car-hours removed at each edge and the online-fleet
  curve per minute (canonical, ramped and target), for the density study to reuse.

The canonical `supply.csv` files are unchanged, so existing baselines stay valid; a run uses the
ramped fleet only when it is given `-supply benchmarks/<set>/supply_ramped.csv`. Rebuild from the
repo root (standard library only, deterministic; the seed is each set's build seed):

```sh
python3 benchmarks/ramp_supply.py --all benchmarks
python3 benchmarks/ramp_supply.py --set benchmarks/peak_under_tune --mode demand_following --slack 2 \
    --out /tmp/supply_slack2.csv --stats /tmp/slack2.json   # any set, any fleet, any mode
```

**Edge-only mode (the default, and what the committed files use).** Supply inside
[first request, last request] is exactly the canonical supply. The fleet needed over time follows
Little's law: `n(t)` is the number of requests whose busy interval covers `t`, where a request keeps a
car busy for its straight-line trip time plus a 120 s pickup allowance plus the 45 s of dwells, and
may need it 15 min before it is made. The target is `T(t) = min(peak, slack × level_scale × n(t) +
edge_cars)`, with `level_scale` chosen so that the middle of the request window sits at today's peak
(each set keeps its own supply-to-demand ratio).
- *Start edge.* Cars online at the first request are still online then, but their starts are spread
  over the 15 min before it, following the shape of `n(t)`, so the fleet grows gradually instead of
  stepping up. A car never starts earlier than its canonical start.
- *End edge.* After the last request, shift ends are pulled back while the fleet is above `T(t)`,
  never before the last request and never leaving a shift shorter than 15 min.
- Every row is kept, and the fleet never has more cars online than the canonical fleet at any time.

**Demand-following mode (`--mode demand_following --slack S`).** Starts and ends may be trimmed
anywhere while the fleet is above `T(t)`, so the fleet follows the demand curve inside the window too.
`slack` above 1 keeps more cars than the curve needs. It is not used by the committed files; see the
slack finding in the pull request that added it.

**Steady-state measurement window (reporting only).**
`python3 benchmarks/steady_state_metrics.py --requests <set>/requests.csv --run label=<run dir> ...`
prints each run's metrics over the full run and over [first request + 20 min, last request], side by side. Utilization and
empty share use car time and distance inside the window; completed, canceled and wait metrics use the
requests made inside it. Nothing is fed back to the simulator. `--verify` checks that the rebuilt
full-run numbers equal `run_summary.csv`.

Tests: `uv run python -m unittest discover -s benchmarks -p 'test_*.py'` (also run by `go test ./tests`, which uses `uv run` when `uv` is installed and otherwise falls back to `python3`, which must be Python 3.11 or newer). See [Tests](../README.md#tests).

## Density ladder (research tool, not a benchmark set)

`build_density_ladder.py` builds demand-density levels for the supply-efficiency-versus-density study
(multiples 1/8 to 32 of `peak_under_tune`'s 500 requests per hour) from the raw RideAustin files, which are not in the
repo. Output is never committed. Each level folder holds `requests.csv`, a `supply.csv` master (about twice
the source cars-per-request ratio), `fleet_order.csv` (the seeded order for a later nested fleet-size search),
`supply_ramped.csv` and `ramp_stats.json` (written by `ramp_supply()`), and `build_stats.json`. Levels are nested
(each contains the one below it) and replicate 0 at multiple 1 is byte-identical to `peak_under_tune/requests.csv`.

```
python3 benchmarks/build_density_ladder.py --raw /workspace/data/rideaustin --out /workspace/density/ladder \
    --multiples 0.125 1 32 --replicates 0
```

Needs `pandas`. Method and flags: [docs/benchmark_spec.md](../docs/benchmark_spec.md#density-ladder-research-tool).

## Density ladder fleet search (research tool)

For each ladder level, `density_fleet_search.py` finds the smallest fleet that meets the service bar on straight-line
routing with the dispatch defaults (`density_study_settings.toml`, a byte copy of the baseline `dispatch_simple.toml`):
completion at least 99.5%, median wait at most 224 s, p90 wait at most 550 s (the full-window numbers of
`peak_under_tune`). The fleet is the first K cars of the level's `fleet_order.csv` (nested), re-ramped with
`ramp_supply()`; the search brackets by 1.25 and bisects to within max(2 cars, 2%), at most 8 runs per level, and logs
every probe (with settings, requests, supply and binary hashes) to `probes.jsonl`. `density_metrics.py` then computes
utilization, empty share, kilometres per trip, trips per vehicle-hour and cars per 1,000 requests per hour at that fleet,
over the full window and a steady-state window. The committed results are in `density_ladder_results.csv`
(replicate 0, straight-line, 8 m/s); the generated level data and probe outputs are not committed.

Since the reassignment-off change, every benchmark settings file (`density_study_settings.toml`, the baseline configs, `austin_weekday_100` and `austin_weekday_10k`) has `reassignment_enabled = false`. All density results committed before it (K\*, fits, supply-response curves, batching-window sweep) were measured with reassignment on and are labeled that way where the setting is recorded; they have not been rerun.

```
python3 benchmarks/density_fleet_search.py --binary rhs --ladder LADDER_DIR --work WORK_DIR \
    --multiples 1 2 4 8 --initial-cars-per-request 0.3 --csv density_ladder_results.csv
```

Each level starts from the previous level's fleet per request, so the levels are searched in the order given. Levels below
1x are denser-to-sparser in the opposite direction, so they need their own chain, run from the 1x result, for example
`--multiples 0.5 0.25 0.125 --initial-cars-per-request 0.318`. The probe log `probes.jsonl` of a level is cleared when that
level's search starts, so a rerun does not duplicate probes.

Details: [docs/benchmark_spec.md](../docs/benchmark_spec.md#density-ladder-fleet-search).

## Density study replicates, aggregation and fits (research tool)

Phase 3a of the density study repeats the fleet search on fresh replicates of the ladder, straight-line only, for
1/8x to 8x (no 16x or 32x, no OSRM). Replicate counts follow the design: 8 at 1/8x, 4 at 1/4x, 3 at 1/2x and above.
Replicate 0 is the phase 2 search; `density_replicate_run.py` adds replicates 1 and up, strictly one cell at a time
(so the 4x and 8x cells never overlap), and checks a runtime budget before each cell (default 7,200 s). The guard only looks
between cells, so one slow cell can still run past the budget; it scales the remaining estimate by the observed
actual-to-expected ratio only after 60 s of expected work are done, because a ratio from sub-second cells is noise. Each replicate starts from replicate 0's K* per request at its level. Replicates 1 and up are fresh
draws: request stream `seed:replicate:requests`, supply stream `seed:replicate:supply`, ramp seed `seed + replicate`.

```
python3 benchmarks/build_density_ladder.py --raw RAW --out LADDER --multiples 0.125 --replicates 1 2 3 4 5 6 7
python3 benchmarks/density_replicate_run.py --binary rhs --ladder LADDER --work WORK --reference REPLICATE0_WORK
python3 benchmarks/density_aggregate.py --work REPLICATE0_WORK WORK --ladder LADDER0 LADDER --out RESULTS \
    --scratch POOLED_SCRATCH [--run-pooled 0.125 0.25 --binary rhs]
python3 benchmarks/density_fits.py --replicates-csv RESULTS/density_replicate_results.csv --out RESULTS/density_fits.json
python3 benchmarks/density_plots.py --replicates-csv RESULTS/density_replicate_results.csv --fits RESULTS/density_fits.json --out RESULTS/plots
```

- **Aggregation** (`density_aggregate.py`): one row per replicate (K*, status, seeds, input hashes) and one per level
  (geometric mean of K*, the mean of log K*, with the min and max across replicates; pooled median and p90 wait over
  the replicates' K* runs). A replicate that never meets the bar within its supply master is `supply_starved`: its K* is
  censored above the master. Each such replicate is listed with its master's cars per request, and the level line reads
  "K* above master (>1.15-1.31 cars/request) in 4 of 8" next to the reached-only mean, which is a biased, easier subset.
  At 1x the noise calibration reads every replicate's probe at one fixed fleet, 318 cars (replicate 0's K*).
- **Pooled-bar fleet at low density** (an addition, see the PR): at 1/8x one request is 0.8% of completion, so one
  cancel fails the 99.5% bar. Every replicate is run at the same cars per request on a grid, the trips are pooled,
  and the bar is judged on the pooled trips; a bootstrap over replicates gives a range. This is a secondary column.
  Each replicate runs up to its own master, then is held at the master and flagged `capped` (the grid used to stop at the
  smallest master). Bootstrap resamples that never pass inside the grid are kept, so the upper end reads ">grid top,
  censored" instead of being dropped. The pooled p90 at the pooled-bar fleet is over all replicates of the level.
- **Fits** (`density_fits.py`, needs scipy): utilization `u(x) = u_lo + (u_hi - u_lo) / (1 + exp(-(x - x0)/s))` with
  `x = log2 m`, and cars per 1,000 requests/h `c(m) = c_inf + a m^-b`; bootstrap over replicates within each level
  (1,000 draws, fixed seed); knee and 90%-of-asymptote points, flagged when beyond 8x. Descriptive only, no
  significance claims. **The censored 1/8x level is dropped from the primary fits** (the whole level, not only the
  censored replicates, because the reached replicates are a biased subset); a sensitivity fit keeps it
  (`density_fits_all_levels.json`; `--exclude-multiples 0.125` makes the primary). A lower-bound (censored regression)
  treatment is not implemented. The 90% point is then measured from the lowest fitted level, 1/4x. With 3-4 replicates the
  knee locations are fragile and indicative only: dropping 1/8x moves the Austin utilization knee from 7.4x to 4.8x.
- **Plots** (`density_plots.py`, needs matplotlib): the six plots of the design, small PNGs.

Committed results: `benchmarks/density_study_replicates/` (CSV tables, JSON fits, plots). Generated run data is not committed.

## Density study OSRM spot-checks (research tool)

`density_osrm_check.py` runs replicate 0's straight-line K* fleet once on real roads for chosen levels (1x, 4x, 8x in
phase 3b) and writes `density_study_osrm/osrm_spot_checks.csv`: whether the bar is still met, the slack, waits, completion,
utilization, empty share, kilometres per trip and mean pickup distance, next to the straight-line numbers. It is not a
search. The OSRM server (default `http://127.0.0.1:5000`) must already be up; the script only checks it and stops with a
message if it is down, and never starts one. The settings are `density_study_settings.toml` with `routing = "osrm"` and an
`[osrm]` block; the route cache is a copy. Each run is watched through the simulator's progress line and stopped if the
elapsed time or the projection passes 1,800 s, with an optional fallback level (`--fallback 8:2`).

```
python3 benchmarks/density_osrm_check.py --binary rhs --ladder LADDER --search REPLICATE0_WORK --work WORK \
    --multiples 1 4 8 --fallback 8:2 --metadata METADATA.json --cache CACHE_COPY.jsonl --csv osrm_spot_checks.csv
```

## Density study synthetic city (research tool, design B5)

`density_synthetic.py` builds a ladder on a uniform square of Austin's area (2,088 km2) instead of Austin's clustered
geography, to separate the edge and geography effect from the density effect. Arrivals are an inhomogeneous Poisson process
with the Austin window's five-minute time profile at the level's rate (so the request count is Poisson, not fixed);
origins are uniform; each destination is drawn at a trip length from the 101 quantiles of Austin's trip lengths in a
uniform direction and redrawn until inside the square. Supply shifts have Austin-quantile durations, overlap the window by
at least five minutes, and start uniformly; the fleet order is a seeded shuffle and the ramp is the existing `ramp_supply`.
The profile (`density_synthetic_profile.json`) is extracted once from the raw data with `--extract-profile`.

```
python3 benchmarks/density_synthetic.py --out LADDER --supply-multiple 16
python3 benchmarks/density_replicate_run.py --binary rhs --ladder LADDER --work WORK --reference AUSTIN_REPLICATE0_WORK \
    --first-replicate 0 --replicates-per-level 3 --start-cars-per-request 0.125=4.1 0.25=2.3 0.5=1.2 1=0.66 2=0.45 4=0.33 8=0.28
python3 benchmarks/density_aggregate.py --work WORK --ladder LADDER --out RESULTS --refresh-metrics
python3 benchmarks/density_edge_effect.py --austin-levels A/density_level_summary.csv --synthetic-levels RESULTS/density_level_summary.csv \
    --austin-fits A/density_fits.json --synthetic-fits S/density_fits.json --out OUT
```

`density_edge_effect.py` puts the two cities side by side per level (K*, cars per request, utilization, cars per 1,000
requests/h) and for the fits, with a two-panel plot. Committed results: `benchmarks/density_study_synthetic/`.

## Insights data: density ladder with reassignment off

`insights_density_ladder.py` turns the `density_aggregate.py` output of a ladder rerun into the tidy CSVs under
`reports/insights_data/density_ladder/` (one row per replicate and one per level, with provenance columns and the
reassignment-on K* for comparison). See that folder's NOTES.md.

`insights_density_osrm_spot_checks.py` does the same for the real-road spot-checks of `density_osrm_check.py`
(`reports/insights_data/density_osrm_spot_checks/`), and `insights_density_ladder.py --name density_synthetic_city --old ...` writes the
synthetic city's tables (`reports/insights_data/density_synthetic_city/`).

`insights_supply_response.py` writes the supply-response curves of `density_supply_response.py` (rerun with reassignment off) as tidy CSVs under
`reports/insights_data/supply_response/`, with provenance columns and the reassignment-on comparison.

`insights_batching_window.py` writes the batching-window sweep of `batching_window_sweep.py` (rerun with reassignment off) as tidy CSVs under
`reports/insights_data/batching_window/`, with provenance columns, the change from 0 s and the reassignment-on comparison.

`insights_reassignment_mode.py` writes the reassignment-mode table (`re_decide_all`, `new_car_only`, off) as tidy CSVs under
`reports/insights_data/reassignment_mode/`, with provenance columns and the matcher speedup relative to `re_decide_all`.
