# Synthetic city ladder rerun with reassignment off (insights data, study 1b, part 2)

Descriptive only. No significance claims, no public claims.

## What was run
- Commit 7cc77d7 (main), `benchmarks/density_study_settings.toml` (file sha256 `0439bee1...`, run settings sha256 `df3662e2...`),
  straight-line routing, `reassignment_enabled = false`, `reassignment_mode` default `re_decide_all` (inactive with reassignment off).
- The synthetic uniform-square ladder of the earlier study (`density_synthetic.py`, 1/8x to 8x, replicates 0 to 2: 21 levels, with the same
  requests, supply masters, fleet orders and ramp seeds), same bar, same search and the same driver as the Austin rerun
  (`density_replicate_run.py --replicates-per-level 3 --first-replicate 0`), one search at a time.
- The earlier synthetic study searched only replicate 0 at 8x. This rerun searches 8x replicates 1 and 2 as well, so 8x has three
  replicates (K* 2042, 2083, 2038). Those two have no reassignment-on counterpart.
- Search time: 21 searches took 19.9 minutes (1,189 s of search time); 8x replicate 1 alone took 589 s against about 195 s for the other two.

## Files
- `density_synthetic_city_replicates.csv`: one row per (level, replicate), the columns of the density ladder file
  (`reports/insights_data/density_ladder/`): K*, K* per request, completion and cancellation as percent of requests, waits, steady and full
  window metrics, the reassignment-on K* of the same replicate and the change in percent; counts trailing.
- `density_synthetic_city_levels.csv`: one row per level, as the ladder file, plus `k_star_geometric_mean_over_old_replicates` and its change:
  the new geometric mean over only the replicates the old study has. At 8x the old study has one replicate, so the plain old-versus-new
  level comparison (2042 against 2054) mixes one replicate with three; use the replicate rows or the over-old-replicates columns there.
- Generator: `benchmarks/insights_density_ladder.py --name density_synthetic_city --old benchmarks/density_study_synthetic/density_replicate_results.csv`.

## Reading it
- K* with reassignment off is within about 2% of reassignment on at every replicate (replicate changes -1.0% to +1.8%), which is inside the
  search resolution. The level geometric means differ by +0.0% to +0.7%.
- Completion is 100% at every K* (nothing is canceled in the synthetic city); the median wait is the binding term everywhere.
- Utilization (full window) rises from 0.041 at 1/8x to 0.520 at 8x; K* per request falls from 3.35 to 0.257.

## Caveats
- No level is censored (K* is below the supply master everywhere). The pooled-bar grid was not run for the synthetic city, as before, so the
  pooled-bar columns are blank.
- The synthetic city has no geography; the comparison with Austin is in `benchmarks/density_study_synthetic/` (edge-effect study), not repeated here.
