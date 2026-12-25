#!/bin/bash
# Queue for the offline optimal solver on the saved 64 requests/min replicate 0
# OSRM run. It waits until no 256 requests/min pipeline process, no simulator
# run and no other optimal-solver run is alive, then builds the travel-time
# table, runs solve A and solve B, evaluates and checks the results, all at low
# priority. It writes under /workspace/optimal_solver_64.
#
# Start it (after review) with:
#   nohup bash benchmarks/optimal_solver_64_queue.sh > /dev/null 2>&1 &
set -u

REPO=$(cd "$(dirname "$0")/.." && pwd)
OUT=/workspace/optimal_solver_64
PIPELINE=/workspace/density_256_requests_per_minute
REQUESTS=/workspace/rate_ladder_plan/ladder_run/ladder/multiple_7.68_replicate_0/requests.csv
CELL=/workspace/rate_ladder_plan/ladder_run/cells/rate_64_replicate_0
SUPPLY=$CELL/multiple_7.68_replicate_0/k_1532/supply_ramped.csv
SETTINGS=$CELL/osrm_settings.toml
CELL_CACHE=$CELL/osrm_cache_private.jsonl
SHARED_CACHE=/workspace/fwdfix/osrm_cache_austin.jsonl

mkdir -p "$OUT"
LOG=$OUT/queue.log
log() { echo "$(date '+%F %T %Z') $*" >> "$LOG"; }

# own_processes lists the process that runs the busy check and all of its
# ancestors, so the busy check never counts the queue itself, the shell that
# started it, or nohup. Each ancestor's command line can name this script or
# its directory. It starts from BASHPID, not $$, because machine_busy runs
# busy_processes inside $(...), a subshell whose command line is still this
# script. $$ is the main script even in a subshell, so starting from $$ left
# that subshell out and the queue always saw itself as busy.
own_processes() {
  local pid=$BASHPID
  while [ -n "$pid" ] && [ "$pid" != "0" ] && [ -r "/proc/$pid/stat" ]; do
    echo "$pid"
    pid=$(sed 's/^.*) //' "/proc/$pid/stat" | awk '{print $2}')
  done
}

# busy_processes prints one line per process that makes the machine busy:
# - a 256 requests/min pipeline driver script or job runner;
# - any process whose arguments name the pipeline directory;
# - any running simulator, a process whose program name starts with "rhs" and
#   whose arguments include "run";
# - another optimal-solver run: another queue script, the solver binary, or
#   the master script.
# It reads /proc directly instead of pgrep, so no helper process of the check
# can match its own pattern.
busy_processes() {
  local own pid cmd exe name base arg is_run
  own=" $(own_processes | tr '\n' ' ')"
  for dir in /proc/[0-9]*; do
    pid=${dir#/proc/}
    case "$own" in *" $pid "*) continue ;; esac
    cmd=$( { tr "\0" " " < "$dir/cmdline"; } 2>/dev/null) || continue
    [ -n "$cmd" ] || continue
    if [[ "$cmd" =~ pipeline_after_searches\.sh|run_jobs_256\.py|batch_searches\.sh|fixed_supply_256\.py ]]; then
      echo "$pid pipeline: $cmd"; continue
    fi
    if [[ "$cmd" == *density_256_requests_per_minute* ]]; then
      echo "$pid pipeline directory: $cmd"; continue
    fi
    if [[ "$cmd" =~ optimal_solver_64_queue\.sh|rhs-optimal|optimal_solver_64_master\.py ]]; then
      echo "$pid optimal solver: $cmd"; continue
    fi
    exe=$(readlink "$dir/exe" 2>/dev/null)
    is_run=0
    while IFS= read -r -d '' arg; do
      [ "$arg" = "run" ] && is_run=1
    done 2>/dev/null < "$dir/cmdline"
    if [ "$is_run" = 1 ]; then
      base=$(basename "${exe:-unknown}")
      name=$(basename "$({ tr '\0' '\n' < "$dir/cmdline"; } 2>/dev/null | head -1)")
      if [[ "$base" == rhs* || "$name" == rhs* ]]; then
        echo "$pid simulator run: $cmd"; continue
      fi
    fi
  done
}

machine_busy() { [ -n "$(busy_processes)" ]; }

log "queue started; waiting until no 256 pipeline process, simulator run or other optimal-solver run is alive"
while true; do
  if ! machine_busy; then
    # Check twice, a minute apart, so a gap between two steps is not mistaken
    # for the end.
    sleep 60
    if ! machine_busy; then
      break
    fi
  fi
  sleep 60
done
log "machine free; shared cache sha256 before: $(sha256sum "$SHARED_CACHE" | cut -d' ' -f1)"

available_memory() { awk '/^MemAvailable:/ {printf "%.1f GiB", $2/1048576}' /proc/meminfo; }

# run_step runs one heavy step at low priority. If the step is killed by a
# signal, for example by the out-of-memory killer, the log records it and the
# queue stops. Nothing is retried and the setup is not changed.
run_step() {
  local name=$1; shift
  nice -n 19 "$@" >> "$LOG" 2>&1
  local status=$?
  if [ "$status" -gt 128 ]; then
    log "$name was killed by signal $((status - 128)) (exit status $status); stopping without retry; available memory $(available_memory)"
    exit 1
  fi
  if [ "$status" -ne 0 ]; then
    log "$name failed with exit status $status; stopping"
    exit 1
  fi
}

BIN=$OUT/rhs-optimal
(cd "$REPO" && nice -n 19 go build -o "$BIN" ./cmd/rhs-optimal) >> "$LOG" 2>&1 || { log "build failed"; exit 1; }

TRAVEL=$OUT/travel_times.bin
if [ ! -f "$TRAVEL" ]; then
  PRIVATE=$OUT/osrm_cache_optimal_solver_$(date +%Y%m%d_%H%M%S).jsonl
  # The travel-time build of December 24, 2026 stopped on an OSRM timeout and
  # left a partial private cache. If it is still there, read it as an extra
  # seed cache, next to the cell cache, so the costs it holds are read from it.
  # The travel command only reads seed caches. The restart still writes its
  # own new private cache.
  SEEDS=$CELL_CACHE
  PARTIAL_CACHE=$OUT/osrm_cache_optimal_solver_20261224_033345.jsonl
  if [ -f "$PARTIAL_CACHE" ]; then
    SEEDS=$SEEDS,$PARTIAL_CACHE
  fi
  log "travel-time build start; available memory $(available_memory); private cache $PRIVATE; seed caches $SEEDS"
  run_step "travel-time build" "$BIN" travel -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" \
    -seed-caches "$SEEDS" -private-cache "$PRIVATE" -output "$TRAVEL"
  log "travel-time build done"
fi

log "solve start; available memory $(available_memory)"
run_step "solve" python3 "$REPO/benchmarks/optimal_solver_64_master.py" --binary "$BIN" --requests "$REQUESTS" --supply "$SUPPLY" \
  --settings "$SETTINGS" --travel "$TRAVEL" --output "$OUT/results" --work "$OUT/work"
log "solve done"

for part in a b; do
  run_step "evaluate $part" "$BIN" evaluate -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" -travel "$TRAVEL" \
    -solution "$OUT/results/solution_$part.json" -output "$OUT/results" -name "solve_$part"
done
run_step "check a" "$BIN" check -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" -travel "$TRAVEL" \
  -solution "$OUT/results/solution_a.json" -assignments "$OUT/results/solve_a_assignments.csv" -metrics "$OUT/results/solve_a_metrics.json"
run_step "check b" "$BIN" check -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" -travel "$TRAVEL" \
  -solution "$OUT/results/solution_b.json" -assignments "$OUT/results/solve_b_assignments.csv" -metrics "$OUT/results/solve_b_metrics.json" -require-p90

run_step "report" python3 "$REPO/benchmarks/optimal_solver_64_report.py" --results "$OUT/results" --output "$OUT/results/comparison.csv"
log "shared cache sha256 after: $(sha256sum "$SHARED_CACHE" | cut -d' ' -f1)"
log "queue finished"
touch "$OUT/queue_finished"
