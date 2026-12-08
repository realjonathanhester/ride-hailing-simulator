# Density ladder rerun with reassignment off (insights data, study 1a)

Descriptive only. No significance claims, no public claims.

## What was run
- Commit 7cc77d7 (main), `benchmarks/density_study_settings.toml` (file sha256 `0439bee1…`, run settings sha256 `df3662e2…`, the
  `dispatch_simple` family): straight-line routing at 8 m/s, dispatch defaults, `reassignment_enabled = false`. `reassignment_mode`
  is the default `re_decide_all`, which does nothing while reassignment is off.
- The Austin ladder of the earlier study, 1/8x to 8x, replicates 0 to 2 at every level (21 searches), with the same inputs
  (requests, supply masters, fleet orders, ramp seeds) as the reassignment-on study. Same bar (completion at least 99.5%, median wait
  at most 224 s, p90 wait at most 550 s, full window), same search (`density_fleet_search.py`: first-K fleets, re-ramped, bracket by
  1.25 and bisect to within max(2 cars, 2%), at most 8 runs) and the same censoring (`density_aggregate.py`).
- Driver: `density_replicate_run.py --replicates-per-level 3 --first-replicate 0`, one search at a time (wall times are valid
  single-run timings). The searches took about 12.4 minutes; the pooled-bar grids at 1/8x and 1/4x and aggregation 14 s more.

## Files
- `density_ladder_replicates.csv`: one row per (level, replicate). K*, K* per request, completion and cancellation as percent of
  requests at K*, median and p90 wait at K*, utilization, empty share, kilometres per trip and trips per vehicle-hour in the steady
  window and the full window, the reassignment-on K* of the same replicate and the change in percent. Counts are the trailing columns.
- `density_ladder_levels.csv`: one row per level. Geometric mean, min and max of K* and of K* per request over the replicates that
  reached the bar, censored count, mean metrics, pooled median and p90 wait over the K* runs, the pooled-bar fleet where computed, and
  the reassignment-on geometric mean K* over the same replicates 0 to 2 with the change in percent.
- Generator: `benchmarks/insights_density_ladder.py` (reads the `density_aggregate.py` output, the search probes and
  `benchmarks/density_study_replicates/density_replicate_results.csv`).

## Caveats
- Censoring: at 1/8x, replicates 1 and 2 never meet the bar within their supply master (K* above about 1.2-1.3 cars per request);
  they have no K* and are left out of the K* mean, min and max, which then describe only replicate 0. The same two replicates were
  censored with reassignment on. The pooled-bar fleet at 1/8x is censored too (no grid point passes for 74.6% of the bootstrap
  resamples), so it is blank.
- The old comparison uses replicates 0 to 2 only. The earlier study's own level table used 8 replicates at 1/8x and 4 at 1/4x, so its
  level means differ from the "old" columns here.
- The search stops within max(2 cars, 2%), so a K* change of about 2% or less is inside the search's resolution. At 1/8x and 1/4x one
  request is 0.8% or 0.4% of completions, so K* there moves in jumps.
- The K* comparison holds the inputs fixed; only the reassignment setting (and the code between the two commits, which keeps all
  other outputs byte-identical) differs.
- Steady window: first request + 1,200 s to the last request. Full window: the whole run.
- Utilization and empty share are fractions (0-1); completion and cancellation are percent.
