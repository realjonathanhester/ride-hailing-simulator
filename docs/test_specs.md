# ride-hailing-simulator: Test specification

All tests are component tests, as required in [spec.md](spec.md#testing). Each test runs one full simulation from a settings file, a supply file and a demand file, then asserts on the outputs.

## Contents

- [Fixture layout](#fixture-layout)
- [Naming conventions](#naming-conventions)
- [Landmarks](#landmarks)
- [Reference test matcher](#reference-test-matcher)
- [How expected values are derived](#how-expected-values-are-derived)
- [Test cases](#test-cases)
- [Ramped supply](#ramped-supply)
- [Density ladder](#density-ladder)
- [Density ladder fleet search](#density-ladder-fleet-search)
- [Density study replicates, aggregation and fits](#density-study-replicates-aggregation-and-fits)
- [Density study phase 3b](#density-study-phase-3b-censoring-osrm-spot-checks-synthetic-city)

## Fixture layout

```
tests/fixtures/
├── settings/   # one TOML file per settings variation
├── supply/     # supply CSVs
└── demand/     # ride request CSVs
```

A test names one file from each folder. Files are shared: most tests reuse `base_default.toml`, `one_car_at_kezar_stadium.csv` or `single_trip.csv`. Add a new file only when no existing one fits.

Each settings file is complete on its own (no inheritance), so a reader can see every value in one place. Settings that are off are left out, because TOML has no null. Reader and writer paths are set by the test harness, not the fixtures.

## Naming conventions

| Item | Convention | Example |
|---|---|---|
| File names | Lowercase `snake_case` describing the scenario, not the test | `simple_forward_dispatch.csv` |
| Settings files | The one thing that differs from the baseline | `short_pickup_timeout.toml` |
| Supply files | Number of cars and where they start, plus any timing twist | `one_car_online_late_at_kezar_stadium.csv` |
| Demand files | The scenario shape | `simple_pool.csv` |
| `request_id` | `<origin landmark>_to_<destination landmark>` | `kezar_stadium_to_coit_tower` |
| `supply_id` | `car_at_<starting landmark>` | `car_at_ferry_building` |
| Test names | `snake_case` sentence of the behavior | `pooling_off_serves_requests_one_after_another` |
| Times | Base time `T = 1767225600` (2026-01-01 00:00:00 UTC) plus small offsets | `T+60 = 1767225660` |

Optional CSV columns are always present in fixtures (empty when unset), so headers match the spec exactly.

## Landmarks

| Landmark | `lat` | `lng` |
|---|---|---|
| `kezar_stadium` | 37.767263 | -122.456743 |
| `coit_tower` | 37.802395 | -122.405822 |
| `ferry_building` | 37.795490 | -122.393680 |
| `union_square` | 37.787994 | -122.407437 |
| `painted_ladies` | 37.776120 | -122.432700 |
| `oracle_park` | 37.778595 | -122.389270 |
| `chase_center` | 37.768019 | -122.387569 |
| `palace_of_fine_arts` | 37.802816 | -122.448391 |
| `twin_peaks` | 37.751586 | -122.447722 |
| `lombard_street` | 37.802139 | -122.418740 |
| `conservatory_of_flowers` | 37.772031 | -122.460217 |
| `de_young` | 37.771470 | -122.468658 |

The first five are used by the current fixtures; the rest are reserved for future tests. Coordinates were checked against Wikipedia and OpenStreetMap to within about 100 m.

## Reference test matcher

`reference_test_matcher` is a simple, deterministic matcher used **only by tests**. It is not a recommended production strategy.

1. Consider open requests in `requested_at` order, then by `request_id`. With reassignment off, only `requested` (unassigned) requests are considered. With reassignment on, assigned requests not yet picked up are also considered.
2. For each request, evaluate every online supply that isn't `going_offline`, in `supply_id` order:
   - **Pooling off:** append pickup and dropoff to the end of the car's plan (forward dispatch when the plan isn't empty).
   - **Pooling on:** try every valid insertion of the pickup and dropoff into the remaining plan, keeping existing stop order and seat limits, and keep the one with the lowest total plan duration. Ties go to the earliest positions.
3. Choose the car with the earliest pickup ETA. Ties go to the lowest `supply_id`. An assigned request moves only if another car is strictly earlier.
4. Return a plan change for every car whose plan changed; return nothing if no plan changed.
5. With `[matching] max_candidate_cars = N`, step 2 evaluates only the N open cars and the N busy cars closest to the pickup by haversine distance, ties to the lowest `supply_id`. No fixture sets it, so every case below prices every car.

## How expected values are derived

- Distance is haversine (mean Earth radius 6,371,008.8 m), rounded to whole meters. Duration is the rounded distance divided by 10 m/s (`average_speed_meters_per_second = 10.0`), rounded to whole seconds.
- Mid-leg positions are linearly interpolated along the straight segment.
- All times below are offsets from `T = 1767225600`.

| Leg | `distance_meters` | `duration_seconds` |
|---|---|---|
| kezar_stadium → coit_tower | 5940 | 594 |
| union_square → kezar_stadium | 4908 | 491 |
| ferry_building → kezar_stadium | 6369 | 637 |
| coit_tower → ferry_building | 1314 | 131 |
| coit_tower → painted_ladies | 3757 | 376 |
| painted_ladies → union_square | 2583 | 258 |
| coit_tower → kezar_stadium | 5940 | 594 |
| union_square → coit_tower | 1608 | 161 |

## Test cases

Unless noted, every case uses `base_default.toml`. Every settings fixture sets `default_num_requested_seats = 1` explicitly (the spec default is 4), and every demand fixture also states `num_requested_seats` per request.

Cases 1 and 4 are the **exhaustive output tests**: they assert every field of every output. All other cases are **behavior tests** and assert only the few values their behavior is about.

### 1. `single_trip_from_car_at_origin` (exhaustive)

- **Purpose:** Verifies every output field on the simplest trip. The car is already at the origin, so pickup is immediate.
- **Fixtures:** `base_default.toml`, `one_car_at_kezar_stadium.csv`, `single_trip.csv`
- **Trip `kezar_stadium_to_coit_tower`:** `status = completed`, `requested_at = T+60`, `num_requested_seats = 1`, `first_assigned_at = assigned_at = T+60`, `supply_id = car_at_kezar_stadium`, `reassign_count = 0`, `ridepool_type = p0d0`, `eta_at_assignment_seconds = 0`, `driver_arrived_at = pickup_at = T+60`, `dropoff_at = T+654`, `wait_seconds = 0`, `trip_distance_meters = 5940`, `trip_duration_seconds = 594`, `direct_distance_meters = 5940`, `direct_duration_seconds = 594`, `detour_ratio = 1.0`, `pickup_distance_meters = 0`, `max_co_riders = 0`, `canceled_at` and `cancel_reason` empty.
- **Event log:** `online` (T), `plan_updated` (T+60), `arrived_pickup` (T+60), `pickup` (T+60), `arrived_dropoff` (T+654), `dropoff` (T+654), `idle` (T+654), each with `lat`, `lng`, `state_after`, `request_id`, `plan_id`, `seats_in_use` and `odometer_meters` (0 until the dropoff rows, then 5940). The polyline and `plan` cells match the router output.
- **Supply summary:** `online_at = T`, `offline_at = T+654` (every request is resolved, so the run stops and the car goes `offline`; the event log ends with that `offline` row), `idle_seconds = 60`, `en_route_seconds = 0`, `on_trip_seconds = 594`, `idle_meters = 0`, `en_route_meters = 0`, `on_trip_meters = 5940`, `requests_served = 1`, `utilization = 594 / 654`, `deadhead_ratio = 0`, `full_polyline` from Kezar Stadium to Coit Tower.
- **Run metadata:** `simulator_version`, the three SHA-256 hashes, `settings` JSON, `simulation_start_at = T+60`, `simulation_end_at = T+654`.
- **Run summary:** 1 completed, 0 canceled, median and p90 wait 0, mean detour ratio 1.0, 1 matcher call with trigger `request` (plus 0 for each other trigger).

### 2. `idle_car_drives_to_pickup`

- **Fixtures:** `base_default.toml`, `one_car_at_union_square.csv`, `single_trip.csv`
- **Assert:** `pickup_at = T+551` (`wait_seconds = 491`), `pickup_distance_meters = 4908`.

### 3. `simple_forward_dispatch`

- **Fixtures:** `base_default.toml`, `one_car_at_kezar_stadium.csv`, `simple_forward_dispatch.csv`
- **Assert:** `coit_tower_to_ferry_building` has `ridepool_type = d1p0d0` and `pickup_at = T+654`. At T+654 the first request's `dropoff` is logged before the second's `pickup`.

### 4. `simple_pool` (exhaustive)

- **Purpose:** Verifies every output field when two riders share a car, including the detour fields.
- **Fixtures:** `pooling_enabled.toml`, `one_car_at_kezar_stadium.csv`, `simple_pool.csv`
- **Plan:** at T+120 the car is 600 m along its route, and the plan becomes pickup `painted_ladies_to_union_square`, dropoff `painted_ladies_to_union_square`, dropoff `kezar_stadium_to_coit_tower` (595 s, against 713 s and 1168 s for the other insertions).
- **Trip `painted_ladies_to_union_square`:** `requested_at = assigned_at = T+120`, `eta_at_assignment_seconds = 176`, `driver_arrived_at = pickup_at = T+296`, `wait_seconds = 176`, `pickup_distance_meters = 1763`, `dropoff_at = T+554`, `trip_distance_meters = direct_distance_meters = 2583`, `trip_duration_seconds = 258`, `direct_duration_seconds = 258`, `detour_ratio = 1.0`, `ridepool_type = p0d0`, `max_co_riders = 1`.
- **Trip `kezar_stadium_to_coit_tower`:** as in case 1, except `ridepool_type = p0p1d1d0`, `dropoff_at = T+715`, `trip_distance_meters = 6554`, `trip_duration_seconds = 655`, `direct_duration_seconds = 594`, `detour_ratio = 6554 / 5940`, `max_co_riders = 1`.
- **Event log and summaries:** every row and field is asserted, as in case 1. Max `seats_in_use = 2`, final `odometer_meters = 6554`, `on_trip_meters = 6554`, `requests_served = 2`.

### 5. `pooling_off_serves_requests_one_after_another`

- **Fixtures:** `base_default.toml`, `one_car_at_kezar_stadium.csv`, `simple_pool.csv`
- **Assert:** `painted_ladies_to_union_square` has `ridepool_type = d1p0d0` and `pickup_at = T+1030`, `max_co_riders = 0`. `seats_in_use` never exceeds 1.

### 6. `party_of_four_cannot_pool`

- **Fixtures:** `pooling_enabled.toml`, `one_car_at_kezar_stadium.csv`, `simple_pool_second_rider_party_of_four.csv`
- **Assert:** `painted_ladies_to_union_square` has `ridepool_type = d1p0d0` (1 + 4 seats exceeds 4).

### Pooling characterization (current built-in semantics)

These cases pin today's pooling behavior. They change no matcher or simulator
rules. Built-in pooling still has unlimited detours.

### 31. `aboard_rider_is_not_reassigned_when_closer_car_appears`

- **Purpose:** An in-progress rider (status `on_trip`) is never reassigned. Reassignment only reconsiders `assigned` requests that are not yet arrived-at.
- **Fixtures:** `pooling_enabled.toml`, `ferry_building_car_then_union_square_car_online_after_pickup.csv` (Ferry Building car from T+0; Union Square car from T+700, after the Ferry Building pickup at T+697), `single_trip.csv`
- **Assert:** `kezar_stadium_to_coit_tower` stays on `car_at_ferry_building` with `reassign_count = 0`, `assigned_at = T+60`, `pickup_at = T+697`, `dropoff_at = T+1291`. The Union Square car has no `plan_updated` or `pickup` for this request. Contrast case 12, where the same second car online at T+120 steals the request before pickup.

### 32. `request_does_not_pool_onto_car_at_capacity`

- **Purpose:** Seat limits block pooling onto a car that is already full.
- **Fixtures:** `pooling_enabled.toml`, `two_seat_car_at_kezar_and_four_seat_car_at_palace.csv` (Kezar car has 2 seats; Palace of Fine Arts car has 4), `three_requests_from_kezar.csv` (three one-seat requests from Kezar a second apart)
- **Assert:** the first two requests complete on `car_at_kezar_stadium` with `max_co_riders = 1`; the third completes on `car_at_palace_of_fine_arts` with `max_co_riders = 0`. `seats_in_use` on the Kezar car never exceeds 2.

Same-input determinism for pooling is case 16 (`same_inputs_give_identical_outputs`); `TestPoolingSameInputsAreDeterministic` in `tests/pooling_test.go` calls that test so the characterization suite is easy to find.

### 7. `rider_cancels_when_no_car_is_online`

- **Fixtures:** `short_assignment_timeout.toml`, `one_car_online_late_at_kezar_stadium.csv`, `single_trip.csv`
- **Assert:** `status = canceled`, `cancel_reason = max_request_to_assignment`, `canceled_at = T+180`.

### 8. `rider_cancels_when_pickup_takes_too_long`

- **Fixtures:** `short_pickup_timeout.toml`, `one_car_at_ferry_building.csv`, `single_trip.csv`
- **Assert:** `cancel_reason = max_request_to_pickup`, `canceled_at = T+360`. The car logs `stop_removed`, `idle`, then `offline` (early stop) at T+360, and `simulation_end_at = T+360`.

### 9. `per_request_pickup_limit_overrides_setting`

- **Fixtures:** `short_pickup_timeout.toml`, `one_car_at_ferry_building.csv`, `single_trip_with_pickup_timeout_override.csv`
- **Assert:** `status = completed`, `pickup_at = T+697` (past the 300 s setting, within the 900 s override).

### 10. `dwell_times_delay_pickup_and_dropoff`

- **Fixtures:** `with_dwell_times.toml`, `one_car_at_kezar_stadium.csv`, `single_trip.csv`
- **Assert:** `pickup_at = T+90`, `dropoff_at = T+704`, `trip_duration_seconds = 614` (594 driving plus the 20 s dropoff dwell).

### 11. `car_goes_offline_after_finishing_plan`

- **Fixtures:** `base_default.toml`, `one_car_at_kezar_stadium_offline_early.csv`, `single_trip.csv`
- **Assert:** the trip is `completed`; the car's last rows are `dropoff` then `offline` at T+654.

### 12. `closer_car_takes_over_when_reassignment_enabled`

- **Fixtures:** `base_default.toml`, `ferry_building_car_then_union_square_car_online_late.csv`, `single_trip.csv`
- **Assert:** `supply_id = car_at_union_square`, `reassign_count = 1`, `first_assigned_at = T+60`, `assigned_at = T+120`. At T+120, `car_at_ferry_building` is 577 s away and `car_at_union_square` is 491 s away.

### 13. `assigned_car_keeps_request_when_reassignment_disabled`

- **Fixtures:** `reassignment_disabled.toml`, `ferry_building_car_then_union_square_car_online_late.csv`, `single_trip.csv`
- **Assert:** `supply_id = car_at_ferry_building`, `reassign_count = 0`.

### 14. `batch_ticks_without_changes_are_no_ops`

- **Fixtures:** `batch_every_60_seconds.toml`, `one_car_at_union_square.csv`, `single_trip.csv`
- **Assert:** exactly one `plan_updated` row; trips are identical to case 2.

### 15. `supply_online_runs_before_request_at_same_second`

- **Fixtures:** `base_default.toml`, `one_car_online_with_first_request_at_kezar_stadium.csv`, `single_trip.csv`
- **Assert:** at T+60, `online` is logged before `plan_updated`, and `wait_seconds = 0`.

### 16. `same_inputs_give_identical_outputs`

- **Fixtures:** `pooling_enabled.toml`, `one_car_at_kezar_stadium.csv`, `simple_pool.csv`
- **Assert:** two runs produce byte-identical trips, supply event log and supply summary (run summary excluding timings), and identical run metadata.

### 17. `input_hashes_pair_runs_with_different_settings`

- **Fixtures:** `pooling_enabled.toml` and `base_default.toml`, each with `one_car_at_kezar_stadium.csv` and `simple_pool.csv`
- **Assert:** `requests_sha256` and `supply_sha256` match across the two runs; `settings_sha256` differs.

### Early stop

`tests/early_stop_test.go` covers `stop_when_requests_resolved` (default true): the run ends at the last dropoff or cancellation and every online car's log ends with `offline` at or before `simulation_end_at`; it does not stop during a lull before a later request, while a reassigned request is in flight, or while a rider is `waiting_for_handoff`; a repositioning car is cut off where it is (`return_to_origin_stop_early.toml`); the viewer loads the outputs; and no requests at all is still an input error.

### Driver behavior

Cases 18 to 23 are in `tests/driver_behavior_test.go`. `return_to_origin.toml` is `base_default.toml` plus `driver_behavior = "return_to_origin"` under `[hooks]` and `stop_when_requests_resolved = false` (so the run keeps going after the last trip), and `simple_driver_behavior.toml` is `base_default.toml` plus `driver_behavior = "simple"` under `[hooks]`.

### 18. `simple_driver_behavior_is_the_default`

- **Fixtures:** `base_default.toml` and `simple_driver_behavior.toml`, each with `one_car_at_union_square.csv` and `single_trip.csv`
- **Assert:** both runs produce byte-identical trips, supply event log, supply summary, run summary (excluding timings) and run metadata, including `settings_sha256`. Every earlier case runs with the default and is unchanged.

### 19. `car_returns_to_origin_after_dropoff`

- **Fixtures:** `return_to_origin.toml`, `one_car_at_kezar_stadium.csv`, `single_trip.csv`
- **Assert:** after `dropoff` and `idle` at T+654, there's a `reposition_started` row at Coit Tower (`state_after = repositioning`, `planned_polyline` set, `plan` empty). `reposition_arrived` follows at T+1248 at Kezar Stadium (`state_after = idle`, `odometer_meters = 11880`). Supply summary: `idle_seconds = 654` (60 + 594), `idle_meters = 5940`, `on_trip_meters = 5940`. `simulation_end_at = T+1248`.

### 20. `car_is_assigned_mid_reposition_from_interpolated_position`

- **Fixtures:** `return_to_origin.toml`, `one_car_at_kezar_stadium.csv`, `second_trip_requested_mid_return.csv` (`kezar_stadium_to_coit_tower` at T+60, then `coit_tower_to_ferry_building` at T+954)
- **Assert:** at T+954 the car is 300 s, or 3000 m, into its return. `plan_updated` at T+954 is logged at (37.784652, -122.431540) with `odometer_meters = 8940` and `state_after = en_route`. `coit_tower_to_ferry_building` has `eta_at_assignment_seconds = 300`, `pickup_at = T+1254` and `pickup_distance_meters = 3000`. After its dropoff, the car repositions again from the Ferry Building: 2 `reposition_started` rows and 1 `reposition_arrived`. `idle_meters = 9369` (3000 + 6369), `en_route_meters = 3000`.

### 21. `no_reposition_when_already_at_origin`

- **Fixtures:** `return_to_origin.toml`, `one_car_at_kezar_stadium.csv`, `round_trip_back_to_kezar_stadium.csv` (Kezar Stadium to Coit Tower at T+60, then Coit Tower to Kezar Stadium at T+61, forward-dispatched)
- **Assert:** the last row is `idle` at T+1248 at Kezar Stadium, with no `reposition_started` rows and `idle_meters = 0`.

### 22. `car_goes_offline_during_reposition`

- **Fixtures:** `return_to_origin.toml`, `one_car_at_kezar_stadium_offline_during_return.csv` (`offline_at = T+954`), `single_trip.csv`
- **Assert:** the last row is `offline` at T+954 at the interpolated position (37.784652, ...), with `odometer_meters = 8940` and no `reposition_arrived`. Supply summary `offline_at = T+954`, `idle_meters = 3000`.

### 23. `going_offline_car_does_not_reposition`

- **Fixtures:** `return_to_origin.toml`, `one_car_at_kezar_stadium_offline_early.csv`, `single_trip.csv`
- **Assert:** the last row is `offline` at T+654 at Coit Tower, with no `reposition_started` rows.

### Matcher repositioning

Cases 57 to 64 are in `tests/matcher_reposition_test.go`, with the test matchers, driver behaviors and router in `tests/matcher_reposition_plugins_test.go`. The `matcher_reposition*.toml` settings tick every 60 s from T+60 (`batch_matching_interval_seconds = 60`), use zero dwell at 10 m/s on straight lines and keep running after the last trip. The test matchers match requests with greedy and, on batch ticks, send every idle or repositioning car without a plan change to one target: Union Square on every tick (`reposition_to_union_square_repeating_matcher`), or Union Square, the Ferry Building or Kezar Stadium once per car. The first tick after the T+654 dropoff at Coit Tower is T+660. Supply `one_car_at_kezar_stadium_offline_during_return.csv` (`offline_at = T+954`) keeps the run going past the dropoff where nothing else would.

### 57. `matcher_repositions_idle_car`

- **Fixtures:** `matcher_reposition.toml`, `one_car_at_kezar_stadium_offline_during_return.csv`, `single_trip.csv`
- **Assert:** one `reposition_started` at T+660 (`state_after = repositioning`, `planned_polyline` set, `plan` and `request_id` empty), and one `reposition_arrived` at T+821 at Union Square. The same target, sent again on every tick, logs nothing. No `plan_rejected`. `idle_meters = 1608`, `idle_seconds = 360`.

### 58. `return_to_origin_car_drives_home_after_matcher_target`

- **Fixtures:** `matcher_reposition_return_to_origin.toml` (`reposition_to_union_square_once_matcher`, `return_to_origin`), `one_car_at_kezar_stadium.csv`, `single_trip.csv`
- **Assert:** `reposition_started` rows at T+654 (on_idle, home), T+660 (the matcher's redirect from 60 m along, `odometer_meters = 6000`) and T+817 (on_idle after arriving at Union Square, home). `reposition_arrived` at Union Square, then at Kezar Stadium at T+1308. `idle_meters = 6533`. At T+660 the matcher's supply view shows `state = repositioning` with `reposition_target` Kezar Stadium, and no `offline_at`.

### 59. `invalid_matcher_repositions_are_rejected`

- **Fixtures:** `matcher_reposition_invalid.toml` (`invalid_reposition_matcher`), `one_car_at_kezar_stadium_offline_during_return.csv`, `single_trip.csv`
- **Assert:** `plan_rejected` at T+120 (car on its trip), T+660 (latitude not a number), T+720 (a plan and a target together), T+780 (two changes for one car) and T+840 (latitude 95). The trip is unchanged (dropoff T+654). The valid target at T+900 starts the only `reposition_started`.

### 60. `driver_declines_matcher_reposition`

- **Fixtures:** `matcher_reposition_declined.toml` (driver behavior `decline_reposition_driver`), `one_car_at_kezar_stadium_offline_during_return.csv`, `single_trip.csv`
- **Assert:** one `plan_declined` at T+660 with `state_after = idle`, no `reposition_started`, `idle_meters = 0`.

### 61. `driver_overrides_matcher_reposition`

- **Fixtures:** `matcher_reposition_overridden.toml` (driver behavior `override_reposition_to_ferry_building_driver`), `one_car_at_kezar_stadium_offline_during_return.csv`, `single_trip.csv`
- **Assert:** one `reposition_started`, and `reposition_arrived` at the Ferry Building, not Union Square.

### 62. `unroutable_matcher_reposition_keeps_earlier_reposition`

- **Fixtures:** `matcher_reposition_router_failure.toml` (`return_to_origin`, a straight-line router that can't route to the Ferry Building, `reposition_to_ferry_building_once_matcher`), `one_car_at_kezar_stadium.csv`, `single_trip.csv`
- **Assert:** `reposition_rejected` at T+660 with `state_after = repositioning`; the car keeps driving home and arrives at Kezar Stadium at T+1248 as in case 19, `idle_meters = 5940`.

### 63. `car_is_assigned_mid_matcher_reposition`

- **Fixtures:** `matcher_reposition_to_kezar.toml` (`reposition_to_kezar_once_matcher`), `one_car_at_kezar_stadium.csv`, `second_trip_requested_mid_return.csv`
- **Assert:** `reposition_started` at T+660; at T+954 `plan_updated` (`state_after = en_route`, `odometer_meters = 8880`) ends it 294 s, or 2940 m, along. No `reposition_arrived`, `pickup_distance_meters = 2940`, `idle_meters = 2940`.

### 64. `car_goes_offline_during_matcher_reposition`

- **Fixtures:** `matcher_reposition_to_kezar.toml`, `one_car_at_kezar_stadium_offline_during_return.csv`, `single_trip.csv`
- **Assert:** the last row is `offline` at T+954 with `odometer_meters = 8880` and no `reposition_arrived`; `idle_meters = 2940`. The matcher's supply view carries `offline_at = T+954`. The reposition ends cleanly: the car's last two rows are `reposition_started` then `offline`, the `offline` row is at the interpolated position (37.785006, -122.431025) with `state_after = offline` and no `planned_polyline`.

### 65. `rejected_handoff_batch_rejects_its_repositions`

- **Fixtures:** `handoffs_reject_batch_with_reposition.toml` (`reject_batch_and_reposition_matcher`: the invalid linked handoff of case 35 plus a reposition for the idle Ferry Building car to Coit Tower, in the same batch), `kezar_ferry_and_union_rematch.csv`, `single_trip.csv`
- **Assert:** the trip cancels. On each of the 12 matcher calls from T+60 to T+170 (every 10 s), all three cars log `plan_rejected`, including `car_at_ferry_building`, whose only change was the reposition, with `state_after = idle`. At T+60 the rows are in `supply_id` order: ferry, kezar, union. The Ferry Building car never logs `reposition_started`, and its `idle_meters = 0`.

### Candidate pruning

Component tests call the `greedy_nearest_eta` matcher directly with a fake router that prices every leg at 100 s, so every car has the same pickup time and only pruning decides. Points are in downtown Austin.

### 24. `pruning_excludes_far_car_even_with_equal_pickup_time`

- **Input:** `max_candidate_cars = 1`, idle `car_a_far` 3.6 km from the pickup and idle `car_b_near` 90 m away
- **Assert:** `car_b_near` is assigned, and the far car is neither routed from nor prefetched

### 25. `without_pruning_equal_pickup_times_go_to_lowest_supply_id`

- **Input:** case 24 with `max_candidate_cars = 0`
- **Assert:** `car_a_far` is assigned on the `supply_id` tie-break, and it was routed from

### 26. `pruning_tie_on_distance_keeps_lowest_supply_id`

- **Input:** `max_candidate_cars = 1`, idle `car_z_north` and `car_y_south` each 310 m from the pickup
- **Assert:** `car_y_south` is assigned and the north car is never routed from

### 27. `pruning_limits_pooling_candidates_separately`

- **Input:** pooling on, `max_candidate_cars = 1`, busy `car_a_busy_far` and `car_b_busy_near` (one rider each) and idle `car_c_open_far` 310 m away
- **Assert:** `car_b_busy_near` is assigned with plan pickup, dropoff, its rider's dropoff; the far busy car is never routed from; the open car is still priced as the one kept open car; and the busy car's planned stop is a prefetch destination

### 28. `zero_candidate_limit_is_the_default`

- **Fixtures:** `base_default.toml` and `no_candidate_limit.toml`, each with `ferry_building_car_then_union_square_car_online_late.csv` and `single_trip.csv`
- **Assert:** both runs produce byte-identical trips, supply event log, supply summary, run summary (excluding timings) and run metadata, including `settings_sha256`

### Live progress

Cases in `tests/progress_test.go`. Progress is also covered by package tests in `progress/`.

### 29. `progress_does_not_change_outputs`

- **Fixtures:** `base_default.toml`, `one_car_at_union_square.csv`, `single_trip.csv`
- **Assert:** a run with live progress writing to a buffer produces byte-identical trips, supply event log, supply summary, run summary (excluding timings) and run metadata compared with a run that has progress off; the buffer contains driver and request counts

### 30. `progress_line_reports_completed_trip`

- **Fixtures:** `base_default.toml`, `one_car_at_kezar_stadium.csv`, `single_trip.csv`
- **Assert:** the final progress line includes a percent, a `T+` clock and `1 completed`


### Handoffs

Cases in `tests/handoff_test.go`. Scripted matchers live in `tests/handoff_matchers_test.go`. Every case sets `handoffs_enabled = true` except the byte-identity check.

### 32. `two_car_successful_handoff`

- **Fixtures:** `handoffs_enabled.toml`, `kezar_and_union_square_cars.csv`, `single_trip.csv`
- **Assert:** completed with `handoff_count = 1`, zero handoff wait, two `trip_legs` rows (kezar then union), dropoff/pickup at the handoff at the same second

### 33. `wrong_onward_location_rejects_batch`

- **Assert:** whole batch `plan_rejected`; trip cancels on assignment timeout; no `plan_updated`

### 34. `duplicate_onward_pickup_rejects_batch`

- **Assert:** three-car duplicate onward batch is fully rejected

### 35. `linked_handoff_batch_all_or_nothing_rejection`

- **Assert:** one invalid onward plan rejects every linked change (`plan_rejected` on both cars)

### 36. `onward_car_offline_then_handoff_timeout`

- **Assert:** offline removes the onward stop; rider cancels with `max_handoff_wait`; no orphan

### 37. `onward_car_offline_then_rematch`

- **Assert:** after offline unassignment, a later matcher call assigns a replacement car and the trip completes

### 38. `handoff_deadline_during_onward_assignment`

- **Assert:** deadline fires while the onward car is still en route (`assigned` / not yet picked up); stops removed; `max_handoff_wait`

### 39. `handoffs_disabled_omit_new_outputs`

- **Fixtures:** `base_default.toml` (handoffs off)
- **Assert:** no `handoff_count` column and no `trip_legs.csv`

### 40. `capacity_freed_across_handoff`

- **Assert:** a one-seat car handoffs rider 1, freeing the seat so rider 2 completes on that car


### 41. `matcher_removal_of_onward_pickup_unassigns_visibly`

- **Assert:** matcher drops an onward pickup; `stop_removed` is logged; assignment fields clear; rider returns to `waiting_for_handoff` then times out

### 42. `greedy_preserves_existing_handoff_plan`

- **Assert:** after a handoff plan is installed, later greedy calls keep the Union Square handoff dropoff location

### 43. `third_party_assignment_before_handoff`

- **Assert:** the eventual onward car can complete an unrelated trip before taking the waiting handoff rider

### 44. `cancel_onward_preserves_aboard_rider_dropoff`

- **Assert:** canceling an onward rider on a shared car does not remove an already-boarded rider's dropoff or drive seats negative

### Case 45: Original pickup deadline does not cancel after handoff

- Settings: `handoffs_pickup_deadline_after_handoff.toml` (`handoffs_enabled=true`, `max_handoff_wait_seconds=120`)
- Demand: `late_handoff_single_trip.csv` — request at T+699 with `max_request_to_pickup_seconds=501` (deadline T+1200)
- Matcher: `first_leg_handoff_only_matcher` — first-leg dropoff at Union Square (~491s), no onward assignment
- Assert: handoff at T+1190; rider is **not** canceled at T+1200 with `max_request_to_pickup`; canceled at T+1310 with `max_handoff_wait`


### Comparison B transfer matcher

Cases in `tests/transfermatcher_test.go` and `experiments/transfermatcher/transfermatcher_test.go`. Design: `design/comparison_b_matcher.md`.

### 46. `transfermatcher_handoffs_off_matches_greedy`

- **Fixtures:** `transfermatcher_handoffs_off.toml` vs `transfermatcher_greedy.toml`, `kezar_and_union_square_cars.csv`, `simple_pool.csv`
- **Assert:** trips, supply events and supply summary are byte-identical

### 46b. `transfermatcher_transfers_off_matches_greedy_pooling`

- **Fixtures:** `transfermatcher_transfers_off.toml` vs `greedy_handoffs_on.toml`, same pooling supply/demand
- **Assert:** with `handoffs_enabled=true` and `transfers_enabled=false`, trips/events/summaries match built-in greedy (delegated; no duplicate-greedy drift). Package tests also cover a busy multi-request fixture with an unrelated `waiting_for_handoff` rider: ordinary plans match greedy while onward rematch still runs in the same Match call

### 47. `transfermatcher_metadata_records_ratio_and_matcher`

- **Assert:** run_metadata settings include `matching_hook=transfermatcher`, `transfers_enabled=true`, `max_rider_path_ratio=1.25`, `max_insertion_evaluations=5000`, `max_handoff_wait_seconds=300`

### 48. `transfermatcher_deterministic_outputs`

- **Assert:** two identical treatment runs on the mid-corridor transfer fixture produce byte-identical trips, events and trip_legs

### 49. `transfermatcher_budget_skips_transfer`

- **Fixtures:** `transfermatcher_budget_1.toml` (`max_insertion_evaluations=1`)
- Package test: tiny transfer budget still lets built-in greedy assign a single-leg trip; transfer search does not win. The 5000 ceiling is transfer/provisional/onward only — not a total greedy+transfer router-call bound (OD single-leg cap distance is outside it too)

### 50. `realized_aboard_distance_exposed_to_matcher`

- **Matcher:** `capture_realized_distance_matcher`
- **Assert:** `RealizedAboardDistanceMeters` is 0 before the handoff dropoff and equals the completed first `trip_legs` distance at the live `waiting_for_handoff` match

### 51. `transfermatcher_straight_line_transfer_wins`

- **Fixtures:** `transfermatcher_treatment.toml`, `transfer_mid_corridor_cars.csv`, `transfer_win_mid_corridor.csv`
- **Assert:** completed with `handoff_count=1`, two trip legs, realized+second-leg ≤ floor(1.25×OD), second-leg pickup at/after the handoff dropoff (same-car handoff allowed); ordinary straight-line router only

### 52. `comparison_b_control_settings_omit_transfer_fields`

- **Assert:** Comparison-B control settings JSON omits transfer fields and uses `greedy_nearest_eta`

### 53. `comparison_b_treatment_settings_record_matcher_config`

- **Assert:** Comparison-B treatment settings JSON records `transfers_enabled`, ratio, budget and 300s handoff cap

### 54. Ownership retention under transfer/onward overlays (package)

- **Assert:** transfer A insertion retains every other pickup already on A's working plan (assigned S with reassignment off stays on car_a; driver_arrived S is never omitted from an emitted car_a plan). Onward rematch skips candidate plans that drop an earlier overlay pickup. Helper `retainsPickups` rejects displacing candidates.

### 55. Compliant onward insertion when min-end violates remaining (package)

- **Assert:** `bestOnwardInsertion` selects earliest-pickup/min-end among path≤remaining candidates; an over-cap min-end via-far insertion loses to a compliant alternative.

### 56. Handoff-leg freeze across greedy/transfer/onward (package)

- **Assert:** a car whose plan already has a first-leg handoff dropoff rejects new ordinary greedy insertions, new transfer A/B candidacy, and different-onward insertions; the existing transfer leg's stops are unchanged. Ordinary greedy freeze likewise covers handoff dropoffs (not only onward pickups).

Package unit tests also cover: delegated greedy (no second implementation), only A committed at transfer selection, per-(A,B) handoff points including each B location, compliant insertion when ETA-best violates the path cap, compliant onward insertion when min-end violates the remaining path budget, rematch path ratio, handoff-leg freeze (v1) for ordinary greedy and for new transfer/onward candidates on cars already holding a handoff dropoff or onward pickup, onward offline rematch, ownership retention of other riders' pickups under transfer/onward overlays (assigned and driver_arrived; no silent displace), `P_max=8` skip on transfer/onward only, and transfers_enabled=false plan equality on busy fixtures.

## Ramped supply

Tests for `benchmarks/ramp_supply.py` and `benchmarks/steady_state_metrics.py` (see [benchmark_spec.md](benchmark_spec.md#ramped-supply-opt-in)). The Python tests are `benchmarks/test_ramp_supply.py` (standard `unittest`, run by `go test ./tests` as `TestBenchmarkPythonToolTests`); the simulator test is `TestEdgeOnlyRampedSupplyKeepsRiderOutcomes` in `matchers/dispatch`.

- **Determinism:** the same seed gives byte-identical CSV and JSON, a different seed differs, and shuffling the input rows changes nothing.
- **Rows and columns:** every `supply_id` and every column other than `online_at` and `offline_at` is preserved; the row count is unchanged.
- **Peak fleet size:** the peak inside the request window is preserved, the all-time peak is not exceeded, and at no minute are more cars online than in the canonical supply.
- **Edge-only keeps the window:** every shift's time inside [first request, last request] equals its canonical time, so online counts at every sampled instant of the window are equal and `car_hours_removed.inside_request_window` is 0.
- **Start ramp:** the count at the first request is unchanged, no starts earlier than canonical, no more than 15% of the cars start in any one minute, the fleet is smaller 10 min before the first request than 1 min before it, and fewer than 10% start exactly at the first request.
- **Tail:** ends are pulled back but never before the last request and never below the minimum shift length.
- **Stats:** removed car-hours add up to the car-hour difference; the fleet curves match the files at sampled minutes; the seed is recorded.
- **Demand-following mode:** it only trims, respects the minimum shift, never exceeds the canonical peak, and more slack keeps more car-hours.
- **Committed files:** each of the six sets' `supply_ramped.csv` and `ramp_stats.json` regenerate byte for byte from their recorded seed.
- **Steady-state tool:** on a one-car hand-made run, the full-window numbers equal the run summary, a window counts car time and distance inside it and the request cohort, and the default window starts after the warm-up and ends at the last request.
- **Rider outcomes (simulator):** on `peak_under_tune` with the dispatch matcher (immediate, repositioning off, straight-line), the ramped run's `trips.csv` is byte-identical to the canonical run's, utilization is higher, and `steady_state_metrics.py --verify` reproduces both runs' own utilization and empty share.

## Density ladder

Tests for `benchmarks/build_density_ladder.py` (see [benchmark_spec.md](benchmark_spec.md#density-ladder-research-tool)) are in `benchmarks/test_build_density_ladder.py`, run by `go test ./tests` with the other Python tests. They use a small synthetic pool and skip without pandas; the anchor test needs the raw RideAustin files (`/workspace/data/rideaustin`, or `RIDEAUSTIN_RAW`) and skips without them.

- **Nesting:** for each replicate, the requests of each multiple contain those of every lower multiple, and so does the supply master.
- **No duplicate ids:** `request_id` and `supply_id` are unique in every level; request counts are `multiple x base requests`.
- **Anchor:** replicate 0 at multiple 1 is exactly the anchor ids, lower multiples thin it, higher multiples keep all of it; fresh replicates differ. With the raw data, multiple 1 replicate 0 `requests.csv` equals `benchmarks/peak_under_tune/requests.csv` byte for byte.
- **Deterministic:** the same seed gives byte-identical files; another seed gives different requests.
- **Supply:** clipped to the window plus lead and finish buffer, about twice the source cars-per-request ratio, `fleet_order.csv` is a permutation of the master with ranks 0 to N-1.
- **Ramp reuse:** the module's `ramp_supply` is `ramp_supply.ramp_supply`, and `supply_ramped.csv` equals a direct call with seed = build seed + replicate.
- **Errors and measures:** more requests than the pool, or an anchor id outside it, raise; requests per hour and per square kilometre per hour; the fixed-grid area.

## Density ladder fleet search

Tests for `benchmarks/density_fleet_search.py` and `benchmarks/density_metrics.py` are in `benchmarks/test_density_fleet_search.py` (standard library only, run by `go test ./tests`). The driver tests use a fake evaluator (a step function of K), so no simulator runs.

- **Scaler:** the K cars are the first K of `fleet_order.csv`; fleets are nested across K; `supply_ramped.csv` is exactly what `ramp_supply()` writes for the K-car file (rows equal K, not the master size); same level and K give identical bytes; K outside 1..master is an error.
- **Slack and fit:** each of the three terms binds when it is the largest; a missing wait is infinitely bad; the isotonic fit is non-increasing in K and conserves the sum.
- **Bracket and stop:** brackets up by 1.25 (rounded up) and down by 1.25, bisects to within max(2 cars, 2%), stops at 8 runs and reports `converged = false`, never probes a K twice, logs every probe, flags a supply-starved level (master too small), stops at 1 car, clamps the start to the master, takes the larger infeasible K as the lower bound, and K* is a probed K from the isotonic fit.
- **Results:** the results row and the summary CSV have the documented columns.
- **Metrics:** on a hand-made one-car run, full-window and steady-state utilization, empty share, kilometres per trip, trips per vehicle-hour and cars per 1,000 requests per hour equal hand-computed values.

## Density study replicates, aggregation and fits

Tests for `density_replicate_run.py`, `density_aggregate.py`, `density_fits.py` and `density_plots.py` are in `benchmarks/test_density_replicates.py`, run with the other Python tests. Synthetic inputs only; the fits and plots tests skip without scipy, numpy and matplotlib.

- **Runner:** the projection ignores the observed ratio until 60 s of expected work are done; the plan has 20 cells (replicates 1 and up) in level order; the projection scales by the observed ratio but never below 1; all cells run in order inside the budget; the run stops before the next cell when the projection passes the budget, and before the first cell when the estimate alone is too big.
- **Fits:** noise-free synthetic data recover the logistic midpoint and the power exponent; the extrapolation flag is set past 8x; the bootstrap is deterministic for a seed; replicates without a K\* are left out.
- **Aggregation:** the geometric mean is the mean of logs; the noise calibration uses every replicate's probe at the fixed fleet; pooling lets a cancel that fails one small replicate pass; the pooled-bar fleet needs every larger grid point to pass; the pooled bootstrap is deterministic; level rows count reached replicates and leave out the rest; the seed and hash columns exist.
- **Plots:** six PNG files are written, each under 120 KB.

## Density study phase 3b (censoring, OSRM spot-checks, synthetic city)

Tests are in `benchmarks/test_density_phase_three_b.py` and `benchmarks/test_density_synthetic.py`, run with the other Python tests (standard library; the fit tests skip without scipy and numpy).

- **Censored report:** the level line shows the range of the censored replicates' master cars per request ("K\* above master (>1.15 to 1.31) in 4 of 8"); a level without censoring says none.
- **Pooled bar:** bootstrap resamples that never pass are kept and the upper end is censored; an always-passing grid has no never-pass share; `pooled_at` reports trips, waits and the capped replicates; with a fake evaluator each replicate runs to its own master, is held there and flagged capped, and a repeated K shares one run.
- **Excluded level:** the fit leaves the level out, the lowest fitted multiple and the reference point move, and noise-free parameters survive.
- **OSRM check:** the settings switch to OSRM with the copied cache and refuse a non-straight-line base; the progress line is parsed; the stop rule uses the projection after 5% and the wall time; a closed port reads as down; the guarded run reports finished, failed and stopped; the straight-line numbers come from the K\* probe.
- **Edge-effect comparison:** ratio and utilization gap per level, only shared levels are compared, a missing value gives an empty ratio, and the fit table has every parameter and point.
- **Synthetic generator:** quantile draws; the arrival count has the Poisson mean and variance; times are sorted inside the window; the profile shape is followed and empty bins stay empty; square area and metre conversion; points inside the square; trip-length mean; a small square shortens trips through the redraw; directions are uniform; shifts overlap the window and are clipped; build files and stats; determinism for a seed; scaling with the multiple; the committed profile has the expected shape.
