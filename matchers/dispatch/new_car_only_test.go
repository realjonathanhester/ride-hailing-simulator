package dispatch

import (
	"reflect"
	"strings"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// reassignment_mode = "new_car_only": on supply_online an assigned request is
// compared only with the car that just came online (MatchInput.TriggerSupplyID),
// by the same cost rule, hysteresis and tie-breaks as re_decide_all. Open
// requests and batch_tick are unchanged. All inputs build on
// forwardDispatchedInput: coit_tower_to_ferry_building is assigned to the
// Kezar car (pickup eta T+594) at now = T+320.

const (
	newCar   = "car_new"
	otherCar = "car_other_idle"
)

func modeConfig(t *testing.T, mode string, settings ...string) []byte {
	t.Helper()
	config := readConfig(t, "base_dispatch.toml")
	if mode != "" {
		config = withSetting(config, "reassignment_mode", `"`+mode+`"`)
	}
	for i := 0; i+1 < len(settings); i += 2 {
		config = withSetting(config, settings[i], settings[i+1])
	}
	return config
}

// newCarInput is the assigned request with a car that just came online at
// newCarAt, and optionally another idle car at otherAt that did not just
// come online.
func newCarInput(t *testing.T, newCarAt model.Location, otherAt *model.Location) (model.MatchInput, *fakeRouter) {
	t.Helper()
	router := newFakeRouter(t).straightLine(coitTower, ferryBuilding, paintedLadies, unionSquare, kezarStadium)
	in := forwardDispatchedInput(router, idleCar(newCar, newCarAt))
	in.TriggerSupplyID = newCar
	in.Router = router
	if otherAt != nil {
		in.Supplies = append(in.Supplies, idleCar(otherCar, *otherAt))
	}
	return in, router
}

func runMode(t *testing.T, mode string, in model.MatchInput, settings ...string) ([]model.PlanChange, *Matcher) {
	t.Helper()
	m := initMatcher(t, modeConfig(t, mode, settings...), in)
	return m.Match(in), m
}

func TestNewCarOnlyMovesAnAssignedRequestToTheNewCarOnly(t *testing.T) {
	in, _ := newCarInput(t, coitTower, nil)
	changes, _ := runMode(t, ReassignmentNewCarOnly, in)
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != newCar {
		t.Fatalf("assigned to %q, want %s; changes %+v", got, newCar, changes)
	}
	kezar := changeFor(changes, "car_at_kezar_stadium")
	if kezar == nil || len(kezar.Plan) != 1 || kezar.Plan[0].RequestID != "kezar_stadium_to_coit_tower" {
		t.Fatalf("the Kezar car should keep only its own dropoff, got %+v", kezar)
	}
}

func TestNewCarOnlyStaysWhenTheNewCarIsWorse(t *testing.T) {
	// The Union Square car is 1608 m from the pickup: no improvement (see
	// TestReassignmentCheckWithoutImprovementCostsNothing).
	in, router := newCarInput(t, unionSquare, nil)
	changes, m := runMode(t, ReassignmentNewCarOnly, in)
	if len(changes) != 0 || router.calls() != 0 || len(m.report.rows) != 0 {
		t.Fatalf("want no change, no routing and no decision, got %+v, %d calls, %d decisions", changes, router.calls(), len(m.report.rows))
	}
}

func TestNewCarOnlyIgnoresAnotherBetterCarThatIsNotNew(t *testing.T) {
	in, _ := newCarInput(t, unionSquare, &coitTower)
	all, _ := runMode(t, ReassignmentReDecideAll, in)
	if got := assignedTo(all, "coit_tower_to_ferry_building"); got != otherCar {
		t.Fatalf("control: re_decide_all assigned to %q, want %s", got, otherCar)
	}
	only, m := runMode(t, ReassignmentNewCarOnly, in)
	if len(only) != 0 || len(m.report.rows) != 0 {
		t.Fatalf("new_car_only moved the request to a car that did not just come online: %+v", only)
	}
}

// The hysteresis is added to every move, so a new car that is better by less
// than it does not win, and one that is better by more does.
func TestNewCarOnlyNeedsTheImprovementToBeatTheHysteresis(t *testing.T) {
	in, _ := newCarInput(t, coitTower, nil)
	changes, _ := runMode(t, ReassignmentNewCarOnly, in, "reassignment_hysteresis_dollars", "100.0")
	if len(changes) != 0 {
		t.Fatalf("with a $100 hysteresis the request moved: %+v", changes)
	}
	changes, _ = runMode(t, ReassignmentNewCarOnly, in, "reassignment_hysteresis_dollars", "0.0")
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != newCar {
		t.Fatalf("with no hysteresis assigned to %q, want %s", got, newCar)
	}
}

// Two assigned requests with the same pickup compete for one new car. They
// are decided oldest first, so the older takes it; the car is then used this
// cycle, so the younger has no candidate and stays.
func TestNewCarOnlyGivesTheNewCarToTheOlderAssignedRequest(t *testing.T) {
	in, _ := newCarInput(t, coitTower, nil)
	second := onTripCar("car_b", paintedLadies, "painted_ladies_to_coit_tower", coitTower, T+594)
	second.Plan = append(second.Plan,
		model.Waypoint{RequestID: "coit_tower_second", Type: model.Pickup, Location: coitTower, EtaAt: T + 594, NumRequestedSeats: 1},
		model.Waypoint{RequestID: "coit_tower_second", Type: model.Dropoff, Location: ferryBuilding, EtaAt: T + 725, NumRequestedSeats: 1})
	request := openRequest("coit_tower_second", coitTower, ferryBuilding, T+265)
	assignedAt := T + 265
	request.Status, request.SupplyID, request.AssignedAt = model.StatusAssigned, "car_b", &assignedAt
	in.Supplies = append(in.Supplies, second)
	in.Requests = append(in.Requests, request)
	changes, _ := runMode(t, ReassignmentNewCarOnly, in)
	if got := assignedTo(changes, "coit_tower_to_ferry_building"); got != newCar {
		t.Fatalf("older request assigned to %q, want %s; changes %+v", got, newCar, changes)
	}
	if got := assignedTo(changes, "coit_tower_second"); got != "" {
		t.Fatalf("younger request moved to %q; the new car was already used; changes %+v", got, changes)
	}
}

// Open requests are decided against every car, as in re_decide_all; the new
// car does not have to be the one they take.
func TestNewCarOnlyDecidesOpenRequestsAgainstAllCars(t *testing.T) {
	build := func() model.MatchInput {
		in, _ := newCarInput(t, unionSquare, &coitTower)
		in.Supplies = append(in.Supplies, idleCar("car_other_idle_2", coitTower))
		in.Requests = append(in.Requests, openRequest("coit_tower_open", coitTower, ferryBuilding, T+310))
		return in
	}
	only, _ := runMode(t, ReassignmentNewCarOnly, build())
	all, _ := runMode(t, ReassignmentReDecideAll, build())
	if got := assignedTo(all, "coit_tower_to_ferry_building"); got != "car_other_idle_2" {
		t.Fatalf("control: re_decide_all moved the assigned request to %q, want car_other_idle_2; changes %+v", got, all)
	}
	if got := assignedTo(only, "coit_tower_open"); got != otherCar {
		t.Fatalf("open request assigned to %q, want %s (not the new car); changes %+v", got, otherCar, only)
	}
	if got := assignedTo(only, "coit_tower_to_ferry_building"); got != "" {
		t.Fatalf("the assigned request moved to %q; changes %+v", got, only)
	}
}

// batch_tick is unchanged by the mode (TriggerSupplyID is ignored there), with
// batching off and on.
func TestNewCarOnlyLeavesBatchTicksUnchanged(t *testing.T) {
	for _, batching := range []bool{false, true} {
		build := func() model.MatchInput {
			in, _ := newCarInput(t, unionSquare, &coitTower)
			in.Trigger = model.TriggerBatchTick
			in.TriggerSupplyID = newCar // set on purpose: a tick must ignore it
			interval := int64(10)
			in.Settings.BatchMatchingIntervalSeconds = &interval
			in.Requests = append(in.Requests, openRequest("coit_tower_open", unionSquare, ferryBuilding, T+310))
			return in
		}
		extra := []string{}
		if batching {
			extra = []string{"batch_assignment_enabled", "true"}
		}
		all, _ := runMode(t, ReassignmentReDecideAll, build(), extra...)
		only, _ := runMode(t, ReassignmentNewCarOnly, build(), extra...)
		if len(all) == 0 || !reflect.DeepEqual(all, only) {
			t.Fatalf("batching %v: batch_tick changes differ between modes:\nre_decide_all %+v\nnew_car_only  %+v", batching, all, only)
		}
		if got := assignedTo(only, "coit_tower_to_ferry_building"); got != otherCar {
			t.Fatalf("batching %v: the assigned request went to %q, want %s (every car is considered on a tick)", batching, got, otherCar)
		}
	}
}

// A core that leaves TriggerSupplyID empty gets re_decide_all; reassignment
// off wins over the mode.
func TestNewCarOnlyFallbacks(t *testing.T) {
	in, _ := newCarInput(t, unionSquare, &coitTower)
	in.TriggerSupplyID = ""
	all, _ := runMode(t, ReassignmentReDecideAll, in)
	only, _ := runMode(t, ReassignmentNewCarOnly, in)
	if len(all) == 0 || !reflect.DeepEqual(all, only) {
		t.Fatalf("empty TriggerSupplyID: new_car_only %+v differs from re_decide_all %+v", only, all)
	}
	in, _ = newCarInput(t, coitTower, &coitTower)
	in.Settings.ReassignmentEnabled = false
	if changes, _ := runMode(t, ReassignmentNewCarOnly, in); len(changes) != 0 {
		t.Fatalf("reassignment off: %+v", changes)
	}
}

// The default mode is not in the canonical JSON, so the config hash of every
// existing run is unchanged; the other mode is, at the end.
func TestReassignmentModeConfigAndHash(t *testing.T) {
	const defaultHash = "41233c592311e11485945162d8862ccf9c75937c8528a50ef8a109f3709909be"
	def := DefaultConfig()
	explicit, err := parseConfig([]byte("[dispatch]\nreassignment_mode = \"re_decide_all\"\n"))
	if err != nil {
		t.Fatal(err)
	}
	if def.ReassignmentMode != ReassignmentReDecideAll || def.sha256() != defaultHash || explicit.sha256() != defaultHash ||
		strings.Contains(string(def.canonicalJSON()), "reassignment_mode") {
		t.Fatalf("the default mode changed the config hash or JSON: %s", def.canonicalJSON())
	}
	only, err := parseConfig([]byte("[dispatch]\nreassignment_mode = \"new_car_only\"\n"))
	if err != nil {
		t.Fatal(err)
	}
	if only.sha256() == defaultHash || !strings.HasSuffix(string(only.canonicalJSON()), `,"reassignment_mode":"new_car_only"}`) {
		t.Fatalf("new_car_only should end the config JSON: %s", only.canonicalJSON())
	}
	if _, err := parseConfig([]byte("[dispatch]\nreassignment_mode = \"everyone\"\n")); err == nil || !strings.Contains(err.Error(), "reassignment_mode") {
		t.Fatalf("want an error naming reassignment_mode, got %v", err)
	}
}
