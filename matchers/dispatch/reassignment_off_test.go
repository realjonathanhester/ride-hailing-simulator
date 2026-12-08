package dispatch

import (
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// With reassignment_enabled = false the matcher decides only open (requested)
// requests, whatever triggered the cycle (matchers/dispatch/dispatch.go, the
// reassign gate in Match). These tests pin that with the forward-dispatched
// request of forwardDispatchedInput (assigned to the Kezar car, an idle car
// now sits at its pickup) and, in the control rows, show the same input does
// re-decide it when reassignment is on, so the checks can fail.

const (
	forwardDispatchedRequest = "coit_tower_to_ferry_building"
	openRequestID            = "coit_tower_open"
)

// reassignmentInput is the forward-dispatched input on the given trigger with
// the given reassignment setting, plus the batch interval a tick needs.
func reassignmentInput(t *testing.T, trigger string, reassignment bool, withOpenRequest bool) (model.MatchInput, *fakeRouter) {
	t.Helper()
	router := newFakeRouter(t).straightLine(coitTower, ferryBuilding, paintedLadies, unionSquare, kezarStadium)
	in := forwardDispatchedInput(router, idleCar("car_at_coit_tower", coitTower))
	in.Trigger = trigger
	in.Settings.ReassignmentEnabled = reassignment
	interval := int64(10)
	in.Settings.BatchMatchingIntervalSeconds = &interval
	if withOpenRequest {
		// A second idle car at the pickup, so that with reassignment on both requests have a car to take.
		in.Supplies = append(in.Supplies, idleCar("car_at_coit_tower_2", coitTower))
		in.Requests = append(in.Requests, openRequest(openRequestID, coitTower, ferryBuilding, T+310))
	}
	return in, router
}

func reassignmentConfig(t *testing.T, batching bool) []byte {
	if batching {
		return withSetting(readConfig(t, "base_dispatch.toml"), "batch_assignment_enabled", "true")
	}
	return readConfig(t, "base_dispatch.toml")
}

func decidedRequests(m *Matcher) map[string]int {
	counts := map[string]int{}
	for _, row := range m.report.rows {
		counts[row.requestID]++
	}
	return counts
}

func TestReassignmentOffNeverRedecidesAssignedRequests(t *testing.T) {
	for _, trigger := range []string{model.TriggerSupplyOnline, model.TriggerBatchTick} {
		batching := trigger == model.TriggerBatchTick
		t.Run(trigger+"/only assigned request", func(t *testing.T) {
			// Off: nothing to decide, so no plan change, no decision and no routing,
			// although the idle car at the pickup would take the request over.
			in, router := reassignmentInput(t, trigger, false, false)
			m := initMatcher(t, reassignmentConfig(t, batching), in)
			if changes := m.Match(in); len(changes) != 0 {
				t.Fatalf("reassignment off: want no plan change, got %+v", changes)
			}
			if len(m.report.rows) != 0 || router.calls() != 0 {
				t.Fatalf("reassignment off: %d decisions and %d router calls, want none", len(m.report.rows), router.calls())
			}
			// Control: on, the request is decided again and moves to the idle car.
			in, _ = reassignmentInput(t, trigger, true, false)
			m = initMatcher(t, reassignmentConfig(t, batching), in)
			changes := m.Match(in)
			if got := assignedTo(changes, forwardDispatchedRequest); got != "car_at_coit_tower" {
				t.Fatalf("reassignment on: assigned to %q, want car_at_coit_tower; changes %+v", got, changes)
			}
			if decidedRequests(m)[forwardDispatchedRequest] != 1 {
				t.Fatalf("reassignment on: decisions %v, want one for %s", decidedRequests(m), forwardDispatchedRequest)
			}
		})
		t.Run(trigger+"/with an open request", func(t *testing.T) {
			// Off: only the open request is decided and takes the idle car; the
			// assigned request and its Kezar car are untouched.
			in, _ := reassignmentInput(t, trigger, false, true)
			m := initMatcher(t, reassignmentConfig(t, batching), in)
			changes := m.Match(in)
			if got := assignedTo(changes, openRequestID); got != "car_at_coit_tower" && got != "car_at_coit_tower_2" {
				t.Fatalf("reassignment off: open request assigned to %q, want an idle Coit Tower car; changes %+v", got, changes)
			}
			if changeFor(changes, "car_at_kezar_stadium") != nil || assignedTo(changes, forwardDispatchedRequest) != "" {
				t.Fatalf("reassignment off: the assigned request was touched: %+v", changes)
			}
			if len(changes) != 1 {
				t.Fatalf("reassignment off: %d plan changes, want 1 (the open request): %+v", len(changes), changes)
			}
			counts := decidedRequests(m)
			if counts[openRequestID] != 1 || counts[forwardDispatchedRequest] != 0 || len(m.report.rows) != 1 {
				t.Fatalf("reassignment off: decisions %v, want exactly one, for %s", counts, openRequestID)
			}
			// Control: on, the assigned request is decided as well (after the open one) and moves to the other idle car.
			in, _ = reassignmentInput(t, trigger, true, true)
			m = initMatcher(t, reassignmentConfig(t, batching), in)
			changes = m.Match(in)
			counts = decidedRequests(m)
			if got := assignedTo(changes, forwardDispatchedRequest); got == "" || got == "car_at_kezar_stadium" {
				t.Fatalf("reassignment on: %s stayed on %q, want it moved to an idle car; changes %+v", forwardDispatchedRequest, got, changes)
			}
			if counts[openRequestID] != 1 || counts[forwardDispatchedRequest] != 1 || len(m.report.rows) != 2 {
				t.Fatalf("reassignment on: decisions %v, want one each for %s and %s", counts, openRequestID, forwardDispatchedRequest)
			}
		})
	}
}

// The request trigger never re-decided assigned requests, with or without
// reassignment; only supply_online and batch_tick do.
func TestReassignmentOffMatchesRequestTriggerBehaviour(t *testing.T) {
	in, _ := reassignmentInput(t, model.TriggerRequest, true, false)
	m := initMatcher(t, reassignmentConfig(t, false), in)
	if changes := m.Match(in); len(changes) != 0 || len(m.report.rows) != 0 {
		t.Fatalf("request trigger with reassignment on: %d changes, %d decisions, want none", len(changes), len(m.report.rows))
	}
}
