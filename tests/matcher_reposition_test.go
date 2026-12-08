package tests

import (
	"strings"
	"testing"
)

// Matcher repositioning cases 57 to 64 from docs/test_specs.md. Each fixture
// ticks every 60 s from T+60, so the first tick after the T+654 dropoff at
// Coit Tower is T+660.

const kezarCar = "car_at_kezar_stadium"

// Case 57: an idle car sent to Union Square drives there, counted as idle,
// and re-sending the same target every tick changes nothing.
func TestMatcherRepositionsIdleCar(t *testing.T) {
	o := simulate(t, "matcher_reposition", "one_car_at_kezar_stadium_offline_during_return", "single_trip")
	started := o.eventsWithAction(kezarCar, "reposition_started")
	assertEquals(t, count(started), "1")
	assertEquals(t, started[0]["at"], at(660))
	assertEquals(t, started[0]["state_after"], "repositioning")
	assertEquals(t, started[0]["request_id"], "")
	assertEquals(t, started[0]["plan"], "")
	assertEquals(t, boolCell(started[0]["planned_polyline"] != ""), "true")
	arrived := o.eventsWithAction(kezarCar, "reposition_arrived")
	assertEquals(t, count(arrived), "1")
	assertEquals(t, arrived[0]["at"], at(821))
	assertEquals(t, arrived[0]["lat"], "37.787994")
	assertEquals(t, arrived[0]["lng"], "-122.407437")
	assertEquals(t, count(o.eventsWithAction(kezarCar, "plan_rejected")), "0")
	summary := o.supplySummary(kezarCar)
	assertEquals(t, summary["idle_meters"], "1608")
	assertEquals(t, summary["idle_seconds"], "360")
}

// Case 58: a return_to_origin car heading home is redirected from where it
// is, and after reaching the matcher's target its on_idle sends it home.
func TestReturnToOriginCarDrivesHomeAfterMatcherTarget(t *testing.T) {
	observedSupplies = nil
	o := simulate(t, "matcher_reposition_return_to_origin", "one_car_at_kezar_stadium", "single_trip")
	started := o.eventsWithAction(kezarCar, "reposition_started")
	assertEquals(t, count(started), "3")
	assertEquals(t, started[0]["at"], at(654)) // on_idle: home
	assertEquals(t, started[1]["at"], at(660)) // matcher: Union Square, from 60 m along
	assertEquals(t, started[1]["lat"], "37.802040")
	assertEquals(t, started[1]["odometer_meters"], "6000")
	assertEquals(t, boolCell(started[1]["driven_polyline"] != ""), "true")
	assertEquals(t, started[2]["at"], at(817)) // on_idle again: home
	arrived := o.eventsWithAction(kezarCar, "reposition_arrived")
	assertEquals(t, count(arrived), "2")
	assertEquals(t, arrived[0]["lat"], "37.787994")
	assertEquals(t, arrived[1]["at"], at(1308))
	assertEquals(t, arrived[1]["lat"], "37.767263")
	assertEquals(t, arrived[1]["lng"], "-122.456743")
	assertEquals(t, o.supplySummary(kezarCar)["idle_meters"], "6533")

	// The matcher saw the car repositioning toward Kezar Stadium at T+660.
	found := false
	for _, seen := range observedSupplies {
		if seen.at == T+660 && seen.view.SupplyID == kezarCar {
			found = true
			assertEquals(t, seen.view.State, "repositioning")
			assertEquals(t, boolCell(seen.view.RepositionTarget != nil && *seen.view.RepositionTarget == kezarStadium), "true")
			assertEquals(t, boolCell(seen.view.OfflineAt == nil), "true")
		}
	}
	assertEquals(t, boolCell(found), "true")
}

// Case 59: invalid repositions are rejected and change nothing: a car on a
// trip, a target that isn't a number, a plan sent with a target, two changes
// for one car, and a latitude off the globe. A valid one then starts.
func TestInvalidMatcherRepositionsAreRejected(t *testing.T) {
	o := simulate(t, "matcher_reposition_invalid", "one_car_at_kezar_stadium_offline_during_return", "single_trip")
	rejected := o.eventsWithAction(kezarCar, "plan_rejected")
	assertEquals(t, count(rejected), "5")
	for i, offset := range []int{120, 660, 720, 780, 840} {
		assertEquals(t, rejected[i]["at"], at(offset))
	}
	assertEquals(t, rejected[0]["state_after"], "on_trip")
	assertEquals(t, rejected[1]["state_after"], "idle")
	assertEquals(t, o.trip("kezar_stadium_to_coit_tower")["dropoff_at"], at(654))
	started := o.eventsWithAction(kezarCar, "reposition_started")
	assertEquals(t, count(started), "1")
	assertEquals(t, started[0]["at"], at(900))
}

// Case 60: a driver behavior that declines leaves the car standing still.
func TestDriverDeclinesMatcherReposition(t *testing.T) {
	o := simulate(t, "matcher_reposition_declined", "one_car_at_kezar_stadium_offline_during_return", "single_trip")
	declined := o.eventsWithAction(kezarCar, "plan_declined")
	assertEquals(t, count(declined), "1")
	assertEquals(t, declined[0]["at"], at(660))
	assertEquals(t, declined[0]["state_after"], "idle")
	assertEquals(t, count(o.eventsWithAction(kezarCar, "reposition_started")), "0")
	assertEquals(t, o.supplySummary(kezarCar)["idle_meters"], "0")
}

// Case 61: a driver behavior that overrides drives to its own target.
func TestDriverOverridesMatcherReposition(t *testing.T) {
	o := simulate(t, "matcher_reposition_overridden", "one_car_at_kezar_stadium_offline_during_return", "single_trip")
	assertEquals(t, count(o.eventsWithAction(kezarCar, "reposition_started")), "1")
	arrived := o.eventsWithAction(kezarCar, "reposition_arrived")
	assertEquals(t, count(arrived), "1")
	assertEquals(t, arrived[0]["lat"], "37.795490")
	assertEquals(t, arrived[0]["lng"], "-122.393680")
}

// Case 62: when the router can't reach the matcher's target, the car logs
// reposition_rejected and keeps driving home as before.
func TestUnroutableMatcherRepositionKeepsEarlierReposition(t *testing.T) {
	o := simulate(t, "matcher_reposition_router_failure", "one_car_at_kezar_stadium", "single_trip")
	rejected := o.eventsWithAction(kezarCar, "reposition_rejected")
	assertEquals(t, count(rejected), "1")
	assertEquals(t, rejected[0]["at"], at(660))
	assertEquals(t, rejected[0]["state_after"], "repositioning")
	arrived := o.eventsWithAction(kezarCar, "reposition_arrived")
	assertEquals(t, count(arrived), "1")
	assertEquals(t, arrived[0]["at"], at(1248))
	assertEquals(t, arrived[0]["lat"], "37.767263")
	assertEquals(t, o.supplySummary(kezarCar)["idle_meters"], "5940")
}

// Case 63: a request assigned mid matcher reposition ends it where the car is.
func TestCarIsAssignedMidMatcherReposition(t *testing.T) {
	o := simulate(t, "matcher_reposition_to_kezar", "one_car_at_kezar_stadium", "second_trip_requested_mid_return")
	assertEquals(t, o.eventsWithAction(kezarCar, "reposition_started")[0]["at"], at(660))
	planUpdated := o.eventsWithAction(kezarCar, "plan_updated")[1]
	assertEquals(t, planUpdated["at"], at(954))
	assertEquals(t, planUpdated["state_after"], "en_route")
	assertEquals(t, planUpdated["odometer_meters"], "8880")
	assertEquals(t, count(o.eventsWithAction(kezarCar, "reposition_arrived")), "0")
	assertEquals(t, o.trip("coit_tower_to_ferry_building")["pickup_distance_meters"], "2940")
	assertEquals(t, o.supplySummary(kezarCar)["idle_meters"], "2940")
}

// Case 64: offline_at during a matcher reposition takes the car offline
// where it is, and the matcher saw offline_at in the supply view.
func TestCarGoesOfflineDuringMatcherReposition(t *testing.T) {
	observedSupplies = nil
	o := simulate(t, "matcher_reposition_to_kezar", "one_car_at_kezar_stadium_offline_during_return", "single_trip")
	events := o.events(kezarCar)
	last := events[len(events)-1]
	assertEquals(t, last["action"], "offline")
	assertEquals(t, last["at"], at(954))
	assertEquals(t, last["odometer_meters"], "8880")
	assertEquals(t, count(o.eventsWithAction(kezarCar, "reposition_arrived")), "0")
	assertEquals(t, o.supplySummary(kezarCar)["idle_meters"], "2940")
	// The reposition ends cleanly where the car is: the offline row is logged
	// at the interpolated position, straight after reposition_started, with
	// no reposition_arrived, idle or other row in between or after it.
	var actions []string
	for _, event := range events {
		actions = append(actions, event["action"])
	}
	assertEquals(t, strings.Join(actions[len(actions)-2:], " "), "reposition_started offline")
	assertEquals(t, last["state_after"], "offline")
	assertEquals(t, last["lat"], "37.785006")
	assertEquals(t, last["lng"], "-122.431025")
	assertEquals(t, last["planned_polyline"], "")
	found := false
	for _, seen := range observedSupplies {
		if seen.view.SupplyID == kezarCar {
			found = true
			assertEquals(t, boolCell(seen.view.OfflineAt != nil && *seen.view.OfflineAt == T+954), "true")
		}
	}
	assertEquals(t, boolCell(found), "true")
}
