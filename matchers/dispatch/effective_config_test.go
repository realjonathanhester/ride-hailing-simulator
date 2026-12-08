package dispatch

import (
	"encoding/json"
	"testing"
)

func TestEffectiveConfigFillsOmittedRepositionAndBatchDefaults(t *testing.T) {
	off, err := json.Marshal(DefaultConfig())
	if err != nil {
		t.Fatal(err)
	}
	effective, err := EffectiveConfig(off)
	if err != nil {
		t.Fatal(err)
	}
	for key, want := range map[string]any{
		"reposition_enabled": false, "reposition_zone_meters": int64(1500), "reposition_wait_saved_seconds": float64(600),
		"batch_assignment_enabled": false, "fidelity": "high",
	} {
		if got := effective[key]; got != want {
			t.Errorf("%s = %#v, want %#v", key, got, want)
		}
	}
	on := DefaultConfig()
	on.RepositionEnabled = true
	onData, _ := json.Marshal(on)
	effectiveOn, err := EffectiveConfig(onData)
	if err != nil {
		t.Fatal(err)
	}
	if effectiveOn["reposition_enabled"] != true {
		t.Errorf("reposition_enabled = %#v, want true", effectiveOn["reposition_enabled"])
	}
}
