# 256 requests per minute: rate-based density ladder on real roads (OSRM), fixed supply and four studies

Descriptive only. No significance claims, no public claims.

## What was run
The 256 requests per minute level (multiple 30.72, 30,720 requests over the 2-hour window) on the December 16 rate ladder
setup (`reports/insights_data/density_ladder_osrm_rates`, pull request #74), with the same studies as
`reports/insights_data/density_ladder_osrm_rates_replicates_and_fixed_supply` (pull request #75) and
`reports/insights_data/osrm_reruns_of_four_report_studies` (pull request #76):

1. **K\* search**, replicates 0, 1 and 2 (18 search runs).
2. **Fixed supply per request**, replicate 0: one point each at 0.25, 0.28 and 0.32 online car-hours per request (3 tries).
3. **Serial baseline rerun** of the replicate 0 K\* run (K\* 6415), the reference for the studies below.
4. **Study 1, fleet size around K\***: twice K\* (12830) finished. **Half K\* (3208) is missing** (see Missing runs).
5. **Study 2, batching windows**: 5, 10, 20, 30 and 60 s at K\* 6415. 0 s is the serial baseline rerun.
6. **Study 3, reassignment modes**: re-decide all and new car only at K\* 6415. Off is the serial baseline rerun.
7. **Study 4, forward dispatch off** (driver assignment queueing off) at K\* 6415: **missing** (see Missing runs).
   On is the serial baseline rerun.

All finished runs exited 0. `trips.csv` and `supply_event_log.csv` are kept for the finished runs in the run folders on the
computer (`/workspace/density_256_requests_per_minute/`). They are not committed.

## Missing runs
Two planned runs were killed by the kernel out-of-memory killer and left no output folder and no `metrics.json`.
They are marked **missing**, and no values are filled in for them.

- **Half K\* (3208 shifts, study 1)**: killed at 15:59:11 and again at 18:09:53 on December 23, 2026 (Pacific time), and the
  lower-memory retry (runtime settings `GOGC=25 GOMEMLIMIT=6GiB`, no code change) was killed at 03:10:01 on December 24, 2026
  (Pacific time). No output.
- **Forward dispatch off (driver assignment queueing off, K\* 6415, study 4)**: killed at 20:06:39 on December 23, 2026
  (Pacific time). Its retry was not started, because the script that would have started it was killed with the half K\* retry
  at 03:10:01 on December 24. No output.

In `..._study1_fleet_size.csv` the half K\* row has `status` = `missing`, and in `..._study4_forward_dispatch.csv` the off row has
`status` = `missing`. In both rows every result field is empty, and the `source` column gives the reason. The study 4 change
columns (off minus on) are empty because there is no off result.

## Setup and provenance
- Runs from a detached worktree at 1eaaf8c. Simulator binary built from 0e2e179 (sha256 `4ef8c99e021f519e12615001544c0ef9c1c4777555f4a890c52cb495c8fc43f8`);
  the simulator and benchmark code are unchanged between 0e2e179 and main 6f24c9a. No simulator code change.
- Configuration `config_256.toml` (sha256 `12ab35ec063c...`): the December 16 configuration `benchmarks/density_ladder_rates_osrm.toml`
  plus one level, 256 requests per minute, warm start fleet 6666 (about twice the 128 requests per minute K\* 3333).
  Not committed. OSRM real roads, `reassignment_enabled = false`, bar of completion at least 98% and p90 wait at most 600 s,
  no median condition, search tolerance max(2 cars, 2%), at most 8 runs per replicate.
- Ladder inputs: `build_density_ladder.py --rates-per-minute 1 2 4 8 16 32 64 128 256 --replicates 0 1 2`, seed 20161001.
  The 1 to 128 requests per minute levels are byte-identical to the December 16 ladder. The window is 2 hours, so
  r requests per minute is r x 120 requests, and the ladder multiple is r x 0.12.
- Settings: the December 16 ladder settings (`benchmarks/density_study_settings.toml` with `routing = "osrm"` and an `[osrm]` block).
  Settings sha256 written by the simulator `3e743f03...`; settings file sha256 with the private `cache_path` and `matching_config`
  lines removed `78b1aeba...`, the same as December 16. Per-run values are in `settings_sha256_run`,
  `settings_file_sha256_without_cache_path_this_run` and `matcher_config_sha256`.
- Reassignment: `reassignment_enabled = false` in every run except the two study 3 reassignment modes, which have
  `reassignment_enabled = true` (`reassignment_enabled_this_run` column).
- Routing: OSRM v26.11.0, Austin extract of 2026-11-04 (dataset sha256 `bf44b230729c6f6c89c3449c4be7939658b2e26056c16175f11166af5310ca2f`),
  one local server on 127.0.0.1:5000.
- Route cache: each worker had its own private copy of the warm cache. The shared cache `/workspace/fwdfix/osrm_cache_austin.jsonl`
  had sha256 `39897cb48c29657409d89311958ef48d9d776ba6775d5a2177d95b4583385332` before and after.

## Timeline (Pacific time)
- December 23, 08:02:23: the three K\* searches started in parallel. Finished 10:18:58 to 10:19:10.
- 10:19:23 to 11:42:48: fixed supply, replicate 0, alone.
- 11:42:48 to 14:32:11: serial batch, one run at a time: baseline rerun at K\* 6415, batching windows 5 to 60 s, reassignment
  re-decide all and new car only.
- 14:32:11: later batch started with half K\* (3208). 15:59:11: half K\* killed for running out of memory.
- 15:59:44: later batch resumed with half K\*. 18:09:53: half K\* killed again for running out of memory.
- 18:10:12: twice K\* (12830) and forward dispatch off started, one at a time, without half K\*. Twice K\* finished 18:35:02.
- 20:06:39: forward dispatch off killed for running out of memory.
- 21:57:50: lower-memory half K\* retry started. December 24, 03:10:01: retry killed for running out of memory; the forward
  dispatch off retry was not started.

## Timing conditions
- The K\* searches ran three at a time, so their timings are not used.
- Fixed supply, the serial baseline rerun, studies 2 and 3, twice K\* and the missing runs ran one at a time.

## Definitions
- Completion and cancellation are percent of the level's requests (30,720). Unserved requests are 0 in every finished run.
  Counts are the trailing columns. Demand is requests per minute.
- Waits: median and p90 from `run_summary.csv`; the 25th percentile is the nearest-rank percentile of completed trips'
  `wait_seconds` in `trips.csv`.
- Utilization, empty-driving share and trips per online car-hour: `benchmarks/density_metrics.py`, as in the earlier studies.
  Full window: the whole run. Steady-state window: [first request + 1,200 s, last request + 1 s).
- Online car-hours per request: sum over cars of (offline_at - online_at) in `supply_summary.csv`, divided by 3,600 and by requests.
- Matcher CPU seconds: `matcher_duration_microseconds` in `run_summary.csv`.
- K\*: the smallest probed fleet above the largest failing fleet that meets the bar. Spread is (maximum - minimum) / geometric mean.
- Changes are differences (run minus reference), in the units of the metric.

## K\* by replicate
| replicate | K\* | bound | status | converged | check below K\* | completion at K\* | cancellation at K\* | median wait (s) | p90 wait (s) | binding | utilization steady / full | trips per online car-hour steady / full | online car-hours per request |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 6415 | 6332 < K* <= 6415 | searched | yes | K = 6286, misses the bar | 99.964% | 0.036% | 244 | 595 | p90 | 70.1% / 61.5% | 4.70 / 4.07 | 0.2457 |
| 1 | 6749 | 6666 < K* <= 6749 | searched | yes | K = 6614, misses the bar | 99.971% | 0.029% | 234 | 586 | p90 | 68.2% / 59.6% | 4.58 / 3.95 | 0.2530 |
| 2 | 6915 | 6832 < K* <= 6915 | searched | yes | K = 6776, misses the bar | 99.977% | 0.023% | 233 | 594 | p90 | 67.4% / 58.7% | 4.51 / 3.90 | 0.2566 |

Geometric mean K\* 6689.7, minimum 6415, maximum 6915, spread 7.47%.
No replicate was flagged non-monotone. p90 wait is the binding condition at K\* in all three replicates.

### Search runs
| replicate | run | K | meets bar | completion | cancellation | median wait (s) | p90 wait (s) |
|---|---|---|---|---|---|---|---|
| 0 | 1 | 6666 (warm start) | yes | 99.977% | 0.023% | 218 | 541 |
| 0 | 2 | 5999 | no | 99.704% | 0.296% | 342 | 902 |
| 0 | 3 | 6332 | no | 99.964% | 0.036% | 257 | 634 |
| 0 | 4 | 6499 | yes | 99.977% | 0.023% | 230 | 562 |
| 0 | 5 | 6415 (K\*) | yes | 99.964% | 0.036% | 244 | 595 |
| 0 | 6 | 6286 | no | 99.951% | 0.049% | 262 | 649 |
| 1 | 1 | 6666 (warm start) | no | 99.961% | 0.039% | 246 | 607 |
| 1 | 2 | 7333 | yes | 99.977% | 0.023% | 198 | 514 |
| 1 | 3 | 6999 | yes | 99.974% | 0.026% | 210 | 541 |
| 1 | 4 | 6832 | yes | 99.967% | 0.033% | 221 | 566 |
| 1 | 5 | 6749 (K\*) | yes | 99.971% | 0.029% | 234 | 586 |
| 1 | 6 | 6614 | no | 99.964% | 0.036% | 251 | 628 |
| 2 | 1 | 6666 (warm start) | no | 99.928% | 0.072% | 261 | 676 |
| 2 | 2 | 7333 | yes | 99.971% | 0.029% | 203 | 532 |
| 2 | 3 | 6999 | yes | 99.974% | 0.026% | 221 | 563 |
| 2 | 4 | 6832 | no | 99.945% | 0.055% | 240 | 611 |
| 2 | 5 | 6915 (K\*) | yes | 99.977% | 0.023% | 233 | 594 |
| 2 | 6 | 6776 | no | 99.935% | 0.065% | 246 | 631 |

## Fixed supply per request (replicate 0)
| target | fleet K | realized online car-hours per request | realized minus target | within ±0.005 | completion | cancellation | median wait (s) | p90 wait (s) | meets bar | tries |
|---|---|---|---|---|---|---|---|---|---|---|
| 0.25 | 6699 | 0.2544 | +0.0044 | yes | 99.980% | 0.020% | 215 | 542 | yes | 1 |
| 0.28 | 7526 | 0.28 | +0.0000 | yes | 99.990% | 0.010% | 188 | 492 | yes | 1 |
| 0.32 | 8597 | 0.3151 | -0.0049 | yes | 99.997% | 0.003% | 161 | 438 | yes | 1 |

Each point was within ±0.005 on its first try.

## Serial baseline rerun at K\* 6415 (replicate 0)
Completion 99.964%, cancellation 0.036%, median wait 244 s,
p90 wait 595 s, meets bar: yes. The rerun reproduces the replicate 0 K\* search run:
`trips.csv`, `supply_summary.csv`, `dispatch_decisions.csv`, `supply_event_log.csv` and `matcher_summary.json` are byte-identical,
and `run_summary.csv` differs only in the matcher and router timing columns
(`identical_to_search_probe_except_timings` = true). Serial matcher CPU 301.7 s,
against 211.1 s in the parallel search.

## Study 1: fleet size around K\* (replicate 0)
| fleet | fleet K | status | completion | cancellation | 25th percentile wait (s) | median wait (s) | p90 wait (s) | meets bar | utilization steady / full | trips per online car-hour steady / full | online car-hours per request |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.5x (half K\*) | 3208 | missing | missing | missing | missing | missing | missing | missing | missing | missing | missing |
| 1x (K\*) | 6415 | finished | 99.964% | 0.036% | 114 | 244 | 595 | yes | 70.1% / 61.5% | 4.70 / 4.07 | 0.2457 |
| 2x (twice K\*) | 12830 | finished | 99.997% | 0.003% | 41 | 96 | 295 | yes | 38.6% / 33.5% | 2.59 / 2.22 | 0.4508 |

Half K\* (3208) is missing: killed for running out of memory, left no output.

## Study 2: batching windows (serial timings, K\* 6415, replicate 0)
| window (s) | completion | cancellation | median wait (s) | p90 wait (s) | meets bar | matcher CPU (s) | matcher CPU speedup versus 0 s | change median wait versus 0 s (s) | change p90 wait versus 0 s (s) |
|---|---|---|---|---|---|---|---|---|---|
| 0 | 99.964% | 0.036% | 244 | 595 | yes | 301.67 | 1.00x | 0 | 0 |
| 5 | 99.938% | 0.062% | 239 | 592 | yes | 95.61 | 3.15x | -5 | -3 |
| 10 | 99.925% | 0.075% | 239 | 597 | yes | 79.42 | 3.80x | -5 | +2 |
| 20 | 99.847% | 0.153% | 235 | 609 | no | 85.49 | 3.53x | -9 | +14 |
| 30 | 99.785% | 0.215% | 238 | 617 | no | 84.73 | 3.56x | -6 | +22 |
| 60 | 99.629% | 0.371% | 261 | 666 | no | 135.63 | 2.22x | +17 | +71 |

## Study 3: reassignment modes (serial timings, K\* 6415, replicate 0)
| mode | reassignment enabled | completion | cancellation | median wait (s) | p90 wait (s) | meets bar | reassignments | matcher CPU (s) | utilization steady | trips per online car-hour steady | change p90 wait versus off (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| re-decide all | yes | 99.984% | 0.016% | 233 | 556 | yes | 4789 | 1698.76 | 71.1% | 4.74 | -39 |
| new car only | yes | 99.974% | 0.026% | 233 | 561 | yes | 1774 | 462.63 | 70.7% | 4.73 | -34 |
| off | no | 99.964% | 0.036% | 244 | 595 | yes | 0 | 301.67 | 70.1% | 4.70 | 0 |

## Study 4: forward dispatch on / off (K\* 6415, replicate 0)
| forward dispatch | status | completion | cancellation | median wait (s) | p90 wait (s) | meets bar | forward dispatch assignments | assignments | forward dispatch share of assignments |
|---|---|---|---|---|---|---|---|---|---|
| on | finished | 99.964% | 0.036% | 244 | 595 | yes | 15015 | 30717 | 48.882% |
| off | missing | missing | missing | missing | missing | missing | missing | missing | missing |

Forward dispatch off (driver assignment queueing off) is missing: killed for running out of memory, left no output.

## Files
- `density_ladder_osrm_rates_256_requests_per_minute_k_star_level.csv`: one row for the level, with K\* by replicate, geometric mean, minimum, maximum and spread.
- `density_ladder_osrm_rates_256_requests_per_minute_k_star_by_replicate.csv`: one row per replicate, with status, bound, non-monotone flag, and results at K\*.
- `density_ladder_osrm_rates_256_requests_per_minute_k_star_search_runs.csv`: one row per search run (18 rows).
- `density_ladder_osrm_rates_256_requests_per_minute_fixed_supply_points.csv`: one row per target, the chosen try.
- `density_ladder_osrm_rates_256_requests_per_minute_fixed_supply_tries.csv`: one row per try.
- `density_ladder_osrm_rates_256_requests_per_minute_baseline_serial_rerun.csv`: the serial rerun of the replicate 0 K\* run.
- `density_ladder_osrm_rates_256_requests_per_minute_study1_fleet_size.csv`: half K\* (missing), K\* and twice K\*.
- `density_ladder_osrm_rates_256_requests_per_minute_study2_batching_windows.csv`: 0 s (serial baseline rerun) and 5, 10, 20, 30 and 60 s.
- `density_ladder_osrm_rates_256_requests_per_minute_study3_reassignment_modes.csv`: re-decide all, new car only and off (serial baseline rerun).
- `density_ladder_osrm_rates_256_requests_per_minute_study4_forward_dispatch.csv`: forward dispatch on (serial baseline rerun) and off (missing).
- Completion and cancellation are percent of requests. Counts (`requests`, `completed`, `canceled`, `unserved`) are
  trailing columns. Demand is requests per minute.
- Every row carries provenance: main commit, binary commit and sha256, settings sha256, settings file sha256 without the
  cache path, configuration sha256, reassignment, routing, OSRM version and dataset, and the bar.
- The CSVs were built from the saved run outputs only, with `build_results_256.py` plus the missing-run rows described above.
  Nothing was rerun for this pull request.
