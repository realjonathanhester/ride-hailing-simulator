# Supply-response curves at fixed demand (research tool)

New files only, so this does not touch the phase 3b pull request. Descriptive only; no significance claims.
Straight-line routing, ramped supply (first-K scaler that re-calls `ramp_supply`), the dispatch defaults of
`density_study_settings.toml`.

## Question

At a fixed demand level, how do the service and efficiency numbers move when the fleet is below or above the
smallest fleet that meets the bar (K*)? The demand levels are 1/4x, 1x (`peak_under_tune` nested master) and 4x, with
replicates 0-2 of the phase 3a ladder (replicate 0 is the phase 2 search).

## Grid

K / K* = 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0, with each replicate's own K* from its search. K is the
nearest car, halves rounded up. A grid point above the replicate's supply master is capped at the master and flagged
`capped` (none was in this run). The CSV keeps the exact K and the exact K / K* of the run that was used.

## Reuse first

`density_supply_response.py` collects every probe of the phase 2 and 3a searches (`probes.jsonl` under the search
and replicates work folders). A grid point snaps to an existing probe when all of these hold:

- the probe's K is within +-1% of the grid point's K;
- the probe's input hashes (settings, requests, master supply, fleet order) equal the ladder files;
- the ramped supply rebuilt for that K equals the probe's ramped-supply hash;
- the saved output still has `trips.csv` and `supply_event_log.csv` (the search deleted them for every probe other
  than K*, so those probes cannot supply the steady-state and distance metrics and are run again).

Only the missing K values are run, one at a time, and before running the new-run wall time is projected from the probe
wall times (scaled up for fleets larger than K*). If the projection passes the budget (default 3,600 s) nothing runs.

## Metrics

Full window and steady-state window (steady: [first request + 20 minutes, last request + 1 s)), computed with
`density_metrics` and `steady_state_metrics` by import:

- **completion %** and **cancellation %**: percent of the requests made in the window (headline; the standing rule is
  that completion and cancellation are rates). Raw counts (`full_requests`, `full_completed`, `full_canceled`, and the
  steady-state ones) are extra columns at the end of the CSV only.
- median and p90 wait of the completed trips requested in the window (nearest rank);
- time utilization, empty share of distance, kilometres per trip, trips per vehicle-hour.

`steady_dropoffs_percent_of_requests_made` is an extra column: trips dropped off inside the steady window over the requests
made inside it (the flow used by the density metrics). It is not a completion rate: a dropoff in the window can belong to a
request made before the window, so the number can pass 100%. It was called `steady_completion_by_dropoff_percent` before.

## Outputs

- `density_supply_response/density_supply_response.csv`: one row per level, replicate and grid point.
- `density_supply_response/plots/`: one small PNG per metric and horizontal axis (K / K* and cars per request), three
  panels (one per level), line = mean over the 3 replicates, band = replicate min-max, dashed line = the service bar
  where it applies (completion 99.5%, median 224 s, p90 550 s), dotted line = K / K* = 1.

```
python3 benchmarks/density_supply_response.py --binary rhs --ladder LADDER0 LADDER_REPS \
    --existing SEARCH_WORK REPLICATES_WORK --work WORK --out OUT [--budget-seconds 3600] [--plan-only]
python3 benchmarks/density_supply_response_plots.py --csv OUT/density_supply_response.csv --out OUT/plots
```

Generated run data is not committed.

## Tests

`benchmarks/test_density_supply_response.py`: grid ratios, nearest-car rounding with halves up, capping and its flag,
snapping within +-1% and tie-breaking, probe collection, the output-completeness and input-hash checks, the percent-rate
headline columns with counts at the end, and 32 small PNGs.
