package dispatch

import (
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// north returns the point meters due north of a location.
func north(l model.Location, meters float64) model.Location {
	return model.Location{Lat: l.Lat + meters/metersPerDegreeForTests, Lng: l.Lng}
}

const metersPerDegreeForTests = 111195.08

func TestBoundOnlyMakesNoRouterCalls(t *testing.T) {
	router := newFakeRouter(t)
	in := model.MatchInput{
		Now: T + 60, Trigger: model.TriggerRequest, Settings: testSettings(), Router: router,
		Supplies: []model.SupplyView{idleCar("car_at_union_square", unionSquare), idleCar("car_at_ferry_building", ferryBuilding)},
		Requests: []model.RequestView{openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+60)},
	}
	if changes := match(t, "bound_only.toml", in); len(changes) != 1 {
		t.Fatalf("want one plan change, got %+v", changes)
	}
	if router.calls() != 0 || router.elements != 0 {
		t.Fatalf("router called %d times for %d elements, want 0", router.calls(), router.elements)
	}
}

func TestRoutingCostSkipsCandidateWhenBoundGapIsSmall(t *testing.T) {
	// The first car's bound is loose: 900 m away but 100 s by road, so it is
	// exacted first and is best. The second car's bound is within the
	// $0.005 call cost of that J (small gap) or about 5 s of wait below it
	// (large gap); by road it is slower. The fixture loose_estimate_detour.toml
	// pins fidelity = "medium" ($0.005), so this is not the default cost.
	first := north(coitTower, 900)
	for _, tc := range []struct {
		name         string
		secondMeters float64
		wantElements int
	}{
		{name: "small gap", secondMeters: 1005, wantElements: 1},
		{name: "large gap", secondMeters: 950, wantElements: 2},
	} {
		second := north(coitTower, tc.secondMeters)
		router := newFakeRouter(t).set(first, coitTower, 100, 1000).set(second, coitTower, 120, 1200)
		in := model.MatchInput{
			Now: T + 60, Trigger: model.TriggerRequest, Settings: testSettings(), Router: router,
			Supplies: []model.SupplyView{idleCar("car_first", first), idleCar("car_second", second)},
			Requests: []model.RequestView{openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+60)},
		}
		changes := match(t, "loose_estimate_detour.toml", in)
		if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_first" {
			t.Errorf("%s: assigned to %q, want car_first", tc.name, got)
		}
		if router.elements != tc.wantElements {
			t.Errorf("%s: router priced %d elements, want %d", tc.name, router.elements, tc.wantElements)
		}
	}
}

func TestCacheHitIsNotCharged(t *testing.T) {
	router := newFakeRouter(t).straightLine(unionSquare, coitTower)
	in := typicalForwardDispatchInput(router)
	m := initMatcher(t, readConfig(t, "wide_supply_radius.toml"), in)
	m.Match(in)
	calls, elements := router.calls(), router.elements
	first, err := m.Summary()
	if err != nil {
		t.Fatal(err)
	}
	if elements == 0 || first.Fields["elements_charged"] == "0" {
		t.Fatalf("the first Match should charge at least one element, got %d (summary %s)", elements, first.Fields["elements_charged"])
	}
	m.Match(in)
	if router.calls() != calls || router.elements != elements {
		t.Fatalf("second Match called the router: %d calls, %d elements, want %d, %d", router.calls(), router.elements, calls, elements)
	}
	second, err := m.Summary()
	if err != nil {
		t.Fatal(err)
	}
	if second.Fields["elements_charged"] != first.Fields["elements_charged"] {
		t.Fatalf("elements_charged went from %s to %s", first.Fields["elements_charged"], second.Fields["elements_charged"])
	}
}
