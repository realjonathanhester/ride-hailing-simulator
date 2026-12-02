package dispatch

import (
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// forwardDispatchedInput has coit_tower_to_ferry_building already
// forward-dispatched to the Kezar car (pickup eta_at T+594) at now = T+320,
// on a supply_online cycle, plus one more idle car.
func forwardDispatchedInput(router model.Router, idle model.SupplyView) model.MatchInput {
	kezar := onTripCar("car_at_kezar_stadium", paintedLadies, "kezar_stadium_to_coit_tower", coitTower, T+594)
	kezar.Plan = append(kezar.Plan,
		model.Waypoint{RequestID: "coit_tower_to_ferry_building", Type: model.Pickup, Location: coitTower, EtaAt: T + 594, NumRequestedSeats: 1},
		model.Waypoint{RequestID: "coit_tower_to_ferry_building", Type: model.Dropoff, Location: ferryBuilding, EtaAt: T + 725, NumRequestedSeats: 1})
	request := openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+264)
	assignedAt := T + 264
	request.Status, request.SupplyID, request.AssignedAt = model.StatusAssigned, "car_at_kezar_stadium", &assignedAt
	return model.MatchInput{
		Now: T + 320, Trigger: model.TriggerSupplyOnline, Settings: testSettings(), Router: router,
		Supplies: []model.SupplyView{idle, kezar},
		Requests: []model.RequestView{request},
	}
}

func TestForwardDispatchedRequestMovesToNewIdleCar(t *testing.T) {
	router := newFakeRouter(t).straightLine(coitTower)
	changes := match(t, "base_dispatch.toml", forwardDispatchedInput(router, idleCar("car_at_coit_tower", coitTower)))
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_coit_tower" {
		t.Fatalf("assigned to %q, want car_at_coit_tower; changes %+v", got, changes)
	}
	kezar := changeFor(changes, "car_at_kezar_stadium")
	if kezar == nil || len(kezar.Plan) != 1 || kezar.Plan[0].RequestID != "kezar_stadium_to_coit_tower" {
		t.Fatalf("the Kezar car should keep only its own dropoff, got %+v", kezar)
	}
}

func TestLockedForwardDispatchDoesNotMove(t *testing.T) {
	router := newFakeRouter(t).straightLine(coitTower)
	if changes := match(t, "lock_forward_dispatch.toml", forwardDispatchedInput(router, idleCar("car_at_coit_tower", coitTower))); len(changes) != 0 {
		t.Fatalf("want no plan change, got %+v", changes)
	}
	if router.calls() != 0 {
		t.Fatalf("router called %d times, want 0", router.calls())
	}
}

func TestReassignmentCheckWithoutImprovementCostsNothing(t *testing.T) {
	router := newFakeRouter(t)
	// The Union Square car is 1608 m from the pickup, outside the supply
	// radius, so supply is scarce: its bound of 160 s at $20 + $24 per hour
	// ($1.96) is over J_current - h ($1.02), so no leg is worth routing.
	if changes := match(t, "base_dispatch.toml", forwardDispatchedInput(router, idleCar("car_at_union_square", unionSquare))); len(changes) != 0 {
		t.Fatalf("want no plan change, got %+v", changes)
	}
	if router.calls() != 0 {
		t.Fatalf("router called %d times, want 0", router.calls())
	}
}
