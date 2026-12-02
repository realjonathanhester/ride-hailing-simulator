package dispatch

import (
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// The core cancels a rider at requested_at + max_request_to_pickup even while
// the driver is still dwelling at the pickup, so a driver must arrive at least
// pickup_dwell_seconds before that deadline.
func TestPickupArrivalDeadlineIncludesPickupDwell(t *testing.T) {
	const (
		maxRequestToPickup = 1200
		pickupDwell        = 30
		arrivalDeadline    = maxRequestToPickup - pickupDwell
	)
	cases := []struct {
		name        string
		arrivalWait int64
		wantAssign  bool
	}{
		{name: "arrives with dwell to spare", arrivalWait: arrivalDeadline, wantAssign: true},
		{name: "arrives one second inside the dwell window", arrivalWait: arrivalDeadline + 1, wantAssign: false},
		{name: "arrives just before the deadline", arrivalWait: maxRequestToPickup - 9, wantAssign: false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			router := newFakeRouter(t).straightLine(paintedLadies, unionSquare, ferryBuilding)
			router.set(paintedLadies, unionSquare, tc.arrivalWait, 9000)
			settings := testSettings()
			limit := int64(maxRequestToPickup)
			settings.MaxRequestToPickupSeconds = &limit
			settings.PickupDwellSeconds = pickupDwell
			in := model.MatchInput{
				Now: T, Trigger: model.TriggerRequest, Settings: settings, Router: router,
				Supplies: []model.SupplyView{idleCar("car_at_painted_ladies", paintedLadies)},
				Requests: []model.RequestView{openRequest("union_square_to_ferry_building", unionSquare, ferryBuilding, T)},
			}
			// A detour factor above 1 makes the tier-1 estimate dearer than the bound,
			// so the matcher routes the leg and chooses on the exact arrival time.
			config := withSetting(readConfig(t, "base_dispatch.toml"), "estimate_detour_factor", "1.5")
			changes := initMatcher(t, config, in).Match(in)
			got := assignedTo(changes, "union_square_to_ferry_building")
			if tc.wantAssign && got != "car_at_painted_ladies" {
				t.Fatalf("arrival %d s after the request: assigned to %q, want car_at_painted_ladies", tc.arrivalWait, got)
			}
			if !tc.wantAssign && got != "" {
				t.Fatalf("arrival %d s after the request lands inside the %d s dwell window but was assigned to %q", tc.arrivalWait, pickupDwell, got)
			}
		})
	}
}
