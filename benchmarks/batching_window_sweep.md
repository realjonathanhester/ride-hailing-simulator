# Batching-window sweep

Descriptive only: how the service, efficiency and matcher-cost numbers move with the batch window of the dispatch matcher's batch
assignment. **Every run here has `reassignment_enabled = true`** (the value in `density_study_settings.toml` at the time of the
sweep; the CSV column `reassignment_enabled` records it per run). No Go change; no significance claims.

## Setup

- Windows: 0 s (immediate matching, batching off, the study settings unchanged) and 5, 10, 20, 30, 60 s
  (`batch_matching_interval_seconds` in the core settings plus `batch_assignment_enabled = true` in a `[dispatch]` matching config
  referenced by `[hooks] matching_config`).
- Everything else is `density_study_settings.toml` (straight-line routing, dispatch defaults).
- Sets: the density ladder at 1/4x, 1x and 4x, replicates 0-2, each at its replicate's bar fleet K* from the fleet search on ramped supply
  (first-K scaler); and `dense_1rps_tune` at a fleet of 1,035 with its ramped supply.
- Dense set: the 3,600 requests are one fixed chunk and the simulator is deterministic, but the supply placement and the ramp are seeded,
  so it runs 3 seeds (20161001 is the committed set, 20161002, 20161003). Fleet 1,035 sits on the bar's edge at the first seed.
- 72 runs (12 sets x 6 windows), one at a time, nothing reused. Total simulator wall time 645 s; the sweep took about 11 minutes.

The K* values came from searches with immediate matching, so 0 s sits at the bar's edge by construction (11 of the 12 sets meet the bar
at 0 s). Fewer sets meet it as the window grows (8, 8, 3, 3, 2 of 12 at 5, 10, 20, 30, 60 s), mostly through the median wait.

## Metrics

Completion and cancellation are percent of the requests made (counts are only extra CSV columns at the end). Waits are seconds from
request to pickup of completed trips. Utilization and empty share come from `density_metrics` for the full run and the steady window
(first request + 1,200 s to the last request). Time to assignment is `first_assigned_at - requested_at` over requests ever assigned.
Batch size is the requests waiting at a tick, over ticks with at least one request (0 s: every request is alone, size 1). Matcher CPU
and router time are the two timing columns of `run_summary.csv`; routing calls and elements charged come from `matcher_summary.json`.

Assignment cost is the decision cost J (wait cost + deadhead cost, dollars) of each request's first assignment in
`dispatch_decisions.csv`. Per batch is the mean over ticks of the tick's total; per request is the total over requests assigned.
J uses the wait estimated when the decision is made, so it does not include the time a request waited for its tick. A lower cost per
request at a longer window is therefore partly an artifact; compare the realized waits for service.

## Files

- `batching_window_sweep.py` runs the sweep (`--plan-only`, `--timing-first`, `--csv-only`, a wall-time guard that stops when the
  projected total passes `--limit-seconds`). Each finished run saves `metrics.json`, so a rerun resumes.
- `batching_window_sweep_report.py` writes the change table and one PNG per metric.
- `batching_window_sweep/` holds the results: `batching_window_sweep.csv`, `change_versus_immediate.csv` / `.md`, and `plots/` (line =
  mean over replicates or seeds, band = min-max, dashed line = the bar where it applies). The per-run folders (settings, outputs) stay
  out of git.

## Change from 0 s (mean over replicates or seeds of the change from the same replicate's 0 s run)

pp = percentage points. Matcher CPU and routing calls are the change in the per-run total.

| set | window (s) | runs | completion (pp) | cancellation (pp) | median wait (s) | p90 wait (s) | median to assignment (s) | p90 to assignment (s) | steady utilization (pp) | steady empty share (pp) | matcher CPU (s) | routing calls | cost per request ($) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ladder 1/4x | 5 | 3 | +0.00 | +0.00 | +6 | -24 | +2.0 | +4.0 | +0.19 | -0.19 | +0.46 | +31 | -0.029 |
| ladder 1/4x | 10 | 3 | -0.13 | +0.13 | +8 | -40 | +4.7 | +9.0 | +0.19 | -0.29 | +0.19 | +19 | -0.056 |
| ladder 1/4x | 20 | 3 | +0.00 | +0.00 | +13 | -6 | +9.3 | +17.7 | +0.07 | -0.06 | +0.12 | +36 | -0.027 |
| ladder 1/4x | 30 | 3 | -0.13 | +0.13 | +19 | +2 | +14.0 | +27.3 | +0.11 | -0.15 | +0.04 | +39 | -0.027 |
| ladder 1/4x | 60 | 3 | -0.13 | +0.13 | +28 | +1 | +29.7 | +53.7 | +0.23 | -0.01 | +0.00 | +11 | -0.033 |
| ladder 1x | 5 | 3 | +0.03 | -0.03 | -3 | -11 | +2.0 | +4.0 | +0.24 | -0.38 | +2.37 | +834 | -0.052 |
| ladder 1x | 10 | 3 | +0.00 | +0.00 | +7 | -6 | +4.7 | +8.7 | +0.22 | -0.07 | +1.00 | +465 | -0.015 |
| ladder 1x | 20 | 3 | -0.03 | +0.03 | +8 | +9 | +9.3 | +17.7 | -0.04 | +0.08 | +0.28 | +734 | -0.026 |
| ladder 1x | 30 | 3 | -0.10 | +0.10 | +12 | +19 | +15.3 | +26.7 | -0.03 | -0.11 | +0.08 | +652 | -0.036 |
| ladder 1x | 60 | 3 | +0.00 | -0.00 | +22 | +31 | +29.7 | +53.7 | +0.01 | -0.54 | -0.20 | +70 | -0.077 |
| ladder 4x | 5 | 3 | +0.01 | -0.01 | +1 | +11 | +2.0 | +4.0 | -0.08 | +0.02 | +17.71 | +3044 | +0.005 |
| ladder 4x | 10 | 3 | -0.02 | +0.02 | +4 | +14 | +4.7 | +9.0 | -0.08 | +0.04 | +2.87 | -204 | -0.015 |
| ladder 4x | 20 | 3 | +0.00 | -0.00 | +6 | +34 | +10.0 | +17.7 | -0.34 | +0.19 | -4.55 | -2619 | -0.017 |
| ladder 4x | 30 | 3 | -0.04 | +0.04 | +8 | +21 | +14.3 | +26.3 | -0.19 | +0.08 | -6.96 | -3561 | -0.071 |
| ladder 4x | 60 | 3 | -0.07 | +0.07 | +20 | +31 | +29.7 | +53.7 | -0.19 | -0.33 | -9.07 | -6253 | -0.112 |
| dense 1 req/s | 5 | 3 | -0.04 | +0.04 | +2 | -12 | +2.0 | +4.0 | +0.05 | -0.25 | +32.23 | +5629 | -0.005 |
| dense 1 req/s | 10 | 3 | +0.06 | -0.06 | +4 | -9 | +5.0 | +9.0 | +0.06 | -0.21 | +13.63 | +5152 | -0.003 |
| dense 1 req/s | 20 | 3 | +0.00 | +0.00 | +8 | -1 | +9.0 | +17.0 | +0.05 | -0.40 | +3.62 | +4561 | -0.005 |
| dense 1 req/s | 30 | 3 | -0.05 | +0.05 | +14 | +2 | +15.0 | +26.0 | +0.04 | -0.41 | +0.85 | +4097 | -0.007 |
| dense 1 req/s | 60 | 3 | -0.04 | +0.04 | +29 | +13 | +29.3 | +53.7 | +0.16 | -0.73 | -2.10 | +2784 | -0.023 |

