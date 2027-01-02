package simulator

import (
	"math"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// legRouter returns, for every leg, a straight west-to-east road split in
// two halves: the first half is driven slowly and the second half fast, so
// the distance fraction along the leg differs from the time fraction.
type legRouter struct{}

func (legRouter) Route(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error) {
	var legs []model.Leg
	from := start
	for _, to := range waypoints {
		mid := model.Location{Lat: (from.Lat + to.Lat) / 2, Lng: (from.Lng + to.Lng) / 2}
		half := int64(1000)
		legs = append(legs, model.Leg{
			Segments: []model.Segment{
				{Polyline: []model.Location{from, mid}, DistanceMeters: half, DurationSeconds: 200},
				{Polyline: []model.Location{mid, to}, DistanceMeters: half, DurationSeconds: 50},
			},
			DistanceMeters: 2 * half, DurationSeconds: 250,
		})
		from = to
	}
	return legs, nil
}

var (
	testDepot  = model.Location{Lat: 30.20, Lng: -97.80}
	testPickup = model.Location{Lat: 30.20, Lng: -97.70}
	testDrop   = model.Location{Lat: 30.20, Lng: -97.60}
	testNext   = model.Location{Lat: 30.25, Lng: -97.60}
)

// drivingCar builds a simulator with one car driving from the depot to
// request a's pickup, starting at t=0, and moves the clock to now.
func drivingCar(t *testing.T, now int64) (*Simulator, *car) {
	t.Helper()
	s := New(model.Settings{PickupDwellSeconds: 30, DropoffDwellSeconds: 15, DefaultNumRequestedSeats: 1, DefaultNumAvailableSeats: 4}, legRouter{}, nil)
	for _, in := range []model.Request{
		{RequestID: "a", Origin: testPickup, Destination: testDrop},
		{RequestID: "b", Origin: testNext, Destination: testDrop},
	} {
		s.requests[in.RequestID] = &request{input: in, seats: 1, status: model.StatusRequested}
	}
	c := &car{input: model.Supply{SupplyID: "car"}, capacity: 4, online: true, aboard: map[string]int{},
		baseLocation: testDepot, pathStops: map[int]bool{}}
	s.cars["car"] = c
	s.carOrder = []string{"car"}
	if _, err := s.replan(c, []model.Stop{{RequestID: "a", Type: model.Pickup}, {RequestID: "a", Type: model.Dropoff}}); err != nil {
		t.Fatal(err)
	}
	s.now = now
	s.sync(c)
	return s, c
}

func liveArrival(s *Simulator, c *car) *event {
	for _, e := range s.queue {
		if e.kind == eventArrive && e.id == c.input.SupplyID && e.version == c.version {
			return e
		}
	}
	return nil
}

// A mid-leg plan_updated that appends a queued trip but leaves the first
// stop unchanged must keep the active leg: same legEndAt, same arrival.
func TestMidLegPlanUpdateKeepsActiveLeg(t *testing.T) {
	s, c := drivingCar(t, 125) // halfway by time: 125 s of 250 s
	if c.phase != phaseDriving || c.legEndAt != 250 {
		t.Fatalf("setup: phase %d legEndAt %d, want driving 250", c.phase, c.legEndAt)
	}
	endBefore, remainingBefore, etaBefore := c.legEndAt, c.legRemaining, c.stops[0].etaAt
	planned, err := s.replan(c, []model.Stop{
		{RequestID: "a", Type: model.Pickup}, {RequestID: "a", Type: model.Dropoff},
		{RequestID: "b", Type: model.Pickup}, {RequestID: "b", Type: model.Dropoff},
	})
	if err != nil {
		t.Fatal(err)
	}
	if c.legEndAt != endBefore {
		t.Errorf("legEndAt = %d after mid-leg plan_updated, want %d", c.legEndAt, endBefore)
	}
	if c.legRemaining != remainingBefore {
		t.Errorf("legRemaining = %d after mid-leg plan_updated, want %d", c.legRemaining, remainingBefore)
	}
	if c.stops[0].etaAt != etaBefore {
		t.Errorf("first stop eta = %d, want %d", c.stops[0].etaAt, etaBefore)
	}
	if arrival := liveArrival(s, c); arrival == nil || arrival.at != endBefore {
		t.Errorf("scheduled arrival = %+v, want at %d", arrival, endBefore)
	}
	// Later stops are timed from the kept arrival plus the dwell.
	if want := endBefore + 30 + 250; c.stops[1].etaAt != want {
		t.Errorf("dropoff eta = %d, want %d", c.stops[1].etaAt, want)
	}
	if want := endBefore + 30 + 250 + 15 + 250; c.stops[2].etaAt != want {
		t.Errorf("queued pickup eta = %d, want %d", c.stops[2].etaAt, want)
	}
	if len(planned) == 0 || planned[0] != c.baseLocation || planned[len(planned)-1] != testDrop {
		t.Errorf("planned route = %v, want it to start at the car %v and end at %v", planned, c.baseLocation, testDrop)
	}
	found := false
	for _, p := range planned {
		if p == testPickup {
			found = true
		}
	}
	if !found {
		t.Errorf("planned route %v does not pass the first stop %v", planned, testPickup)
	}
	// The kept leg still ends at the original arrival.
	s.now = 250
	s.sync(c)
	if c.baseLocation != testPickup {
		t.Errorf("at %d the car is at %v, want the pickup %v", s.now, c.baseLocation, testPickup)
	}
}

// A mid-leg plan_updated that changes the first stop still reroutes from
// where the car is.
func TestMidLegPlanUpdateWithNewFirstStopReroutes(t *testing.T) {
	s, c := drivingCar(t, 125)
	if _, err := s.replan(c, []model.Stop{{RequestID: "b", Type: model.Pickup}, {RequestID: "b", Type: model.Dropoff}}); err != nil {
		t.Fatal(err)
	}
	if c.legEndAt != 125+250 {
		t.Errorf("legEndAt = %d after rerouting to a new first stop, want %d", c.legEndAt, 375)
	}
	if c.stops[0].RequestID != "b" {
		t.Errorf("first stop = %s, want b", c.stops[0].RequestID)
	}
}

// profileRouter drives west to east on a straight road whose first half
// takes 200 s and second half 50 s, and reports those per-edge durations.
type profileRouter struct{ annotated bool }

func (r profileRouter) Route(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error) {
	var legs []model.Leg
	from := start
	for _, to := range waypoints {
		mid := model.Location{Lat: from.Lat, Lng: (from.Lng + to.Lng) / 2}
		segment := model.Segment{Polyline: []model.Location{from, mid, to}, DistanceMeters: 2000, DurationSeconds: 250}
		if r.annotated {
			segment.EdgeSeconds = []float64{200, 50}
			segment.EdgeMeters = []float64{1000, 1000}
		}
		legs = append(legs, model.Leg{Segments: []model.Segment{segment}, DistanceMeters: 2000, DurationSeconds: 250})
		from = to
	}
	return legs, nil
}

func profileCar(t *testing.T, annotated bool, now int64) (*Simulator, *car) {
	t.Helper()
	s := New(model.Settings{PickupDwellSeconds: 30, DropoffDwellSeconds: 15, DefaultNumRequestedSeats: 1, DefaultNumAvailableSeats: 4}, profileRouter{annotated}, nil)
	for _, in := range []model.Request{
		{RequestID: "a", Origin: testPickup, Destination: testDrop},
		{RequestID: "b", Origin: testNext, Destination: testDrop},
	} {
		s.requests[in.RequestID] = &request{input: in, seats: 1, status: model.StatusRequested}
	}
	c := &car{input: model.Supply{SupplyID: "car"}, capacity: 4, online: true, aboard: map[string]int{},
		baseLocation: testDepot, pathStops: map[int]bool{}}
	s.cars["car"] = c
	if _, err := s.replan(c, []model.Stop{{RequestID: "a", Type: model.Pickup}, {RequestID: "a", Type: model.Dropoff}}); err != nil {
		t.Fatal(err)
	}
	s.now = now
	s.sync(c)
	return s, c
}

// Halfway through a 250 s leg whose first half takes 200 s, the car is only
// 125/200 of the way along the first half, not halfway along the road as
// uniform-speed placement assumes.
func TestMidLegPositionUsesRoadDurations(t *testing.T) {
	_, timed := profileCar(t, true, 125)
	_, uniform := profileCar(t, false, 125)
	wantLng := testDepot.Lng + (testPickup.Lng-testDepot.Lng)/2*(125.0/200.0)
	if math.Abs(timed.baseLocation.Lng-wantLng) > 1e-9 {
		t.Errorf("time-based position lng = %.6f, want %.6f", timed.baseLocation.Lng, wantLng)
	}
	uniformLng := (testDepot.Lng + testPickup.Lng) / 2
	if math.Abs(uniform.baseLocation.Lng-uniformLng) > 1e-9 {
		t.Errorf("uniform position lng = %.6f, want %.6f", uniform.baseLocation.Lng, uniformLng)
	}
	if math.Abs(timed.baseLocation.Lng-uniform.baseLocation.Lng) < 1e-6 {
		t.Errorf("time-based and uniform placement agree at %.6f; the road speeds were ignored", timed.baseLocation.Lng)
	}
	// 625 m of the 1000 m slow half.
	if timed.baseOdometer < 620 || timed.baseOdometer > 630 {
		t.Errorf("odometer = %d, want about 625", timed.baseOdometer)
	}
}

// A mid-leg reroute to a new first stop starts from the time-based position
// and keeps the remaining road timing.
func TestRerouteStartsFromTimeBasedPosition(t *testing.T) {
	s, c := profileCar(t, true, 125)
	before := c.baseLocation
	if _, err := s.replan(c, []model.Stop{{RequestID: "b", Type: model.Pickup}, {RequestID: "b", Type: model.Dropoff}}); err != nil {
		t.Fatal(err)
	}
	if c.baseLocation != before {
		t.Errorf("reroute moved the car from %v to %v", before, c.baseLocation)
	}
	if len(c.legProfile) != len(c.legPath) || len(c.legProfile) == 0 {
		t.Errorf("rerouted leg profile has %d edges for %d path points", len(c.legProfile), len(c.legPath))
	}
}

// Keeping the active leg keeps its road timing, so a later mid-leg position
// is still placed by road time.
func TestKeptLegKeepsRoadTiming(t *testing.T) {
	s, c := profileCar(t, true, 125)
	if _, err := s.replan(c, []model.Stop{
		{RequestID: "a", Type: model.Pickup}, {RequestID: "a", Type: model.Dropoff},
		{RequestID: "b", Type: model.Pickup}, {RequestID: "b", Type: model.Dropoff},
	}); err != nil {
		t.Fatal(err)
	}
	if c.legEndAt != 250 {
		t.Fatalf("legEndAt = %d, want 250", c.legEndAt)
	}
	s.now = 200 // end of the slow half
	s.sync(c)
	mid := (testDepot.Lng + testPickup.Lng) / 2
	if math.Abs(c.baseLocation.Lng-mid) > 1e-9 {
		t.Errorf("at 200 s the car is at lng %.6f, want the half-way point %.6f", c.baseLocation.Lng, mid)
	}
	s.now = 225 // half of the fast half
	s.sync(c)
	want := mid + (testPickup.Lng-mid)/2
	if math.Abs(c.baseLocation.Lng-want) > 1e-9 {
		t.Errorf("at 225 s the car is at lng %.6f, want %.6f", c.baseLocation.Lng, want)
	}
}
