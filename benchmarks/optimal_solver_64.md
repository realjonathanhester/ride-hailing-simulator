# Offline optimal solver for the 64 requests/min replicate 0 OSRM run

This folder's scripts and the Go packages `optimal` and `cmd/rhs-optimal` compute, with perfect foresight, what the saved fleet of the 64 requests/min replicate 0 OSRM run could have achieved.

## Inputs

- Requests: `/workspace/rate_ladder_plan/ladder_run/ladder/multiple_7.68_replicate_0/requests.csv` (7,680 requests).
- Supply: `/workspace/rate_ladder_plan/ladder_run/cells/rate_64_replicate_0/multiple_7.68_replicate_0/k_1532/supply_ramped.csv` (1,532 shifts). This is the ramped supply of k_1532, not `supply.csv` and not the ramped supply of k_1703.
- Settings: `/workspace/rate_ladder_plan/ladder_run/cells/rate_64_replicate_0/osrm_settings.toml` (pickup dwell 30 s, dropoff dwell 15 s).

### Supply choice

The optimum must use the same shift timing and starting positions as the baseline. The baseline that completed 7,543 of 7,680 requests with p90 1,014 s ran on `k_1532/supply_ramped.csv`, so the solver uses that file.

- The value `181b7160…` in `k_1532/output/run_metadata.csv` is `supply_sha256`, the simulator's hash of the canonical parsed supply JSON, not a hash of the file bytes. It equals the canonical hash of `k_1532/supply_ramped.csv`. The canonical hash of `k_1532/supply.csv` is `fc3d33c4…`.
- The saved `k_1532/output/supply_summary.csv` lists the `online_at` from `supply_ramped.csv` for all 1,532 shifts, and from `supply.csv` for 839.
- `supply_ramped.csv` and `supply.csv` have the same starting locations, but differ on `online_at` for 693 shifts and on `offline_at` for 509 shifts.
- The sha256 of the bytes of `k_1532/supply_ramped.csv` is `6af60fe71184e6f06fefc57739f804ec541be913b2976cba08c9f08b88228200`. The sha256 of the bytes of `k_1532/supply.csv` is `f1252ced7868e9a4f66e1a9f9bd7c40ccbbe67b6504d7898c298f2bcea68778d`.
- Use the k_1532 ramped file, not k_1703's. The two ramped files differ on `online_at` for 667 of the 1,532 shared shifts, because the edge ramp depends on fleet size. The bytes of `k_1703/supply_ramped.csv` hash to `c3548f44637b2f5fb49274d6c282fea46bd174ca6d04bc925d74bcb0ec78d78e`.

## Model

- Each shift serves a chain of trips, with no shared rides.
- A car starts at its `online_at` and online location and leaves for its next pickup as soon as it is free, never before `online_at`. With static travel times, leaving earlier never hurts, and a detour never beats driving straight to the chosen pickup.
- A trip can join a shift only if `requested_at < offline_at`. The offline event is processed before a request at the same second (`simulator/queue.go`), and a car that is going offline takes no new assignment (`simulator/matching.go`). A trip assigned before `offline_at` may finish later.
- `wait = max(arrival, requested_at) + pickup dwell - requested_at`. The cap of 750 s means arrival at or before `requested_at + 720`. After `pickup_at` the car drives the trip, spends the dropoff dwell, and is free.
- The simulator's 300 s assignment timeout and 1,200 s pickup timeout are not applied.
- Travel times and distances are OSRM `/table` values rounded to whole seconds and meters, with points rounded to 1e-5 degrees, as `routing/osrm` does.

## Method

The problem is a set of chains, one per shift, that share no trip.

A chain's timing depends on its history: if a car reaches a pickup late, it becomes free later, which can make the next trip infeasible. So a plain trip-to-trip graph, where an arc depends only on its two trips, is not exact. The pricing step therefore uses states `(trip, pickup offset)`, where the offset is how many seconds after `requested_at` the car arrived, from 0 to 720. The offset fixes when the car becomes free, so every transition depends only on the state it leaves.

A state graph can still visit the same request twice, because a short trip can bring a car back to a request before that request's wait window closes. Pricing therefore keeps, in each label, the requests already served whose window is still open, and refuses to serve them again. Labels at the same state are dropped when another label has at least as much weight and a subset of those still-open requests. This is an exact elementary longest-path labeling with time windows.

The master problem chooses columns (feasible chains of one shift). Each request is in at most one chosen column, and each shift has at most one. The objective is the number of trips in the chosen columns. Column generation starts from the prefixes of chains grown greedily, plus at most one feasible single trip for each request that those prefixes do not serve (the feasible single trip with the smallest wait, lowest shift index on a tie), solves the master linear program with HiGHS through `scipy`, and prices every shift. When no shift has a chain whose reduced cost is positive, the dual solution is feasible for every possible chain, so the linear program value is an upper bound on every integer solution.

If the linear program solution is fractional, the master is solved as an integer program over the columns generated so far. If that integer value reaches the linear program bound, it is optimal. Otherwise the search branches on one request: one branch forces it to be served, the other forbids it. Every integer solution falls in one branch, so branching loses nothing. The search ends when no open node can beat the best integer solution found.

The starting set does not need every feasible single trip. A request that no column serves may stay unserved, so the master linear program is feasible at the root and at every branch that only forbids requests. Column generation adds any chain with a positive reduced cost, including chains that serve a request the starting set missed, so the optimum is the same. Listing every feasible single trip on every shift gave the 64 requests/min instance 5,244,679 starting columns, and its first master linear program did not finish in hours.

Every master linear program writes a start line and an end line with its rows, columns, nonzeros, method, status, objective and elapsed seconds, and shows the HiGHS log. `optimal_solver_64_master.py` accepts `--lp-method` (`highs`, the default, `highs-ds` or `highs-ipm`), `--lp-time-limit` (seconds for one master linear program, default 600; reaching it stops the solve with an error) and `--quiet-solver` (hides the HiGHS log but keeps the start and end lines).

Because trip counts are integers, a gap below 1e-6 cannot hide a better solution.

Solve B limits long trips, those with wait above 600 s. For C completed trips, the nearest-rank p90 is at most 600 s exactly when at most `C - ceil(0.9 C)` completed trips are long. The long count is a master constraint with its own dual, which lowers the pricing weight of a long state. The search goes downward from the solve A optimum. If the largest number of trips achievable under the long limit of candidate C is below C, then C is infeasible, and so is every candidate between that number and C, because the long limit does not decrease as C grows. The search continues from that achievable number. The first feasible candidate is the largest feasible C, which is solve B.

## Outputs

Written under `/workspace/optimal_solver_64/results`:

- `solution_a.json`, `solution_b.json`: chains as shift and request indexes.
- `solve_a_assignments.csv`, `solve_b_assignments.csv`: request, shift, pickup time, wait.
- `solve_a_metrics.json`, `solve_b_metrics.json`: completion rate, waits, fleet utilization and deadhead ratio, defined as in the simulator's `run_summary` and `supply_summary`.
- `comparison.csv`: the current matcher beside solve A and solve B, with completion as a rate and the completed count in the trailing column.

Fleet utilization is on-trip seconds, including the dropoff dwell, divided by online seconds. A car that is busy at `offline_at` stays online until it becomes free, as in `supply_summary`. The deadhead ratio is approach meters divided by all meters.

## Checker

`rhs-optimal check` replays each chain from the shift start with the saved travel times, checks the shift-end rule, the wait cap and unique trips and shifts, recomputes pickup times and waits, and compares them with the written assignments and metrics.

## Queue

`benchmarks/optimal_solver_64_queue.sh` no longer waits for `/workspace/density_256_requests_per_minute/pipeline_finished`. The 256 requests/min pipeline stopped at 8:06 PM PT on December 23, 2026, when an out-of-memory kill ended its last run, so that file will never be written.

Instead, the queue starts only when the machine is free. The machine is busy if any of these processes is alive:

- a 256 requests/min pipeline driver script or job runner: `pipeline_after_searches.sh`, `run_jobs_256.py`, `batch_searches.sh` or `fixed_supply_256.py`;
- any process whose arguments name `/workspace/density_256_requests_per_minute`, including a simulator run for that pipeline;
- any running simulator, meaning a process whose program name starts with `rhs` and whose arguments include `run`;
- another optimal-solver run: another copy of the queue script, the `rhs-optimal` binary, or `optimal_solver_64_master.py`.

The check reads `/proc` directly instead of using `pgrep`, and it skips the queue script's own process and all of its ancestors. Those ancestors include the shell that started it and `nohup`, whose command lines can name the script. The queue checks twice, one minute apart, so a gap between two steps is not mistaken for the end.

If `/workspace/optimal_solver_64/travel_times.bin` already exists, the queue skips the travel-time build and reuses that file, so a restart after a stopped solve does not rebuild the travel times and does not need OSRM.

Before the travel-time build and before the solve, the queue logs available memory. Every heavy step runs through `run_step`. If a step exits with a status above 128, it was killed by a signal, for example signal 9 from the out-of-memory killer, which gives status 137. The queue then logs the step, the signal and the available memory, and stops. The master script passes on a signal that killed one of its solver steps as status 128 plus the signal, instead of exiting with 1. Nothing is retried, and the setup is not changed.

Start it with:

```
cd <repository> && nohup bash benchmarks/optimal_solver_64_queue.sh > /dev/null 2>&1 &
```
