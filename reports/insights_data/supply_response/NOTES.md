# Supply-response curves with reassignment off (insights data, study 2)

Descriptive only. No significance claims, no public claims.

## What was run
- Commit 7cc77d7 (main), `benchmarks/density_study_settings.toml` (file sha256 `0439bee1...`, run settings sha256 `df3662e2...`, the
  `dispatch_simple` family): straight-line routing at 8 m/s, `reassignment_enabled = false`; `reassignment_mode` is the default
  `re_decide_all`, inactive while reassignment is off. Every row carries these.
- Same method as #60 (`benchmarks/density_supply_response.py`): levels 1/4x, 1x and 4x of the Austin ladder, replicates 0 to 2, and for
  each replicate the grid K / K* = 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0 around that replicate's own K*, taken from the
  reassignment-off ladder rerun (#64): 1/4x 127, 120, 169; 1x 318, 290, 314; 4x 1014, 1045, 1061. K is the nearest car (halves up),
  capped at the replicate's supply master.
- 90 grid points: 9 reused (the K* run of each replicate, from the #64 searches, hashes verified) and 81 new, run one at a time. Elapsed
  12.4 minutes (11:56-12:08 PT), including building the tables.
- One point is capped: 1/4x replicate 2 at K / K* = 2.0 would be 338 cars but the supply master has 285 (K / K* = 1.69). It is flagged
  `capped` and its K is the capped one. Nothing was capped in #60.

## Files
- `supply_response_replicates.csv`: one row per (level, replicate, grid point). K, K*, K / K*, cars per request, source (reused or new),
  per run wall time, completion and cancellation as percent of the requests in the window, median and p90 wait, utilization, empty share,
  kilometres per trip and trips per vehicle-hour for the full and steady windows, then the reassignment-on values of the same replicate and
  grid ratio and the change. Counts (`*_requests`, `*_completed`, `*_canceled`) are the trailing columns.
- `supply_response_levels.csv`: one row per (level, grid ratio): the mean over the replicates (min and max for full-window completion and p90),
  the reassignment-on mean and the change, counts summed and trailing.
- Generator: `benchmarks/insights_supply_response.py` (reads the `density_supply_response.py` CSV, the probe logs and the committed
  reassignment-on CSV `benchmarks/density_supply_response/density_supply_response.csv`).

## Windows and definitions
- Full window: every request of the run. Steady window: first request + 1,200 s to the last request + 1 s.
- Completion and cancellation are percent of the requests made in the window; wait percentiles are nearest rank over the completed trips
  requested in the window.
- `steady_dropoffs_percent_of_requests_made` (named `steady_completion_by_dropoff_percent` in #60) is the trips dropped off inside the steady
  window divided by the requests made inside it. It is a flow ratio, not a completion rate: a dropoff in the window can belong to a request
  made before it, so it can pass 100% (the largest value here is 104.3%) when the fleet is large and the queue is short. The steady
  completion rate is `steady_completion_percent`. The committed #60 CSV's header is renamed to match (values unchanged).

## Reassignment-on comparison
It lines up by level, replicate and grid ratio. Each study scales its own K*, so the fleets differ by the K* change: 1/4x +12.6% on average
(K* 137.1 against 121.8), within about 2% at 1x and above. At 1/4x the reassignment-off fleets are therefore larger at the same ratio, which
is why that level's utilization is lower and its waits shorter at the same K / K* than in #60. At 1x and 4x the curves are close: the mean completion differs by at most 2.3 percentage points (at 0.5 K*, 1x) and by under 1 point at
every other ratio from 0.6 up; above 1.0 K* it differs by under 0.2 points. The p90 at 0.9 K* is about 54 s higher at 1x (690 against
636 s) and 60 s higher at 4x (920 against 860 s), and 62 s higher at 0.8 K* at 1x; elsewhere it is within about 20 s. These are means of three
replicates; the replicate ranges are in the levels file.

Mean over the 3 replicates, full window, reassignment off (reassignment on in brackets):

| K / K* | 1/4× completion % | 1/4× p90 (s) | 1/4× utilization | 1× completion % | 1× p90 (s) | 1× utilization | 4× completion % | 4× p90 (s) | 4× utilization |
|---|---|---|---|---|---|---|---|---|---|
| 0.5 | 92.40 (87.07) | 950 (1028) | 0.488 (0.504) | 65.63 (63.33) | 1174 (1178) | 0.577 (0.579) | 61.01 (60.52) | 1184 (1184) | 0.630 (0.634) |
| 0.6 | 95.47 (95.33) | 923 (933) | 0.449 (0.488) | 79.23 (78.30) | 1174 (1173) | 0.578 (0.579) | 71.62 (71.38) | 1181 (1181) | 0.624 (0.627) |
| 0.7 | 98.40 (97.07) | 711 (750) | 0.417 (0.455) | 89.93 (89.57) | 1157 (1154) | 0.570 (0.579) | 83.88 (83.96) | 1174 (1174) | 0.632 (0.635) |
| 0.8 | 99.07 (98.93) | 600 (623) | 0.379 (0.415) | 97.17 (96.43) | 971 (909) | 0.570 (0.577) | 92.83 (92.38) | 1145 (1147) | 0.633 (0.637) |
| 0.9 | 99.33 (98.80) | 518 (547) | 0.337 (0.370) | 99.27 (99.13) | 690 (636) | 0.547 (0.555) | 99.22 (99.40) | 920 (860) | 0.629 (0.637) |
| 1.0 | 99.60 (99.60) | 488 (525) | 0.308 (0.342) | 99.60 (99.60) | 516 (512) | 0.508 (0.515) | 99.91 (99.91) | 545 (533) | 0.595 (0.602) |
| 1.1 | 99.73 (99.60) | 455 (482) | 0.282 (0.312) | 99.77 (99.73) | 437 (441) | 0.470 (0.477) | 99.94 (99.92) | 447 (449) | 0.551 (0.556) |
| 1.25 | 99.73 (99.73) | 426 (455) | 0.255 (0.279) | 99.80 (99.80) | 384 (382) | 0.416 (0.426) | 99.97 (99.95) | 391 (372) | 0.495 (0.501) |
| 1.5 | 99.87 (99.73) | 371 (392) | 0.215 (0.237) | 99.90 (99.90) | 317 (318) | 0.350 (0.355) | 99.97 (99.97) | 296 (289) | 0.422 (0.427) |
| 2.0 | 99.87 (99.87) | 331 (343) | 0.170 (0.182) | 100.00 (100.00) | 262 (260) | 0.269 (0.273) | 99.97 (99.97) | 206 (207) | 0.322 (0.326) |

## Caveats
- Three replicates per level; the min and max over replicates are in the levels file. The 1/4x level is the noisiest (K* 120 to 169).
- The bar is completion >= 99.5%, median <= 224 s, p90 <= 550 s. Below K* completion and p90 are steep; above K* completion is flat near
  100% while p90 and utilization keep falling.
- Only K* runs could be reused (the searches delete the other runs' trips and event logs), so all other points are new runs.
