package dispatch

import "testing"

func TestIdleCarWinsWhenSupplyIsPlentiful(t *testing.T) {
	router := newFakeRouter(t).straightLine(unionSquare, coitTower)
	changes := match(t, "wide_supply_radius.toml", typicalForwardDispatchInput(router))
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_union_square" {
		t.Fatalf("assigned to %q, want car_at_union_square; changes %+v", got, changes)
	}
	if changeFor(changes, "car_at_kezar_stadium") != nil {
		t.Fatalf("busy car changed: %+v", changes)
	}
}

func TestSoonFreeNearbyCarFlipsChoiceToIdle(t *testing.T) {
	router := newFakeRouter(t).straightLine(unionSquare, coitTower)
	in := typicalForwardDispatchInput(router)
	// Frees in 200 s at the Ferry Building, 1314 m from the pickup: half an
	// open car. busy_candidate_limit = 1 keeps only the Kezar car as a
	// candidate.
	in.Supplies = append(in.Supplies, onTripCar("car_at_painted_ladies", unionSquare, "painted_ladies_to_ferry_building", ferryBuilding, T+464))
	changes := match(t, "one_busy_candidate.toml", in)
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_union_square" {
		t.Fatalf("assigned to %q, want car_at_union_square; changes %+v", got, changes)
	}

	// Without the soon-free car the same config forward-dispatches.
	in.Supplies = in.Supplies[:2]
	if got := assignedTo(match(t, "one_busy_candidate.toml", in), "coit_tower_to_ferry_building"); got != "car_at_kezar_stadium" {
		t.Fatalf("without the soon-free car assigned to %q, want car_at_kezar_stadium", got)
	}
}
