# ride-hailing-simulator: Tooling specification

A local web app for exploring simulation outputs, served by the `rhs` binary. It reads the output tables defined in [spec.md](spec.md#outputs), including `direct_duration_seconds` and `max_co_riders` in Trips and the run metadata table and never re-runs the simulation or calls the router.

## Contents

- [Goal and non-goals](#goal-and-non-goals)
- [Running the viewer](#running-the-viewer)
- [Conventions](#conventions)
- [Navigation and URLs](#navigation-and-urls)
- [1. Aggregate results dashboard](#1-aggregate-results-dashboard)
- [2. Trip view](#2-trip-view)
- [3. Supply view](#3-supply-view)
- [4. Run comparison](#4-run-comparison)
- [5. Matching decisions](#5-matching-decisions)
- [6. Playback](#6-playback)
- [Map icons](#map-icons)
- [Offline benchmark tools](#offline-benchmark-tools)
- [Decisions](#decisions)

## Goal and non-goals

- **Goal:** let someone who just ran a simulation see its results without writing code. That means checking aggregate quality, drilling into one trip or one car, and comparing two runs of the same inputs.
- **Non-goals:**
  - No hosting, accounts or auth. The viewer serves on localhost only.
  - No editing of inputs or outputs.
  - No live streaming of a running simulation.
  - No multi-user state.

## Running the viewer

```sh
rhs view -output out/ [-compare out2/] [-port 8080] [-settings viewer.toml] [-timezone America/Chicago]
```

| Flag | Meaning |
|---|---|
| `-output` | Output directory of the run to view (required) |
| `-compare` | A second output directory; enables [run comparison](#4-run-comparison) |
| `-port` | Port to listen on; default `8080`. Binds to `127.0.0.1` only |
| `-settings` | Local viewer settings file; default `viewer.toml` (missing is fine) |
| `-timezone` | IANA zone for local wall-clock times, such as `America/Chicago`; see [Local time](#local-time) |

- The UI (HTML, JS, CSS) is embedded in the binary with `go:embed`, so there is nothing else to install. The server exposes the parsed outputs as JSON under `/api/...` and serves the UI for every other path.
- Maps use the Google Maps JavaScript API. The API key is read from the `GOOGLE_MAPS_API_KEY` environment variable or from `[viewer] google_maps_api_key` in a local settings file passed with `-settings`. The environment variable wins. An optional Map ID (`GOOGLE_MAPS_MAP_ID` or `[viewer] google_maps_map_id`) enables vector maps and advanced markers; without it the viewer uses raster maps and classic markers.
  - The key is never committed: fixtures and examples leave it out, and `.gitignore` covers a local `viewer.toml`.
  - The key is sent only to the browser page served on localhost and is never written to outputs or logs.
  - With no key, every page still works and maps are replaced by a notice.
- Outputs are read through the same reader plugins as the simulator, so non-CSV outputs work once a reader exists.
- **Performance:** outputs never change while the viewer runs, so derived data is computed once per run and reused. Right after it starts listening, `rhs view` builds in the background the dashboard (including the timeline), the comparison, an index of what every plan says about each request (origin, destination, and which cars were planned to serve it), and the playback segments. A request that arrives before that finishes computes the same thing on demand and waits for it. Each page then filters or paginates these cached results instead of rescanning the supply event log.
- `/api/...` responses are gzip-compressed when the browser sends `Accept-Encoding: gzip`, which every browser does; the JSON is the same either way. The embedded UI files are served uncompressed.

## Conventions

- Field names, units and timestamps follow [spec.md conventions](spec.md#conventions): `_seconds`, `_meters`, integer epoch seconds and signed decimal lat/lng. Times are shown as offsets from the run start (`T+654`) followed by the local wall-clock time; see [Local time](#local-time).
### Local time

Every simulated time the viewer shows (playback clock, slider, jump box, the dashboard, trips, supply and comparison tables, trip and supply details, map info windows and event logs) is shown as the `T+` offset and the local wall-clock time with the zone abbreviation:

- Full form, used in details, info windows and the playback clock: `T+20304 · Wed Jan 7 2026, 5:38:24 AM CST`.
- Compact form, used in dense tables and event logs: `T+20304 · 5:38:24 AM`. The tooltip has the full date and the epoch value.
- The zone is resolved by the server, first match wins: the `-timezone` flag, then `[viewer] display_timezone` in the viewer settings file, then the run's `run_metadata` `timezone` (from `[simulation] timezone`, see [spec.md](spec.md#settings-file)), then the browser's own zone. Names must be IANA zone names; an unknown name is a startup error.
- `GET /api/config` returns `timezone` (the resolved IANA name, or empty for the browser's zone) and `timezone_source` (`flag`, `viewer_settings`, `run_metadata` or `browser`). The browser formats times with `Intl.DateTimeFormat` in that zone, and the top bar names the zone in use.
- With `-compare`, the zone comes from run A.

- `Trips`, `SupplyEvents`, `SupplySummary` and `RunMetadata` mean the output tables of the same names. `completed` means trips with `status = completed`, and `N(x)` is the number of rows in `x`.
- Percentiles use the nearest-rank method, the same as the run summary.
- The Go server computes every aggregate and paginates long tables (100 rows per page by default); the browser never loads a whole table.
- A ratio with a zero denominator is shown as `n/a`, not 0.
- Every metric on the dashboard links to its definition in this document.

## Navigation and URLs

Every view has a stable URL, so a link can be pasted into a PR comment.

| URL | View |
|---|---|
| `/` | Aggregate dashboard |
| `/trips` | Trip list: sortable, filterable by status, `ridepool_type` and `cancel_reason` |
| `/trips/{request_id}` | Trip view |
| `/supply` | Supply summary list |
| `/supply/{supply_id}` | Supply view |
| `/supply/{supply_id}?at={epoch}` | Supply view with the timeline and map focused at a time |
| `/compare` | Run comparison (only with `-compare`) |
| `/compare/trips/{request_id}` | One trip in both runs, side by side |
| `/decisions` | Reserved for a matching decisions page ([matching decisions](#5-matching-decisions)); `GET /api/decisions` already serves the list that playback steps through |
| `/playback` | [Playback](#6-playback) of the whole fleet |
| `/playback?at={epoch}&speed={n}` | Playback paused at a time, with a speed preselected |

A top bar links to the dashboard, Trips, Supply, Playback and Compare. A `request_id` or `supply_id` shown anywhere is a link to its view.

## 1. Aggregate results dashboard

A headline row shows completed and canceled requests (count and share), median and p90 wait, and fleet utilization (`on_trip_time_share`); the API's `requests` object carries the `total`, `completed` and `canceled` counts. Supply utilization is split into share-of-time and share-of-distance tables. Values are formatted by kind: shares and rates as percents to one decimal, seconds and meters as whole units, other ratios to two decimals (the raw value is in the cell's tooltip).

Numbers come with a small distribution chart where noted. Definitions:

### Supply utilization

Let `online_seconds = (offline_at or run end) - online_at` for each row of SupplySummary, and let `total_meters = idle_meters + en_route_meters + on_trip_meters`. Run end is `RunMetadata.simulation_end_at`.

| Metric | Definition |
|---|---|
| `on_trip_time_share` | `sum(on_trip_seconds) / sum(online_seconds)` |
| `en_route_time_share` | `sum(en_route_seconds) / sum(online_seconds)` |
| `idle_time_share` | `sum(idle_seconds) / sum(online_seconds)` |
| `on_trip_distance_share` | `sum(on_trip_meters) / sum(total_meters)` |
| `en_route_distance_share` | `sum(en_route_meters) / sum(total_meters)` |
| `idle_distance_share` | `sum(idle_meters) / sum(total_meters)` (repositioning) |
| `deadhead_distance_share` | `en_route_distance_share + idle_distance_share` |
| `utilization` distribution | Histogram of per-car `utilization` |

The time shares add up to 1. Time spent `going_offline` counts in whichever of the three it was doing, and time spent `repositioning` counts as idle, following the simulator's supply summary. A stacked bar shows the three time shares and the three distance shares.

### Rider wait

| Metric | Definition |
|---|---|
| `wait_seconds` mean, median, p90, max | Over completed trips: `pickup_at - requested_at` |
| Wait distribution | Histogram of `wait_seconds` in 60 s buckets |
| `eta_at_assignment_seconds` mean, median, p90 | Over trips with `assigned_at` |
| `assignment_delay_seconds` mean, median, p90 | Over trips with `first_assigned_at`: `first_assigned_at - requested_at` |
| `eta_error_seconds` mean, median, p90 | Over completed trips: `driver_arrived_at - (assigned_at + eta_at_assignment_seconds)`. It's 0 with the straight-line router unless the plan changed; positive means the car arrived late |

### Efficiency

| Metric | Definition |
|---|---|
| `rider_meters_per_supply_meter` | `sum(direct_distance_meters over completed) / sum(total_meters)`. It's above 1 only when pooling saves distance |
| `rider_meters_driven_per_supply_meter` | `sum(trip_distance_meters over completed) / sum(total_meters)` |
| `pickup_distance_meters` mean, median, p90 | Over completed trips |
| `requests_served_per_supply_hour` | `N(completed) / (sum(online_seconds) / 3600)` |

### Completion and cancellations

Rates are over all rows of Trips.

| Metric | Definition |
|---|---|
| `completion_rate` | `N(completed) / N(Trips)` |
| `cancel_rate` | `N(status = canceled) / N(Trips)` |
| `cancel_rate_max_request_to_assignment` | `N(cancel_reason = max_request_to_assignment) / N(Trips)` |
| `cancel_rate_max_request_to_pickup` | `N(cancel_reason = max_request_to_pickup) / N(Trips)` |
| `unserved_rate` | Rows still open at the end of the run (any other status) `/ N(Trips)` |
| `cancel_after_assignment_share` | Of canceled trips, the share with `first_assigned_at` set (a car was spent on them) |

### Pooling

A completed trip is **shared** if `max_co_riders > 0`: at any moment while its rider was aboard, another rider was aboard too. This uses `max_co_riders` rather than `ridepool_type`, which doesn't show riders who boarded before this trip's `assigned_at` and got out after its dropoff. A trip can be both shared and forward-dispatched.

| Metric | Definition |
|---|---|
| `shared_trip_rate` (match rate) | `N(shared completed) / N(completed)` |
| `forward_dispatch_rate` | Completed trips whose `ridepool_type` has a `d` before `p0`, `/ N(completed)` |
| `ridepool_type` breakdown | Count and share of each distinct `ridepool_type` over completed trips, most common first. Each row links to `/trips?ridepool_type=...` |
| `max_co_riders` distribution | Histogram of `max_co_riders` over completed trips |
| `max_riders_aboard` distribution | Per car, histogram of the largest number of riders aboard at once: requests picked up but not yet dropped off, counted from SupplyEvents pickup and dropoff rows |

### Rider inconvenience

All over completed trips. Dwell time is left out of every ratio, so `dropoff_dwell_seconds` is subtracted from `trip_duration_seconds`.

| Metric | Definition |
|---|---|
| `extra_meters` mean, median, p90 | `trip_distance_meters - direct_distance_meters` |
| `detour_ratio` mean, median, p90 | `trip_distance_meters / direct_distance_meters`, from Trips |
| `extra_seconds` mean, median, p90 | `trip_duration_seconds - direct_duration_seconds - dropoff_dwell_seconds` |
| `duration_ratio` mean, median, p90 | `(trip_duration_seconds - dropoff_dwell_seconds) / direct_duration_seconds` |
| `total_time_ratio` mean, median, p90 | `(dropoff_at - requested_at - dropoff_dwell_seconds) / direct_duration_seconds`: the whole wait plus ride against an instant direct trip |

`dropoff_dwell_seconds` comes from `RunMetadata.settings`.

### Other

| Metric | Definition |
|---|---|
| `reassignment_rate` | `N(reassign_count > 0) / N(trips with first_assigned_at)` |
| `reassignments_per_trip` | `sum(reassign_count) / N(trips with first_assigned_at)` |
| `plan_rejected_count` | `N(SupplyEvents where action = plan_rejected)`. Shown in red if above 0, since the reference matcher should never be rejected |
| Matcher calls by trigger | From the run summary |
| Requests and online supply over time | Line chart in 60 s buckets: open requests (requested, assigned or driver_arrived) and cars by state. Built from Trips timestamps and SupplyEvents `state_after` |

## 2. Trip view

`/trips/{request_id}`

- **Map:**
  - The car's path from `assigned_at` to `dropoff_at`: the `driven_polyline` cells of `supply_id`'s SupplyEvents rows in that window.
  - The path to the pickup is drawn dashed and the path with the rider aboard solid.
  - Markers for the car's location at `assigned_at` (car icon), the origin (pickup, origin icon) and the destination (dropoff, destination icon). See [map icons](#map-icons).
  - A thin grey straight line for the direct origin-to-destination route.
  - For a forward dispatch, the **current dropoff** icon (an orange pin with a down arrow) at the dropoff of each rider already aboard that the car serves before this request's pickup: the dropoff stops that come before this request's pickup in the plan the car got at `assigned_at`, for riders whose own pickup is not in that plan. A legend under the map names it, and its info window links the rider. `GET /api/trips/{request_id}` lists them as `current_dropoffs` (`request_id`, `lat`, `lng`, `eta_at`; empty when the car goes straight to the pickup).
  - For a canceled trip, the planned pickup route from the last `plan_updated` row before `canceled_at` and the point where the car was at cancellation.
- **Metrics:**
  - Every Trips field for the row, grouped as times, distances and assignment, with times as `T+` offsets. Each group's heading sits above its own table.
  - Derived: `extra_meters`, `extra_seconds`, `assignment_delay_seconds` and `eta_error_seconds`.
- **Ridepool:**
  - `ridepool_type` rendered as a token sequence (for example `p0 p1 d1 d0`), with each token labeled by its `request_id`. Labels come from matching the car's pickup and dropoff rows after `assigned_at`.
  - Tokens other than `0` link to the co-rider's trip view, and a `shared` badge shows if `max_co_riders > 0`.
- **Links:** the supply view at the assignment time (`/supply/{supply_id}?at={assigned_at}`). With reassignment, a list of earlier cars, from SupplyEvents `plan_updated` rows whose `plan` contains this request.
- **Compare:** with `-compare`, a link to `/compare/trips/{request_id}`.

## 3. Supply view

`/supply`: one row per SupplySummary row, showing every column plus `online_seconds` and `total_meters`. Sortable; each `supply_id` links to its view.

`/supply/{supply_id}`

- **Map:** the car's driven path, one polyline per SupplyEvents row. Each row's `driven_polyline` was driven in the previous row's `state_after`, so it's colored by that state:

  | State | Color |
  |---|---|
  | `idle` | grey |
  | `en_route` | blue |
  | `on_trip` | green, darker for 2+ riders aboard |
  | `going_offline` | orange |
  | `repositioning` | purple, labeled **Repositioning** |

  Markers show each pickup (origin icon) and dropoff (destination icon), titled with the `request_id`. See [map icons](#map-icons). Hovering a stop highlights its timeline row.
- **Stats:** the SupplySummary row, plus `online_seconds`, `max_riders_aboard` and `plan_rejected_count` for this car.
- **Timeline:**
  - Every SupplyEvents row in order: `T+` time, `action`, `state_after`, `request_id` (linked), `seats_in_use` and `odometer_meters`.
  - `plan_updated` rows expand to show the plan's stops with `eta_at`, and draw `planned_polyline` dashed on the map.
  - A state band above the timeline shows time in each state.
  - `?at=` scrolls to that time and puts the car icon at its interpolated position, using the interpolation rule in spec.md, colored by its state then and rotated to its heading.
- **Trips:** a list of every request assigned to this car at any time, linked, with status and `ridepool_type`. Requests the car lost to reassignment are marked `reassigned away`.

## 4. Run comparison

`rhs view -output A/ -compare B/` serves `/compare`. A is the baseline, B the candidate. Only two runs are compared for now; several runs against one baseline is planned for later.

- **Paired check.** A comparison is paired only if both runs used the same inputs. The viewer compares `requests_sha256` and `supply_sha256` from each run's [run metadata](spec.md#5-run-metadata-one-row), which hash the parsed records so reformatting a CSV doesn't break pairing.
  - If the hashes match, the header shows **Paired: identical requests and supply**.
  - If they differ, a red banner says the comparison is **not paired**, and per-trip comparison is turned off.
  - Settings count toward the comparison but don't block it, since comparing settings is usually the point. A `simulator_version` mismatch shows a warning.
- **Run labels.** Each run is labeled with its output directory name (the last path element of `-output` and of `-compare`), or with a manifest name if a run ever has one. `GET /api/compare` returns the labels as `label_a` and `label_b`, and `GET /api/config` returns them too. The compare page uses them in every A/B column header and section heading, for example `A: peak_under_tune_reposition (baseline)` and `B: peak_under_tune (candidate)`, in the paired trips columns (`Status peak_under_tune_reposition`), and in the playback run selector. When a label is unknown, the page falls back to `A` and `B`.
- **Settings diff (effective settings).** The settings diff table lists every effective setting whose value differs, resolved when the viewer loads each run. Nothing new is written to the output directory, so simulation output bytes don't change.
  - **Core settings:** the `settings` JSON from run metadata. Core settings that the JSON leaves out when they have their default (`driver_behavior_hook`, `max_candidate_cars`, `handoffs_enabled`, `max_handoff_wait_seconds`, `max_rider_path_ratio`, `max_insertion_evaluations`, `transfers_enabled`) are filled in with that default.
  - **Matcher settings:** read from the matcher's own config file in the output directory, `<matcher>_config.json` (for example `dispatch_config.json`), and prefixed with the matcher name, for example `dispatch.reposition_enabled`. The matcher name comes from `matcher_summary.json`, or from `matching_hook` in the settings.
    - For the dispatch matcher, the viewer uses the exported reader `dispatch.EffectiveConfig`: `DefaultConfig` overlaid with the keys in the run's `dispatch_config.json`. Keys that file leaves out while a feature is off come back at their defaults, so repositioning off against on shows `dispatch.reposition_enabled` `false` against `true`, and likewise `dispatch.batch_assignment_enabled`.
    - For any other matcher, or one without a reader, the viewer falls back to a raw key-by-key diff of its config JSON. A key missing on one side shows `(not recorded)`.
  - **`matcher_config_sha256`:** the optional run metadata column is added as a row when the two runs' values differ. So the page never says "Settings are identical." when the matcher configs differ, even if neither matcher config file can be read.
  - `settings_differ` is true exactly when this diff has any rows; it no longer depends on `settings_sha256` alone.
- **Aggregate table:**
  - Every [dashboard](#1-aggregate-results-dashboard) metric is shown with `A`, `B`, `delta = B - A` and `percent_delta = (B - A) / A * 100` (shown as `n/a` when `A = 0`).
  - Each metric declares whether higher is better (for example `completion_rate`) or lower is better (for example `wait_seconds` p90), so deltas are colored green or red. Neutral metrics, such as matcher calls, aren't colored.
- **Distributions:** wait, `detour_ratio` and utilization histograms are overlaid for A and B.
- **Paired trips:**
  - When the comparison is paired, a table joins A and B Trips on `request_id`. It shows status in A and B and `wait_seconds_delta`, plus `trip_distance_meters_delta` and `detour_ratio_delta` for trips completed in both.
  - The table can be sorted to find the biggest regressions, and filtered to trips whose status changed.
  - Each row links to `/compare/trips/{request_id}`, which shows both trip views side by side. The two maps are independent: each pans (drag) and zooms on its own.
- **Ridepool type breakdown:** the dashboard's Ridepool Type Breakdown table (type, count and share of completed trips) for A and for B, side by side. `GET /api/compare` returns each run's rows as `ridepool_types.a` and `ridepool_types.b`. Only A's types link to the Trips list, which shows run A.
- **Fleet:** SupplySummary is joined on `supply_id` with per-car deltas of utilization and `total_meters`.

## 5. Matching decisions

A **matching decision** is one car being given one request it did not have in its plan before. The viewer derives them from the SupplyEvents log, so every matcher has them:

- Each `plan_updated` row lists the car's whole remaining plan. Every request in the plan that was not in that car's previous plan is one decision, with the row's time and car. A row that adds two requests is two decisions.
- A request leaves a car's plan when the car drops it off (`dropoff`), when it is taken off the car (`stop_removed`), or when a later `plan_updated` row no longer lists it. Giving it to a car again, the same car or another, is a new decision. A plan row that only drops requests, or re-sends the same plan, is not a decision.
- A decision is a *forward dispatch* when the plan has dropoffs of riders already aboard (stops for riders whose pickup is not in the plan) before the request's pickup. They are the decision's `current_dropoffs`. It is a *reassignment* when the request's previous decision was for another car (`reassigned_from`).
- Decisions are ordered by time, then by their order in the log, and numbered from 1.

`GET /api/decisions[?run=b]` returns `{"total": N, "decisions": [...]}`. Each decision has `index`, `at`, `supply_id`, `request_id`, `car` (the car's location in the row), `pickup` and `dropoff` locations, `forward_dispatch`, `current_dropoffs` (`request_id`, `lat`, `lng`, `eta_at`) and, for a reassignment, `reassigned_from`. Playback uses it for its Previous and Next buttons ([Playback](#6-playback)). `/decisions` stays reserved for a page of its own.

## 6. Playback

`/playback`: a map that animates the whole fleet and every open request over simulated time.

- **Controls:**
  - Play and pause.
  - Speed multipliers `1x`, `10x`, `60x` and `300x` simulated seconds per wall-clock second. Default `60x`.
  - A time slider over `[simulation_start_at, simulation_end_at]` for scrubbing, labeled with `T+` offsets and local times; its tooltip shows the full local time.
  - A jump-to-time box that takes a `T+` offset, an epoch value, or a local time in the display zone: `17:30`, `5:30 pm` or `17:30:15` on the playhead's local date, or `2026-01-07 17:30` for a given date.
  - The URL keeps `?at=` and `?speed=` in sync when paused, so a moment can be shared.
- **Cars:**
  - Each car is drawn at its position at the current time, interpolated linearly in lat/lng between consecutive SupplyEvents rows of that car. Between two rows a car drives one straight constant-speed piece or stands still, so this is the same as the supply view's `?at=` and the interpolation rule in [spec.md](spec.md).
  - Before its first row and after it goes `offline`, a car isn't drawn.
  - The car icon is colored by the state it's driving in (the previous row's `state_after`), using the supply view's state colors: `idle` grey, `repositioning` purple, `en_route` blue, `on_trip` green (darker for 2+ riders aboard) and `going_offline` orange. It's rotated to its heading on the current segment, and keeps its last heading while standing still.
- **Requests:**
  - An open request is shown with the origin icon at its origin from `requested_at` until `pickup_at`, or until `canceled_at` or the run end if it was never picked up.
  - An active trip, picked up but not yet dropped off, shows the destination icon at its destination from `pickup_at` until `dropoff_at`.
- **Info windows:** clicking a car shows its `supply_id`, state and riders aboard, with links to `/supply/{supply_id}?at={now}`. Clicking a request icon shows the request's status and times, with links to `/trips/{request_id}`.
- **Counters:** the header shows the current `T+` time and local time, riders waiting (open requests) and riding (active trips), and cars in every playback state (zeros included), each with a tooltip. Cars and requests are read at the same instant with the same half-open `[start, end)` rule; at the very end of the run they are read just before it, so a final dropoff counts on both sides.
- **Legend:** below the counters, the car state colors (plus pooled), the pickup and drop-off icons, and the colors of the selected [matching decision](#5-matching-decisions).
- **Decision stepping:** *Previous decision* and *Next decision* buttons move the playhead to the time of the previous or next matching decision. With a decision selected and the playhead still at its time they step through the list one decision at a time, so several decisions at the same second are visited one by one. Otherwise they go to the nearest decision before or after the playhead. A line shows the current step, for example `Decision 12 of 340 · T+1607 · car ... · request ...`, with the reassignment and forward dispatch notes. The selected decision is highlighted: a ring labeled with the car, a ring on the pickup and on the dropoff it was assigned, the current dropoff icon for each dropoff the car serves first, and a dashed line along car, current dropoffs, pickup and dropoff. The map frames them. The ring follows the car while the playback runs. The highlight ends at the earliest of the request's dropoff, its cancellation, and a later decision that gives the same request to a different car; from then on it is hidden while playback continues. The decision stays selected and is still named in the step line. *Previous decision* and *Next decision* keep their rules above, so once the playhead has moved they go by time, and stepping back to a decision before its end shows the highlight again. Scrubbing or jumping to a time clears the selection. The URL keeps `&decision=N`.
- **Initial view:** the map fits the 5th to 95th percentile of pickup and drop-off points in the first hour of the run, so a few far-out trips don't zoom it out.
- **Compare:** with `-compare`, a run selector (A or B) switches which run is played. Side-by-side synchronized playback of A and B is future work.
- **Without a maps key:** the page still has the controls and counters, and the map is replaced by the usual notice.

### Playback API

`GET /api/playback?from={epoch}&to={epoch}[&run=b]` returns the timeline for one window of simulated time. The browser fetches windows ahead of the playhead, so it never loads the whole run.

- `from` defaults to `simulation_start_at`. `to` defaults to `from + 900` and is capped at `from + 3600` and at `simulation_end_at`. A `to` before `from` is a 400.
- `cars`: one entry per car with any segment overlapping the window, sorted by `supply_id`. Each has `supply_id`, `link` and `segments`. A segment covers the time between two consecutive SupplyEvents rows of that car: `start_at`, `end_at`, `from` and `to` locations, `state` (the earlier row's `state_after`) and `riders_aboard`. When the later row's `driven_polyline` has bends (more than two points), the segment also has `path`: `from`, the polyline's inner points, then `to`; playback moves the car along `path` at constant speed by length instead of straight from `from` to `to`. After a car's last row, unless it's `offline`, a standing segment runs to `simulation_end_at`. Zero-length segments are dropped.
- `requests`: one entry per request whose visible span overlaps the window, sorted by `requested_at` then `request_id`. Each has `request_id`, `link`, `status`, `supply_id`, `origin`, `destination`, `requested_at`, and `pickup_at`, `dropoff_at` and `canceled_at` when set. The origin and destination come from the car plans that list the request; a request no plan listed has no locations and isn't returned.
- The response also echoes `from`, `to`, `simulation_start_at` and `simulation_end_at`.

## Map icons

Every map uses the same small inline SVG icons, drawn for this project and embedded in the binary:

| Icon | Meaning | Used on |
|---|---|---|
| Person with a hand raised | A request origin (pickup) | Trip view, supply view, playback |
| Checkered flag | A request destination (dropoff) | Trip view, supply view, playback |
| Top-down car, rotated to its heading and colored by state | A car | Trip view (car at assignment and at cancellation), supply view (`?at=`), playback |
| Orange pin with a down arrow | A current dropoff: a dropoff the car serves before a new request's pickup (forward dispatch) | Trip view and compare trip view, playback (selected decision) |

With a Map ID they're advanced-marker content; without one they're classic marker icons. Icons are anchored at the point they mark: the person's feet, the flag pole's base, the pin's tip and the car's center.

Google's own POI and transit icons are hidden (`clickableIcons: false`, and on raster maps a style that turns off `poi` and `transit` label icons) so they can't be mistaken for request icons; with a Map ID, hide them in the map style. In playback, when a car has a row exactly at the playhead, the segment starting there wins, so a pickup at T+0 shows the car as on trip next to its flag.

## Offline benchmark tools

Several Python tools (all standard library except the ladder builder, which needs pandas) sit beside the benchmark builders in `benchmarks/`. None of them is part of the simulator or the viewer; they read and write CSV and JSON files only.

| Tool | Purpose | Interface |
|---|---|---|
| `ramp_supply.py` | Writes an opt-in `supply_ramped.csv` and a `ramp_stats.json` beside a set's canonical supply. | `ramp_supply(requests_csv, supply_csv, out_csv, *, mode="edge_only", slack=1.0, edge_cars=0, pre_position_seconds=900, ramp_lead_seconds=900, min_shift_seconds=900, seed=1, stats_path=None)` returns the stats dictionary. CLI: `--set DIR` or `--all BENCHMARKS_DIR`, `--mode edge_only\|demand_following`, `--slack`, `--edge-cars`, `--seed` (default: the set's build seed), `--out`, `--stats`. |
| `steady_state_metrics.py` | Reports a finished run's metrics over the full run and over a steady-state window, side by side. | `window_metrics(run_dir, window_start, window_end)`, `steady_window(requests_csv, warm_up_seconds=1200, cool_down_seconds=0)`, `table(...)`. CLI: `--requests FILE --run LABEL=DIR ... [--warm-up-seconds] [--cool-down-seconds] [--verify]`. |
| `build_density_ladder.py` | Builds nested demand-density levels (1/8x to 32x of `peak_under_tune`) from the raw RideAustin files for the density study. Needs pandas. Research layer; output is not committed. | `build_level(pool, multiple, replicate, out_root, *, seed=20161001, anchor_ids=(), base_requests=1000, supply_multiple=2.0, ramp=True)` writes one level folder and returns its stats; `load_pool(raw_dir)` reads the raw files. CLI: `--raw`, `--out`, `--multiples`, `--replicates`, `--seed`, `--anchor`, `--base-requests`, `--supply-multiple`, `--no-ramp`. Method: [benchmark_spec.md](benchmark_spec.md#density-ladder-research-tool). |
| `density_fleet_search.py` | Finds the smallest fleet that meets the service bar at each ladder level: nested first-K fleet scaler, bracket-and-bisect driver, probe log. Straight-line only. | `first_k_fleet(level_dir, k, out_dir)` writes the K-car `supply.csv` and `supply_ramped.csv` (via `ramp_supply()`). `search_fleet_size(evaluate, start_k, master_size, *, bracket_factor=1.25, max_runs=8, tolerance_cars=2, tolerance_fraction=0.02)` returns the cell result for any `evaluate(k) -> Outcome`. `search_level(...)` runs the real simulator. CLI: `--binary`, `--ladder`, `--work`, `--multiples`, `--replicate`, `--initial-cars-per-request`, `--keep-outputs`, `--csv`, `--summarize`. Method: [benchmark_spec.md](benchmark_spec.md#density-ladder-fleet-search). |
| `density_metrics.py` | Utilization, empty share, kilometres per trip, trips per vehicle-hour and cars per 1,000 requests per hour for a finished run, over the full and the steady-state window (reuses `steady_state_metrics.window_metrics`). | `level_metrics(run_dir, requests_csv, window_start, window_end, warm_up_seconds=1200)` returns a dictionary with `full` and `steady` entries. CLI: `--run`, `--requests`, `--window-start`, `--window-end`. |
| `density_replicate_run.py` | Runs the replicate fleet searches of the density study one cell at a time, with a runtime budget guard. | `plan_cells()`, `projected_total(elapsed, expected_remaining, expected_done, actual_done)`, `run_plan(cells, expected_seconds, run_cell, budget_seconds)`. CLI: `--binary`, `--ladder`, `--work`, `--reference`, `--budget-seconds`, `--replicates-per-level`, `--first-replicate`, `--multiples`, `--start-cars-per-request`, `--expected-scale`. The projection uses the observed ratio only after 60 s of expected work. |
| `density_aggregate.py` | Per-replicate and per-level tables (geometric mean of K\*, min, max, pooled median and p90), noise calibration at 1x, pooled-bar fleet at low density. | `replicate_row`, `level_rows`, `noise_calibration`, `pooled_k_star`, `bootstrap_pooled`, `run_pooled_grid`. CLI: `--work`, `--ladder`, `--out`, `--refresh-metrics`, `--run-pooled`, `--pooled-grid`, `--scratch`, `--binary`. Censored replicates report their master's cars per request; the pooled grid runs each replicate up to its own master (`capped` beyond); `pooled_at`; `bootstrap_pooled` keeps never-pass resamples. |
| `density_fits.py` | Descriptive logistic and power-plus-floor fits, bootstrap over replicates, knee and 90%-of-asymptote points. Needs scipy. | `fit_logistic`, `fit_power_floor`, `summarize(rows, draws=1000, seed=20161001)`. CLI: `--replicates-csv`, `--out`, `--draws`, `--exclude-multiples` (levels left out of the fit; the censored 1/8x in the study). |
| `density_plots.py` | The six density-study plots as small PNGs. Needs matplotlib. | `make_all(rows, fits_result, out)`. CLI: `--replicates-csv`, `--fits`, `--out`. |
| `density_osrm_check.py` | OSRM spot-checks of replicate 0's straight-line K\* fleet at chosen levels, beside the straight-line numbers. Never starts the server; stops a run that passes the time limit. | `server_up`, `osrm_settings_text`, `progress_of`, `projected_seconds`, `should_stop`, `run_guarded`, `straight_line_numbers`, `spot_check`. CLI: `--binary`, `--ladder`, `--search`, `--work`, `--multiples`, `--fallback`, `--url`, `--metadata`, `--cache`, `--limit-seconds`, `--csv`. |
| `density_synthetic.py` | Synthetic uniform-square ladder of Austin's area (design B5): Poisson arrivals with the Austin time profile, Austin trip-length quantiles, Austin shift durations. | `quantile_draw`, `arrival_times`, `Square`, `destination`, `make_requests`, `make_supply`, `build_level`, `extract_profile`. CLI: `--extract-profile --raw`, `--out`, `--multiples`, `--replicates`, `--seed`, `--supply-multiple`, `--no-ramp`. |
| `density_edge_effect.py` | Austin versus synthetic side by side: level table, fit table, two-panel plot. | `comparison_rows`, `fit_rows`, `plot_comparison`. CLI: `--austin-levels`, `--synthetic-levels`, `--austin-fits`, `--synthetic-fits`, `--synthetic-all-fits`, `--austin-replicates-csv`, `--synthetic-replicates-csv`, `--out`. |

- **`ramp_stats.json`** records the parameters and seed, `level_scale`, the peak fleet size in total and inside the request window (canonical and ramped), car-hours canonical and ramped, `car_hours_removed` before the first request, inside the request window and after the last request, and `fleet_curve`: online cars at every minute from `start_epoch`, as `canonical`, `ramped` and `target` arrays.
- **Steady-state window:** [first request + warm-up, last request + 1 s − cool-down), default warm-up 20 min and cool-down 0. Utilization and empty-driving share use the car time and distance inside the window, rebuilt from `SupplyEvents`; completed, canceled, median and p90 wait and waits over 600 s use the requests whose `requested_at` is inside it. Percentiles use nearest rank. Over the full run the rebuilt utilization and empty share equal the run summary and the `SupplySummary` meters (`--verify`).
- The window is for reporting only and is shown next to the full-run numbers, never instead of them.

## Decisions

1. **Pairing:** the input hashes cover the parsed records, not the raw files. Settings count toward pairing: a different `settings_sha256` is shown as a settings diff but doesn't block the comparison.
2. **Shared:** a trip is shared if another rider was aboard at any moment of it (`max_co_riders > 0`). No minimum overlap.
3. **Forward dispatch rate:** counts only completed trips. A trip can be both forward-dispatched and shared.
4. **Dwell:** left out of every inconvenience ratio.
5. **Commands:** `rhs view` and `rhs run` are subcommands of one binary.
6. **Scale:** the Go server aggregates and paginates; the browser gets only what a page shows.
7. **Maps:** an API key is required for maps, and an optional Map ID enables vector maps and advanced markers.
8. **Comparison:** two runs now; several runs against one baseline later.
9. **Playback interpolation:** linear in lat/lng between consecutive SupplyEvents rows, the same rule as the supply view and the simulator. Car state during a segment is the earlier row's `state_after`.
10. **Playback windows:** the server returns windows of at most 3600 simulated seconds (900 by default) through `/api/playback`, and the browser prefetches the next window, so playback scales with the window and not the run.
11. **Playback compare:** one run at a time with an A/B selector. Side-by-side synchronized playback is future work.
12. **Icons:** original inline SVGs (person with a hand raised, checkered flag, top-down car) with no external assets or licenses, used on every map.
13. **Repositioning:** the viewer shows it as its own state (purple, "Repositioning") on the supply view, the state band, playback cars and counters. The dashboard counts it as idle, the same as the supply summary does.
14. **Local time:** times show the `T+` offset and the local wall-clock time together; the offset stays because it lines up with spec timings, and wall-clock time is what people read. Zone precedence is flag, viewer settings, run metadata, then browser, so a benchmark can carry its own zone and a person can still override it. The server resolves and validates the IANA name; the browser formats with `Intl.DateTimeFormat`, so no time zone database ships in the UI.
15. **Viewer performance:** everything derived is cached per run for the life of the server, and the dashboard timeline sweeps each trip and each car's event log once instead of rescanning them at every sample. On the Austin benchmark (10,000 trips, 66,190 event rows) this took the dashboard from about 32 s to a few milliseconds and the comparison from about 70 s to a few milliseconds, with byte-identical JSON. Memory grows by roughly the size of those results; there is no cache invalidation because outputs are read once at startup.
16. **Compression:** API JSON is gzipped (fastest level) because playback windows and the comparison are hundreds of KB of repetitive JSON; on Austin a one-hour playback window drops from 907 KB to 114 KB. The UI files are small and embedded, so they skip it.
17. **Run progress:** `rhs run` prints a live status line on stderr, then a one-line end-of-run summary (completed, canceled, median and p90 wait, fleet utilization, output directory) (percent bar by simulated time versus the latest input timestamp, wall elapsed and remaining, local clock, driver and request counts, and OSRM request and cache counts when that router is in use). A terminal redraws in place about four times a second; a non-terminal gets a plain line every few seconds. `-progress=false` turns it off. Progress never touches outputs or determinism.
