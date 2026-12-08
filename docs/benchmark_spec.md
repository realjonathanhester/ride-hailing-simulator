# ride-hailing-simulator: Benchmark specification

Benchmark scenarios are fixed, versioned input sets built from public trip data, so that matchers and settings can be compared on the same realistic demand and supply. A scenario contains only simulator inputs ([spec.md](spec.md#inputs-and-settings)); the source data's matches and routes are not used except for optional calibration.

## Contents

- [What a scenario is](#what-a-scenario-is)
- [Layout and naming](#layout-and-naming)
- [Reproducibility](#reproducibility)
- [Sampling method](#sampling-method)
- [Licensing and provenance](#licensing-and-provenance)
- [Required stats and reference run](#required-stats-and-reference-run)
- [Extra columns](#extra-columns)
- [Caveats](#caveats)
- [Catalog](#catalog)
- [Decisions](#decisions)

## What a scenario is

A scenario is one directory with:

| File | Contents |
|---|---|
| `requests.csv` | Ride requests in the [demand format](spec.md#demand-ride-requests) |
| `supply.csv` | Cars in the [supply format](spec.md#supply-cars) |
| `settings.toml` | The reference settings the published results were run with |
| `README.md` | Source, license, method, stats, reference run and caveats |
| `build.py` | Deterministic build script from raw data to the files above |
| `build_stats.json` | Machine-readable build stats (see below) |
| `profile.png` | Optional: demand and supply by time of day |

Raw source data is never committed. The README says where to get it and gives its sha256.

## Layout and naming

- Path: `benchmarks/<name>/`.
- `<name>` is lowercase snake_case: `<city>_<day type>_<size>`, for example `austin_weekday_10k`. A different sample, window or method is a new name, never an edit in place; a fix that changes outputs adds a version suffix (`_v2`).
- IDs in the CSVs are scenario-local and deterministic; source IDs, if kept, go in extra columns.

## Reproducibility

- **Fixed seed.** One integer seed, recorded in `build.py` and `build_stats.json`. Every random draw uses it.
- **Raw-data hashes.** The README lists the sha256 of every raw input file. `build.py` should check them.
- **Deterministic build.** The same raw files and seed produce byte-identical `requests.csv`, `supply.csv` and `build_stats.json`. Sorts must be stable with explicit tie-breaks.
- **Synthetic date.** Trips sampled from many source days are mapped onto one synthetic day by keeping their time of day relative to their source day's local midnight. The README states the synthetic date and its midnight epoch.
- **Timezone.** Times of day are taken in the source city's local timezone (IANA name in the README); CSV timestamps stay epoch seconds per [spec.md conventions](spec.md#conventions).
- **Inputs, not results.** The scenario is identified by the `requests_sha256` and `supply_sha256` of a run, which also make paired comparisons work in the viewer.

## Sampling method

Scenarios built from multi-day trip data follow these rules unless the README says otherwise and why:

1. **Day filter.** Use one day type (for example Mon–Fri). Exclude public holidays, holiday weeks and large events (for example SXSW), and early periods when service was still ramping up.
2. **Demand profile.** Allocate the target request count across (15-minute slot × requested vehicle category) cells by largest remainder of the filtered pool's distribution, then draw trips uniformly at random within each cell. Each trip keeps its real origin, destination and time of day.
3. **Supply from driver shifts.** Chain each driver's trips over the whole source timeline (across midnight); a gap longer than a threshold (1 h by default) starts a new shift. A shift goes online at its first request minus a lead time (5 min by default) at its first pickup and goes offline at its last dropoff.
4. **Shift thinning.** For each sampled trip, keep its real shift with probability 1/(trips in that shift). This is a Horvitz–Thompson estimate that keeps the shift count and timing at the sample's scale without favoring long shifts. Shifts are mapped onto the synthetic day like the trips, so they may start before 00:00 or end after 24:00.
5. **No driver IDs.** If the source has no driver IDs, size a fleet from peak demand with a recorded seed and document it.

## Ramped supply (opt-in)

The sampling method above clips every shift to the scenario window plus a lead and a finish buffer, so most cars are online from the first minute and many idle after the last request. That dilutes utilization and empty-driving share. A scenario may therefore ship an opt-in `supply_ramped.csv` and a `ramp_stats.json` beside its canonical `supply.csv`, built by `benchmarks/ramp_supply.py`:

- **Canonical files never change.** A run uses the ramped fleet only when given `-supply .../supply_ramped.csv`, so the scenario's `supply_sha256`, its baselines and the immutability rule hold. The ramped file is a different supply input with its own hash.
- **Edge-only by default.** Supply inside [first request, last request] is exactly the canonical supply. The start edge spreads the starts of cars that are online at the first request over the 15 min before it; the end edge pulls shift ends back after the last request while the fleet is above the needed curve. Every row is kept and the ramped fleet never exceeds the canonical fleet at any time, so peak fleet size is preserved.
- **Needed curve.** Little's law over the set's own requests: a request keeps a car busy for its straight-line trip time plus a pickup allowance (120 s) plus dwells (45 s), and may need it 15 min before it is made. The target is scaled so its plateau equals the canonical peak, which keeps each set's own supply-to-demand ratio.
- **Demand-following mode** (`--mode demand_following --slack S`) also trims inside the window; it is available for studies but not used by the committed files, because on `peak_under_tune` it keeps rider outcomes only with so much slack that it removes almost nothing beyond the edges.
- **Deterministic.** A seeded draw (each set's build seed, recorded in `ramp_stats.json`) fixes the order of trimming. The same inputs and seed give byte-identical files.
- **Rider outcomes.** With the dispatch matcher, edge-only ramped supply gives a byte-identical `trips.csv` on all six tune and hold sets. A matcher that reads a car's offline time can change a decision near the end of the window.
- **Steady-state window.** For reporting, `benchmarks/steady_state_metrics.py` computes metrics offline over [first request + 20 min, last request] next to the full-run numbers. It never feeds back into the simulator.

## Density ladder (research tool)

`benchmarks/build_density_ladder.py` generates request-density levels for the supply-efficiency-versus-density study. It is a research-layer tool: it changes no core code, no committed set and no baseline, and its output is not committed.

- **Fixed window and area.** The 18:00 to 20:00 local window and the Austin metro box of `austin_weekday_10k/build.py`. Density varies only through the request rate: multiple `m` means `m` x 1,000 requests (500 requests per hour at 1x). Default multiples are 1/8, 1/4, 1/2, 1, 2, 4, 8, 16, 32. The pool is every weekday trip of the 10k builder's pool inside the window (91,097 trips), so 64x is the practical ceiling.
- **Pool code is shared.** The builder imports `load`, `shifts` and `weekday_pool` from `austin_weekday_10k/build.py` (`weekday_pool` was split out of `main` with no change to its output).
- **Nested requests.** Each window trip gets a seeded random key (stream: seed, replicate); level `m` takes the lowest `m` x 1,000. Levels are supersets of lower levels. Replicate 0 puts the committed `peak_under_tune` requests first, so multiple 1 reproduces that file byte for byte, lower multiples thin it, and higher ones add trips from the rest of the pool. Replicates 1 and up are fresh independent draws.
- **Supply master.** Every real shift in the pool that overlaps the window gets a seeded key `u`; a shift is in the master when `u < supply_multiple x requests / window pool trips` (default supply multiple 2). In expectation that is the Horvitz-Thompson rate of the 10k builder at twice the source cars-per-request ratio (0.58 in this pool; `peak_under_tune` uses 0.3), it nests across levels, and it copies nothing. Shifts are clipped to [window start - 15 min, window end + 60 min] as in `build_osrm_sets.py`. `fleet_order.csv` gives a second seeded key's order so a later search can take the first K cars.
- **Ramped fleet.** `supply_ramped.csv` and `ramp_stats.json` come from calling `ramp_supply()` (seed = build seed + replicate). The fleet search should call it on the subset it picks.
- **Density measures** in `build_stats.json`: the multiple, requests per hour, and requests per square kilometre per hour over one fixed area: the 2 km x 2 km cells holding an origin or destination of any window pool trip (about 2,090 square kilometres), computed once from the pool, not from each sample.
- **Deterministic.** The same raw files, seed and arguments give byte-identical files.

## Density ladder fleet search

`benchmarks/density_fleet_search.py` and `benchmarks/density_metrics.py` size the fleet at each ladder level. Research layer: no core, matcher or committed set changes; straight-line routing only; generated data is not committed (only `benchmarks/density_ladder_results.csv`).

- **The bar.** The full-window numbers of `peak_under_tune` with the dispatch defaults and the dispatch `simple` driver behavior (`benchmarks/density_study_settings.toml`): completion at least 99.5%, median wait at most 224 s, p90 wait at most 550 s. Slack `s(K) = max(p90/550 - 1, median/224 - 1, (0.995 - completion)/0.005)`; `s <= 0` is feasible, and the largest term is the binding constraint. Matcher settings are not retuned per level.
- **Nested fleet scaler.** `first_k_fleet(level_dir, k, out_dir)` takes the first K cars by `fleet_order.csv` (so the K cars are inside the K+1 cars), writes them as `supply.csv`, and calls `ramp_supply()` on those K cars (the level's recorded ramp seed) to write `supply_ramped.csv`. Runs use the ramped file.
- **Search.** Start at K0 (default: the previous level's K per request times this level's requests, 0.3 per request at the first level). Run it; multiply (or divide) K by 1.25 until one infeasible and one feasible K are known; then bisect on whole cars until the bracket is within max(2 cars, 2% of K). At most 8 runs per level. With a feasible probe below an infeasible one the larger infeasible K is the lower bound and the cell is flagged `non_monotone`. K* is the smallest probed K where the isotonic (non-increasing in K) fit of the slack is at or below 0. If the search reaches the top of the master without a feasible K, the level is flagged `supply_starved` (status `supply_starved`). If no feasible K is found because the 8 runs ran out, the status is `run_cap_reached`, which is not supply starvation. A level that used all 8 runs without closing the bracket has `converged = false`, and its K* is the smallest feasible K probed (an upper bound).
- **Probe log.** Every probe is one JSON line in `probes.jsonl`: level, K, outcome, wall seconds, and the sha256 of the settings file, requests, K-car ramped supply, supply master, fleet order and binary, the ramp seed used for the K cars, plus the run's own `settings_sha256`, `requests_sha256` and `supply_sha256` from `run_metadata.csv`. The log is cleared when a level's search starts, so a rerun does not duplicate probes.
- **Metrics at K*.** Full window: whole run for utilization, empty share, kilometres per trip and trips per vehicle-hour (equal to `run_summary.csv` and `supply_summary.csv`); cars per 1,000 requests per hour is the mean number of cars online during the level's demand window divided by (requests per hour / 1,000). Steady-state window: first request + 20 min to the last request, as in `steady_state_metrics.py`; car time and metres inside it, trips counted by dropoff time inside it over all trips in `trips.csv`, including trips requested before the window, requests per hour counted by request time inside it.

## Density study replicates, aggregation and fits

Straight-line only, 1/8x to 8x. Research layer; generated run data is not committed.

- **Replicates.** 8 at 1/8x, 4 at 1/4x, 3 at 1/2x and above, replicate 0 included. Replicates 1 and up are fresh draws from the ladder builder (request stream `seed:replicate:requests`, supply stream `seed:replicate:supply`, ramp seed `seed + replicate`). `density_replicate_run.py` runs the cells one at a time, cheapest level first, each starting from replicate 0's K* per request at its level, and stops before a cell whose projected total (elapsed plus the replicate-0 wall times of the remaining cells, scaled by the observed ratio of actual to expected time, never below 1, and used only after 60 s of expected work are done) passes the budget.
- **Per-replicate K\*.** From the unchanged search of `density_fleet_search.py`. Status `supply_starved` means no fleet within the supply master met the bar: K\* is censored above the master. The level table reports it next to the reached-only mean as "K\* above master (>lowest-highest master cars per request) in n of N replicates" (1/8x: >1.15 to 1.31 cars per request in 4 of 8, masters of 164, 151, 144 and 160 cars for 125 requests).
- **Level summary.** Geometric mean of K\* over the replicates that reached the bar (the mean of log K\*), with min and max; pooled median and p90 wait: nearest rank over the completed-trip waits of all the K\* runs at the level.
- **Noise calibration at 1x.** Every 1x replicate's probe at 318 cars (replicate 0's K\*, the start fleet of the later replicates).
- **Pooled-bar fleet at low density (addition).** At 1/8x (125 requests) one cancel is 0.8% and fails the 99.5% completion bar, so a replicate can be supply-starved even with the whole master. All replicates of the level are run at the same cars per request on a geometric grid; completion, median and p90 are computed on the pooled trips and the bar is judged on them. The pooled-bar fleet is the smallest grid point from which every larger grid point meets the pooled bar. The grid is not capped at the smallest master: each replicate runs up to its own master and is then held there and flagged `capped`. A bootstrap resamples the replicates with replacement (1,000 draws); resamples that never pass inside the grid are kept as above the grid, and the upper end is reported as ">grid top, censored". The pooled p90 is computed over all replicates of the level at the pooled-bar fleet. This is a secondary column; the 99.5% bar is unchanged.
- **Censored level in the fits.** The primary fits drop the whole 1/8x level (its reached replicates are a biased, easier subset); a sensitivity fit keeps every level. The censored point is not treated as a lower bound. With 3 to 4 replicates the knee locations are fragile and indicative only: dropping 1/8x moves the Austin utilization knee from 7.4x to 4.8x.
- **Fits.** Logistic utilization against `x = log2 m`: `u(x) = u_lo + (u_hi - u_lo) / (1 + exp(-(x - x0)/s))`. Power plus floor for cars per 1,000 requests/h: `c(m) = c_inf + a m^-b`. One point per replicate at its K\* run (full-run metrics). Bootstrap: resample replicates within each level, refit, report the 2.5 and 97.5 percentiles as a range.
- **Knee and 90% points.** Utilization knee: past the steepest doubling, the first density where one more doubling adds under 1 percentage point. Cars knee: the first density where one more doubling saves under 5% of the fitted change from 1x to 8x (the design says 1x to 32x, which is not in this phase). The 90% point is where the fitted curve has covered 90% of the way from its value at the lowest fitted level (1/4x when 1/8x is left out) to its asymptote. Points beyond 8x are flagged extrapolated.
- **Metrics additions.** `window_metrics` also returns `idle_meters`, `en_route_meters` and `repositioning_meters`; `level_metrics` adds `pickup_share` (en-route distance over all vehicle distance), `empty_kilometres_per_trip` and `occupied_kilometres_per_trip`. Existing keys are unchanged.

## Density study OSRM spot-checks

`benchmarks/density_osrm_check.py`: replicate 0 at its straight-line K\* fleet, at 1x, 4x and 8x, on OSRM (approved for exactly these runs; no OSRM search). The server must already be up (checked, never started); a down server is reported, not worked around. Same dispatch settings as the study with `routing = "osrm"`; the route cache is a copy. A run is stopped when its elapsed time or progress-based projection passes 1,800 s, and the level is replaced by its fallback (8x by 2x). The output is whether the bar is met and the slack, with median and p90 wait, completion, utilization, empty share, kilometres per trip and mean pickup distance, beside the straight-line values. The fleet is not re-sized, so a miss on OSRM is a statement about that fleet only.

## Density study synthetic city (design B5)

`benchmarks/density_synthetic.py` (research layer): a uniform square of the Austin area (2,088 km2); inhomogeneous Poisson arrivals with the Austin window's 24 five-minute arrival-bin counts scaled to the level's rate (exact: exponential gaps in operational time mapped through the inverse cumulative profile); uniform origins; destinations at a trip length drawn from 101 Austin quantiles in a uniform direction, redrawn until inside the square (the square's own edge effect). Supply master shifts have Austin-quantile durations, overlap the window by at least five minutes, start uniformly and are clipped to the window minus 15 minutes and plus 60 minutes; the fleet order is a seeded shuffle; the ramp is `ramp_supply` with seed = build seed + replicate. Draws are independent between levels and replicates. The Austin profile is committed (`density_synthetic_profile.json`, extracted from the raw data). The same ladder, search, bar and aggregation as Austin are used, straight-line routing, 3 replicates per level. `benchmarks/density_edge_effect.py` compares the two cities level by level and fit by fit. Descriptive only; no significance claims.

## Licensing and provenance

- The source must allow redistribution of derived data. Record the license and where it was confirmed; if the original page is gone, cite a mirror that states it.
- The README names the dataset, the publisher, download URLs (and mirrors used), the raw file hashes and the license.
- Datasets with unclear licenses stay planned until cleared.

## Required stats and reference run

`build_stats.json` includes at least: seed, number of pool days and trips, requests, supply rows, distinct source drivers, requests by category, supply by seats, requests by hour, peak online cars and peak active trips with their local times.

The README publishes a reference run: the `settings.toml` used, the commit it ran on, and the `run_summary.csv` values `requests_completed`, `requests_canceled` (by reason), `requests_unserved`, `median_wait_seconds`, `p90_wait_seconds`, `mean_detour_ratio` and `fleet_utilization`. Timing columns are not published. A change to the simulator that changes these numbers updates the README in the same PR.

## Extra columns

Scenario CSVs may carry extra columns; the CSV reader looks columns up by header name and ignores unknown ones. Current extras:

- requests: `vehicle_category`, `source_requested_at_local`, `source_driver_id`
- supply: `vehicle_categories` (`|`-separated), `source_driver_id`, `source_trips_in_shift`

`vehicle_category` and `vehicle_categories` are informational until type-aware matching is specified in [spec.md](spec.md).

## Caveats

- Public trip data usually holds completed trips only, so canceled and unserved demand is missing.
- Driver idle time before the first and after the last trip is not recorded, so shifts are a lower bound on time online.
- Source coordinates may be rounded (about 100 m for RideAustin) or zone-level.
- Results with `straight_line` routing are directional; real-road routing will change wait times.

## Catalog

| Name | Source | Status |
|---|---|---|
| [`austin_weekday_10k`](../benchmarks/austin_weekday_10k/README.md) | RideAustin, Oct 2016–Apr 2017 weekdays; 10,000 requests, 3,377 shifts | Available |
| [`austin_weekday_100`](../benchmarks/austin_weekday_100/README.md) | Cut from `austin_weekday_10k`: 100 requests drawn with seed 20161001 from 18:30–19:00 local time (the busiest 30 minutes); car shifts online from 18:15 to 19:00 kept with probability 100 / requests in window (143 shifts), clipped to 18:15–20:00 | Available |
| [`peak_under_tune`](../benchmarks/README.md) | Internal dispatch-matcher tuning set cut from `austin_weekday_10k`, 1000 requests; undersupplied evening peak | Available |
| [`peak_under_hold`](../benchmarks/README.md) | Internal dispatch-matcher holdout set cut from `austin_weekday_10k`, 1000 requests; undersupplied evening peak | Available |
| [`midday_balanced_tune`](../benchmarks/README.md) | Internal dispatch-matcher tuning set cut from `austin_weekday_10k`, 1000 requests; source-ratio midday | Available |
| [`midday_balanced_hold`](../benchmarks/README.md) | Internal dispatch-matcher holdout set cut from `austin_weekday_10k`, 1000 requests; source-ratio midday | Available |
| [`morning_over_tune`](../benchmarks/README.md) | Internal dispatch-matcher tuning set cut from `austin_weekday_10k`, 1000 requests; oversupplied morning | Available |
| [`morning_over_hold`](../benchmarks/README.md) | Internal dispatch-matcher holdout set cut from `austin_weekday_10k`, 1000 requests; oversupplied morning | Available |
| `sf_cabspotting_*` | CRAWDAD epfl/mobility, ~536 SF cabs, May–Jun 2008, CC BY | Planned |
| `nyc_manhattan_week` | NYC TLC trip records / FleetPy Manhattan week (Zenodo 15187906) | Planned |
| `chicago_tnp_week` | Chicago TNP trips / FleetPy June 2022 week (Zenodo 15189440) | Planned |
| `porto_*` | ECML/PKDD 2015 Porto taxi trajectories, 442 taxis | Planned (license unclear) |

## Decisions

1. **Inputs only:** scenarios ship requests, supply and settings; source matches and routes are used only for calibration.
2. **No raw data in git:** raw files are referenced by URL and sha256 and rebuilt with `build.py`.
3. **One synthetic day:** multi-day samples are collapsed onto one synthetic day in the source's local timezone.
4. **Shift thinning:** keep probability 1/(trips in shift), so supply matches the sample's scale.
5. **Vehicle categories:** carried as extra columns, ignored by the simulator until type-aware matching is specified.
6. **Immutability:** a scenario's outputs never change under the same name.
