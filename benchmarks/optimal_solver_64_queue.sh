#!/bin/bash
# Queue for the offline optimal solver on the saved 64 requests/min replicate 0
# OSRM run. It waits until the 256 requests/min pipeline has finished, then
# builds the travel-time table, runs solve A and solve B, evaluates and checks
# the results, all at low priority. It writes under /workspace/optimal_solver_64.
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

# The machine is free when the pipeline wrote pipeline_finished and no process
# of the pipeline is still alive: its driver scripts, its job runner, or a
# simulator run whose arguments name the pipeline directory.
pipeline_active() {
  pgrep -f "pipeline_after_searches.sh|run_jobs_256.py|batch_searches.sh|fixed_supply_256.py" > /dev/null && return 0
  pgrep -f "density_256_requests_per_minute" | while read -r pid; do
    [ "$pid" = "$$" ] && continue
    if tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "rhs.* run "; then echo "$pid"; fi
  done | grep -q . && return 0
  return 1
}

log "queue started; waiting for $PIPELINE/pipeline_finished and no active 256 run"
while true; do
  if [ -f "$PIPELINE/pipeline_finished" ] && ! pipeline_active; then
    # Check twice, a minute apart, so a gap between two pipeline steps is not
    # mistaken for the end.
    sleep 60
    if [ -f "$PIPELINE/pipeline_finished" ] && ! pipeline_active; then
      break
    fi
  fi
  sleep 60
done
log "machine free; shared cache sha256 before: $(sha256sum "$SHARED_CACHE" | cut -d' ' -f1)"

BIN=$OUT/rhs-optimal
(cd "$REPO" && nice -n 19 go build -o "$BIN" ./cmd/rhs-optimal) >> "$LOG" 2>&1 || { log "build failed"; exit 1; }

TRAVEL=$OUT/travel_times.bin
if [ ! -f "$TRAVEL" ]; then
  PRIVATE=$OUT/osrm_cache_optimal_solver_$(date +%Y%m%d_%H%M%S).jsonl
  log "travel-time build start; private cache $PRIVATE"
  nice -n 19 "$BIN" travel -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" \
    -seed-caches "$CELL_CACHE" -private-cache "$PRIVATE" -output "$TRAVEL" >> "$LOG" 2>&1 || { log "travel-time build failed"; exit 1; }
  log "travel-time build done"
fi

log "solve start"
nice -n 19 python3 "$REPO/benchmarks/optimal_solver_64_master.py" --binary "$BIN" --requests "$REQUESTS" --supply "$SUPPLY" \
  --settings "$SETTINGS" --travel "$TRAVEL" --output "$OUT/results" --work "$OUT/work" >> "$LOG" 2>&1 || { log "solve failed"; exit 1; }
log "solve done"

for part in a b; do
  nice -n 19 "$BIN" evaluate -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" -travel "$TRAVEL" \
    -solution "$OUT/results/solution_$part.json" -output "$OUT/results" -name "solve_$part" >> "$LOG" 2>&1 || { log "evaluate $part failed"; exit 1; }
done
nice -n 19 "$BIN" check -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" -travel "$TRAVEL" \
  -solution "$OUT/results/solution_a.json" -assignments "$OUT/results/solve_a_assignments.csv" -metrics "$OUT/results/solve_a_metrics.json" >> "$LOG" 2>&1 || { log "check a failed"; exit 1; }
nice -n 19 "$BIN" check -requests "$REQUESTS" -supply "$SUPPLY" -settings "$SETTINGS" -travel "$TRAVEL" \
  -solution "$OUT/results/solution_b.json" -assignments "$OUT/results/solve_b_assignments.csv" -metrics "$OUT/results/solve_b_metrics.json" -require-p90 >> "$LOG" 2>&1 || { log "check b failed"; exit 1; }

nice -n 19 python3 "$REPO/benchmarks/optimal_solver_64_report.py" --results "$OUT/results" --output "$OUT/results/comparison.csv" >> "$LOG" 2>&1 || { log "report failed"; exit 1; }
log "shared cache sha256 after: $(sha256sum "$SHARED_CACHE" | cut -d' ' -f1)"
log "queue finished"
touch "$OUT/queue_finished"
