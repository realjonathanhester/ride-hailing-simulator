# Batching-window sweep with reassignment off (insights data, study 3)

Descriptive only. No significance claims, no public claims.

## What was run
- Commit 7cc77d7 (main's simulator code, unchanged since), `benchmarks/density_study_settings.toml` (file sha256 `0439bee1...`):
  straight-line routing at 8 m/s, dispatch defaults, `reassignment_enabled = false`; `reassignment_mode` is the default `re_decide_all`,
  inactive while reassignment is off. The run settings sha256 is per run and differs by window (the batch interval and the matching config
  are part of the settings; the 0 s runs have `df3662e2...`).
- Same method as #61 (`benchmarks/batching_window_sweep.py`, unchanged): windows 0 s (immediate matching) and 5, 10, 20, 30, 60 s
  (`batch_matching_interval_seconds` plus `batch_assignment_enabled = true`); ladder 1/4x, 1x and 4x, replicates 0 to 2, each at **its own
  reassignment-off K\*** from the density ladder rerun (#64; 1/4x 127, 120, 169; 1x 318, 290, 314; 4x 1014, 1045, 1061); and the dense
  1 request/s set at a fleet of 1,035 with 3 seeds (20161001, 20161002, 20161003). 12 sets x 6 windows = 72 runs, nothing reused.
- **One run at a time**, so the matcher timings are valid single-run timings. The simulator's wall time summed over the 72 runs is 237 s;
  the sweep took 4.3 minutes (12:11-12:16 PT).

## Files
- `batching_window_runs.csv`: one row per run (set, replicate or seed, window). Completion and cancellation as percent of requests,
  median and p90 wait, utilization and empty share for the full and steady windows, whether the run meets the bar, time to assignment
  (median, p90), batch size, assignment cost, matcher CPU seconds, router seconds, routing calls, elements charged, matcher calls and wall
  time; the change from the same replicate's 0 s run; the reassignment-on values of the same set, replicate and window (#61), their change
  and the reassignment-on change from 0 s. Counts are the trailing columns.
- `batching_window_levels.csv`: one row per (set, window): means over the replicates or seeds, the mean change from 0 s, the share of
  runs meeting the bar (count trailing), and the reassignment-on comparison.
- Generator: `benchmarks/insights_batching_window.py` (reads the sweep CSV, each run's `run_metadata.csv` and the committed
  reassignment-on sweep `benchmarks/batching_window_sweep/batching_window_sweep.csv`).

## Definitions
As in #61. Bar: completion at least 99.5%, median wait at most 224 s, p90 at most 550 s, full window. Steady window: first request +
1,200 s to the last request. Assignment cost is the decision cost J of each request's first assignment; it uses the wait estimated at
decision time and so leaves out the time spent waiting for the tick (a lower cost per request at a longer window is partly an artifact).
Matcher CPU and router seconds are the simulator's own timing columns.

## Reading it (means over three replicates or seeds; "on" = reassignment on, #61)
- **0 s sits on the bar by construction at the ladder** (K\* came from immediate matching): all nine ladder sets meet the bar at 0 s. The
  dense fleet of 1,035 was tuned with reassignment on and not re-searched, so with reassignment off 2 of its 3 seeds meet the bar at 0 s.
- **Waits.** The median wait rises with the window about as before (+23 s at 30 s on 1/4x, +13 s at 1x, +8 s at 4x, +13 s dense; on:
  +19, +12, +8, +14), and the median time to assignment is half the window. The p90 does **not** fall at short windows with reassignment
  off: at 5 s the p90 change is -4, +0, +7 and +0 s on 1/4x, 1x, 4x and dense against -24, -11, +11 and -12 s with reassignment on. At 60 s
  the p90 is +37, +15, +18 and +16 s (on: +1, +31, +31, +13).
- **Bar.** Fewer sets meet the bar as the window grows, mostly through the median at 1/4x and 1x and through the p90 at 4x: the p90 of the 4x
  fleet is already near 550 s at 0 s (545 s mean), so any window pushes it over (1, 0, 0, 1, 1 of 3 at 5-60 s). The table has the counts.
- **Matcher cost.** With reassignment on a 5 s window cost 2.4 to 10 times the matcher CPU of 0 s (1/4x: 0.05 s to 0.51 s; 1x: 0.53 s to 2.9 s; 4x: 12.4 s to
  30.1 s; dense 6.6 s to 38.8 s), because every tick re-decides. With reassignment off, batching makes the matcher cheaper at 4x and dense (4x: 3.47 s at 0 s,
  1.75 s at 5 s, 1.43 s at 60 s; dense 7.48 s, 2.79 s, 2.21 s) and costs a little more at 5 s on 1/4x and 1x (0.04 to 0.12 s and 0.30 to
  0.41 s, small in absolute terms). Routing calls move by up to about 680 per run, with no clear direction.
- Completion barely moves (under 0.2 points in the means at every window).

## Key table: change from 0 s (mean of the replicates' own changes), reassignment off / on

| set | window (s) | meets bar, off / on (of 3) | median wait change, off / on (s) | p90 wait change, off / on (s) | median to assignment (s) | matcher CPU (s) off, change off / on | routing calls change, off |
|---|---:|---|---|---|---:|---|---|
| 1/4× | 0 | 3 / 3 | – | – | 0 | 0.04 | – |
| 1/4× | 5 | 3 / 1 | +4 / +6 | -4 / -24 | 2.0 | 0.12, +0.07 / +0.46 | -4 |
| 1/4× | 10 | 2 / 0 | +8 / +8 | +8 / -40 | 4.7 | 0.07, +0.02 / +0.19 | -7 |
| 1/4× | 20 | 2 / 0 | +12 / +13 | +2 / -6 | 9.3 | 0.04, -0.00 / +0.12 | -15 |
| 1/4× | 30 | 2 / 0 | +23 / +19 | +19 / +2 | 14.3 | 0.03, -0.01 / +0.04 | +8 |
| 1/4× | 60 | 0 / 0 | +36 / +28 | +37 / +1 | 29.7 | 0.03, -0.02 / +0.00 | +7 |
| 1× | 0 | 3 / 3 | – | – | 0 | 0.30 | – |
| 1× | 5 | 3 / 3 | -5 / -3 | +0 / -11 | 2.0 | 0.41, +0.11 / +2.37 | +126 |
| 1× | 10 | 3 / 3 | -1 / +7 | -6 / -6 | 4.7 | 0.23, -0.07 / +1.00 | +106 |
| 1× | 20 | 2 / 1 | +1 / +8 | -8 / +9 | 9.3 | 0.16, -0.13 / +0.28 | +221 |
| 1× | 30 | 1 / 1 | +13 / +12 | +9 / +19 | 15.3 | 0.15, -0.15 / +0.08 | +181 |
| 1× | 60 | 1 / 0 | +17 / +22 | +15 / +31 | 29.3 | 0.14, -0.16 / -0.20 | +314 |
| 4× | 0 | 3 / 3 | – | – | 0 | 3.47 | – |
| 4× | 5 | 1 / 3 | +1 / +1 | +7 / +11 | 2.0 | 1.75, -1.72 / +17.71 | +319 |
| 4× | 10 | 0 / 2 | +4 / +4 | +13 / +14 | 4.7 | 1.38, -2.09 / +2.87 | -410 |
| 4× | 20 | 0 / 0 | +7 / +6 | +14 / +34 | 9.7 | 1.21, -2.26 / -4.55 | +64 |
| 4× | 30 | 1 / 1 | +8 / +8 | +12 / +21 | 14.3 | 1.21, -2.26 / -6.96 | +341 |
| 4× | 60 | 1 / 1 | +19 / +20 | +18 / +31 | 29.7 | 1.43, -2.04 / -9.07 | +681 |
| dense | 0 | 2 / 2 | – | – | 0 | 7.48 | – |
| dense | 5 | 1 / 1 | +1 / +2 | +0 / -12 | 2.0 | 2.79, -4.70 / +32.23 | -47 |
| dense | 10 | 3 / 3 | +3 / +4 | +2 / -9 | 5.0 | 2.18, -5.30 / +13.63 | -26 |
| dense | 20 | 1 / 2 | +8 / +8 | +11 / -1 | 9.0 | 2.05, -5.43 / +3.62 | -129 |
| dense | 30 | 0 / 1 | +13 / +14 | +6 / +2 | 15.0 | 2.02, -5.47 / +0.85 | -18 |
| dense | 60 | 0 / 1 | +29 / +29 | +16 / +13 | 29.3 | 2.21, -5.28 / -2.10 | -340 |

"Meets bar" counts runs of 3 that meet the bar at that window. Matcher CPU is the mean per run in seconds with the change from 0 s;
routing calls are the change in the per-run total (off only here; both are in the levels CSV).

## Caveats
- The ladder replicates are at each study's own K\*, so the ladder fleets differ from #61's by the K\* change (1/4x about +12%, within 2%
  at 1x and above); the dense set has the same fleet and seeds in both.
- Three replicates or seeds per row; a mean of three says little about spread, and the runs have no noise calibration of their own.
- Matcher timings come from one machine, one at a time, but the box is shared, so treat differences of a few percent as noise.
