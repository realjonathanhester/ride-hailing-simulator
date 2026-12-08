# Dispatch matcher: Test specification

REVISED DRAFT. The only kind of test in `matchers/dispatch/` is a component test of the matcher itself, plus the simulation smoke tests (and two stated exceptions: the repositioning leakage tests, see [Repositioning leakage](#repositioning-leakage-reposition_leakage_testgo), and the batch solver and gating tests, see [Batch assignment](#batch-assignment-batch_testgo)). There are no unit tests of internals (cost model, candidate generator, MeteredRouter, cache, supply model, stopping rule, or config parsing).

## Rule

Every behavior test builds a `model.MatchInput`, calls `Init` (to load config and simulation info) and `Match`, and asserts on the returned `[]PlanChange`. Routing spend is inspected on the fake counting router and, where useful, on `Summary`. Property-style tests are allowed only when they also go through `Match` with generated `MatchInput`s (a deterministic parameter grid; no random numbers).

Behavior tests assert only what the behavior is about. Names are `snake_case` and map to `TestXxx` in Go.

A/B comparisons against greedy on a benchmark are not a test; see [spec.md open questions](spec.md#open-questions).

## File layout

All of this stays inside `matchers/dispatch/`:

```
matchers/dispatch/
├── helpers_test.go         # fake counting router, landmarks, MatchInput builders, Init helper
├── forward_test.go         # eligibility, scarce/plentiful choice, extra-wait cap, chain limit
├── supply_test.go          # supply-aware weight, soon-free cars
├── routing_test.go         # call-cost stopping, bound_only, cache hits
├── reassignment_test.go    # soft move, lock, no-improvement costs nothing
├── properties_test.go      # generated MatchInputs: exact vs exhaustive, monotone cost, deterministic, vs greedy
├── reposition_test.go      # repositioning through Match: off by default, opt-in and hash when off, gap, inbound supply, limits, no reposition for changed cars
├── reposition_leakage_test.go # repositioning leakage: truncation, perturbation, latest requested_at (simulation level, the stated exception)
├── batch_test.go           # batch assignment: solver vs brute force, gating loop, Match on ticks, batch smoke run
├── smoke_test.go           # the simulation smoke test
└── testdata/
    ├── dispatch/           # matcher config TOML passed to Init (`base_dispatch.toml` and variants)
    └── smoke/              # the smoke fixture: settings.toml, batch_settings.toml (batching on, 10 s ticks), supply.csv, requests.csv
```

`helpers_test.go` is the only shared test helper. It does not test anything on its own.

## Fixtures and helpers

Landmarks, IDs and base time `T = 1767225600` follow the core [test_specs.md](../../../docs/test_specs.md#naming-conventions). Straight-line / bound speeds in Match tests are 10 m/s, with `estimate_detour_factor = 1.0` and `demand_history_seconds = 0` unless a case says otherwise. Each config file is complete (no inheritance) and names in its file name the one thing that differs from `base_dispatch.toml`.

`MatchInput`s are built in helpers (cars, requests, plans, `now`, trigger, settings). They are not loaded from the smoke CSVs. A typical forward-dispatch input at `now = T+264` is: one open request `coit_tower_to_ferry_building`; a busy car `car_at_kezar_stadium` whose last stop is a dropoff at Coit Tower with `eta_at = T+594` (W = 330, D = 0); an idle car `car_at_union_square` 1608 m from the pickup (W = D = 161 at 10 m/s).

**Fake counting router.** `fakeRouter` implements `model.Router` and `model.LegEstimator` from a table of landmark-pair costs. It is asymmetric and not proportional to haversine, so a bound can be loose or misleading. It counts `Route` and `Estimate` calls and every element, and fails the test on a missing pair. Tests compare those counts with the decision (and with `Summary` when the charge itself is the point). For cases that use true straight-line times, the table is filled with those times.

Each test constructs a fresh matcher, calls `Init` with the config bytes and a `SimulationInfo` derived from the input (start, horizon, bounds), then `Match`.

## Tests

### Supply-aware weighting and forward-dispatch choice (`supply_test.go`, `forward_test.go`)

#### `forward_dispatch_wins_when_supply_is_scarce`

- **Input:** the typical FD input above; `base_dispatch.toml` (R = 1500, `v_r` = $20/h, `c_d` = $6/h).
- **Why:** Remaining 330 > `T_soon` 300, so the busy car is not soon-free. The idle car is outside R, so S = 0, g = 4, `c_d_eff` = $24/h. Busy J = 20·330/3600 = $1.8333. Idle J = 20·161/3600 + 24·161/3600 = $1.9678. Extra wait 169 s is under the 600 s time cap.
- **Assert:** one `PlanChange` for `car_at_kezar_stadium` that appends pickup and dropoff of `coit_tower_to_ferry_building`. The idle car is unchanged (no change, or not listed).

#### `idle_car_wins_when_supply_is_plentiful`

- **Input:** same `MatchInput`, `wide_supply_radius.toml` (R = 2000).
- **Why:** The idle car is now in S: S = 1, D_L = 1, ρ = 1, g = 1, `c_d_eff` = $6/h. Idle J = 20·161/3600 + 6·161/3600 = $1.1628 < busy J = $1.8333.
- **Assert:** the plan change assigns the request to `car_at_union_square`.

#### `soon_free_nearby_car_flips_choice_to_idle`

- **Input:** the scarce input (R = 1500) plus a third busy car whose dropoff is within R of the pickup, remaining 200 s (≤ `T_soon`), but which is not itself a candidate (`busy_candidate_limit = 1` keeps only the closer Kezar car).
- **Why:** The third car adds 0.5 to S. ρ = 0.5, g = 2, `c_d_eff` = $12/h. Idle J = 20·161/3600 + 12·161/3600 = $1.4311 < busy J = $1.8333. Without that car, the scarce case assigns to Kezar.
- **Assert:** the request is assigned to `car_at_union_square`.

#### `extra_wait_cap_blocks_forward_dispatch`

- **Input:** scarce input, `short_forward_extra_wait.toml` (`forward_dispatch_max_extra_wait_seconds = 120`).
- **Assert:** assigned to `car_at_union_square` (169 s > 120 s time cap), even though J in dollars would prefer the busy car.

#### `forward_dispatch_eligibility`

Table of `MatchInput`s, each with one open request and one otherwise-usable busy car. Assert the busy car receives no plan change (and the request is assigned to an idle car when one is present, otherwise not assigned):

- car is `going_offline`
- plan ends in a pickup, not a dropoff
- plan holds a handoff stop (the plan is left untouched)
- queued, not-yet-picked-up requests already equal `forward_dispatch_max_chain` (default 1)
- `available_at − now` exceeds `forward_dispatch_max_remaining_seconds` (900)

#### `en_route_car_is_forward_dispatch_eligible`

- **Input:** one `en_route` car `car_at_kezar_stadium` with plan [pickup A, dropoff A] (dropoff at Coit Tower, `eta_at = T+594`), its assigned rider A, and a new open request at Coit Tower; no other car. Config default.
- **Assert:** the new request is assigned to the `en_route` car, and the car's plan is [pickup A, dropoff A, pickup new, dropoff new].

#### `forward_dispatch_chain_limit_counts_queued_pickups_only`

- **Input:** two cases, each with one busy car that already holds one forward-dispatched pickup B behind another rider's dropoff, the assigned riders A and B, and a new open request at Coit Tower; no other car. Config default, chain limit 1.
  - `on_trip`: [dropoff A, pickup B, dropoff B]
  - `en_route`: [pickup A, dropoff A, pickup B, dropoff B]
- **Assert:** no plan change in either case.

#### `en_route_forward_wait_uses_last_dropoff_eta`

- **Input:** one `en_route` car with plan [pickup A at `T+400`, dropoff A at Coit Tower at `T+594`], `now = T+264`, dropoff dwell 20 s, and a new open request whose pickup is the Ferry Building (131 s from Coit Tower); no other car.
- **Assert:** the new request is forward-dispatched to the `en_route` car, and its `dispatch_decisions.csv` row (from `Summary`) has `candidate_kind = forward_dispatch` and `wait_estimate_seconds = 481` = (594 − 264) + 20 + 131. This shows the pending pickup is counted once, through the last dropoff's `eta_at`: not skipped (which would give 287 from the pickup's `eta_at`) and not added again.

#### `forward_dispatch_chain_limit`

- **Input:** the Kezar car already has one queued (not-yet-picked-up) request in its plan; a new open request at Coit Tower; no other car. Config default, chain limit 1.
- **Assert:** no plan change on the Kezar car (the new request is not appended).

### Routing-cost tradeoff (`routing_test.go`)

#### `bound_only_makes_no_router_calls`

- **Input:** two candidate cars and one request; `bound_only.toml`.
- **Assert:** a plan change is returned; the fake router’s element and call counts stay 0.

#### `routing_cost_skips_candidate_when_bound_gap_is_small`

- **Input:** an exacted-best car and a second car whose admissible `cost_bound` is within `routing_call_cost` of that J in dollars (gap ≤ the dollar `call_cost`) vs a variant where the gap is strictly larger.
- **Assert:** the small-gap input does not call the router for the second car; the large-gap input does. The chosen plan is the first car in both cases if its exact J is best.

#### `cache_hit_is_not_charged`

- **Input:** any input that causes at least one charged element; the same matcher (cache_scope = run) is then called again with an identical `MatchInput`.
- **Assert:** the second `Match` adds no new elements or router calls on the fake router; `Summary` charged elements are unchanged after the second call.

### Reassignment (`reassignment_test.go`)

Reassignment cases use trigger `supply_online` (or `batch_tick`), `reassignment_enabled = true`, and a request already `assigned`.

#### `forward_dispatched_request_moves_to_new_idle_car`

- **Input:** the scarce assignment already on the Kezar car (pickup `eta_at = T+594`); `now = T+320` (remaining wait 274 s, J = 20·274/3600 = $1.5222); a new idle car at Coit Tower; `h` = $0.50.
- **Assert:** plan changes unassign the Kezar car and assign the request to `car_at_coit_tower` (J = $0 beats $1.5222 by more than $0.50).

#### `locked_forward_dispatch_does_not_move`

- **Input:** the same, with `lock_forward_dispatch = true`.
- **Assert:** no plan change (the request stays on the Kezar car).

#### `reassignment_check_without_improvement_costs_nothing`

- **Input:** the same assigned request, plus a far idle car whose `cost_bound` in dollars exceeds `J_current − h`.
- **Assert:** no plan change, and the fake router is not called.

### Properties, through `Match` (`properties_test.go`)

A fixed table of 50 `MatchInput`s (5 to 40 cars and 1 to 10 open requests on a 6 × 6 landmark grid, nested loops, no random numbers). The fake router’s table is the oracle: the test can compute exact J for any eligible car without calling matcher internals.

#### `cost_zero_equals_exhaustive`

With `fidelity = exact` (`routing_call_cost = $0`) and one open request, the assigned `supply_id` equals the eligible car with minimum exact J in dollars (ties to lower `supply_id`). This is also the check that bound-and-cut does not change the winner versus pricing every generated candidate.

#### `raising_cost_never_increases_calls`

For one open request on a fixed `MatchInput`, as `routing_call_cost` goes $0, $0.001, $0.005, $0.05, +Inf, the fake router’s charged-element count is non-increasing. This is a per-`Match` claim only; it is not asserted across a simulation.

#### `zero_driver_cost_matches_greedy`

With `driver_cost_per_hour = 0`, `routing_call_cost = $0`, extra-wait cap off and `reassignment_hysteresis_dollars = 0`, `Match` returns the same plan changes (same `supply_id` and stop order) as `matching.NewGreedy().Match` on that input. `J` then reduces to rider-wait dollars, which preserves nearest-ETA ranking.

#### `deterministic_match`

Two fresh matchers, each `Init`+`Match` on equal inputs, return equal `[]PlanChange` and produce equal fake-router counts.

### Repositioning (`reposition_test.go`)

Demand at Coit Tower comes from requests already assigned to a busy car at Kezar Stadium that frees up long after `supply_soon_seconds`, requested 60 s before `now`, so they count only as trailing arrivals and no router is needed. The base config is `reposition_enabled = true` with every other default.

#### `repositioning_is_off_by_default_and_explicit_on_opts_in`

With no config, the defaults have `reposition_enabled = false` and `reposition_wait_saved_seconds = 600` (the tuned value, used when repositioning is switched on), and `Match` sends no reposition. An explicit `reposition_enabled = true` sends the idle car, so the strategy stays covered. With repositioning on, `dispatch_config.json` records the reposition settings and `reposition_decisions.csv` is written. A config that sets `reposition_enabled = false` (even with another reposition setting) leaves no reposition field in `dispatch_config.json`, writes no `reposition_decisions.csv`, and has the `ConfigSHA256` of the config as it was before repositioning existed, so off runs reproduce the earlier outputs byte for byte.

#### `idle_car_is_sent_to_undersupplied_zone`

An idle car at Union Square and two riders' demand at Coit Tower: the car is sent to Coit Tower (the centroid). `reposition_decisions = 1`; the one row has `target_gap = 2` and `latest_requested_at_used = T+540`.

#### `inbound_cars_fill_the_gap`

With one rider's demand, only the lower `supply_id` of two idle cars moves. A car already repositioning toward Coit Tower counts as its supply, so nobody moves. A car repositioning elsewhere is not sent again.

#### `no_reposition_for_car_changed_in_the_same_call`

When the idle car is assigned an open request at Coit Tower in the same call, it gets that plan and no reposition. In the typical forward-dispatch input, on a request trigger and on a batch tick, no car gets two changes, a plan and a reposition, or a reposition with a plan.

#### `reposition_limits`

Each limit alone stops the move in the base case: `reposition_max_meters = 1000`, `reposition_max_seconds = 100`, `reposition_min_gap_requests = 3`, `reposition_hysteresis_dollars = 5`, `reposition_compliance = 0`, `reposition_min_idle_seconds = 60` (first sight). A car whose `offline_at` is 300 s away is still repositioned, and `reposition_offline_buffer_seconds` is rejected as an unknown setting. After a move, the car seen idle again 100 s later stays (cooldown 300 s), and moves 400 s later. With compliance 0.5, between 10 and 30 of 40 idle cars move, the same ones on every run.

### Repositioning leakage (`reposition_leakage_test.go`)

These are the plan's leakage tests, run through `runner.RunFiles` on `benchmarks/austin_weekday_100` on straight lines with `reposition_enabled = true` (explicit opt-in). They are the one stated exception to the single smoke test: leakage can only be shown across whole runs. The cut `t` is the median `requested_at`.

#### `reposition_leakage_truncation`

The full request file and a copy keeping only `requested_at <= t` give the same `reposition_decisions.csv` rows and `reposition_started` rows up to `t`, and there are some.

#### `reposition_leakage_perturbation`

Requests after `t` are perturbed: one in three deleted, one in three moved 0.01 degrees north, and one in three copied under a new id. Rows up to `t` are unchanged, and the decisions as a whole do change, so the perturbation matters.

#### Latest `requested_at` instrumentation

In every leakage run, every decision's `latest_requested_at_used` is at or before its `decided_at`.

### Batch assignment (`batch_test.go`)

The solver and gating cases are the stated exception to the no-internals rule: they call `solveAssignment` and `gatedAssignment` directly, because only brute force can check optimality. Configs `batch_assignment.toml` (base plus `batch_assignment_enabled = true`) and inline `fidelity = "exact"` configs, with `batch_matching_interval_seconds = 10` in the settings.

#### `solve_assignment_matches_brute_force_on_random_instances`
- 3,000 seeded random instances of 0–6 requests by 0–6 cars, with missing pairs, infeasible edges and integer costs (many ties). The solver's assigned count and total cost equal brute force (most requests assigned, then lowest total), no car is used twice, no infeasible edge is used, and a second solve returns the same assignment.

#### `solve_assignment_prefers_assigning_more_requests_over_lower_cost`
- The dummy column never beats a feasible car, however expensive, and an infeasible edge is never used.

#### `solve_assignment_breaks_ties_by_request_and_car_order`
- All-equal costs assign request i to car i, and one request with three tied cars takes the first car by ID.

#### `gated_assignment_ends_with_every_chosen_edge_exact_and_equals_all_exact_solve`
- 2,000 random instances whose bounds are at most the exact costs, settled at their exact costs. Every chosen edge ends exact, the count and total equal a solve with every edge exact from the start, there are at most `edges + 1` solves, and each edge is settled at most once.

#### `gated_assignment_fails_clearly_at_the_solve_cap`
- With a cap of one solve and an edge to settle, the loop returns the error "unsettled chosen edges after 1 solves (cap 1)". A settle function that leaves an edge unsettled is an error, not a loop.

#### `batch_assignment_lowers_total_cost_over_sequential_on_a_tick`
- Two open requests (Coit Tower, then the Ferry Building) and idle cars at Union Square and Painted Ladies, exact fidelity. Sequentially, the older request takes the Union Square car. Batched on a tick, it takes the Painted Ladies car and the younger request takes the Union Square car. The summary reports one tick of two requests, and both decision rows have trigger `batch_tick` and fidelity 2.

#### `batch_assignment_only_observes_between_ticks`
- With batching on, `request`, `supply_online` and `supply_offline` calls return no changes and make no router calls.

#### `batch_tick_solves_then_reassigns_then_repositions`
- The forward-dispatched reassignment input on a tick, plus an open request at Coit Tower, with repositioning on. The joint solve gives the idle Coit Tower car to the open request, so the forward-dispatched request stays on the Kezar car, and the car the solve used gets no reposition. The same input on `supply_online` returns nothing.

#### `batch_assignment_needs_the_core_batch_interval`
- `Init` with batching on and no `batch_matching_interval_seconds` fails, naming that setting.

#### `batch_assignment_off_keeps_the_config_hash`
- The default config and an explicit `batch_assignment_enabled = false` keep hash `41233c59…9909be`. Batching on adds `"batch_assignment_enabled":true` to the end of the canonical JSON.

#### `batch_assignment_smoke_assigns_on_ticks`
- The smoke fixture with `batch_settings.toml`. The first request (at the first `requested_at`) is first assigned at the first tick, 10 s later. The second request arrives on a tick and is assigned at that tick. Both complete, and `batch_ticks.csv` is written.

#### `batch_assignment_assigns_a_request_that_arrives_between_ticks`
- The smoke fixture with `batch_settings.toml` (10 s ticks) and `requests_late_request.csv`: the first request, plus `late_request` 50,003 s after it, with no deadlines and cars that never go offline. `late_request` is completed and first assigned at the next tick, 1767275670 (7 s after it arrives). Before the core fix in `hasLiveWork`, the ticks stopped once only ticks were left and the late request stayed `requested`.

#### `batch_assignment_reports_a_gating_failure_through_summary`
- With the gating loop replaced by one that returns the solve-cap error, a batch tick assigns nothing, doesn't panic, and `Summary` returns that error, so the runner fails the run.

Byte-identity with batching off is checked outside `go test`, against the 30 saved baseline runs (see the PR).

### Smoke test (`smoke_test.go`)

Exactly one simulation-level test, `dispatch_smoke_runs_through_simulator`. It is the only test that calls `runner.RunFiles`.

- **Fixtures:** `testdata/smoke/` — a tiny settings file with `[hooks] matching = "dispatch"` and `routing = "straight_line"`, one supply file (one or two cars), one demand file (one or two requests), and a `matching_config` pointing at `testdata/dispatch/base_dispatch.toml`.
- **Assert:** the run succeeds; every request is `completed` or `canceled`; `matcher_summary.json` is written in the output directory and reports non-negative `elements_charged`, router-call and cache-hit counts, non-negative dollar totals for objective, wait cost, deadhead cost and routing spend, and a `config_sha256`. No other core output is exhaustively checked.

## Out of scope (not tests)

- An A/B of dispatch versus `greedy_nearest_eta` on `austin_weekday_100` (or any other benchmark). Internal comparisons may be run by hand; they are not part of this test plan.
- Any other simulation-level or CLI-level test.
- Unit tests of internals (except the batch solver and gating loop above), including config-key rejection and config-hash stability as standalone cases (unknown keys still fail `Init`; that is not a dedicated test).

A byte-identity test that a greedy run without `matching_config` keeps its `run_metadata.csv` columns would live in the core `tests/` folder, as part of the lifecycle core change, not in `matchers/dispatch/`. Whether to add it is an open question in [spec.md](spec.md#open-questions).
