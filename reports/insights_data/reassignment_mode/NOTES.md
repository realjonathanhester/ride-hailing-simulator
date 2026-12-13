# Reassignment-mode table (insights data, study 4)

Descriptive only. No significance claims, no public claims.

## What was run
- Simulator binary built from 7cc77d7, which is the `main_commit` recorded here. It is also the binary of the other insights studies, and the simulator is unchanged since. Straight-line
  routing, dispatch defaults of `benchmarks/density_study_settings.toml` (file sha256 `0439bee1...`).
- Three modes per level and replicate:
  - `re_decide_all`: `reassignment_enabled = true`, the default mode (re-decide the assigned cars too);
  - `new_car_only`: `reassignment_enabled = true` with `reassignment_mode = "new_car_only"` in a `[dispatch]` matching config;
  - `off`: `reassignment_enabled = false`.
- Ladder 1/4x, 1x and 4x, replicates 0 to 2, each at **its own reassignment-off K\*** from the density ladder rerun (#64): 1/4x 127, 120,
  169; 1x 318, 290, 314; 4x 1014, 1045, 1061. 1/4x is included because it added under a second in total.
- 27 runs (3 levels x 3 replicates x 3 modes), **one at a time**, so the matcher timings are valid single-run timings. The runs took
  1.8 minutes (12:19-12:21 PT).
- The same comparison was made in #63 with the reassignment-on K\* and a binary from that branch; the modes are the same, the K\* differ
  only at 1/4x (about +12%; within 2% at 1x and above).

## Files
- `reassignment_mode_replicates.csv`: one row per (level, replicate, mode). Fleet K, cars per request, completion and cancellation as
  percent of requests, median and p90 wait, utilization, empty share, kilometres per trip and trips per vehicle-hour for the full and
  steady windows, whether the run meets the bar, reassignments, matcher CPU seconds, router seconds, wall seconds, and the speedups
  relative to the same replicate's `re_decide_all` run. Counts are the trailing columns.
- `reassignment_mode_levels.csv`: one row per (level, mode): the mean over the replicates, min and max for completion, waits and matcher
  CPU, runs meeting the bar, mean speedups, counts summed and trailing.
- Generator: `benchmarks/insights_reassignment_mode.py` (run folders are in `/workspace/density/insights_modes/work/`, outside git).

## Provenance columns
- `main_commit`: short, 7 characters, as in the density ladder CSVs of #64.
- `settings_sha256`: the core settings the simulator recorded (`61b4936e...` with reassignment on, `df3662e2...` with it off).
- `matching_config_sha256`: the matching configuration the simulator recorded. The mode `new_car_only` is set in the matching
  configuration, not in the core settings, so `re_decide_all` and `off` share one configuration (`41233c59...`) and `new_car_only` has
  another (`8bd4205e...`).
- `reassignment_mode` is the mode actually used; for `off` it is the default `re_decide_all`, inactive while reassignment is off.

## Reading it (mean of three replicates, min-max in brackets; timings from one machine, one run at a time)

| level | mode | completion % | median wait (s) | p90 wait (s) | runs meeting bar (of 3) | reassignments | matcher CPU (s) | wall (s) | matcher CPU speedup vs re_decide_all | wall speedup vs re_decide_all |
|---|---|---|---|---|---|---|---|---|---|---|
| 1/4× | re_decide_all | 99.60 (99.60–99.60) | 182 (159–207) | 474 (444–503) | 3 | 3 | 0.07 | 0.10 | 1.00× | 1.00× |
| 1/4× | new_car_only | 99.60 (99.60–99.60) | 182 (159–207) | 480 (460–503) | 3 | 3 | 0.05 | 0.08 | 1.49× | 1.22× |
| 1/4× | off | 99.60 (99.60–99.60) | 185 (157–223) | 488 (463–527) | 3 | 0 | 0.04 | 0.08 | 1.59× | 1.28× |
| 1× | re_decide_all | 99.60 (99.50–99.70) | 197 (179–214) | 486 (463–498) | 3 | 36 | 0.64 | 0.95 | 1.00× | 1.00× |
| 1× | new_car_only | 99.60 (99.50–99.70) | 207 (181–221) | 513 (491–526) | 3 | 32 | 0.40 | 0.69 | 1.61× | 1.39× |
| 1× | off | 99.60 (99.50–99.80) | 203 (179–222) | 516 (488–540) | 3 | 0 | 0.32 | 0.57 | 1.98× | 1.65× |
| 4× | re_decide_all | 99.92 (99.88–99.95) | 182 (175–189) | 519 (510–525) | 3 | 298 | 13.04 | 17.08 | 1.00× | 1.00× |
| 4× | new_car_only | 99.90 (99.85–99.95) | 181 (175–187) | 533 (521–544) | 3 | 179 | 5.71 | 9.35 | 2.29× | 1.83× |
| 4× | off | 99.91 (99.83–99.97) | 183 (177–186) | 545 (542–550) | 3 | 0 | 3.16 | 6.72 | 4.12× | 2.55× |

- **Completion** is 99.6% or above in the level means for every mode at every level; 4 of the 27 individual runs are at 99.5%, which still meets the bar. The bar (completion at least 99.5%, median at most 224 s, p90 at most
  550 s) is met by all 27 runs.
- **Waits.** In the level means the median wait moves by at most 10 s between modes; single replicates move more (1x replicate 2: 199 s with `re_decide_all`, 220 s with `new_car_only`). The p90 is higher without the full re-decision: at 4x it is 519 s
  (`re_decide_all`), 533 s (`new_car_only`) and 545 s (`off`), and at 1x 486, 513, 516 s. At 1/4x the differences are 6 to 14 s and the
  replicates spread widely.
- **Matcher cost.** `new_car_only` cuts matcher CPU by 1.5-2.3 times against `re_decide_all`, and `off` by 1.6-4.1 times. The saving grows
  with density (4x: 2.29 and 4.12 times). Wall time saves less (4x: 1.83 and 2.55 times).
- The reassignment counts fall from 298 to 179 at 4x with `new_car_only` (mean per run) and to 0 with `off`.

## Caveats
- Three replicates per level; the 1/4x runs take a tenth of a second, so their timings are noisy.
- The box is shared with other agents, so treat small timing differences as noise.
