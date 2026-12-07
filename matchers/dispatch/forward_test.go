package dispatch

import (
	"reflect"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

func TestForwardDispatchWinsWhenSupplyIsScarce(t *testing.T) {
	router := newFakeRouter(t).straightLine(unionSquare, coitTower)
	changes := match(t, "base_dispatch.toml", typicalForwardDispatchInput(router))
	if len(changes) != 1 || changes[0].SupplyID != "car_at_kezar_stadium" {
		t.Fatalf("want one change for car_at_kezar_stadium, got %+v", changes)
	}
	plan := changes[0].Plan
	coit := coitTower
	want := []model.Stop{
		{RequestID: "kezar_stadium_to_coit_tower", Type: model.Dropoff, Location: &coit},
		{RequestID: "coit_tower_to_ferry_building", Type: model.Pickup},
		{RequestID: "coit_tower_to_ferry_building", Type: model.Dropoff},
	}
	if !reflect.DeepEqual(plan, want) {
		t.Fatalf("plan %+v, want %+v", plan, want)
	}
}

func TestExtraWaitCapBlocksForwardDispatch(t *testing.T) {
	router := newFakeRouter(t).straightLine(unionSquare, coitTower)
	changes := match(t, "short_forward_extra_wait.toml", typicalForwardDispatchInput(router))
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_union_square" {
		t.Fatalf("assigned to %q, want car_at_union_square", got)
	}
}

func TestForwardDispatchEligibility(t *testing.T) {
	const requestID = "coit_tower_to_ferry_building"
	busy := func() model.SupplyView {
		return onTripCar("car_at_kezar_stadium", paintedLadies, "kezar_stadium_to_coit_tower", coitTower, T+594)
	}
	queued := openRequest("union_square_to_kezar_stadium", unionSquare, kezarStadium, T+200)
	queued.Status, queued.SupplyID = model.StatusAssigned, "car_at_kezar_stadium"
	queuedToCoit := openRequest("union_square_to_coit_tower", unionSquare, coitTower, T+200)
	queuedToCoit.Status, queuedToCoit.SupplyID = model.StatusAssigned, "car_at_kezar_stadium"
	cases := []struct {
		name     string
		car      func() model.SupplyView
		extra    []model.RequestView
		handoffs bool
	}{
		{name: "car is going_offline", car: func() model.SupplyView {
			s := busy()
			s.State = model.StateGoingOffline
			return s
		}},
		{name: "plan ends in a pickup", extra: []model.RequestView{queued}, car: func() model.SupplyView {
			s := busy()
			s.State = model.StateEnRoute
			s.SeatsInUse = 0
			s.Plan = []model.Waypoint{{RequestID: queued.RequestID, Type: model.Pickup, Location: coitTower, EtaAt: T + 594, NumRequestedSeats: 1}}
			return s
		}},
		{name: "plan holds a handoff stop", handoffs: true, car: func() model.SupplyView {
			// The rider aboard is dropped at Coit Tower short of their
			// destination; with handoffs on the matcher leaves the plan alone.
			return busy()
		}},
		{name: "queued requests reach forward_dispatch_max_chain", extra: []model.RequestView{queuedToCoit}, car: func() model.SupplyView {
			s := busy()
			s.Plan = append(s.Plan,
				model.Waypoint{RequestID: queuedToCoit.RequestID, Type: model.Pickup, Location: unionSquare, EtaAt: T + 755, NumRequestedSeats: 1},
				model.Waypoint{RequestID: queuedToCoit.RequestID, Type: model.Dropoff, Location: coitTower, EtaAt: T + 916, NumRequestedSeats: 1})
			return s
		}},
		{name: "remaining time exceeds forward_dispatch_max_remaining_seconds", car: func() model.SupplyView {
			s := busy()
			s.Plan[0].EtaAt = T + 264 + 901
			return s
		}},
	}
	for _, tc := range cases {
		for _, withIdle := range []bool{true, false} {
			router := newFakeRouter(t).straightLine(unionSquare, coitTower)
			in := typicalForwardDispatchInput(router)
			in.Settings.HandoffsEnabled = tc.handoffs
			in.Supplies = []model.SupplyView{tc.car()}
			if withIdle {
				in.Supplies = append(in.Supplies, idleCar("car_at_union_square", unionSquare))
			}
			in.Requests = append(in.Requests, tc.extra...)
			changes := match(t, "base_dispatch.toml", in)
			if changeFor(changes, "car_at_kezar_stadium") != nil {
				t.Errorf("%s (idle car %v): busy car changed: %+v", tc.name, withIdle, changes)
			}
			want := ""
			if withIdle {
				want = "car_at_union_square"
			}
			if got := assignedTo(changes, requestID); got != want {
				t.Errorf("%s (idle car %v): assigned to %q, want %q", tc.name, withIdle, got, want)
			}
		}
	}
}

func TestForwardDispatchChainLimit(t *testing.T) {
	queued := openRequest("union_square_to_coit_tower", unionSquare, coitTower, T+200)
	queued.Status, queued.SupplyID = model.StatusAssigned, "car_at_kezar_stadium"
	car := onTripCar("car_at_kezar_stadium", paintedLadies, "kezar_stadium_to_coit_tower", unionSquare, T+400)
	car.Plan = append(car.Plan,
		model.Waypoint{RequestID: queued.RequestID, Type: model.Pickup, Location: unionSquare, EtaAt: T + 400, NumRequestedSeats: 1},
		model.Waypoint{RequestID: queued.RequestID, Type: model.Dropoff, Location: coitTower, EtaAt: T + 561, NumRequestedSeats: 1})
	in := model.MatchInput{
		Now: T + 264, Trigger: model.TriggerRequest, Settings: testSettings(), Router: newFakeRouter(t),
		Supplies: []model.SupplyView{car},
		Requests: []model.RequestView{openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+264), queued},
	}
	if changes := match(t, "base_dispatch.toml", in); len(changes) != 0 {
		t.Fatalf("want no plan change, got %+v", changes)
	}
}

// An en_route car's own pickup is not a queued request, so with no
// forward-dispatched pickup behind it the car is eligible and, with no other
// car, gets the new request appended.
func TestEnRouteCarIsForwardDispatchEligible(t *testing.T) {
	car := enRouteCar("car_at_kezar_stadium", paintedLadies, "kezar_stadium_to_coit_tower", unionSquare, T+400, coitTower, T+594)
	in := model.MatchInput{
		Now: T + 264, Trigger: model.TriggerRequest, Settings: testSettings(), Router: newFakeRouter(t).straightLine(paintedLadies, unionSquare, coitTower),
		Supplies: []model.SupplyView{car},
		Requests: []model.RequestView{
			openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+264),
			assignedRequest("kezar_stadium_to_coit_tower", kezarStadium, coitTower, T+200, "car_at_kezar_stadium"),
		},
	}
	changes := match(t, "base_dispatch.toml", in)
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_kezar_stadium" {
		t.Fatalf("assigned to %q, want car_at_kezar_stadium (forward dispatch); changes %+v", got, changes)
	}
	coit, union := coitTower, unionSquare
	want := []model.Stop{
		{RequestID: "kezar_stadium_to_coit_tower", Type: model.Pickup, Location: &union},
		{RequestID: "kezar_stadium_to_coit_tower", Type: model.Dropoff, Location: &coit},
		{RequestID: "coit_tower_to_ferry_building", Type: model.Pickup},
		{RequestID: "coit_tower_to_ferry_building", Type: model.Dropoff},
	}
	if plan := changeFor(changes, "car_at_kezar_stadium").Plan; !reflect.DeepEqual(plan, want) {
		t.Fatalf("plan %+v, want %+v", plan, want)
	}
}

// A car that already holds a forward-dispatched pickup (one behind another
// rider's dropoff) is at forward_dispatch_max_chain = 1, whether it is on_trip
// or en_route to its own pickup.
func TestForwardDispatchChainLimitCountsQueuedPickupsOnly(t *testing.T) {
	const (
		carID  = "car_at_kezar_stadium"
		riderA = "kezar_stadium_to_coit_tower"
		riderB = "union_square_to_coit_tower"
	)
	onTrip := onTripCar(carID, paintedLadies, riderA, coitTower, T+594)
	onTrip.Plan = append(onTrip.Plan,
		model.Waypoint{RequestID: riderB, Type: model.Pickup, Location: unionSquare, EtaAt: T + 755, NumRequestedSeats: 1},
		model.Waypoint{RequestID: riderB, Type: model.Dropoff, Location: coitTower, EtaAt: T + 916, NumRequestedSeats: 1})
	enRoute := enRouteCar(carID, paintedLadies, riderA, paintedLadies, T+300, coitTower, T+594)
	enRoute.Plan = append(enRoute.Plan,
		model.Waypoint{RequestID: riderB, Type: model.Pickup, Location: unionSquare, EtaAt: T + 755, NumRequestedSeats: 1},
		model.Waypoint{RequestID: riderB, Type: model.Dropoff, Location: coitTower, EtaAt: T + 916, NumRequestedSeats: 1})
	for _, tc := range []struct {
		name string
		car  model.SupplyView
	}{{"on_trip [dropoff A, pickup B, dropoff B]", onTrip}, {"en_route [pickup A, dropoff A, pickup B, dropoff B]", enRoute}} {
		t.Run(tc.name, func(t *testing.T) {
			in := model.MatchInput{
				Now: T + 264, Trigger: model.TriggerRequest, Settings: testSettings(), Router: newFakeRouter(t).straightLine(paintedLadies, unionSquare, coitTower),
				Supplies: []model.SupplyView{tc.car},
				Requests: []model.RequestView{
					openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+264),
					assignedRequest(riderA, kezarStadium, coitTower, T+200, carID),
					assignedRequest(riderB, unionSquare, coitTower, T+200, carID),
				},
			}
			if changes := match(t, "base_dispatch.toml", in); len(changes) != 0 {
				t.Fatalf("want no plan change, got %+v", changes)
			}
		})
	}
}

// The en_route car is free at its last dropoff's eta_at, which the core
// computes along the whole plan (drive to the pending pickup, pickup dwell,
// drive to the dropoff). The forward wait is that remaining time plus the
// dropoff dwell plus the leg from the last dropoff to the new pickup, so the
// pending pickup is counted once, through the plan.
//
// now = T+264; pending pickup T+400, last dropoff at Coit Tower T+594; dropoff
// dwell 20 s. Forward W = (594 − 264) + 20 + 131 = 481 (leg Coit Tower to the
// Ferry Building). Using the pickup's eta_at would give 287; adding the pickup
// leg again would give more than 481.
func TestEnRouteForwardWaitUsesLastDropoffEta(t *testing.T) {
	car := enRouteCar("car_at_kezar_stadium", paintedLadies, "kezar_stadium_to_coit_tower", unionSquare, T+400, coitTower, T+594)
	settings := testSettings()
	settings.DropoffDwellSeconds = 20
	in := model.MatchInput{
		Now: T + 264, Trigger: model.TriggerRequest, Settings: settings, Router: newFakeRouter(t).straightLine(paintedLadies, unionSquare, coitTower, ferryBuilding),
		Supplies: []model.SupplyView{car},
		Requests: []model.RequestView{
			openRequest("coit_tower_to_ferry_building", ferryBuilding, unionSquare, T+264),
			assignedRequest("kezar_stadium_to_coit_tower", kezarStadium, coitTower, T+200, "car_at_kezar_stadium"),
		},
	}
	m := initMatcher(t, readConfig(t, "base_dispatch.toml"), in)
	changes := m.Match(in)
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != "car_at_kezar_stadium" {
		t.Fatalf("assigned to %q, want car_at_kezar_stadium (forward dispatch); changes %+v", got, changes)
	}
	summary, err := m.Summary()
	if err != nil {
		t.Fatal(err)
	}
	row := decisionFor(t, summary, "coit_tower_to_ferry_building")
	if row["candidate_kind"] != "forward_dispatch" {
		t.Fatalf("candidate_kind %q, want forward_dispatch", row["candidate_kind"])
	}
	if row["wait_estimate_seconds"] != "481" {
		t.Errorf("wait_estimate_seconds %q, want 481 = (594 − 264) + dropoff dwell 20 + leg 131", row["wait_estimate_seconds"])
	}
}
