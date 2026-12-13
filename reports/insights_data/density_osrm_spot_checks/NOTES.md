# Real-road (OSRM) spot-checks with reassignment off (insights data, study 1b, part 1)

Descriptive only. No significance claims, no public claims. One replicate per level: this is not a search.

## What was run
- Commit 7cc77d7 (main). For levels 1x, 4x and 8x of the Austin ladder, replicate 0: the straight-line K* fleet of the density ladder rerun
  (`reports/insights_data/density_ladder/`, K* = 318, 1014, 2034) run once on real roads, with OSRM at 127.0.0.1:5000
  (`density_osrm_check.py`, one run at a time). Fleets are not resized for roads, so a miss says only that this fleet misses on roads.
- Settings: `benchmarks/density_study_settings.toml` (file sha256 `0439bee1...`) with `routing = "osrm"` and an `[osrm]` block, so the run's
  own settings sha256 is `3e743f03...` (column `settings_sha256`); the straight-line run's is `df3662e2...`
  (`straight_line_settings_sha256`). `reassignment_enabled = false`; `reassignment_mode` is the default `re_decide_all`, inactive while
  reassignment is off. The road network is the cropped Austin extract of 2026-11-04 (`osrm_dataset_sha256`).
- Cache: a copy of the warm OSRM cache of the earlier spot-checks (2.7 million entries), so the shared file was not changed. Wall times
  (`osrm_elapsed_seconds`) are therefore warm-cache times: 11.5 s, 37.4 s and 95.4 s at 1x, 4x and 8x (the three runs together took
  about 2.4 minutes including start-up). Cache hits and router calls are the trailing columns.

## File
`density_osrm_spot_checks.csv`, one row per level. Bar: completion at least 99.5%, median wait at most 224 s, p90 at most 550 s.
- Road and straight-line columns side by side for the same fleet: completion and cancellation (percent of requests), median and p90 wait,
  slack and binding term, and utilization, empty share, kilometres per trip and trips per vehicle-hour for the steady and full windows
  (steady: first request + 1,200 s to the last request; full: the whole run), plus mean pickup distance.
- `osrm_bar_outcome` says whether the road run meets the bar or misses it (`meets_bar_on_roads` in words). `osrm_binding` names the bar
  term with the largest slack: the limit that is tightest for that run. It is not a failure by itself: at 8x it is `median`, yet the run
  meets the bar (road slack -0.116). Whether the bar is met is the sign of the slack (positive misses, zero or negative meets), or the
  `osrm_bar_outcome` column.
- `main_commit` is the short commit (7 characters), as in the density ladder CSVs of #64.
- `median_wait_gap_seconds_osrm_minus_straight_line`, `p90_wait_gap_seconds_osrm_minus_straight_line`, `completion_gap_percentage_points`.
- `old_*_reassignment_on`: the committed reassignment-on spot-checks (`benchmarks/density_study_osrm/osrm_spot_checks.csv`), which used
  the reassignment-on K* of the same replicate (318, 999, 1973), so the fleets differ slightly at 4x and 8x. Counts are the trailing columns.

## Reading it
- With reassignment off the result matches the reassignment-on one: the straight-line K* fleet misses the bar on roads at 1x and 4x
  (median binding, +41 s and +44 s over straight line) and meets it at 8x.
- The median wait on roads is longer than straight line by +41, +44 and +42 s at 1x, 4x and 8x (reassignment on: +33, +45, +34 s). It
  does not shrink with density. What changes with density is the p90: the road p90 is below the straight-line p90 by 13, 40 and 57 s
  (reassignment on: 2, 26 and 69 s), so the road slack at 8x is negative (meets) while at 1x it is not. The p90 of the straight-line
  fleet at K* is close to the bar, so this partly reflects where the search stopped.
- Roads lower utilization and raise empty share and kilometres per trip at every level, as before.

## Caveats
- One replicate per level, one road network, one cache state. A cold cache would take longer (wall times here are not cold-start times).
- The straight-line K* is itself resolved to about 2% (max of 2 cars and 2%), and at 1x the straight-line fleet sits exactly on the
  completion bar (99.5%), which is why its slack is 0.
