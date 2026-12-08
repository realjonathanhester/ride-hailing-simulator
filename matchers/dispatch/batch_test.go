package dispatch

import (
	"encoding/csv"
	"errors"
	"math"
	"math/rand"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// Batch assignment tests (docs/test_specs.md, Batch assignment).

// randomProblem is a random batch problem of up to 6 requests and 6 cars.
// Some pairs have no edge, and some edges are infeasible. Bounds are at most
// the exact costs.
type randomProblem struct {
	rows, columns int
	edges         []*batchEdge
	exact         map[*batchEdge]float64
}

func newRandomProblem(random *rand.Rand) randomProblem {
	p := randomProblem{rows: random.Intn(7), columns: random.Intn(7), exact: map[*batchEdge]float64{}}
	for i := 0; i < p.rows; i++ {
		for j := 0; j < p.columns; j++ {
			if random.Float64() < 0.25 {
				continue // no candidate for this pair
			}
			// Integer-valued costs make ties common.
			exact := float64(random.Intn(10))
			e := &batchEdge{Row: i, Column: j, Cost: exact - float64(random.Intn(int(exact)+1)), Infeasible: random.Float64() < 0.15}
			p.exact[e] = exact
			p.edges = append(p.edges, e)
		}
	}
	return p
}

// bruteForce returns the most assigned rows and, among assignments with
// that many, the lowest total cost.
func bruteForce(rows, columns int, edges []*batchEdge) (int, float64) {
	cost := map[[2]int]float64{}
	for _, e := range edges {
		if !e.Infeasible {
			cost[[2]int{e.Row, e.Column}] = e.Cost
		}
	}
	bestCount, bestCost := -1, math.Inf(1)
	used := make([]bool, columns)
	var walk func(row, count int, total float64)
	walk = func(row, count int, total float64) {
		if row == rows {
			if count > bestCount || (count == bestCount && total < bestCost) {
				bestCount, bestCost = count, total
			}
			return
		}
		walk(row+1, count, total) // leave this row unassigned
		for j := 0; j < columns; j++ {
			if c, ok := cost[[2]int{row, j}]; ok && !used[j] {
				used[j] = true
				walk(row+1, count+1, total+c)
				used[j] = false
			}
		}
	}
	walk(0, 0, 0)
	return bestCount, bestCost
}

// checkAssignment verifies that an assignment is valid and returns its
// assigned count and total cost.
func checkAssignment(t *testing.T, rows, columns int, edges []*batchEdge, assigned []int) (int, float64) {
	t.Helper()
	if len(assigned) != rows {
		t.Fatalf("assignment has %d rows, want %d", len(assigned), rows)
	}
	seen := map[int]bool{}
	count, total := 0, 0.0
	for row, column := range assigned {
		if column < 0 {
			continue
		}
		if column >= columns || seen[column] {
			t.Fatalf("assignment %v uses column %d twice or out of range", assigned, column)
		}
		seen[column] = true
		var edge *batchEdge
		for _, e := range edges {
			if e.Row == row && e.Column == column {
				edge = e
			}
		}
		if edge == nil || edge.Infeasible {
			t.Fatalf("assignment %v uses a missing or infeasible edge (row %d, column %d)", assigned, row, column)
		}
		count++
		total += edge.Cost
	}
	return count, total
}

func TestSolveAssignmentMatchesBruteForceOnRandomInstances(t *testing.T) {
	random := rand.New(rand.NewSource(20261207))
	for trial := 0; trial < 3000; trial++ {
		p := newRandomProblem(random)
		assigned := solveAssignment(p.rows, p.columns, p.edges)
		count, total := checkAssignment(t, p.rows, p.columns, p.edges, assigned)
		wantCount, wantTotal := bruteForce(p.rows, p.columns, p.edges)
		if p.rows == 0 {
			wantCount, wantTotal = 0, 0
		}
		if count != wantCount || math.Abs(total-wantTotal) > 1e-9 {
			t.Fatalf("trial %d (%dx%d): solver assigned %d rows at %v, brute force %d at %v", trial, p.rows, p.columns, count, total, wantCount, wantTotal)
		}
		again := solveAssignment(p.rows, p.columns, p.edges)
		for i := range again {
			if again[i] != assigned[i] {
				t.Fatalf("trial %d: solver is not deterministic: %v then %v", trial, assigned, again)
			}
		}
	}
}

// A dummy column must never win over a feasible car, even an expensive one:
// assigning more requests comes first.
func TestSolveAssignmentPrefersAssigningMoreRequestsOverLowerCost(t *testing.T) {
	edges := []*batchEdge{{Row: 0, Column: 0, Cost: 1}, {Row: 1, Column: 0, Cost: 1}, {Row: 1, Column: 1, Cost: 1000}}
	assigned := solveAssignment(2, 2, edges)
	if assigned[0] != 0 || assigned[1] != 1 {
		t.Fatalf("assignment %v, want [0 1]", assigned)
	}
	if got := solveAssignment(1, 1, []*batchEdge{{Row: 0, Column: 0, Cost: 5, Infeasible: true}}); got[0] != -1 {
		t.Fatalf("an infeasible edge was used: %v", got)
	}
}

// On equal costs the lower column (car ID) and lower row (request ID) win.
func TestSolveAssignmentBreaksTiesByRequestAndCarOrder(t *testing.T) {
	var edges []*batchEdge
	for i := 0; i < 3; i++ {
		for j := 0; j < 3; j++ {
			edges = append(edges, &batchEdge{Row: i, Column: j, Cost: 2})
		}
	}
	if got := solveAssignment(3, 3, edges); got[0] != 0 || got[1] != 1 || got[2] != 2 {
		t.Fatalf("tied assignment %v, want [0 1 2]", got)
	}
	if got := solveAssignment(1, 3, edges[:3]); got[0] != 0 {
		t.Fatalf("one request, three tied cars: got column %d, want 0", got[0])
	}
}

// exactSettle settles an edge at its exact cost from the problem.
func exactSettle(p randomProblem, settled *int) func(*batchEdge) {
	return func(e *batchEdge) {
		e.Cost, e.Settled, e.Exact = p.exact[e], true, true
		*settled++
	}
}

func TestGatedAssignmentEndsWithEveryChosenEdgeExactAndEqualsAllExactSolve(t *testing.T) {
	random := rand.New(rand.NewSource(7))
	for trial := 0; trial < 2000; trial++ {
		p := newRandomProblem(random)
		settled := 0
		assigned, solves, err := gatedAssignment(p.rows, p.columns, p.edges, exactSettle(p, &settled), len(p.edges)+1)
		if err != nil {
			t.Fatalf("trial %d: %v", trial, err)
		}
		if solves > len(p.edges)+1 {
			t.Fatalf("trial %d: %d solves for %d edges", trial, solves, len(p.edges))
		}
		for row, column := range assigned {
			for _, e := range p.edges {
				if column >= 0 && e.Row == row && e.Column == column && !e.Exact {
					t.Fatalf("trial %d: chosen edge (row %d, column %d) is not exact", trial, row, column)
				}
			}
		}
		count, total := checkAssignment(t, p.rows, p.columns, p.edges, assigned)
		// The same problem with every edge exact from the start.
		var exact []*batchEdge
		for _, e := range p.edges {
			exact = append(exact, &batchEdge{Row: e.Row, Column: e.Column, Cost: p.exact[e], Infeasible: e.Infeasible})
		}
		wantCount, wantTotal := checkAssignment(t, p.rows, p.columns, exact, solveAssignment(p.rows, p.columns, exact))
		if count != wantCount || math.Abs(total-wantTotal) > 1e-9 {
			t.Fatalf("trial %d: gated %d rows at %v, all-exact %d at %v", trial, count, total, wantCount, wantTotal)
		}
		if settled > len(p.edges) {
			t.Fatalf("trial %d: settled %d times for %d edges", trial, settled, len(p.edges))
		}
	}
}

func TestGatedAssignmentFailsClearlyAtTheSolveCap(t *testing.T) {
	edges := []*batchEdge{{Row: 0, Column: 0, Cost: 1}, {Row: 0, Column: 1, Cost: 2}}
	settle := func(e *batchEdge) { e.Cost, e.Settled, e.Exact = e.Cost+5, true, true }
	_, _, err := gatedAssignment(1, 2, edges, settle, 1)
	if err == nil || !strings.Contains(err.Error(), "unsettled chosen edges after 1 solves (cap 1)") {
		t.Fatalf("want the solve-cap error, got %v", err)
	}
	// A settle that does nothing is caught too, not looped on.
	edges = []*batchEdge{{Row: 0, Column: 0, Cost: 1}}
	if _, _, err := gatedAssignment(1, 1, edges, func(*batchEdge) {}, 10); err == nil || !strings.Contains(err.Error(), "left edge") {
		t.Fatalf("want the unsettled-edge error, got %v", err)
	}
}

// competingRequestsInput is two open requests and two idle cars where the
// older request's nearest car is the only near car of the younger one.
// Sequential assignment gives the older request the Union Square car and
// sends the Painted Ladies car to the Ferry Building; the joint solve swaps
// them for a lower total.
func competingRequestsInput(router model.Router, trigger string) model.MatchInput {
	settings := testSettings()
	interval := int64(10)
	settings.BatchMatchingIntervalSeconds = &interval
	return model.MatchInput{
		Now: T + 10, Trigger: trigger, Settings: settings, Router: router,
		Supplies: []model.SupplyView{idleCar("car_at_painted_ladies", paintedLadies), idleCar("car_at_union_square", unionSquare)},
		Requests: []model.RequestView{
			openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+1),
			openRequest("ferry_building_to_coit_tower", ferryBuilding, coitTower, T+2),
		},
	}
}

var batchExact = []byte("[dispatch]\nfidelity = \"exact\"\nbatch_assignment_enabled = true\n")
var sequentialExact = []byte("[dispatch]\nfidelity = \"exact\"\n")

func TestBatchAssignmentLowersTotalCostOverSequentialOnATick(t *testing.T) {
	points := []model.Location{paintedLadies, unionSquare, coitTower, ferryBuilding}
	sequential := competingRequestsInput(newFakeRouter(t).straightLine(points...), model.TriggerBatchTick)
	changes := initMatcher(t, sequentialExact, sequential).Match(sequential)
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_union_square" {
		t.Fatalf("sequential: older request went to %q, want car_at_union_square", got)
	}
	batch := competingRequestsInput(newFakeRouter(t).straightLine(points...), model.TriggerBatchTick)
	m := initMatcher(t, batchExact, batch)
	changes = m.Match(batch)
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_painted_ladies" {
		t.Fatalf("batch: older request went to %q, want car_at_painted_ladies", got)
	}
	if got := assignedTo(changes, "ferry_building_to_coit_tower"); got != "car_at_union_square" {
		t.Fatalf("batch: younger request went to %q, want car_at_union_square", got)
	}
	summary, err := m.Summary()
	if err != nil {
		t.Fatal(err)
	}
	if summary.Fields["batch_ticks"] != "1" || summary.Fields["batch_requests"] != "2" || summary.Fields["batch_largest_requests"] != "2" {
		t.Fatalf("batch summary fields %v", summary.Fields)
	}
	for _, id := range []string{"coit_tower_to_ferry_building", "ferry_building_to_coit_tower"} {
		row := decisionFor(t, summary, id)
		if row["trigger"] != model.TriggerBatchTick || row["fidelity_of_choice"] != "2" {
			t.Fatalf("decision row for %s: %v", id, row)
		}
	}
}

func TestBatchAssignmentOnlyObservesBetweenTicks(t *testing.T) {
	points := []model.Location{paintedLadies, unionSquare, coitTower, ferryBuilding}
	for _, trigger := range []string{model.TriggerRequest, model.TriggerSupplyOnline, model.TriggerSupplyOffline} {
		router := newFakeRouter(t).straightLine(points...)
		in := competingRequestsInput(router, trigger)
		if changes := initMatcher(t, batchExact, in).Match(in); len(changes) != 0 || router.calls() != 0 {
			t.Fatalf("%s call with batching on: %d changes and %d router calls, want none", trigger, len(changes), router.calls())
		}
	}
}

func TestBatchAssignmentNeedsTheCoreBatchInterval(t *testing.T) {
	err := New().Init(model.MatchInit{Settings: testSettings(), Config: batchExact})
	if err == nil || !strings.Contains(err.Error(), "batch_matching_interval_seconds") {
		t.Fatalf("want an error naming batch_matching_interval_seconds, got %v", err)
	}
}

// Batching off, whether the key is absent or false, keeps the config hash
// and JSON of the defaults; on adds the key to both.
func TestBatchAssignmentOffKeepsTheConfigHash(t *testing.T) {
	const defaultHash = "41233c592311e11485945162d8862ccf9c75937c8528a50ef8a109f3709909be"
	off, err := parseConfig([]byte("[dispatch]\nbatch_assignment_enabled = false\n"))
	if err != nil {
		t.Fatal(err)
	}
	if DefaultConfig().BatchAssignmentEnabled || DefaultConfig().sha256() != defaultHash || off.sha256() != defaultHash {
		t.Fatalf("batching off changed the default config hash: default %s, explicit off %s", DefaultConfig().sha256(), off.sha256())
	}
	on, err := parseConfig([]byte("[dispatch]\nbatch_assignment_enabled = true\n"))
	if err != nil {
		t.Fatal(err)
	}
	if on.sha256() == defaultHash || !strings.HasSuffix(string(on.canonicalJSON()), `,"batch_assignment_enabled":true}`) {
		t.Fatalf("batching on: JSON %s", on.canonicalJSON())
	}
}

// Through the simulator: requests are first assigned only on 10 s ticks
// from the first requested_at, and batch_ticks.csv is written.
func TestBatchAssignmentSmokeAssignsOnTicks(t *testing.T) {
	output := t.TempDir()
	_, err := runner.RunFiles(filepath.Join("testdata", "smoke", "batch_settings.toml"), runner.Paths{
		Requests: filepath.Join("testdata", "smoke", "requests.csv"), Supply: filepath.Join("testdata", "smoke", "supply.csv"), OutputDirectory: output,
	})
	if err != nil {
		t.Fatal(err)
	}
	file, err := os.Open(filepath.Join(output, runner.TripsFile))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	rows, err := csv.NewReader(file).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	column := map[string]int{}
	for i, name := range rows[0] {
		column[name] = i
	}
	want := map[string]string{"kezar_stadium_to_coit_tower": "1767225670", "coit_tower_to_ferry_building": "1767225720"}
	for _, row := range rows[1:] {
		if got := row[column["first_assigned_at"]]; got != want[row[0]] {
			t.Errorf("%s first_assigned_at = %s, want %s", row[0], got, want[row[0]])
		}
		if row[column["status"]] != "completed" {
			t.Errorf("%s status %s", row[0], row[column["status"]])
		}
	}
	if _, err := os.Stat(filepath.Join(output, BatchTicksFile)); err != nil {
		t.Errorf("no %s: %v", BatchTicksFile, err)
	}
}

// On a tick the joint solve runs first, then reassignment over the cars it
// left, then repositioning: the open request takes the idle Coit Tower car,
// so the forward-dispatched request stays on the Kezar car, and the car the
// solve used gets no reposition. The same input on a supply_online call does
// nothing, because reassignment waits for the tick too.
func TestBatchTickSolvesThenReassignsThenRepositions(t *testing.T) {
	config := withSetting(withSetting(readConfig(t, "base_dispatch.toml"), "batch_assignment_enabled", "true"), "reposition_enabled", "true")
	input := func(trigger string) (model.MatchInput, *fakeRouter) {
		router := newFakeRouter(t).straightLine(coitTower, ferryBuilding, paintedLadies, unionSquare, kezarStadium)
		in := forwardDispatchedInput(router, idleCar("car_at_coit_tower", coitTower))
		in.Trigger = trigger
		interval := int64(10)
		in.Settings.BatchMatchingIntervalSeconds = &interval
		in.Requests = append(in.Requests, openRequest("coit_tower_open", coitTower, ferryBuilding, T+310))
		return in, router
	}
	in, _ := input(model.TriggerBatchTick)
	changes := initMatcher(t, config, in).Match(in)
	if got := assignedTo(changes, "coit_tower_open"); got != "car_at_coit_tower" {
		t.Fatalf("open request assigned to %q, want car_at_coit_tower; changes %+v", got, changes)
	}
	if changeFor(changes, "car_at_kezar_stadium") != nil {
		t.Fatalf("the forward-dispatched request moved: %+v", changes)
	}
	if len(repositionsIn(changes)) != 0 {
		t.Fatalf("a car was repositioned on the tick it was assigned: %+v", changes)
	}
	in, router := input(model.TriggerSupplyOnline)
	if changes := initMatcher(t, config, in).Match(in); len(changes) != 0 || router.calls() != 0 {
		t.Fatalf("supply_online with batching on: %+v and %d router calls, want none", changes, router.calls())
	}
}

// A request that arrives between ticks, long after the first trip is over
// and with no deadline, must still be assigned on the next tick. Before the
// core fix, batch ticks stopped once only ticks were left in the queue and
// the late request stayed `requested` forever.
func TestBatchAssignmentAssignsARequestThatArrivesBetweenTicks(t *testing.T) {
	output := t.TempDir()
	_, err := runner.RunFiles(filepath.Join("testdata", "smoke", "batch_settings.toml"), runner.Paths{
		Requests: filepath.Join("testdata", "smoke", "requests_late_request.csv"), Supply: filepath.Join("testdata", "smoke", "supply.csv"), OutputDirectory: output,
	})
	if err != nil {
		t.Fatal(err)
	}
	file, err := os.Open(filepath.Join(output, runner.TripsFile))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	rows, err := csv.NewReader(file).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	column := map[string]int{}
	for i, name := range rows[0] {
		column[name] = i
	}
	found := false
	for _, row := range rows[1:] {
		if row[0] != "late_request" {
			continue
		}
		found = true
		if row[column["status"]] != "completed" || row[column["first_assigned_at"]] != "1767275670" {
			t.Errorf("late_request: status %s, first_assigned_at %q; want completed, assigned at the next tick 1767275670", row[column["status"]], row[column["first_assigned_at"]])
		}
	}
	if !found {
		t.Fatal("no late_request row in trips.csv")
	}
}

// Match can't return an error, so a gating-loop failure is recorded and
// reported by Summary, which makes the runner fail the run. The tick assigns
// nothing and doesn't panic.
func TestBatchAssignmentReportsAGatingFailureThroughSummary(t *testing.T) {
	original := runGatedAssignment
	runGatedAssignment = func(rows, columns int, edges []*batchEdge, settle func(*batchEdge), maxSolves int) ([]int, int, error) {
		return nil, maxSolves, errors.New("dispatch: batch assignment still had unsettled chosen edges after 3 solves (cap 3)")
	}
	defer func() { runGatedAssignment = original }()

	points := []model.Location{paintedLadies, unionSquare, coitTower, ferryBuilding}
	in := competingRequestsInput(newFakeRouter(t).straightLine(points...), model.TriggerBatchTick)
	m := initMatcher(t, batchExact, in)
	if changes := m.Match(in); len(changes) != 0 {
		t.Fatalf("a failed solve assigned requests: %+v", changes)
	}
	if _, err := m.Summary(); err == nil || !strings.Contains(err.Error(), "unsettled chosen edges") {
		t.Fatalf("Summary error = %v, want the gating-loop failure", err)
	}
}
