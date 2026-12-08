package dispatch

import (
	"bytes"
	"crypto/sha256"
	"encoding/csv"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// Repositioning unit tests (docs/test_specs.md, Repositioning). Demand at
// Coit Tower comes from requests already assigned to a busy car that frees
// up long after supply_soon_seconds, so no request is open and no router is
// needed; the matcher has seen them, so they count as trailing arrivals.

var repositionOn = []byte("[dispatch]\nreposition_enabled = true\n")

func busyCarWithCoitDemand(now int64, riders int) (model.SupplyView, []model.RequestView) {
	car := model.SupplyView{SupplyID: "car_busy_at_kezar_stadium", Location: kezarStadium, State: model.StateEnRoute, NumAvailableSeats: 4}
	var requests []model.RequestView
	for i := 0; i < riders; i++ {
		id := "coit_tower_rider_" + strconv.Itoa(i)
		car.Plan = append(car.Plan,
			model.Waypoint{RequestID: id, Type: model.Pickup, Location: coitTower, EtaAt: now + 3000, NumRequestedSeats: 1},
			model.Waypoint{RequestID: id, Type: model.Dropoff, Location: ferryBuilding, EtaAt: now + 4000, NumRequestedSeats: 1})
		requests = append(requests, assignedRequest(id, coitTower, ferryBuilding, now-60, car.SupplyID))
	}
	return car, requests
}

// coitDemandInput is two riders' demand at Coit Tower and the given cars.
func coitDemandInput(now int64, riders int, cars ...model.SupplyView) model.MatchInput {
	busy, requests := busyCarWithCoitDemand(now, riders)
	return model.MatchInput{Now: now, Trigger: model.TriggerRequest, Settings: testSettings(), Supplies: append(cars, busy), Requests: requests}
}

func repositionsIn(changes []model.PlanChange) map[string]model.Location {
	out := map[string]model.Location{}
	for _, c := range changes {
		if c.Reposition != nil {
			out[c.SupplyID] = *c.Reposition
		}
	}
	return out
}

// Repositioning is off by default and opt-in. The default config writes no
// reposition outputs and keeps the pre-repositioning config hash, and an
// explicit reposition_enabled = true still sends the idle car.
func TestRepositioningIsOffByDefaultAndExplicitOnOptsIn(t *testing.T) {
	in := coitDemandInput(T+600, 2, idleCar("car_at_union_square", unionSquare))
	defaults := DefaultConfig()
	if defaults.RepositionEnabled || defaults.RepositionWaitSavedSeconds != 600 {
		t.Fatalf("default reposition settings: enabled %v, wait saved %v; want off, 600", defaults.RepositionEnabled, defaults.RepositionWaitSavedSeconds)
	}
	if got := repositionsIn(initMatcher(t, nil, in).Match(in)); len(got) != 0 {
		t.Fatalf("default config: want no reposition, got %v", got)
	}
	// Explicit opt-in: the strategy still runs with its tuned defaults.
	optIn := []byte("[dispatch]\nreposition_enabled = true\n")
	if got := repositionsIn(initMatcher(t, optIn, in).Match(in)); len(got) != 1 {
		t.Fatalf("explicit reposition_enabled = true: want the idle car repositioned, got %v", got)
	}
	summaryOf := func(config []byte) model.MatcherSummary {
		t.Helper()
		m := initMatcher(t, config, in)
		m.Match(in)
		summary, err := m.Summary()
		if err != nil {
			t.Fatal(err)
		}
		return summary
	}
	var configFile string
	hasRepositionFile := false
	check := func(summary model.MatcherSummary) {
		configFile, hasRepositionFile = "", false
		for _, f := range summary.Files {
			if f.Name == ConfigFile {
				configFile = string(f.Data)
			}
			if f.Name == RepositionDecisionsFile {
				hasRepositionFile = true
			}
		}
	}
	on := summaryOf(optIn)
	check(on)
	if !strings.Contains(strings.ReplaceAll(configFile, " ", ""), `"reposition_wait_saved_seconds":600`) {
		t.Errorf("%s with repositioning on should record the reposition settings:\n%s", ConfigFile, configFile)
	}
	if !hasRepositionFile || on.Fields["reposition_decisions"] == "" {
		t.Error("repositioning on should write reposition_decisions.csv and count it in matcher_summary.json")
	}
	explicitOff := []byte("[dispatch]\nreposition_enabled = false\nreposition_zone_meters = 900\n")
	off := summaryOf(explicitOff)
	check(off)
	if strings.Contains(configFile, "reposition") || hasRepositionFile {
		t.Errorf("repositioning off should leave no trace in the matcher outputs:\n%s", configFile)
	}
	if _, ok := off.Fields["reposition_decisions"]; ok {
		t.Error("matcher_summary.json counts reposition decisions with repositioning off")
	}
	// An explicitly off config hashes as before repositioning existed: the
	// JSON of the config without any reposition field.
	offConfig, err := parseConfig(explicitOff)
	if err != nil {
		t.Fatal(err)
	}
	old, err := json.Marshal(configFields(offConfig))
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(old)
	if off.ConfigSHA256 != hex.EncodeToString(sum[:]) {
		t.Errorf("explicit off hash %s, want the pre-repositioning hash %s", off.ConfigSHA256, hex.EncodeToString(sum[:]))
	}
	if on.ConfigSHA256 == off.ConfigSHA256 {
		t.Error("repositioning on must change the config hash")
	}
}

func TestIdleCarIsSentToUndersuppliedZone(t *testing.T) {
	in := coitDemandInput(T+600, 2, idleCar("car_at_union_square", unionSquare))
	m := initMatcher(t, repositionOn, in)
	got := repositionsIn(m.Match(in))
	if target, ok := got["car_at_union_square"]; !ok || target != coitTower {
		t.Fatalf("want car_at_union_square sent to Coit Tower, got %v", got)
	}
	summary, err := m.Summary()
	if err != nil {
		t.Fatal(err)
	}
	if summary.Fields["reposition_decisions"] != "1" {
		t.Errorf("reposition_decisions = %q, want 1", summary.Fields["reposition_decisions"])
	}
	rows := repositionRows(t, summary)
	if len(rows) != 1 || rows[0]["supply_id"] != "car_at_union_square" || rows[0]["target_gap"] != "2.000000" {
		t.Fatalf("reposition_decisions.csv = %v", rows)
	}
	if rows[0]["latest_requested_at_used"] != strconv.FormatInt(T+540, 10) {
		t.Errorf("latest_requested_at_used = %s, want T+540", rows[0]["latest_requested_at_used"])
	}
}

func TestInboundCarsFillTheGap(t *testing.T) {
	t.Run("second idle car stays once the first fills the gap", func(t *testing.T) {
		in := coitDemandInput(T+600, 1, idleCar("car_a_at_union_square", unionSquare), idleCar("car_b_at_union_square", unionSquare))
		got := repositionsIn(initMatcher(t, repositionOn, in).Match(in))
		if _, ok := got["car_a_at_union_square"]; !ok || len(got) != 1 {
			t.Fatalf("want only car_a sent, got %v", got)
		}
	})
	t.Run("a car already repositioning there counts as supply", func(t *testing.T) {
		inbound := model.SupplyView{SupplyID: "car_inbound", Location: ferryBuilding, State: model.StateRepositioning, NumAvailableSeats: 4, RepositionTarget: &coitTower}
		in := coitDemandInput(T+600, 1, idleCar("car_at_union_square", unionSquare), inbound)
		if got := repositionsIn(initMatcher(t, repositionOn, in).Match(in)); len(got) != 0 {
			t.Fatalf("want no reposition, got %v", got)
		}
	})
	t.Run("a repositioning car is not sent again", func(t *testing.T) {
		elsewhere := model.SupplyView{SupplyID: "car_heading_to_ferry_building", Location: unionSquare, State: model.StateRepositioning, NumAvailableSeats: 4, RepositionTarget: &ferryBuilding}
		in := coitDemandInput(T+600, 2, elsewhere)
		if got := repositionsIn(initMatcher(t, repositionOn, in).Match(in)); len(got) != 0 {
			t.Fatalf("want no reposition, got %v", got)
		}
	})
}

// The strategy never sends a reposition for a car it assigns, moves a
// request to, or takes a request from in the same call, and never emits two
// changes for one car; the simulator's rejection is only a safety net.
func TestNoRepositionForCarChangedInTheSameCall(t *testing.T) {
	check := func(t *testing.T, changes []model.PlanChange) {
		t.Helper()
		seen := map[string]int{}
		planned := map[string]bool{}
		for _, c := range changes {
			seen[c.SupplyID]++
			if c.Reposition == nil {
				planned[c.SupplyID] = true
			} else if len(c.Plan) > 0 {
				t.Errorf("%s: a reposition with a plan", c.SupplyID)
			}
		}
		for id, n := range seen {
			if n > 1 {
				t.Errorf("%s has %d changes", id, n)
			}
		}
		for id := range repositionsIn(changes) {
			if planned[id] {
				t.Errorf("%s was both planned and repositioned", id)
			}
		}
	}
	t.Run("assigned", func(t *testing.T) {
		router := newFakeRouter(t).straightLine(unionSquare, coitTower, ferryBuilding, kezarStadium)
		in := coitDemandInput(T+600, 2, idleCar("car_at_union_square", unionSquare))
		in.Router = router
		in.Requests = append(in.Requests, openRequest("coit_tower_open", coitTower, ferryBuilding, T+600))
		changes := initMatcher(t, repositionOn, in).Match(in)
		if assignedTo(changes, "coit_tower_open") != "car_at_union_square" {
			t.Fatalf("want the open request assigned to car_at_union_square, got %v", changes)
		}
		if len(repositionsIn(changes)) != 0 {
			t.Fatalf("the assigned car was also repositioned: %v", changes)
		}
		check(t, changes)
	})
	t.Run("forward dispatch and reassignment", func(t *testing.T) {
		router := newFakeRouter(t).straightLine(kezarStadium, coitTower, ferryBuilding, unionSquare, paintedLadies)
		in := typicalForwardDispatchInput(router)
		changes := initMatcher(t, repositionOn, in).Match(in)
		check(t, changes)
		in.Trigger = model.TriggerBatchTick
		check(t, initMatcher(t, repositionOn, in).Match(in))
	})
}

func TestRepositionLimits(t *testing.T) {
	soon := T + 600 + 300
	cases := []struct {
		name    string
		setting string
		value   string
		car     model.SupplyView
	}{
		{"max distance", "reposition_max_meters", "1000", idleCar("car_at_union_square", unionSquare)},
		{"max time", "reposition_max_seconds", "100", idleCar("car_at_union_square", unionSquare)},
		{"minimum gap", "reposition_min_gap_requests", "3", idleCar("car_at_union_square", unionSquare)},
		{"hysteresis", "reposition_hysteresis_dollars", "5.0", idleCar("car_at_union_square", unionSquare)},
		{"nobody complies", "reposition_compliance", "0.0", idleCar("car_at_union_square", unionSquare)},
		{"minimum idle time on first sight", "reposition_min_idle_seconds", "60", idleCar("car_at_union_square", unionSquare)},
		{"offline_at ignored", "", "", func() model.SupplyView {
			car := idleCar("car_at_union_square", unionSquare)
			car.OfflineAt = &soon
			return car
		}()},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			in := coitDemandInput(T+600, 2, tc.car)
			config := repositionOn
			if tc.setting != "" {
				config = withSetting(repositionOn, tc.setting, tc.value)
			}
			got := repositionsIn(initMatcher(t, config, in).Match(in))
			if tc.name == "offline_at ignored" {
				// A real platform doesn't know a driver's offline_at: the car moves anyway.
				if len(got) != 1 {
					t.Fatalf("want the car repositioned despite offline_at 300 s away, got %v", got)
				}
				return
			}
			if len(got) != 0 {
				t.Fatalf("want no reposition, got %v", got)
			}
		})
	}
	if _, err := parseConfig([]byte("[dispatch]\nreposition_offline_buffer_seconds = 300\n")); err == nil {
		t.Error("reposition_offline_buffer_seconds should be an unknown setting")
	}
	t.Run("cooldown after the reposition ends", func(t *testing.T) {
		in := coitDemandInput(T+600, 2, idleCar("car_at_union_square", unionSquare))
		m := initMatcher(t, repositionOn, in)
		if len(repositionsIn(m.Match(in))) != 1 {
			t.Fatal("want the first reposition")
		}
		// At T+700 the car was interrupted and stands idle at Union Square again.
		later := coitDemandInput(T+700, 2, idleCar("car_at_union_square", unionSquare))
		if got := repositionsIn(m.Match(later)); len(got) != 0 {
			t.Fatalf("within the cooldown: got %v", got)
		}
		after := coitDemandInput(T+1000, 2, idleCar("car_at_union_square", unionSquare))
		if got := repositionsIn(m.Match(after)); len(got) != 1 {
			t.Fatalf("after the 300 s cooldown: want a reposition, got %v", got)
		}
	})
	t.Run("compliance is deterministic by supply_id", func(t *testing.T) {
		var cars []model.SupplyView
		for i := 0; i < 40; i++ {
			cars = append(cars, idleCar(fmt.Sprintf("car_%02d_at_union_square", i), unionSquare))
		}
		in := coitDemandInput(T+600, 60, cars...)
		config := withSetting(repositionOn, "reposition_compliance", "0.5")
		first := repositionsIn(initMatcher(t, config, in).Match(in))
		second := repositionsIn(initMatcher(t, config, in).Match(in))
		if len(first) < 10 || len(first) > 30 {
			t.Errorf("compliance 0.5 sent %d of 40 cars", len(first))
		}
		if fmt.Sprint(first) != fmt.Sprint(second) {
			t.Error("the same cars must comply on every run")
		}
	})
}

func repositionRows(t *testing.T, summary model.MatcherSummary) []map[string]string {
	t.Helper()
	for _, f := range summary.Files {
		if f.Name != RepositionDecisionsFile {
			continue
		}
		records, err := csv.NewReader(bytes.NewReader(f.Data)).ReadAll()
		if err != nil {
			t.Fatal(err)
		}
		var rows []map[string]string
		for _, record := range records[1:] {
			row := map[string]string{}
			for i, column := range records[0] {
				row[column] = record[i]
			}
			rows = append(rows, row)
		}
		return rows
	}
	t.Fatalf("no %s", RepositionDecisionsFile)
	return nil
}
