# Dispatch matcher OSRM tuning sets (internal)

Six mid-size slices of `benchmarks/austin_weekday_10k`, built for default-threshold
tuning of `matchers/dispatch`. They are internal simulation fixtures, not a
public benchmark, and results from them are not for public claims.

Rebuild from the repo root (standard library only, deterministic):

```sh
python3 matchers/dispatch/benchmarks/build_osrm_sets.py \
  --source benchmarks/austin_weekday_10k \
  --out matchers/dispatch/benchmarks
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
