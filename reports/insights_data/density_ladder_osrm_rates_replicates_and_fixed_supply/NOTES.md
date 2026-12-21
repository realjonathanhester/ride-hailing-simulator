# Extra replicates and fixed supply per request, rate-based density ladder on real roads (OSRM)

Descriptive only. No significance claims, no public claims.

## What was run
Two pieces of work on the December 16 rate ladder setup (`reports/insights_data/density_ladder_osrm_rates`, pull request #74):

1. **Two more replicates at each of the 8 levels** (1, 2, 4, 8, 16, 32, 64 and 128 requests per minute): replicates 3 and 4
   at 1 and 2 requests per minute, replicates 1 and 2 at 4 to 128 requests per minute. 16 fleet searches.
2. **Fixed supply per request**: one run each at 0.25, 0.28 and 0.32 online car-hours per request, at every level,
   replicate 0. 24 points, 47 tries in all.

Setup, the same as December 16:
- Main 5c5a080. Simulator binary built from 0e2e179 (sha256 `4ef8c99e…`); the simulator and benchmark code
  are unchanged between 0e2e179 and 5c5a080.
- Configuration `benchmarks/density_ladder_rates_osrm.toml` (sha256 `ca3c3152…`): OSRM real roads,
  `reassignment_enabled = false`, bar of completion at least 98% and p90 wait at most 600 s, no median condition,
  search tolerance max(2 cars, 2%), at most 8 runs per level and replicate, warm starts 62, 93, 167, 288, 505, 949, 1893
  and 3799 (the configured warm starts; the command line has no start-fleet override).
- Settings: `benchmarks/density_study_settings.toml` with `routing = "osrm"` and an `[osrm]` block. The settings
  sha256 written by the simulator is `3e743f03…`, the same as December 16. Each work folder's settings file differs only
  in its private `cache_path`; with that line removed, every settings file (December 16 and December 20) has sha256
  `78b1aeba…`.
- Routing: OSRM v26.11.0, Austin extract of 2026-11-04 (dataset sha256 `bf44b230…`), one local server.
- Mapping: the window is 2 hours, so r requests per minute is r × 120 requests, and the ladder multiple is r × 0.12.
- Ladder inputs: the December 16 ladder (`build_density_ladder.py --rates-per-minute … --replicates 0 1 2`, seed 20161001).
  A fresh replicate 0 build matched the December 16 ladder byte for byte at all 8 levels. Replicates 3 and 4 at 1 and 2
  requests per minute were built with the same command and `--replicates 3 4`.
- Route cache: every search cell and every fixed-supply level had its own private copy of the warm cache
  (`/workspace/density/insights_1b/osrm_cache_copy.jsonl`, sha256 `b1cb3b3f…`). The shared cache
  `/workspace/fwdfix/osrm_cache_austin.jsonl` had sha256
  `39897cb48c29657409d89311958ef48d9d776ba6775d5a2177d95b4583385332` before and after.

## Timeline (Pacific time, December 20, 2026)
- 13:41:11 item 1 started, 3 cells at a time (the two 128 requests per minute replicates ran together).
- About 14:18 the computer restarted. It interrupted the 128 requests per minute replicate 1 search after 2 probes
  (K = 3799 and K = 3419). The other 15 searches had finished or finished before the restart; none was rerun.
- 14:22:18 the 128 requests per minute replicate 1 search was restarted from scratch, alone. Its first two probes
  reproduced the interrupted run exactly (K = 3799: completion 99.980%, p90 502 s; K = 3419: completion 99.974%, p90 563 s).
  It finished at 15:19:57.
- 14:22:28 item 2 started for 1 to 32 requests per minute, alongside the restarted search; finished 14:33:44.
- 14:35:25 to 15:04:00 item 2 at 64 requests per minute; 15:06:56 to 15:33:58 item 2 at 128 requests per minute.
- 15:36 the OSRM server was stopped and the shared cache checked.
- Wall time from 13:41 to 15:34 is about 1 hour 53 minutes.

## Item 1: K* by replicate
K* is the smallest probed fleet above the largest failing fleet that meets the bar. The geometric mean and the spread
cover every replicate of the level, December 16 and December 20. Spread is (maximum − minimum) / geometric mean.
The December 16 replicates are 0, 1 and 2 at 1 and 2 requests per minute, and 0 only at 4 to 128 requests per minute.

| requests per minute | K* by replicate | geometric mean | minimum | maximum | spread |
|---|---|---|---|---|---|
| 1 | 0: 55, 1: 60, 2: 82, 3: 75, 4: 75 | 68.6 | 55 | 82 | 39.3% |
| 2 | 0: 101, 1: 95, 2: 98, 3: 131, 4: 100 | 104.3 | 95 | 131 | 34.5% |
| 4 | 0: 181, 1: 142, 2: 158 | 159.5 | 142 | 181 | 24.4% |
| 8 | 0: 284, 1: 239, 2: 280 | 266.9 | 239 | 284 | 16.9% |
| 16 | 0: 492, 1: 492, 2: 517 | 500.2 | 492 | 517 | 5.0% |
| 32 | 0: 937, 1: 913, 2: 949 | 932.9 | 913 | 949 | 3.9% |
| 64 | 0: 1703, 1: 1750, 2: 1798 | 1749.9 | 1703 | 1798 | 5.4% |
| 128 | 0: 3333, 1: 3376, 2: 3514 | 3406.8 | 3333 | 3514 | 5.3% |

- Every search has status `searched` and converged.
- 2 requests per minute replicate 3: K* 131, and the check below K* (K = 128) passed, so `non_monotone` is true for that
  cell. K* is reported as the search found it. All other new cells have `non_monotone` false.
- p90 wait is the binding condition at K* in the new cells, as on December 16.

## Item 2: fixed supply per request
- Online car-hours are the sum over cars of (offline_at − online_at) in the run's `output/supply_summary.csv`, divided by
  3,600. Online car-hours per request divide that by the level's requests.
- Starting guess: the fleet K whose scheduled shift hours in `supply_ramped.csv`, times 1.09, match the target.
  After a miss, K was rescaled by target / realized. At most 3 tries per point. For each point the try closest to the
  target is reported.
- At 128 requests per minute the scheduled-hours curve was sampled every 25 cars and interpolated, because ramping every
  fleet size up to 17,937 cars was slow. This only sets the starting guess; the guesses it gave at 32 and 64 requests per
  minute were within 2 cars of the full-curve guesses.
- `trips.csv` and `supply_event_log.csv` are kept for all 47 tries, in the run folders on the computer
  (`/workspace/rate_ladder_replicates_fixed_supply/item2/`). They are not committed.
- **Reused points: none.** The only December 16 replicate 0 probe that kept `trips.csv` and the event log and is within
  ±0.005 of a target is 32 requests per minute, K = 937 (K*), realized 0.2797, for the 0.28 target. It was not reused:
  the 32 requests per minute level had already run before reuse was considered, and its own run (K = 947, realized 0.2819)
  is within tolerance. Other December 16 probes within ±0.005 of a target did not keep `trips.csv` or the event log.

| requests per minute | target | fleet K | realized car-hours per request | completion | cancellation | median wait | p90 wait | tries |
|---|---|---|---|---|---|---|---|---|
| 1 | 0.25 | 24 | 0.2416 | 81.667% | 18.333% | 837 s | 1156 s | 3 |
| 1 | 0.28 | 25 | 0.2742 | 85.833% | 14.167% | 833 s | 1092 s | 3 |
| 1 | 0.32 | 29 | 0.3234 | 94.167% | 5.833% | 665 s | 1036 s | 1 |
| 2 | 0.25 | 54 | 0.2495 | 79.167% | 20.833% | 988 s | 1150 s | 3 |
| 2 | 0.28 | 59 | 0.2807 | 87.500% | 12.500% | 890 s | 1139 s | 2 |
| 2 | 0.32 | 71 | 0.3240 | 97.500% | 2.500% | 609 s | 945 s | 2 |
| 4 | 0.25 | 103 | 0.2484 | 85.625% | 14.375% | 938 s | 1143 s | 2 |
| 4 | 0.28 | 116 | 0.2798 | 91.875% | 8.125% | 848 s | 1116 s | 2 |
| 4 | 0.32 | 141 | 0.3252 | 99.167% | 0.833% | 647 s | 941 s | 3 |
| 8 | 0.25 | 199 | 0.2548 | 90.208% | 9.792% | 777 s | 1142 s | 2 |
| 8 | 0.28 | 222 | 0.2777 | 95.208% | 4.792% | 587 s | 1087 s | 3 |
| 8 | 0.32 | 271 | 0.3207 | 99.583% | 0.417% | 332 s | 665 s | 1 |
| 16 | 0.25 | 384 | 0.2510 | 93.333% | 6.667% | 583 s | 1114 s | 2 |
| 16 | 0.28 | 458 | 0.2813 | 99.583% | 0.417% | 317 s | 725 s | 2 |
| 16 | 0.32 | 536 | 0.3161 | 99.844% | 0.156% | 233 s | 530 s | 1 |
| 32 | 0.25 | 779 | 0.2497 | 95.938% | 4.062% | 461 s | 1109 s | 3 |
| 32 | 0.28 | 947 | 0.2819 | 99.896% | 0.104% | 254 s | 560 s | 1 |
| 32 | 0.32 | 1092 | 0.3173 | 99.896% | 0.104% | 196 s | 437 s | 2 |
| 64 | 0.25 | 1621 | 0.2541 | 99.857% | 0.143% | 300 s | 721 s | 2 |
| 64 | 0.28 | 1885 | 0.2800 | 99.961% | 0.039% | 205 s | 487 s | 1 |
| 64 | 0.32 | 2150 | 0.3152 | 99.974% | 0.026% | 176 s | 414 s | 1 |
| 128 | 0.25 | 3257 | 0.2511 | 99.948% | 0.052% | 260 s | 620 s | 2 |
| 128 | 0.28 | 3780 | 0.2803 | 99.987% | 0.013% | 197 s | 493 s | 1 |
| 128 | 0.32 | 4367 | 0.3197 | 99.987% | 0.013% | 171 s | 434 s | 2 |

**Points outside ±0.005 after 3 tries** (closest try kept, flagged in `within_tolerance_plus_minus_0_005`):
- 1 request per minute, target 0.25: K = 24, realized 0.2416 (−0.0084). The neighbouring fleets gave 0.2361 (K = 23) and
  0.2742 (K = 25), so no fleet lands within ±0.005.
- 1 request per minute, target 0.28: K = 25, realized 0.2742 (−0.0058). The neighbouring fleets gave 0.2416 (K = 24) and
  0.2911 (K = 26).
- 4 requests per minute, target 0.32: K = 141, realized 0.3252 (+0.0052). Tries at K = 147 and K = 144 gave 0.3259 and
  0.3276.

At 1 request per minute one car changes realized car-hours per request by about 0.02 to 0.04, more than the ±0.005 band.

## Files
- `…_item1_levels.csv`: one row per level, with K* by replicate, geometric mean, minimum, maximum and spread.
- `…_item1_replicates.csv`: one row per level and replicate (December 16 and December 20), with status, bound,
  non-monotone flag, and completion, cancellation, median and p90 wait at K*.
- `…_item1_runs.csv`: one row per search run of every cell, December 16 and December 20.
- `…_item2_points.csv`: one row per level and target, the chosen try.
- `…_item2_tries.csv`: one row per try.
- Completion and cancellation are percent of requests. Counts (`requests`, `completed`, `canceled`, `unserved`) are
  trailing columns. Demand is requests per minute.
- Every row carries provenance: main commit, binary commit and sha256, settings sha256, settings file sha256 without the
  cache path, configuration sha256, reassignment, routing, OSRM version and dataset, and the bar.
