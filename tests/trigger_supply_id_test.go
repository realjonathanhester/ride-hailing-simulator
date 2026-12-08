package tests

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/matching"
	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// triggerRecorder wraps the greedy matcher and records every call's trigger
// and TriggerSupplyID.
type triggerRecorder struct{ inner model.Matcher }

type triggerCall struct{ trigger, supplyID string }

var triggerCalls []triggerCall

func (m triggerRecorder) Match(input model.MatchInput) []model.PlanChange {
	triggerCalls = append(triggerCalls, triggerCall{input.Trigger, input.TriggerSupplyID})
	return m.inner.Match(input)
}

func init() {
	err := runner.RegisterMatcher("trigger_supply_id_recorder", func() (model.Matcher, error) {
		return triggerRecorder{inner: matching.NewGreedy()}, nil
	})
	if err != nil {
		panic(err)
	}
}

func recordTriggers(t *testing.T, settingsFixture, supply string) []triggerCall {
	t.Helper()
	base, err := os.ReadFile(filepath.Join("fixtures", "settings", settingsFixture))
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "settings.toml")
	text := strings.Replace(string(base), `matching = "reference_test_matcher"`, `matching = "trigger_supply_id_recorder"`, 1)
	if err := os.WriteFile(path, []byte(text), 0o644); err != nil {
		t.Fatal(err)
	}
	triggerCalls = nil
	_, err = runner.RunFiles(path, runner.Paths{
		Supply:          filepath.Join("fixtures", "supply", supply+".csv"),
		Requests:        filepath.Join("fixtures", "demand", "single_trip.csv"),
		OutputDirectory: t.TempDir(),
	})
	if err != nil {
		t.Fatal(err)
	}
	return append([]triggerCall(nil), triggerCalls...)
}

// The core sets TriggerSupplyID to the car that came online on supply_online
// calls, and leaves it empty on request, supply_offline and batch_tick calls.
func TestCoreSetsTriggerSupplyIDOnlyOnSupplyOnline(t *testing.T) {
	seen := map[string]int{}
	check := func(calls []triggerCall) {
		for _, call := range calls {
			seen[call.trigger]++
			if call.trigger == model.TriggerSupplyOnline {
				if call.supplyID == "" {
					t.Errorf("supply_online call without TriggerSupplyID")
				}
			} else if call.supplyID != "" {
				t.Errorf("%s call has TriggerSupplyID %q, want empty", call.trigger, call.supplyID)
			}
		}
	}
	// A car comes online two minutes after the request, with batch ticks every 60 s.
	online := recordTriggers(t, "batch_every_60_seconds.toml", "ferry_building_car_then_union_square_car_online_late")
	check(online)
	found := false
	for _, call := range online {
		found = found || (call.trigger == model.TriggerSupplyOnline && call.supplyID == "car_at_union_square")
	}
	if !found {
		t.Errorf("no supply_online call for car_at_union_square in %v", online)
	}
	// A car goes offline after the request.
	check(recordTriggers(t, "base_default.toml", "one_car_at_kezar_stadium_offline_early"))
	for _, trigger := range []string{model.TriggerRequest, model.TriggerSupplyOnline, model.TriggerSupplyOffline, model.TriggerBatchTick} {
		if seen[trigger] == 0 {
			t.Errorf("no %s call was observed, so the check did not cover it (saw %v)", trigger, seen)
		}
	}
}
