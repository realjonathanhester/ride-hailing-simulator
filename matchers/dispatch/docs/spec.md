# Dispatch matcher: Specification

REVISED DRAFT, for review. A supply-aware matching hook for ride-hailing-simulator. It lives in `matchers/dispatch/` and plugs in through `model.Matcher` plus two new optional lifecycle interfaces on the core.

## Contents

- [Goals and non-goals](#goals-and-non-goals)
- [Folder layout and plug-in](#folder-layout-and-plug-in)
- [Matcher lifecycle (core change)](#matcher-lifecycle-core-change)
- [Conventions](#conventions)
- [Interfaces and types](#interfaces-and-types)
- [Match cycle](#match-cycle)
- [Candidate generation and pruning](#candidate-generation-and-pruning)
- [Routing cost and fidelity](#routing-cost-and-fidelity)
- [Objective and cost function](#objective-and-cost-function)
- [Forward dispatch](#forward-dispatch)
- [Repositioning](#repositioning)
- [Batch assignment](#batch-assignment)
- [Configuration](#configuration)
- [Outputs and metrics](#outputs-and-metrics)
- [Testing](#testing)
- [Open questions](#open-questions)
- [Decisions](#decisions)

## Goals and non-goals

Goals (v1):

1. **Spend routing calls deliberately.** Every router call has a cost, expressed in the same dollar units as the match objective. The matcher ranks candidates with free bounds first and calls the router only when the bounded improvement in the objective exceeds that cost.
2. **Trade supply efficiency against rider convenience** with one tunable weight, scaled by how much open supply is near the pickup compared with local demand. Forward dispatch is the first user of this tradeoff.
3. **Stay general.** Candidates, plans, cost terms, the routing-cost knob and supply context are defined so pooling, pickup swap and batch assignment can be added without changing the abstractions.
4. **Deterministic and paired.** Same inputs and same matcher config give byte-identical core outputs and matcher artifacts. No random numbers; ties go to the lowest `supply_id`.
5. **Plug-in core, with the approved lifecycle and stock-binary imports.** Matcher logic stays in `matchers/dispatch/`. The core gains optional `Init`/`Summary` hooks and a blank import in `rhs` and `rhs-sweep` (see [lifecycle](#matcher-lifecycle-core-change)).

Non-goals (v1):

- Pooling. One request per match; with `pooling_enabled = true` the matcher still never puts two riders aboard at once.
- Pickup swap, handoffs and transfers. Cars that hold handoff stops are left untouched and are not candidates.
- Batch (bipartite) assignment by default. It is optional and **off by default; opt in with `batch_assignment_enabled = true`** (see [Batch assignment](#batch-assignment)). The default assigns each request sequentially as it arrives.
- Hard routing-call caps, and many-to-many `Prefetch` (it would bill pairs the stopping rule would skip).
- Pricing, and demand forecasting beyond a trailing arrival count. Repositioning is optional: **off by default; opt in with `reposition_enabled = true`** (see [Repositioning](#repositioning)).
- Any public claim about performance. A/B results are internal only.

## Folder layout and plug-in

Matcher-only commits touch only `matchers/dispatch/`. The lifecycle, `[hooks] matching_config`, and the stock-binary imports are a separate core change (files listed below). Layout: `docs/spec.md`, `docs/test_specs.md`, `README.md`; `dispatch.go` (Init, Match, Summary), `candidates.go`, `routing.go` (MeteredRouter, Ledger, cache), `cost.go`, `supply.go`, `forward.go`, `reposition.go`, `batch.go` (batch assignment in a cycle), `assignment.go` (Hungarian solver and gating loop), `config.go`, `report.go`, `register.go` (`runner.RegisterMatcher("dispatch", ...)` in `init`); test files `helpers_test.go`, `forward_test.go`, `supply_test.go`, `routing_test.go`, `reassignment_test.go`, `properties_test.go`, `reposition_test.go`, `reposition_leakage_test.go`, `batch_test.go`, `smoke_test.go`; and `testdata/dispatch/` (matcher configs) plus `testdata/smoke/` (the smoke fixture, and `batch_settings.toml` for the batch smoke run). `[hooks] matching = "dispatch"` selects it. Config comes through Init. There is no package-level `Configure` and no `rhs-dispatch`.

## Matcher lifecycle (core change)

Existing matchers (`greedy_nearest_eta`, `transfermatcher`, `examples/nearestidle`) keep implementing only `model.Matcher`. The runner type-asserts two optional interfaces, so those matchers are unchanged and existing outputs stay byte-identical.

```go
// Called once after hooks and inputs are loaded, immediately before sim.Run.
type MatcherInitializer interface {
    Init(init MatchInit) error
}

type MatchInit struct {
    Settings   Settings        // resolved core settings (flag path overrides applied; Router metadata already filled in when the router provides it)
    Config     []byte          // raw contents of the file at [hooks] matching_config; nil or empty means defaults
    Simulation SimulationInfo
}

type SimulationInfo struct {
    StartAt         int64   // min request.RequestedAt; equals run_metadata.simulation_start_at
    HorizonAt       int64   // max of every requested_at, online_at and offline_at; the same horizon the progress bar uses
    DurationSeconds int64   // HorizonAt - StartAt. Planned span, not realized simulation_end_at (unknown until the run finishes)
    Bounds          Bounds  // axis-aligned box of every request origin and destination and every supply online location
    RequestCount    int
    SupplyCount     int
    OutputDirectory string  // resolved output path
}

type Bounds struct{ Min, Max Location }

// Called once after a successful Run, after the output directory exists and the core CSVs have been written.
type MatcherReporter interface {
    Summary() (MatcherSummary, error)
}

type MatcherSummary struct {
    ConfigSHA256 string            // SHA-256 of the resolved matcher config as canonical JSON (defaults filled in)
    Fields       map[string]string // recorded in matcher_summary.json
    Files        []MatcherFile     // extra artifacts; Name is a relative basename
}

type MatcherFile struct {
    Name string
    Data []byte
}
```

**Config delivery.** New optional setting `[hooks] matching_config` (a file path). The TOML reader accepts that one key; the file itself is not decoded as core settings. `Settings.MatchingConfigPath` is stored with `json:"-"`, like other I/O paths, so it does not change `settings_sha256`. The runner reads the file bytes and passes them as `MatchInit.Config`. Missing or empty means matcher defaults. The dispatch matcher parses a `[dispatch]` table from those bytes and rejects unknown keys.

**Hashing and recording.** The matcher hashes its resolved config (defaults filled in, canonical JSON) as `ConfigSHA256`. The runner writes `matcher_summary.json` to the output directory from `Fields` plus `config_sha256`. If `ConfigSHA256` is non-empty, the runner also appends a `matcher_config_sha256` column to `run_metadata.csv` for that run only (same optional-column pattern as `timezone`), so greedy runs keep their existing columns and bytes. Two runs are paired when `requests_sha256`, `supply_sha256` and `matcher_config_sha256` match.

**Call sites in `runner.RunWithOptions`:** `Init` immediately before `sim.Run`, after `NewMatcher`, `NewRouter` (including copying `RouterMetadata` onto settings), loading inputs, and `simulator.New`. After a successful `Run`, `MkdirAll` and the core CSV writes, then `Summary`; write `matcher_summary.json` and each `Files` entry to the output directory. Reject a `Name` that is empty, contains a path separator, or collides with a core output name or `matcher_summary.json`. Do not call `Summary` when `Run` fails.

**Core files this touches**

| File | Change |
|---|---|
| `model/model.go` | `MatcherInitializer`, `MatchInit`, `SimulationInfo`, `Bounds`, `MatcherReporter`, `MatcherSummary`, `MatcherFile`; `Settings.MatchingConfigPath string` with `json:"-"` |
| `plugins/tomlsettings/tomlsettings.go` | `[hooks] matching_config` path |
| `runner/runner.go` | `Init` before `Run`; `Summary` after core CSVs; write `matcher_summary.json` and `Files`; append `matcher_config_sha256` when present |
| `cmd/rhs/main.go` | blank import `_ "github.com/realjonathanhester/ride-hailing-simulator/matchers/dispatch"` |
| `experiments/sweep/cmd/rhs-sweep/main.go` | the same blank import |
| `docs/spec.md` | document the optional lifecycle, `[hooks] matching_config`, and the optional metadata column |

Matcher tests live in `matchers/dispatch/` and follow [test_specs.md](test_specs.md). A byte-identity check that greedy without `matching_config` keeps its `run_metadata.csv` columns would be a core test in `tests/`, not a matcher test; whether to add it is an [open question](#open-questions).

## Conventions

Same as the core spec: integer `_seconds` and `_meters`, Unix `_at` times, explicit names, IDs as strings, iteration sorted by ID. The match objective and routing-call costs are float64 dollars. Durations in plans and estimates stay integer seconds. An "element" is one origin→destination leg asked of the router.

## Interfaces and types

Go-ish sketch; names are binding, details are not. v1 uses one `CarPlan` and one request; pooling later adds `Insertion` indices, pickup swap a second `CarPlan`.

```go
type Candidate struct {
    Kind     CandidateKind // Open | ForwardDispatch | (later) Insertion, Swap
    Requests []string      // v1: len == 1
    Plans    []CarPlan     // v1: len == 1
    Bound    PlanEstimate  // tier-0, free, admissible
    Estimate *PlanEstimate // best fidelity reached so far
    Fidelity Tier
}
type CarPlan struct {
    SupplyID      string
    Before, After []model.Stop // After is what PlanChange carries
    AvailableAt   int64
    AvailableFrom model.Location
    Insert        *Insertion // nil in v1; append at end
}
type Insertion struct{ RequestID string; PickupIndex, DropoffIndex int }
type PlanEstimate struct { // marginal, After minus Before
    WaitSeconds, DeadheadSeconds, DeadheadMeters int64
    OtherRiderDelaySeconds                       int64 // 0 in v1
    Exact                                        bool
}
const (
    TierBound    Tier = 0 // haversine / lower_bound_speed; admissible, free
    TierEstimate Tier = 1 // haversine × detour / estimate_speed; free, not admissible
    TierLeg      Tier = 2 // router legs for the new pieces only (v1: 1 element)
    TierPlan     Tier = 3 // whole changed plan (pooling)
)
type CostModel interface{ Cost(c Candidate, e PlanEstimate, s SupplyContext) float64 } // dollars
type TwoRateCost struct { // v1 CostModel
    RiderValuePerHour, DriverCostPerHour float64
    ReassignmentHysteresisDollars         float64
}
type SupplyContext struct {
    OpenSupply, Demand, Ratio float64
    DriverCostPerHour         float64 // effective, after supply scaling
}
type SupplyModel interface {
    Observe(in model.MatchInput)
    Context(at model.Location, now int64) SupplyContext // free
}
type MeteredRouter interface {
    Legs(pairs []LegPair, departAt int64) ([]LegCost, error)
}
type Ledger struct{ Elements, Requests, CacheHits, Charged float64 }
type CandidateGenerator interface{ Generate(cy *Cycle, r model.RequestView) []Candidate }
type Pruner interface{ Prune(cy *Cycle, r model.RequestView, cs []Candidate) []Candidate }
type Assigner interface{ Assign(cy *Cycle, requests []model.RequestView) []model.PlanChange } // v1: Sequential
```

## Match cycle

One `Match` call is one cycle:

1. **Observe.** Rebuild the spatial grid (cells of `grid_cell_meters`), update demand history from requests newly seen (keyed by `requested_at`).
2. **Select work.** Unassigned requests (`requested`), oldest `requested_at` then `request_id`. If `reassignment_enabled` and the trigger is `supply_online` or `batch_tick`, also assigned requests whose car has not arrived, after the unassigned ones. Skip `waiting_for_handoff`.
3. **Per request:** generate, bound, prune, evaluate under the routing-cost stopping rule, choose. Apply the choice to working plans so later requests see it. A car gets at most one new request per cycle.
4. **Emit** a `PlanChange` for every car whose working plan differs from its input plan, sorted by `supply_id`.

With `batch_assignment_enabled`, only `batch_tick` calls run steps 2–4; every other call only updates demand history and returns nothing. In step 3 the unassigned requests are assigned jointly by one solve instead of one by one, and reassignment then runs sequentially over the cars the solve left. See [Batch assignment](#batch-assignment).

## Candidate generation and pruning

All steps before the router are free.

**Generation.** For request `r` with pickup `p`:

- **Open cars:** `idle` or `repositioning`, empty plan, not `going_offline`, enough seats. The `open_candidate_limit` nearest by haversine from the interpolated position, within `candidate_radius_meters`, via grid rings. Ties: lower `supply_id`.
- **Busy cars:** see [eligibility](#forward-dispatch). Up to `busy_candidate_limit` nearest by haversine from the availability point (last planned dropoff).
- **Current car** of an assigned request is always included; its pickup `eta_at` from `SupplyView.Plan` is free.

**Tier-0 bound (admissible).** For each candidate:

```
leg_bound  = floor(haversine(from, p) / lower_bound_speed_meters_per_second)
wait_bound = (available_at - now) + leg_bound   // available_at = now for open cars
dead_bound = leg_bound
cost_bound = Cost(wait_bound, dead_bound)
```

For busy cars, `available_at = eta_at(last dropoff) + dropoff_dwell_seconds`, read from the plan (no router call). With `lower_bound_speed` at least the router's top speed, `cost_bound` never exceeds the true cost.

**Pruning, in order:**

1. Drop if `wait_bound > cancel_at - now` (the rider would cancel anyway). The arrival deadline includes the pickup dwell: the core cancels a rider still dwelling at `cancel_at`, so the check is `wait_bound > cancel_at - pickup_dwell_seconds - now`, and the exact-wait check in the choice uses the same deadline.
2. Drop a forward-dispatch candidate whose `wait_bound` exceeds the best open candidate's tier-1 wait by more than `forward_dispatch_max_extra_wait_seconds`.
3. Sort by `cost_bound`, then `supply_id`. Then apply the [routing-cost stopping rule](#routing-cost-and-fidelity) during evaluation.

## Routing cost and fidelity

There is no hard cap on routing calls. Call cost is traded off against match quality in dollars, the same unit as `J`.

**Unit and charge.** One billed element is one origin→destination leg not already in the matcher's cache. The dollar cost of a call is

```
call_cost = routing_call_cost × new_elements + routing_request_cost × router_calls
```

Default `routing_call_cost` is `$0.001` per uncached element, from the default fidelity preset `high`. The `medium` preset, `$0.005`, is on the order of a commercial routing-matrix list price of about $5 per 1,000 elements. `routing_request_cost` defaults to `$0`; set it if the API bills per request as well. Cached elements are free. At the default rider value of $20/hour, $0.001 is about 0.18 seconds of rider wait ($0.001 × 3600 / $20 = 0.18 s); the `medium` preset of $0.005 is about 0.9 s ($0.005 × 3600 / $20 = 0.9 s).

**Metering.** All matcher router access goes through `MeteredRouter`, which uses `LegEstimator.Estimate` when present (no polylines), else `Route`. Cached elements are free and counted as hits. The simulator's own `Route` calls when it installs a plan are out of scope.

**Cache.** Key: both endpoints rounded to 1e-5° (same as OSRM) plus `depart_at` bucketed by `cache_time_bucket_seconds` (0 ignores `depart_at`, valid for `straight_line` and `osrm`). `cache_scope = run` keeps entries for the whole run; fixed points hit across cycles, moving cars mostly miss.

**Stopping rule.** Evaluate in `cost_bound` order. Let `k` be the charge to exact the next candidate (uncached elements, plus request cost if used). Let `J*` be the best exact `J` found so far, or the best tier-1 `J` if none is exact yet. Spend the call iff

```
J* − cost_bound > call_cost
```

Otherwise stop: even if the bound is tight, the call cannot improve `J` by more than it costs. Cached candidates have `call_cost = 0` and are always exacted. With `routing_call_cost = 0` this is ordinary branch-and-bound and returns the exact optimum of the cost model over the generated set. With `routing_call_cost = +∞` no call is spent and the decision uses tier-1 estimates.

The first exact call happens when the gap between the best tier-1 `J` and the lowest `cost_bound` exceeds that call's dollar cost. Among finished candidates, pick the minimum exact `J` (sunk routing spend is not added back into `J`). If no candidate was exacted, pick the minimum tier-1 `J`. Never pick a candidate that was skipped.

Reassignment starts with the current car's free `J` (plan `eta_at`) and only routes an alternative when `J_current − h − cost_bound > call_cost`, with `h` in dollars.

**Fidelity presets.** `fidelity` sets `routing_call_cost` in dollars per billed element; an explicit `routing_call_cost` overrides it.

| `fidelity` | `routing_call_cost` | Meaning |
|---|---|---|
| `bound_only` | `+Inf` | No router calls; decide on tier-1 estimates |
| `low` | `$0.05` | Call only for a large bounded gain (~9 s of rider wait at $20/hour) |
| `medium` | `$0.005` | Assumed commercial per-element list price |
| `high` (default) | `$0.001` | Call for sub-cent bounded gains (~0.18 s of rider wait at $20/hour) |
| `exact` | `$0` | Branch-and-bound to the exact optimum |

## Objective and cost function

`J` is in dollars. `PlanEstimate` still holds times in seconds; a `CostModel` turns them into dollars. v1 uses `TwoRateCost`. Other strategies can implement the same interface later without changing `Candidate` or `CarPlan`.

```
J = v_r · W/3600 + c_d_eff · D/3600 + v_r · X/3600 + h · M

W = rider wait (now → pickup ETA), seconds
D = added deadhead driving, seconds
X = delay added to other riders, seconds (0 in v1; pooling, swap)
M = 1 if the request moves away from its current car, else 0

v_r      = rider_value_per_hour          (default $20 / hour)
c_d      = driver_cost_per_hour          (default $6 / hour at ρ_ref)
c_d_eff  = c_d · g                       (supply-scaled; see below)
h        = reassignment_hysteresis_dollars (default $0.50)
```

`v_r = $20 / hour` is an assumed mid-range personal value of wait time, to be confirmed. `c_d = $6 / hour` is set so that `c_d / v_r = 0.3` at the reference supply ratio, matching the previous deadhead weight of 0.3. That $6 is closer to an incremental vehicle operating cost than to driver earnings; whether a wage-like rate should be used instead is an open question. Other-rider delay is valued at the same `v_r`. `h = $0.50` is 90 seconds of rider wait at $20/hour (10% of the 15-minute tolerance). Hard constraint: `W ≤ cancel_at − now` when `cancel_at` is set. There is no separate 15-minute wait cap; rider cancellations stay a core setting. Ties on `J` go to lower `W`, then lower `supply_id`.

**Supply-aware driver cost.** Local open supply scales the effective driver rate, not the rider rate. Scarce supply raises the opportunity cost of sending an idle car on a deadhead; rider value of time does not change with density. Keeping `v_r` fixed also leaves routing-call and hysteresis thresholds on a stable dollar scale.

```
S   = Σ open cars within R of p
    + busy_soon_weight · Σ busy cars freeing within T_soon at a point within R
D_L = unassigned open requests with origin within R  (≥ 1, includes r)
    + arrivals within R in the last H_obs seconds · (T_fwd / H_obs)
ρ   = S / max(D_L, 1)
g   = clip( (ρ_ref / ρ)^γ , g_min, g_max )      (ρ = 0 → g_max)
c_d_eff = c_d · g
```

Defaults: `R = supply_radius_meters = 1500`, `T_soon = supply_soon_seconds = 300`, `busy_soon_weight = 0.5`, `H_obs = demand_history_seconds = 900`, `T_fwd = demand_horizon_seconds = 900`, `ρ_ref = 1.0`, `γ = 1.0`, `g_min = 0.25`, `g_max = 1.0`. At the default cap, scarce local supply no longer values deadhead above rider wait; it only stops discounting driver time. Plenty of supply still lowers `c_d_eff` toward rider convenience. A higher `supply_scale_max` (for example 2 or 4) would let `g` rise further when ρ is low. Counts use the grid only, so supply context is free. With pooling, `S` becomes open seats rather than cars; the formula is unchanged. `c_d = 0` (no supply scaling matters) gives pure nearest-ETA, greedy-equivalent choices.

**Worked example.** Idle car 300 s from pickup (W = 300, D = 300). Busy car finishing in 240 s, 90 s from its dropoff to the pickup (W = 330, D = 90). Extra wait is 30 s, under the 600 s time cap. With `v_r = $20 / hour` and `c_d = $6 / hour`:

```
J_idle = 20·300/3600 + c_d_eff·300/3600 = (20 + 6g)/12
J_busy = 20·330/3600 + c_d_eff· 90/3600 = (110 + 9g)/60
```

Busy wins iff `110 + 9g < 100 + 30g`, i.e. `g > 10/21 ≈ 0.476` (the same threshold as `λ_eff > 0.143` under the old seconds-equivalent model).

| Local ρ | g | `c_d_eff` | J_idle | J_busy | Winner |
|---|---|---|---|---|---|
| 4.0 (plentiful) | 0.25 | $1.50/h | $1.7917 | $1.8708 | idle car |
| 1.0 | 1.0 | $6.00/h | $2.1667 | $1.9833 | forward dispatch |
| 0.5 (scarce) | 1.0 (clipped at default `g_max`) | $6.00/h | $2.1667 | $1.9833 | forward dispatch |

## Forward dispatch

**Eligibility** (all free; all must hold):

- State `en_route` or `on_trip`, not `going_offline`; plan non-empty and its last stop a dropoff.
- No handoff stops in the plan.
- Queued requests not yet picked up < `forward_dispatch_max_chain` (default 1). A queued request is one whose pickup sits behind another rider's dropoff in the plan. An `en_route` car's own current pickup has no other rider's dropoff before it, so it is not queued and the car can still be forward-dispatched.
- `available_at − now ≤ forward_dispatch_max_remaining_seconds` (default 900).
- Availability point within `candidate_radius_meters` of the pickup.
- `forward_dispatch_enabled = true` (default).

An online car is eligible even if `offline_at` is soon (`going_offline` is still excluded). A car that hits `offline_at` mid-plan finishes that plan, so a queued rider is still served.

**Plan and ETA.** v1 appends `[pickup r, dropoff r]` (valid with pooling off). `W = (eta_at(last dropoff) − now) + dropoff_dwell_seconds + leg(last dropoff → p)`; the first part is already routed, and the leg is between fixed points so it caches across cycles. `D` is that same leg. A forward-dispatch candidate loses to the best open car if its `W` is more than `forward_dispatch_max_extra_wait_seconds` (default 600) longer, whatever `J` says.

**Commitment.** The core marks the request `assigned` when the plan is installed. Until the current dropoff, the matcher treats it as soft: with `reassignment_enabled` and `lock_forward_dispatch = false` (both default), it is re-checked on `supply_online` and `batch_tick` and moves only if `J` improves by more than `h`. Locking it, or turning core reassignment off, makes it final. If the current rider cancels, the queued pickup's ETA improves and the next cycle sees it. If the queued rider misses `cancel_at`, the core removes the stops. A candidate that would miss `cancel_at` is dropped in pruning. A core `plan_rejected` leaves the request `requested` for the next cycle.

## Repositioning

**Off by default; opt in with `reposition_enabled = true`** in the `[dispatch]` table. When it is on, the other reposition settings are the tuned settings locked on the tune sets (`reposition_wait_saved_seconds = 600`; every other reposition setting at its listed default). Default dispatch runs therefore keep the behavior, outputs and config hash from before repositioning existed. It is opt-in because of the holdout tradeoffs in [open question 13](#still-open): more empty driving, lost completions, and many repositions interrupted. While repositioning is on, `matcher_config_sha256` includes the reposition settings. While on, every `Match` call ends by sending idle cars toward zones short of supply, through the core's [matcher repositioning](../../../docs/spec.md#matcher-repositioning) field. It runs on whatever calls the run has (requests, supply online and offline, batch ticks when set). Without batch ticks a quiet stretch has no calls, so a car that just dropped off waits for the next request. Every call's decisions are counted in `matcher_summary.json` `reposition_decisions` and logged in `reposition_decisions.csv`.

**Zones and the gap.** Zones are `reposition_zone_meters` squares. The grid's longitude scale is fixed on the first call from the lowest `supply_id` online, never from requests or the run's bounding box. After the call's assignments, per zone `z`:

```
S_z   = idle cars standing in z
        + repositioning cars whose target is in z         (inbound, whoever sent them)
        + busy_soon_weight · busy cars freeing within supply_soon_seconds at a last dropoff in z
D_z   = requests still unassigned with origin in z
        + arrivals with origin in z in the last demand_history_seconds · (demand_horizon_seconds / demand_history_seconds)
gap_z = D_z − S_z                                          (positive = undersupplied)
```

Cars given work in this call count in neither. Demand comes only from requests the matcher has been shown, all with `requested_at <= now`; each decision logs the latest `requested_at` it used.

**Value and cost.** For each idle car, in `supply_id` order, and each target zone `z` other than its own source zone `s`:

```
value = v_r · W · (clip(gap_z, 0, 1) − clip(gap_s + 1, 0, 1))   (W = reposition_wait_saved_seconds; leaving makes s one car shorter)
cost  = c_d · g_s · travel                                       (g_s and c_d · g_s as for a pickup at the car's location)
move when value − cost > reposition_hysteresis_dollars
```

The target is the centroid of the demand origins counted in `z`. The car goes to the zone with the largest `value − cost`; ties go to the larger gap, then the shorter distance. After each move the target gains a car and the source loses one, so later cars in the same call don't chase the same gap. The gap is a v1 proxy for expected wait saved, with `W` fixing its scale.

**Which cars.** Only cars standing `idle`, with an empty plan and not changed in this call. A car this call assigns, moves a request to or takes a request from is never repositioned in the same call; the core's rejection of such a change is only a safety net. Repositioning cars are not re-targeted. A car also has to pass every limit: `reposition_min_idle_seconds` since first seen idle, `reposition_cooldown_seconds` since its last reposition from this matcher ended, compliance, `reposition_max_meters`, `reposition_max_seconds`, and a target gap of at least `reposition_min_gap_requests`. No router call is made; the simulator routes the move.

**No offline_at.** Dispatch does not use a car's `offline_at` for any decision, matching or repositioning: a real platform doesn't know when a driver will go offline. The supply view's `OfflineAt` (core, #47) is ignored. There is no shift-end buffer. The `going_offline` state is still excluded, because it is observable.

## Batch assignment

Optional, **off by default; opt in with `batch_assignment_enabled = true`** in the `[dispatch]` table. The window is the core's `batch_matching_interval_seconds`. There is no dispatch-side window, and `Init` fails when batching is on and that core setting is unset. There is no core change: the core already calls the matcher on fixed ticks, and every call carries every open request.

- **Global ticks.** Ticks fall at `simulation_start_at + k × interval`. A request waits for the next tick: at most one interval, about half an interval on average. A request that arrives at a tick's timestamp is assigned at that tick, because the core processes requests before batch ticks at the same time. Arrival-anchored windows would need a core wake-up per request, or would wait up to almost two intervals on fixed ticks.
- **Between ticks** (`request`, `supply_online`, `supply_offline`), the matcher only records newly seen requests for demand history and returns nothing. Reassignment and repositioning also wait for the tick.
- **Each tick:** (1) the joint solve over the unassigned requests, (2) sequential reassignment of assigned requests (as in the [match cycle](#match-cycle)) over the cars the solve left, (3) repositioning, when `reposition_enabled`.
- **Problem.** Rows are the unassigned requests, sorted by `request_id`. Columns are the cars that appear among any request's kept candidates, sorted by `supply_id`: open cars (idle or repositioning) and forward-dispatch-eligible busy cars. A car is one kind or the other, never both. Edges are each request's candidates after the existing generation and pruning, with the same limits, radius, deadline and forward-dispatch rules. Each car takes at most one new request per tick, as in a sequential cycle.
- **Unassigned is a dummy column per request.** Its cost exceeds any full assignment's total J (one plus the sum over rows of each row's largest edge cost), so the solver assigns as many requests as possible first and minimizes total J second. A request is left unassigned only when no feasible edge can be given to it.
- **Solver.** The Hungarian algorithm (shortest augmenting paths with potentials), pure Go in `assignment.go`, with no dependency. Rows and columns are taken in ID order, and strict comparisons keep the lower index on ties, so the result is deterministic. Ticks hold a handful of requests (at most 4–7 on the benchmarks), so a solve takes microseconds.
- **Routing-call gating.** Every edge starts at its tier-0 lower bound cost. The loop solves, then settles each chosen edge that isn't settled yet, then solves again, until every chosen edge is settled. Bounds are admissible, so once every chosen edge is exact the assignment is optimal for the exact costs. Settling one edge uses, as built, the sequential per-request dollar rule of the [stopping rule](#routing-cost-and-fidelity), not a rule over the whole solution: with `J*` the request's best known J so far among its own edges (its best exact J, or its best tier-1 J when none is exact), spend the call iff `J* − cost_bound > call_cost`. Cached legs are free and always exacted. A skipped edge keeps its tier-1 J and is settled, and it is **not** checked against the pickup deadline or the forward-dispatch extra-wait cap, which only exact edges get; pruning already dropped edges whose bound misses the deadline or the cap. An exact edge whose wait misses the pickup deadline, or a forward-dispatch edge whose exact wait is more than `forward_dispatch_max_extra_wait_seconds` behind the request's best open tier-1 wait (fixed at pruning), or one the router can't route, becomes infeasible. Each round settles at least one edge, so the loop ends within `edges + 1` solves. That count is also its cap, and reaching it is a matcher error, not a silent fallback. The cache is unchanged.
- **Decisions.** One `dispatch_decisions.csv` row per request per tick (trigger `batch_tick`), in the sequential order (oldest `requested_at`, then `request_id`). Routing counts are the elements charged for that request's edges.
- **Handoffs.** With `handoffs_enabled`, the core also calls the matcher with trigger `batch_tick` at a handoff dropoff. Batch assignment treats that call as a tick.
- **Byte-identity.** With batching off, `Match` takes the sequential path unchanged, and `batch_assignment_enabled` is left out of the canonical JSON, so runs keep their bytes and `matcher_config_sha256`.

## Configuration

Read in `Init` from `MatchInit.Config`, `[dispatch]` section. Unknown keys are an error. The resolved config is hashed as described under [lifecycle](#matcher-lifecycle-core-change).

Time-based eligibility caps (`forward_dispatch_max_remaining_seconds`, `forward_dispatch_max_extra_wait_seconds`, `supply_soon_seconds`, demand windows, cache buckets) stay in seconds; they are clocks, not terms in `J`. Time-based defaults assume rider ETAs up to 15 minutes are acceptable.

| Name | Type | Default | Meaning |
|---|---|---|---|
| `cost_model` | string | `two_rate` | v1 `CostModel` implementation; other names are reserved |
| `rider_value_per_hour` | float | 20 | `v_r`, $/hour of rider wait (and of other-rider delay). Assumed mid-range personal value of wait |
| `driver_cost_per_hour` | float | 6 | `c_d`, $/hour of deadhead at ρ_ref. Set so `c_d / v_r = 0.3` |
| `reassignment_hysteresis_dollars` | float | 0.50 | `h`. 90 s of rider wait at $20/hour (10% of the 15-minute tolerance) |
| `fidelity` | string | `high` | Preset for `routing_call_cost`: `bound_only`, `low`, `medium`, `high`, `exact` |
| `routing_call_cost` | float | 0.001 | Dollars per uncached element; overrides the preset when set. Default is the `high` preset; the `medium` preset ($0.005) is the assumed ~$5 / 1,000 matrix elements |
| `routing_request_cost` | float | 0 | Extra dollars per router call, if the API bills that way |
| `cache_scope` | string | `run` | `cycle` or `run` |
| `cache_time_bucket_seconds` | int | 0 | `depart_at` bucket for the cache key; 0 ignores it |
| `open_candidate_limit` | int | 12 | Nearest open cars generated per request |
| `busy_candidate_limit` | int | 6 | Nearest forward-dispatch cars generated per request |
| `candidate_radius_meters` | int | 15000 | Haversine generation radius (25 min at the 10 m/s estimate speed). Widened so a feasible car just outside a 15-minute ring is still generated |
| `grid_cell_meters` | int | 500 | Spatial index cell size |
| `lower_bound_speed_meters_per_second` | float | 33.5 | Admissible bound speed (~75 mph); set to `average_speed_meters_per_second` for straight lines |
| `estimate_speed_meters_per_second` | float | 10.0 | Tier-1 estimate speed |
| `estimate_detour_factor` | float | 1.3 | Tier-1 road/haversine ratio |
| `supply_radius_meters` | int | 1500 | R for supply context |
| `supply_soon_seconds` | int | 300 | `T_soon`. Cars freeing within 5 minutes are partial open supply; a full 15-minute window would count almost every busy car |
| `busy_soon_weight` | float | 0.5 | Weight of soon-free busy cars in S |
| `demand_history_seconds` | int | 900 | `H_obs`. Trailing window equal to the acceptable-ETA horizon |
| `demand_horizon_seconds` | int | 900 | `T_fwd`. Converts the observed rate into expected arrivals over that same horizon |
| `supply_ratio_reference` | float | 1.0 | ρ_ref |
| `supply_ratio_exponent` | float | 1.0 | γ |
| `supply_scale_min`, `supply_scale_max` | float | 0.25, 1.0 | g clip. Default `g_max = 1` keeps driver time from being valued above rider wait |
| `forward_dispatch_enabled` | bool | true | |
| `forward_dispatch_max_remaining_seconds` | int | 900 | Max time until the busy car is free. Longer than that, `W ≥ 15 min` already |
| `forward_dispatch_max_chain` | int | 1 | Max queued, not-yet-picked-up requests per car (pickups behind another rider's dropoff; not the car's own current pickup) |
| `forward_dispatch_max_extra_wait_seconds` | int | 600 | Max wait over the best open car (two-thirds of 15 min), a time cap, not a dollar cap. Supply-scaled `c_d_eff` still prefers the idle car when supply is plentiful |
| `lock_forward_dispatch` | bool | false | Never re-check forward-dispatched requests |
| `audit_regret` | bool | false | Test only: also price every generated candidate uncharged and log regret. Requires a free router |
| `reposition_enabled` | bool | false | Send idle cars toward undersupplied zones (see [Repositioning](#repositioning)). Off by default; opt in with `reposition_enabled = true`. While false, every `reposition_*` setting is left out of the config hash and `dispatch_config.json`, so runs keep the bytes and hash from before repositioning existed |
| `reposition_zone_meters` | int | 1500 | Side of the square reposition zones |
| `reposition_max_meters` | int | 3000 | Max straight-line distance from the car to the target |
| `reposition_max_seconds` | int | 600 | Max estimated travel time (`distance × estimate_detour_factor / estimate_speed_meters_per_second`) |
| `reposition_cooldown_seconds` | int | 300 | Wait after one of this matcher's repositions ends (arrived, interrupted, declined or overridden) before sending that car again |
| `reposition_hysteresis_dollars` | float | 0.50 | A move must beat staying by more than this, as reassignment does |
| `reposition_min_gap_requests` | float | 1 | Only zones whose gap `D_z − S_z` is at least this are targets |
| `reposition_min_idle_seconds` | int | 0 | Only cars seen standing idle at least this long move |
| `reposition_compliance` | float | 1.0 | Share of drivers who follow repositions, chosen deterministically: the first 8 bytes of SHA-256(`supply_id`) as a fraction of 2^64, below this value |
| `reposition_wait_saved_seconds` | float | 600 | Rider wait one car saves in an undersupplied zone: the value scale of the zone-gap proxy. 600 is the tuned value locked on the three tune sets (the untuned proposal was 300) |
| `batch_assignment_enabled` | bool | false | Assign requests jointly on the core's batch ticks (see [Batch assignment](#batch-assignment)). Off by default; opt in with `batch_assignment_enabled = true`, which needs the core `batch_matching_interval_seconds`. Left out of the config hash and `dispatch_config.json` while false |
| `reassignment_mode` | string | `re_decide_all` | Only with the core setting `reassignment_enabled = true`. `re_decide_all`: on `supply_online` and `batch_tick`, every assigned request is re-decided against all candidates. `new_car_only`: on `supply_online`, assigned requests are re-decided only against the car that just came online (`TriggerSupplyID`), with the same cost rule, hysteresis and tie-breaks (lower J, then lower wait, then lower supply_id); open requests are still decided against all cars, and `batch_tick` (batching on or off) is unchanged, so it still re-decides against all cars. An empty `TriggerSupplyID` falls back to `re_decide_all`. Left out of the config JSON and hash while `re_decide_all`. |

Core settings read from `MatchInput.Settings` (and `MatchInit.Settings`): `reassignment_enabled`, `pooling_enabled` (ignored beyond "never pool"), `dropoff_dwell_seconds`, `pickup_dwell_seconds`, and `batch_matching_interval_seconds` (checked in `Init` when batching is on). `[matching] max_candidate_cars` is ignored.

## Outputs and metrics

Core outputs are unchanged. After `Summary`, the runner writes `matcher_summary.json` (`config_sha256` plus the fields below) and the matcher's `Files`: `dispatch_config.json` and `dispatch_decisions.csv` (one row per decision: `decided_at`, `trigger`, `request_id`, `supply_id`, `candidate_kind` (`open`, `forward_dispatch`, `none`), `previous_supply_id`, `candidates_generated`, `candidates_kept`, `router_evaluations`, `elements_charged`, `cache_hits`, `routing_cost`, `fidelity_of_choice` (0–3), `wait_estimate_seconds`, `deadhead_estimate_seconds`, `local_open_supply`, `local_demand`, `supply_ratio`, `driver_cost_per_hour_effective`, `wait_cost_dollars`, `deadhead_cost_dollars`, `cost` (J in dollars), and `regret` (dollars) when `audit_regret` is on). `run_metadata.csv` may gain `matcher_config_sha256` as under [lifecycle](#matcher-lifecycle-core-change).

| Metric | Source |
|---|---|
| Completed, canceled by reason, median and p90 wait | core `trips.csv` |
| ETA error: `(driver_arrived_at − assigned_at) − eta_at_assignment_seconds`, mean and p90 absolute | core `trips.csv` |
| Deadhead ratio, utilization | core supply summary |
| Forward-dispatch share: completed trips whose last decision was `forward_dispatch` | decisions |
| Objective total, rider-wait cost, deadhead cost, and routing spend, all in dollars | ledger, in `matcher_summary.json` |
| Elements charged, router calls, cache hits; per match call, per request and per completed trip | ledger |
| Reassignments by the matcher | decisions; core `reassign_count` |
| Reposition decisions (repositioning on): count, and one row each in `reposition_decisions.csv`: `decided_at`, `trigger`, `supply_id`, `source_zone`, `target_zone`, `target_lat`, `target_lng`, `source_supply`, `source_demand`, `target_supply`, `target_demand`, `target_gap`, `travel_seconds_estimate`, `value_dollars`, `cost_dollars`, `driver_cost_per_hour_effective`, `latest_requested_at_used` | `matcher_summary.json` `reposition_decisions`; `reposition_decisions.csv` |
| Repositions started, arrived and interrupted, and reposition meters | core supply event log |
| Mean regret in dollars (audit runs only) | decisions |
| Time from request to first assignment, mean, p50 and p90: `first_assigned_at − requested_at` | core `trips.csv` |
| Batch ticks (batching on): `batch_ticks`, `batch_ticks_with_requests`, `batch_requests`, `batch_largest_requests`, `batch_solves`, and one row per tick in `batch_ticks.csv`: `decided_at`, `requests`, `cars`, `edges`, `assigned`, `solves`, `elements_charged` | `matcher_summary.json`; `batch_ticks.csv` |

## Testing

The only tests in `matchers/dispatch/` are component tests of the matcher: each one builds a `model.MatchInput`, calls `Match`, and asserts on the plan changes (routing counts come from a fake router or from `Summary`). Property-style cases use generated `MatchInput`s the same way. There is one simulation-level smoke run through `runner.RunFiles`, plus a batch smoke run. There are no unit tests of internals except the batch solver and gating loop, which are checked directly against brute force, and no A/B or other simulation tests. Cases and file layout are in [test_specs.md](test_specs.md). `go test ./matchers/dispatch/...` runs them; they also run under `go test ./...`.

## Open questions

Settled: F1–F5; no hard routing caps; per-leg billing; soft forward dispatch; folder `matchers/dispatch/`; R = 1500 m; time eligibility caps (remaining 900, extra wait 600, `T_soon` 300, demand windows 900); generation radius 15000 m and `g_max` 1.0 (retuned with mid-size OSRM evidence); component tests of `Match` plus one smoke test; A/B is not a test. The 0.3 deadhead/wait ratio is preserved as `c_d / v_r` at ρ_ref, not as a seconds-equivalent λ.

Still open:

1. Are `rider_value_per_hour = $20` and `driver_cost_per_hour = $6` the right defaults? $6 preserves the 0.3 ratio but is well below typical driver earnings; a wage-like driver rate would change the tradeoff unless `v_r` is raised to match.
2. Are these dollars a modeling unit for ranking candidates, or should they track actual platform economics (payouts, prices, incentives)?
3. Should rider value vary by time of day or trip, or stay a single rate in v1?
4. ~~Is the $0.005 default `routing_call_cost` right?~~ Resolved: the default is the `high` preset, `$0.001` per uncached element, about 0.18 s of rider wait at $20/hour. `medium` stays the list-price preset at `$0.005` (assumed ~$5 / 1,000 commercial matrix elements, about 0.9 s of wait); the old 5-second medium (~$0.03 at $20/hour) is not used.
5. Supply scaling is applied to the driver rate, not the rider rate, so wait is valued the same in dense and sparse areas. Is that the right hook?
6. ~~Should the time defaults and the new dollar rates be confirmed together by a sweep on `austin_weekday_100`?~~ Addressed by a mid-size OSRM sweep with held-out seeds; `austin_weekday_100` is too small to tune on. Dollar rates were left at $20 / $6; `g_max` and `candidate_radius_meters` were retuned.
7. ~~Is v1.1 batch assignment on `batch_tick` (min-cost bipartite matching over the pruned candidate graph) in scope after v1?~~ Built as an option, off by default (see [Batch assignment](#batch-assignment)).
8. Is the trailing arrival count enough for `D_L`, or should a demand forecast plug in through `SupplyModel`?
9. `rhs-sweep` has no flag to grid over `matching_config` files. Add one in a follow-up, or leave sweep invocation to a settings file per arm?
10. Init's `SimulationInfo` uses the planned horizon, not realized end, and a bounding box rather than a named region (the core has no region field; timezone and router dataset already sit on `Settings`). Is that sufficient?
11. Should the lifecycle core PR add a test in `tests/` that a greedy run without `matching_config` stays byte-identical, including `run_metadata.csv` columns? It cannot live in `matchers/dispatch/`.
12. An A/B of dispatch versus greedy on `austin_weekday_100` is out of scope for the test plan. Manual/internal follow-up after v1, and should it share the `rhs-sweep` work in question 9?
13. **Known tradeoffs of repositioning** (internal holdout results, repositioning on against off; see the PR). These are the reason repositioning is off by default; opt in with `reposition_enabled = true`:
    - **More empty driving.** The deadhead ratio rose on all three hold sets: 0.23 → 0.29 (peak_under_hold), 0.13 → 0.30 (midday_balanced_hold), 0.11 → 0.25 (morning_over_hold).
    - **Lost completions.** `ra_1384795` in peak_under_hold is canceled at the 300 s assignment timeout with repositioning on, while with repositioning off it was served at a 1,050 s wait. `ra_757144` in morning_over_hold is likewise canceled at the 300 s assignment timeout with repositioning on, while with repositioning off it was served at a 1,152 s wait. Completions were 998 against 999 on both sets, and 999 against 999 on midday_balanced_hold.
    - **Many repositions interrupted.** On peak_under_hold, 267 of 506 repositions started (53%) did not arrive: 256 were interrupted by an assignment (`plan_updated`) and 11 ended when the car went offline. The same share was 35% on midday_balanced_hold (369 of 1,053: 303 by assignment, 66 offline) and 21% on morning_over_hold (133 of 643: 105 by assignment, 28 offline).
    - **With the shift-end buffer**, which was later removed, repositioning on had: deadhead ratio 0.23 → 0.29 (peak_under_hold), 0.13 → 0.28 (midday_balanced_hold), 0.11 → 0.24 (morning_over_hold); one lost completion, peak `ra_1384795`; and 261 of 506 (52%), 281 of 967 (29%) and 106 of 620 (17%) repositions started interrupted. The bullets above are without the buffer.
    - **Limits of the leakage tests.** The truncation and perturbation tests catch later request-file rows changing earlier decisions, but would miss subtle indirect leakage. For example, removing the `requested_at <= now` filter, or setting the zone grid's longitude scale from a bounding box over all requests, did not make them fail. The latest-`requested_at` check is self-reported by the code it checks.
14. Retune without the shift-end buffer after batch assignment lands.
15. **One new request per car per tick.** The batch solve is a one-to-one assignment, so a car takes at most one new request per tick, as in a sequential cycle. Pooling, or queueing two requests on one car in one tick, needs car capacity above one. That is a min-cost flow, not the Hungarian algorithm, plus insertion costs for the shared plan. Worth it only once pooling is in scope.
16. **Should batch assignment be on by default?** Internal holdout results (see the PR) with 5 s and 10 s windows against immediate matching, repositioning off: completions, waits and deadhead stayed within a few seconds or units of immediate, the summed objective fell 3–4%, and riders waited a mean of about 2 s (5 s) or 4.6 s (10 s) longer for a car. Kept off by default; revisit with more seeds or denser demand, where ticks hold more competing requests.
17. **Batch gating rule.** As built, an edge is exacted by the sequential per-request rule (the request's best known J minus the edge's bound, compared with `call_cost`), and a skipped edge settles at its tier-1 J without the deadline or forward-dispatch cap checks. The alternative is a solution-level rule, exact a chosen edge only if `J_solution − J_alternative > call_cost`, where `J_alternative` is the best solution that avoids that edge, and to apply the deadline and cap checks to skipped edges too. Would either change the results enough to matter?

## Decisions

1. **Lifecycle, not a private CLI.** Config and artifacts go through optional `Init`/`Summary` hooks. Stock binaries import the package. Matcher commits stay inside `matchers/dispatch/`.
2. **Bounds before routes, cost instead of a cap.** A routing call is spent only when the admissible bound says it can improve `J` by more than it costs. `routing_call_cost = $0` is the exact optimum over the generated set.
3. **One cost scale, in dollars.** v1 is `TwoRateCost`: rider wait and other-rider delay at `v_r`, deadhead at a supply-scaled driver rate. `CostModel` leaves room for other strategies. Pooling and swaps add terms (X) without changing `Candidate`.
4. **Supply context is free.** Grid counts never compete with routing for spend.
5. **15-minute rider ETA tolerance.** Forward-dispatch remaining time is 900 s, extra wait is 600 s, and generation radius and demand windows follow that horizon. Those caps stay in seconds. Soft forward dispatch is unchanged in structure.
6. **No hard routing caps.** `routing_call_cost` is dollars per billed element and is compared directly to the bounded gain in `J`; it does not stop a run.
7. **Component tests of the matcher, not of its internals.** Every behavior test goes through `Match`. The one exception is the batch solver and its gating loop, which are compared with brute force and an all-exact solve on random instances. One smoke test runs the simulator. A/B comparisons are not tests.
8. **`g_max = 1` and a 15 km candidate radius.** Mid-size OSRM holdouts (not `austin_weekday_100`) showed that capping `g` at 1 and widening generation to 15 km raised completions toward greedy without a rider-wait regression on those sets. Component-test fixtures that need the old clip or radius set them explicitly.
9. **Repositioning in the matcher, off by default; opt in with `reposition_enabled = true`, with the tuned settings applying when on.** The owner chose the matcher over the driver behavior plugin because the matcher already sees every car and request and has the supply context. It reuses the core's existing repositioning path through an optional plan-change field, and the dispatch dollars `v_r` and `c_d · g` price moves as they price pickups. A zone gap built from past requests only stands in for expected wait saved in v1. It was built off by default. After the evaluation (tuned on the tune sets, then one holdout run), the owner chose to turn it on by default with the locked config (`reposition_wait_saved_seconds = 600`). On the hold sets, default-on lowered median and p90 wait on all three sets, completed one fewer request on peak_under_hold, and raised the deadhead ratio; results are internal only. **(updated again)** After the shift-end buffer was removed, the rerun also lost one morning_over_hold completion, and midday_balanced_hold's median wait went above off's. The decision is now that repositioning is off by default, as opt-in, and the default keeps the earlier outputs and config hash. See open questions 13 and 14.
