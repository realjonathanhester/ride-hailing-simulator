package dispatch

import "testing"

func TestDefaultRoutingCallCostIsHighFidelity(t *testing.T) {
	cases := []struct {
		name         string
		config       string
		wantFidelity string
		wantCost     Dollars
	}{
		{name: "no config", config: "", wantFidelity: "high", wantCost: 0.001},
		{name: "partial config with neither field", config: "[dispatch]\nopen_candidate_limit = 8\n", wantFidelity: "high", wantCost: 0.001},
		{name: "explicit high", config: "[dispatch]\nfidelity = \"high\"\n", wantFidelity: "high", wantCost: 0.001},
		{name: "explicit medium", config: "[dispatch]\nfidelity = \"medium\"\n", wantFidelity: "medium", wantCost: 0.005},
		{name: "explicit routing_call_cost overrides preset", config: "[dispatch]\nfidelity = \"medium\"\nrouting_call_cost = 0.002\n", wantFidelity: "medium", wantCost: 0.002},
	}
	for _, tc := range cases {
		c, err := parseConfig([]byte(tc.config))
		if err != nil {
			t.Fatalf("%s: parseConfig: %v", tc.name, err)
		}
		if c.Fidelity != tc.wantFidelity || c.RoutingCallCost != tc.wantCost {
			t.Errorf("%s: fidelity %q, routing_call_cost %v; want %q, %v", tc.name, c.Fidelity, c.RoutingCallCost, tc.wantFidelity, tc.wantCost)
		}
	}
	d := DefaultConfig()
	if d.Fidelity != "high" || d.RoutingCallCost != 0.001 {
		t.Errorf("DefaultConfig: fidelity %q, routing_call_cost %v; want high, 0.001", d.Fidelity, d.RoutingCallCost)
	}
	for preset, want := range map[string]float64{"low": 0.05, "medium": 0.005, "high": 0.001, "exact": 0} {
		if got := fidelityCosts[preset]; got != want {
			t.Errorf("preset %s: routing_call_cost %v, want %v", preset, got, want)
		}
	}
}
