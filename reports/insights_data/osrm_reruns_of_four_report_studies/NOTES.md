# OSRM reruns of four report studies, rate-based density ladder on real roads

Descriptive only. No significance claims, no public claims.

## What was run
Four studies that earlier used straight-line routing, rerun on OSRM real roads with the December 16 rate ladder setup
(`reports/insights_data/density_ladder_osrm_rates`, pull request #74). All runs: replicate 0, reassignment off except
study 3, bar of completion at least 98% and p90 wait at most 600 s, no median condition.

1. **Fleet size around K\***: 0.5x and 2x each level's December 16 OSRM K\*, all 8 levels, 16 new runs. The 1x reference is the
   serial rerun of the December 16 K\* run.
2. **Batching windows**: 5, 10, 20, 30 and 60 s, all 8 levels, at the December 16 K\*, 40 new runs. 0 s is the serial rerun.
3. **Reassignment modes**: re-decide all and new car only, all 8 levels, at the December 16 reassignment-off K\*, 16 new runs.
   Off is the serial rerun.
4. **Forward dispatch off** (`forward_dispatch_enabled = false`) against the default on, all 8 levels, at the December 16 K\*,
   8 new runs. On is the serial rerun.

**Reference run.** The December 16 K\* runs kept `trips.csv`, `supply_event_log.csv` and a matcher CPU time, but that time came
from the December 16 parallel batch, so it is not a serial timing. The 8 K\* runs were therefore rerun one at a time (serial), and the
reruns are the 1x, 0 s, off and on references in all four studies. No December 16 run is reused as a reported row. Each serial rerun
reproduces its December 16 run exactly: `trips.csv`, `supply_summary.csv`, `dispatch_decisions.csv`, `supply_event_log.csv`,
`matcher_summary.json` and the fleet file `supply_ramped.csv` are byte-identical, and `run_summary.csv` differs only in the
matcher and router timing columns (see `osrm_four_studies_baseline_serial_reruns.csv`).

In all, 88 runs: 8 serial reference reruns, 40 batching, 16 reassignment, 16 fleet size and 8 forward dispatch off. All exited 0.
`trips.csv` and `supply_event_log.csv` are kept for all 88 runs in the run folders on the computer
(`/workspace/osrm_four_studies/runs/`). They are not committed.

## Setup and provenance
- Main 5c5a080. Simulator binary built from 0e2e179 (sha256 `4ef8c99e021f519e12615001544c0ef9c1c4777555f4a890c52cb495c8fc43f8`);
  the simulator is unchanged between 0e2e179 and 5c5a080. No simulator code change.
- Configuration `benchmarks/density_ladder_rates_osrm.toml` (sha256 `ca3c31521a6ce99b1a5bc06ccc068dacfe88f1f9f16112dc5e9e8e5aac210fd7`):
  OSRM real roads, `reassignment_enabled = false`.
- Ladder inputs: the December 16 ladder, replicate 0 folders `multiple_<multiple>_replicate_0`. The window is 2 hours, so
  r requests per minute is r x 120 requests, and the ladder multiple is r x 0.12.
- December 16 OSRM reassignment-off K\* (replicate 0): 1 per minute 55, 2 per minute 101, 4 per minute 181, 8 per minute 284,
  16 per minute 492, 32 per minute 937, 64 per minute 1703, 128 per minute 3333.
- Settings: the December 16 ladder settings (`benchmarks/density_study_settings.toml` with `routing = "osrm"` and an `[osrm]` block).
  Settings sha256 written by the simulator, and the settings file sha256 with the private `cache_path` and `matching_config` lines removed:
  - default (reference, study 1, study 4 on): run `3e743f03`, file `78b1aeba`;
  - batching windows 5, 10, 20, 30, 60 s (`batch_matching_interval_seconds` plus `[dispatch] batch_assignment_enabled = true` in a
    matching config): run `600643c9`, `34dabc7a`, `488f27c1`, `2b1c4102`, `a5679294`; file `46d605ea`, `3001e0fc`, `9205502a`, `e10e45ed`, `e045d28d`;
    matching configuration `aad13411`;
  - re-decide all and new car only (`reassignment_enabled = true`; new car only adds `[dispatch] reassignment_mode = "new_car_only"`):
    run `c6993aef`, file `75d1db52`; new car only matching configuration `8bd4205e`;
  - forward dispatch off (`[dispatch] forward_dispatch_enabled = false` in a matching config): run `3e743f03` (the matching config path is
    not part of the core settings), matching configuration `9338402e`; default matching configuration `41233c59`.
  The per-run values are in the columns `settings_sha256_run` and `matcher_config_sha256`.
- Routing: OSRM v26.11.0, Austin extract of 2026-11-04 (dataset sha256 `bf44b230729c6f6c89c3449c4be7939658b2e26056c16175f11166af5310ca2f`),
  one local server on 127.0.0.1:5000, started for this work and stopped afterwards.
- Route cache: each worker (serial, worker_a, worker_b) had its own private copy of the warm cache
  (`/workspace/density/insights_1b/osrm_cache_copy.jsonl`, sha256 `b1cb3b3f...`). The shared cache
  `/workspace/fwdfix/osrm_cache_austin.jsonl` had sha256 `39897cb48c29657409d89311958ef48d9d776ba6775d5a2177d95b4583385332`
  before and after.

## Timeline (Pacific time, December 20, 2026)
- 15:38:51 start; serial batch started 15:39:30 (reference reruns, then study 2, then study 3, one run at a time, nothing else running).
- 16:40:45 serial batch finished (64 runs, all exit 0).
- 16:40:50 studies 1 and 4 started on two workers in parallel (worker_a: 64, 16, 4 and 1 requests per minute; worker_b: 128, 32, 8 and
  2 requests per minute). Finished 18:06:44.
- About 18:10 the OSRM server was stopped and the shared cache checked.
- Wall time from 15:38:51 to 18:06:44 is 2 hours 28 minutes. The simulator's own wall time summed over the 88 runs is about 9,760 s.

## Timing conditions
- Studies 2 and 3, and the reference reruns: serial, so their matcher CPU seconds are valid single-run timings. The box is shared
  with other agents, so small differences at low rates (fractions of a second) are noise.
- Studies 1 and 4: two workers in parallel. Their matcher CPU and wall seconds are not serial timings and are not compared.
  Study 1 does not use timings.

## Definitions
- Completion and cancellation are percent of the level's requests. Unserved requests are 0 in every run. Counts are the trailing columns.
- Waits: median and p90 from `run_summary.csv`; the 25th percentile is the nearest-rank percentile of completed trips' `wait_seconds`
  in `trips.csv` (the same nearest-rank rule reproduces the simulator's median).
- Utilization, empty-driving share and trips per online car-hour: `benchmarks/density_metrics.py`, as in the earlier studies.
  Utilization is on-trip car seconds / online car seconds; empty share is (idle + en-route + repositioning metres) / all metres;
  trips per online car-hour is completed trips / online car hours. Full window: the whole run. Steady-state window:
  [first request + 1,200 s, last request + 1 s), the same definition as the earlier reassignment-mode study.
- Online car-hours per request: sum over cars of (offline_at - online_at) in `supply_summary.csv`, divided by 3,600 and by requests.
- Matcher CPU seconds: `matcher_duration_microseconds` in `run_summary.csv`.
- Forward dispatch usage: `forward_dispatch_assignments` in `matcher_summary.json`, which equals the `dispatch_decisions.csv` rows with
  `candidate_kind = forward_dispatch`. Share of assignments is that count / `assignments`.
- Changes are differences (mode minus reference), in the units of the metric (percentage points for rates, shares and utilization).

## Study 1: fleet size around K\*
0.5x K\* is rounded to the nearest integer, halves rounded up: 1 per minute 28 (27.5), 2 per minute 51 (50.5), 4 per minute 91 (90.5),
8 per minute 142, 16 per minute 246, 32 per minute 469 (468.5), 64 per minute 852 (851.5), 128 per minute 1,667 (1,666.5). 2x K\* is exact.

| requests per minute | fleet | fleet K | completion | cancellation | 25th percentile wait (s) | median wait (s) | p90 wait (s) | meets bar | utilization steady / full | trips per online car-hour steady / full | empty share steady / full | online car-hours per request |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 0.5x | 28 | 90.833% | 9.167% | 472 | 679 | 1080 | no | 51.7% / 45.9% | 3.61 / 2.97 | 41.5% / 39.6% | 0.3059 |
| 1 | 1x (K*) | 55 | 100.000% | 0.000% | 204 | 312 | 548 | yes | 35.1% / 30.5% | 2.33 / 1.92 | 31.6% / 29.9% | 0.5197 |
| 1 | 2x | 110 | 100.000% | 0.000% | 130 | 219 | 421 | yes | 18.1% / 16.4% | 1.18 / 1.03 | 22.6% / 21.8% | 0.9679 |
| 2 | 0.5x | 51 | 75.000% | 25.000% | 795 | 1004 | 1148 | no | 54.7% / 49.2% | 3.55 / 3.25 | 40.8% / 41.0% | 0.2310 |
| 2 | 1x (K*) | 101 | 100.000% | 0.000% | 224 | 325 | 580 | yes | 44.2% / 37.2% | 2.87 / 2.39 | 29.6% / 28.9% | 0.4186 |
| 2 | 2x | 202 | 100.000% | 0.000% | 113 | 198 | 431 | yes | 22.3% / 19.0% | 1.45 / 1.22 | 20.9% / 21.2% | 0.8172 |
| 4 | 0.5x | 91 | 77.083% | 22.917% | 811 | 1001 | 1154 | no | 55.5% / 50.4% | 3.80 / 3.49 | 40.8% / 40.5% | 0.2210 |
| 4 | 1x (K*) | 181 | 99.792% | 0.208% | 242 | 343 | 579 | yes | 47.1% / 39.5% | 3.03 / 2.56 | 28.3% / 27.7% | 0.3902 |
| 4 | 2x | 362 | 99.792% | 0.208% | 98 | 182 | 372 | yes | 24.8% / 20.9% | 1.60 / 1.36 | 17.6% / 17.4% | 0.7358 |
| 8 | 0.5x | 142 | 64.583% | 35.417% | 774 | 1017 | 1164 | no | 58.4% / 52.1% | 4.12 / 3.67 | 36.5% / 35.6% | 0.1758 |
| 8 | 1x (K*) | 284 | 99.479% | 0.521% | 182 | 296 | 592 | yes | 53.8% / 45.7% | 3.53 / 3.00 | 25.5% / 24.3% | 0.3319 |
| 8 | 2x | 568 | 99.896% | 0.104% | 88 | 153 | 342 | yes | 29.0% / 24.6% | 1.92 / 1.61 | 16.5% / 16.0% | 0.6212 |
| 16 | 0.5x | 246 | 60.885% | 39.115% | 818 | 1044 | 1173 | no | 60.5% / 53.8% | 4.25 / 3.80 | 33.7% / 33.2% | 0.1603 |
| 16 | 1x (K*) | 492 | 99.740% | 0.260% | 171 | 280 | 585 | yes | 58.4% / 50.2% | 3.91 / 3.36 | 23.8% / 23.1% | 0.2973 |
| 16 | 2x | 984 | 99.896% | 0.104% | 79 | 141 | 319 | yes | 31.9% / 27.3% | 2.16 / 1.83 | 14.6% / 14.1% | 0.5458 |
| 32 | 0.5x | 469 | 63.021% | 36.979% | 842 | 1063 | 1179 | no | 60.8% / 55.9% | 4.52 / 4.10 | 33.6% / 31.9% | 0.1537 |
| 32 | 1x (K*) | 937 | 99.922% | 0.078% | 148 | 260 | 577 | yes | 61.3% / 53.1% | 4.14 / 3.57 | 22.3% / 21.2% | 0.2797 |
| 32 | 2x | 1874 | 100.000% | 0.000% | 70 | 122 | 296 | yes | 32.8% / 28.1% | 2.23 / 1.90 | 13.0% / 12.3% | 0.5265 |
| 64 | 0.5x | 852 | 58.190% | 41.810% | 864 | 1073 | 1182 | no | 62.8% / 58.4% | 4.56 / 4.20 | 31.5% / 29.8% | 0.1387 |
| 64 | 1x (K*) | 1703 | 99.922% | 0.078% | 137 | 254 | 592 | yes | 65.6% / 57.3% | 4.40 / 3.82 | 20.6% / 19.8% | 0.2617 |
| 64 | 2x | 3406 | 100.000% | 0.000% | 64 | 115 | 297 | yes | 36.5% / 31.6% | 2.46 / 2.11 | 12.1% / 11.4% | 0.4741 |
| 128 | 0.5x | 1667 | 58.743% | 41.257% | 858 | 1078 | 1184 | no | 63.7% / 59.6% | 4.61 / 4.27 | 30.4% / 28.3% | 0.1375 |
| 128 | 1x (K*) | 3333 | 99.954% | 0.046% | 117 | 239 | 584 | yes | 67.2% / 58.9% | 4.50 / 3.91 | 19.2% / 18.0% | 0.2559 |
| 128 | 2x | 6666 | 100.000% | 0.000% | 52 | 104 | 284 | yes | 37.1% / 32.3% | 2.50 / 2.15 | 9.9% / 9.2% | 0.4660 |

## Study 2: batching windows (serial timings)
| requests per minute | window (s) | completion | cancellation | median wait (s) | p90 wait (s) | meets bar | matcher CPU (s) | matcher CPU speedup versus 0 s | change median wait versus 0 s (s) | change p90 wait versus 0 s (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 0 | 100.000% | 0.000% | 312 | 548 | yes | 0.37 | 1.00x | 0 | 0 |
| 1 | 5 | 100.000% | 0.000% | 314 | 552 | yes | 0.05 | 7.68x | 2 | 4 |
| 1 | 10 | 100.000% | 0.000% | 310 | 557 | yes | 0.04 | 8.65x | -2 | 9 |
| 1 | 20 | 100.000% | 0.000% | 332 | 589 | yes | 0.05 | 6.68x | 20 | 41 |
| 1 | 30 | 100.000% | 0.000% | 353 | 615 | no | 0.05 | 7.81x | 41 | 67 |
| 1 | 60 | 100.000% | 0.000% | 353 | 653 | no | 0.05 | 7.42x | 41 | 105 |
| 2 | 0 | 100.000% | 0.000% | 325 | 580 | yes | 0.52 | 1.00x | 0 | 0 |
| 2 | 5 | 100.000% | 0.000% | 337 | 624 | no | 0.14 | 3.62x | 12 | 44 |
| 2 | 10 | 100.000% | 0.000% | 337 | 604 | no | 0.06 | 8.34x | 12 | 24 |
| 2 | 20 | 100.000% | 0.000% | 339 | 641 | no | 0.12 | 4.35x | 14 | 61 |
| 2 | 30 | 100.000% | 0.000% | 337 | 678 | no | 0.10 | 5.39x | 12 | 98 |
| 2 | 60 | 100.000% | 0.000% | 366 | 696 | no | 0.05 | 9.87x | 41 | 116 |
| 4 | 0 | 99.792% | 0.208% | 343 | 579 | yes | 1.09 | 1.00x | 0 | 0 |
| 4 | 5 | 99.792% | 0.208% | 365 | 642 | no | 0.51 | 2.17x | 22 | 63 |
| 4 | 10 | 99.792% | 0.208% | 369 | 618 | no | 0.24 | 4.54x | 26 | 39 |
| 4 | 20 | 99.792% | 0.208% | 369 | 620 | no | 0.24 | 4.61x | 26 | 41 |
| 4 | 30 | 99.583% | 0.417% | 347 | 574 | yes | 0.27 | 4.08x | 4 | -5 |
| 4 | 60 | 99.792% | 0.208% | 335 | 587 | yes | 0.28 | 3.96x | -8 | 8 |
| 8 | 0 | 99.479% | 0.521% | 296 | 592 | yes | 1.03 | 1.00x | 0 | 0 |
| 8 | 5 | 99.479% | 0.521% | 309 | 598 | yes | 0.60 | 1.73x | 13 | 6 |
| 8 | 10 | 99.375% | 0.625% | 294 | 589 | yes | 0.38 | 2.74x | -2 | -3 |
| 8 | 20 | 99.688% | 0.312% | 300 | 596 | yes | 0.33 | 3.17x | 4 | 4 |
| 8 | 30 | 99.688% | 0.312% | 314 | 599 | yes | 0.35 | 2.99x | 18 | 7 |
| 8 | 60 | 99.375% | 0.625% | 321 | 593 | yes | 0.33 | 3.14x | 25 | 1 |
| 16 | 0 | 99.740% | 0.260% | 280 | 585 | yes | 5.87 | 1.00x | 0 | 0 |
| 16 | 5 | 99.792% | 0.208% | 258 | 561 | yes | 2.18 | 2.69x | -22 | -24 |
| 16 | 10 | 99.792% | 0.208% | 272 | 576 | yes | 2.07 | 2.83x | -8 | -9 |
| 16 | 20 | 99.688% | 0.312% | 270 | 568 | yes | 1.72 | 3.41x | -10 | -17 |
| 16 | 30 | 99.792% | 0.208% | 286 | 592 | yes | 1.46 | 4.01x | 6 | 7 |
| 16 | 60 | 99.688% | 0.312% | 291 | 604 | no | 1.85 | 3.17x | 11 | 19 |
| 32 | 0 | 99.922% | 0.078% | 260 | 577 | yes | 8.59 | 1.00x | 0 | 0 |
| 32 | 5 | 99.818% | 0.182% | 254 | 563 | yes | 4.15 | 2.07x | -6 | -14 |
| 32 | 10 | 99.818% | 0.182% | 256 | 566 | yes | 3.40 | 2.53x | -4 | -11 |
| 32 | 20 | 99.844% | 0.156% | 263 | 578 | yes | 3.58 | 2.40x | 3 | 1 |
| 32 | 30 | 99.844% | 0.156% | 255 | 557 | yes | 3.59 | 2.39x | -5 | -20 |
| 32 | 60 | 99.766% | 0.234% | 268 | 580 | yes | 4.55 | 1.89x | 8 | 3 |
| 64 | 0 | 99.922% | 0.078% | 254 | 592 | yes | 28.30 | 1.00x | 0 | 0 |
| 64 | 5 | 99.896% | 0.104% | 257 | 617 | no | 13.19 | 2.15x | 3 | 25 |
| 64 | 10 | 99.883% | 0.117% | 264 | 602 | no | 8.92 | 3.17x | 10 | 10 |
| 64 | 20 | 99.844% | 0.156% | 261 | 588 | yes | 9.31 | 3.04x | 7 | -4 |
| 64 | 30 | 99.818% | 0.182% | 267 | 619 | no | 9.63 | 2.94x | 13 | 27 |
| 64 | 60 | 99.766% | 0.234% | 280 | 619 | no | 12.33 | 2.29x | 26 | 27 |
| 128 | 0 | 99.954% | 0.046% | 239 | 584 | yes | 87.43 | 1.00x | 0 | 0 |
| 128 | 5 | 99.967% | 0.033% | 241 | 587 | yes | 32.78 | 2.67x | 2 | 3 |
| 128 | 10 | 99.915% | 0.085% | 237 | 582 | yes | 27.38 | 3.19x | -2 | -2 |
| 128 | 20 | 99.922% | 0.078% | 240 | 583 | yes | 27.00 | 3.24x | 1 | -1 |
| 128 | 30 | 99.863% | 0.137% | 246 | 605 | no | 29.48 | 2.96x | 7 | 21 |
| 128 | 60 | 99.818% | 0.182% | 259 | 625 | no | 35.76 | 2.44x | 20 | 41 |

## Study 3: reassignment modes (serial timings)
| requests per minute | mode | completion | cancellation | 25th percentile wait (s) | median wait (s) | p90 wait (s) | meets bar | utilization steady / full | trips per online car-hour steady / full | empty share steady / full | reassignments | matcher CPU (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | re_decide_all | 100.000% | 0.000% | 190 | 303 | 672 | no | 35.1% / 30.6% | 2.33 / 1.93 | 31.8% / 30.1% | 4 | 0.08 |
| 1 | new_car_only | 100.000% | 0.000% | 190 | 303 | 672 | no | 35.1% / 30.6% | 2.33 / 1.93 | 31.8% / 30.1% | 4 | 0.01 |
| 1 | off | 100.000% | 0.000% | 204 | 312 | 548 | yes | 35.1% / 30.5% | 2.33 / 1.92 | 31.6% / 29.9% | 0 | 0.37 |
| 2 | re_decide_all | 100.000% | 0.000% | 228 | 325 | 595 | yes | 44.5% / 37.4% | 2.87 / 2.40 | 29.8% / 29.0% | 6 | 0.15 |
| 2 | new_car_only | 100.000% | 0.000% | 228 | 325 | 595 | yes | 44.5% / 37.4% | 2.87 / 2.40 | 29.8% / 29.0% | 6 | 0.05 |
| 2 | off | 100.000% | 0.000% | 224 | 325 | 580 | yes | 44.2% / 37.2% | 2.87 / 2.39 | 29.6% / 28.9% | 0 | 0.52 |
| 4 | re_decide_all | 99.792% | 0.208% | 234 | 342 | 566 | yes | 47.1% / 39.5% | 3.04 / 2.56 | 27.1% / 26.8% | 21 | 0.47 |
| 4 | new_car_only | 99.792% | 0.208% | 243 | 344 | 589 | yes | 46.9% / 39.5% | 3.02 / 2.56 | 27.5% / 27.1% | 19 | 0.24 |
| 4 | off | 99.792% | 0.208% | 242 | 343 | 579 | yes | 47.1% / 39.5% | 3.03 / 2.56 | 28.3% / 27.7% | 0 | 1.09 |
| 8 | re_decide_all | 99.583% | 0.417% | 194 | 308 | 574 | yes | 54.2% / 46.1% | 3.53 / 3.01 | 25.3% / 24.2% | 44 | 1.00 |
| 8 | new_car_only | 99.479% | 0.521% | 180 | 299 | 553 | yes | 53.9% / 45.7% | 3.55 / 3.00 | 25.5% / 24.4% | 28 | 0.50 |
| 8 | off | 99.479% | 0.521% | 182 | 296 | 592 | yes | 53.8% / 45.7% | 3.53 / 3.00 | 25.5% / 24.3% | 0 | 1.03 |
| 16 | re_decide_all | 99.792% | 0.208% | 164 | 269 | 560 | yes | 58.6% / 50.4% | 3.91 / 3.37 | 23.3% / 22.5% | 99 | 4.60 |
| 16 | new_car_only | 99.740% | 0.260% | 168 | 277 | 580 | yes | 58.6% / 50.3% | 3.90 / 3.36 | 23.1% / 22.4% | 63 | 2.04 |
| 16 | off | 99.740% | 0.260% | 171 | 280 | 585 | yes | 58.4% / 50.2% | 3.91 / 3.36 | 23.8% / 23.1% | 0 | 5.87 |
| 32 | re_decide_all | 99.870% | 0.130% | 147 | 258 | 552 | yes | 61.9% / 53.4% | 4.17 / 3.59 | 21.5% / 20.5% | 287 | 15.83 |
| 32 | new_car_only | 99.844% | 0.156% | 148 | 256 | 557 | yes | 62.0% / 53.4% | 4.17 / 3.59 | 21.2% / 20.2% | 169 | 5.85 |
| 32 | off | 99.922% | 0.078% | 148 | 260 | 577 | yes | 61.3% / 53.1% | 4.14 / 3.57 | 22.3% / 21.2% | 0 | 8.59 |
| 64 | re_decide_all | 99.909% | 0.091% | 136 | 250 | 562 | yes | 66.1% / 57.8% | 4.43 / 3.85 | 19.4% / 18.7% | 709 | 63.96 |
| 64 | new_car_only | 99.896% | 0.104% | 139 | 257 | 588 | yes | 65.9% / 57.7% | 4.41 / 3.84 | 20.0% / 19.1% | 375 | 22.12 |
| 64 | off | 99.922% | 0.078% | 137 | 254 | 592 | yes | 65.6% / 57.3% | 4.40 / 3.82 | 20.6% / 19.8% | 0 | 28.30 |
| 128 | re_decide_all | 99.974% | 0.026% | 113 | 227 | 546 | yes | 67.7% / 59.2% | 4.53 / 3.92 | 18.2% / 17.1% | 1639 | 288.63 |
| 128 | new_car_only | 99.980% | 0.020% | 115 | 234 | 564 | yes | 67.7% / 59.3% | 4.54 / 3.92 | 18.5% / 17.4% | 797 | 89.54 |
| 128 | off | 99.954% | 0.046% | 117 | 239 | 584 | yes | 67.2% / 58.9% | 4.50 / 3.91 | 19.2% / 18.0% | 0 | 87.43 |

### Change against off
| requests per minute | mode | change completion percent | change median wait seconds | change p90 wait seconds | change utilization steady percent | change utilization full percent | change trips per online car hour steady | change empty share steady percent | change matcher cpu seconds |
|---|---|---|---|---|---|---|---|---|---|
| 1 | re_decide_all | 0.000 | -9 | 124 | -0.03 | 0.10 | 0.000 | 0.19 | -0.28 |
| 1 | new_car_only | 0.000 | -9 | 124 | -0.03 | 0.10 | 0.000 | 0.19 | -0.35 |
| 2 | re_decide_all | 0.000 | 0 | 15 | 0.24 | 0.27 | -0.001 | 0.12 | -0.36 |
| 2 | new_car_only | 0.000 | 0 | 15 | 0.24 | 0.27 | -0.001 | 0.12 | -0.47 |
| 4 | re_decide_all | 0.000 | -1 | -13 | -0.09 | -0.06 | 0.009 | -1.11 | -0.62 |
| 4 | new_car_only | 0.000 | 1 | 10 | -0.25 | -0.01 | -0.019 | -0.79 | -0.85 |
| 8 | re_decide_all | 0.104 | 12 | -18 | 0.38 | 0.39 | 0.001 | -0.22 | -0.03 |
| 8 | new_car_only | 0.000 | 3 | -39 | 0.09 | 0.02 | 0.018 | -0.04 | -0.53 |
| 16 | re_decide_all | 0.052 | -11 | -25 | 0.18 | 0.23 | -0.007 | -0.47 | -1.26 |
| 16 | new_car_only | 0.000 | -3 | -5 | 0.20 | 0.13 | -0.013 | -0.69 | -3.83 |
| 32 | re_decide_all | -0.052 | -2 | -25 | 0.62 | 0.30 | 0.026 | -0.86 | 7.24 |
| 32 | new_car_only | -0.078 | -4 | -20 | 0.72 | 0.35 | 0.030 | -1.09 | -2.74 |
| 64 | re_decide_all | -0.013 | -4 | -30 | 0.56 | 0.54 | 0.038 | -1.19 | 35.66 |
| 64 | new_car_only | -0.026 | 3 | -4 | 0.34 | 0.41 | 0.018 | -0.65 | -6.18 |
| 128 | re_decide_all | 0.020 | -12 | -38 | 0.55 | 0.36 | 0.031 | -1.01 | 201.20 |
| 128 | new_car_only | 0.026 | -5 | -20 | 0.58 | 0.40 | 0.035 | -0.70 | 2.11 |

### Change against re-decide all
| requests per minute | mode | change completion percent | change median wait seconds | change p90 wait seconds | change utilization steady percent | change utilization full percent | change trips per online car hour steady | change empty share steady percent | change matcher cpu seconds |
|---|---|---|---|---|---|---|---|---|---|
| 1 | new_car_only | 0.000 | 0 | 0 | 0.00 | 0.00 | 0.000 | 0.00 | -0.07 |
| 1 | off | 0.000 | 9 | -124 | 0.03 | -0.10 | 0.000 | -0.19 | 0.28 |
| 2 | new_car_only | 0.000 | 0 | 0 | 0.00 | 0.00 | 0.000 | 0.00 | -0.11 |
| 2 | off | 0.000 | 0 | -15 | -0.24 | -0.27 | 0.001 | -0.12 | 0.36 |
| 4 | new_car_only | 0.000 | 2 | 23 | -0.16 | 0.05 | -0.028 | 0.32 | -0.23 |
| 4 | off | 0.000 | 1 | 13 | 0.09 | 0.06 | -0.009 | 1.11 | 0.62 |
| 8 | new_car_only | -0.104 | -9 | -21 | -0.29 | -0.37 | 0.017 | 0.18 | -0.50 |
| 8 | off | -0.104 | -12 | 18 | -0.38 | -0.39 | -0.001 | 0.22 | 0.03 |
| 16 | new_car_only | -0.052 | 8 | 20 | 0.02 | -0.10 | -0.006 | -0.23 | -2.56 |
| 16 | off | -0.052 | 11 | 25 | -0.18 | -0.23 | 0.007 | 0.47 | 1.26 |
| 32 | new_car_only | -0.026 | -2 | 5 | 0.10 | 0.05 | 0.004 | -0.23 | -9.98 |
| 32 | off | 0.052 | 2 | 25 | -0.62 | -0.30 | -0.026 | 0.86 | -7.24 |
| 64 | new_car_only | -0.013 | 7 | 26 | -0.22 | -0.13 | -0.020 | 0.55 | -41.84 |
| 64 | off | 0.013 | 4 | 30 | -0.56 | -0.54 | -0.038 | 1.19 | -35.66 |
| 128 | new_car_only | 0.006 | 7 | 18 | 0.03 | 0.04 | 0.004 | 0.32 | -199.08 |
| 128 | off | -0.020 | 12 | 38 | -0.55 | -0.36 | -0.031 | 1.01 | -201.20 |

## Study 4: forward dispatch off against on
Matcher CPU and wall seconds of the "off" runs come from two parallel workers and are not serial timings; the "on" runs are serial.
| requests per minute | forward dispatch | completion | cancellation | 25th percentile wait (s) | median wait (s) | p90 wait (s) | meets bar | utilization steady / full | trips per online car-hour steady | empty share steady | forward dispatch assignments | assignments | forward dispatch share of assignments | matcher CPU (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | on | 100.000% | 0.000% | 204 | 312 | 548 | yes | 35.1% / 30.5% | 2.33 | 31.6% | 22 | 120 | 18.333% | 0.37 |
| 1 | off | 100.000% | 0.000% | 210 | 311 | 632 | no | 34.7% / 30.6% | 2.25 | 35.7% | 0 | 120 | 0.000% | 0.24 |
| 2 | on | 100.000% | 0.000% | 224 | 325 | 580 | yes | 44.2% / 37.2% | 2.87 | 29.6% | 75 | 240 | 31.250% | 0.52 |
| 2 | off | 100.000% | 0.000% | 259 | 393 | 827 | no | 43.3% / 36.3% | 2.81 | 44.0% | 0 | 240 | 0.000% | 0.43 |
| 4 | on | 99.792% | 0.208% | 242 | 343 | 579 | yes | 47.1% / 39.5% | 3.03 | 28.3% | 195 | 479 | 40.710% | 1.09 |
| 4 | off | 99.792% | 0.208% | 233 | 380 | 765 | no | 46.6% / 39.4% | 3.04 | 40.9% | 0 | 479 | 0.000% | 0.97 |
| 8 | on | 99.479% | 0.521% | 182 | 296 | 592 | yes | 53.8% / 45.7% | 3.53 | 25.5% | 391 | 955 | 40.942% | 1.03 |
| 8 | off | 93.333% | 6.667% | 258 | 473 | 1025 | no | 46.8% / 41.2% | 3.18 | 44.7% | 0 | 896 | 0.000% | 2.11 |
| 16 | on | 99.740% | 0.260% | 171 | 280 | 585 | yes | 58.4% / 50.2% | 3.91 | 23.8% | 895 | 1917 | 46.688% | 5.87 |
| 16 | off | 90.521% | 9.479% | 223 | 412 | 1003 | no | 50.8% / 44.6% | 3.47 | 41.6% | 0 | 1738 | 0.000% | 8.41 |
| 32 | on | 99.922% | 0.078% | 148 | 260 | 577 | yes | 61.3% / 53.1% | 4.14 | 22.3% | 1771 | 3837 | 46.156% | 8.59 |
| 32 | off | 89.167% | 10.833% | 194 | 391 | 983 | no | 52.5% / 46.2% | 3.61 | 40.3% | 0 | 3424 | 0.000% | 33.79 |
| 64 | on | 99.922% | 0.078% | 137 | 254 | 592 | yes | 65.6% / 57.3% | 4.40 | 20.6% | 3721 | 7676 | 48.476% | 28.30 |
| 64 | off | 81.706% | 18.294% | 398 | 649 | 1094 | no | 49.5% / 45.1% | 3.47 | 49.2% | 0 | 6275 | 0.000% | 265.96 |
| 128 | on | 99.954% | 0.046% | 117 | 239 | 584 | yes | 67.2% / 58.9% | 4.50 | 19.2% | 7159 | 15357 | 46.617% | 87.43 |
| 128 | off | 82.025% | 17.975% | 358 | 630 | 1085 | no | 50.9% / 46.8% | 3.54 | 47.2% | 0 | 12599 | 0.000% | 1870.07 |

## Observations (descriptive)
- Study 1: at 0.5x K\* completion is 90.8% at 1 request per minute and 58% to 77% at 2 to 128 requests per minute, with p90 waits of
  1,080 to 1,184 s. At 2x K\* completion is 99.8% or more and p90 waits are 284 to 431 s.
- Study 2: batching lowers matcher CPU against 0 s at every level (about 1.7x to 9.9x). The bar is missed at some windows: all windows
  at 2 requests per minute, 30 and 60 s at 1 request per minute, 5, 10 and 20 s at 4 requests per minute, 60 s at 16 requests per minute,
  5, 10, 30 and 60 s at 64 requests per minute, and 30 and 60 s at 128 requests per minute, mostly through the p90.
- Study 3: at 1 request per minute both reassignment modes give a p90 of 672 s, against 548 s with reassignment off. At 1 and
  2 requests per minute new car only gives the same results as re-decide all. From 16 requests per minute up, re-decide all has the
  lowest p90. Utilization and trips per online car-hour change little between modes.
- Study 4: with forward dispatch off, no level meets the bar. From 8 requests per minute up completion falls to 82% to 93%, and the off
  runs at 64 and 128 requests per minute took about 6 and 37 minutes.
