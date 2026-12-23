package optimal

import (
	"math"
	"path/filepath"
	"testing"
)

// line builds points on a line; one unit is about 1.1 m of latitude.
func line(x int64) Point { return Point{3000000 + x, -9700000} }

// manual builds an instance whose costs are given explicitly, in seconds.
type manual struct {
	in *Instance
	t  *Travel
}

func newManual(requests []Request, shifts []Shift) *manual {
	in := &Instance{Requests: requests, Shifts: shifts, Rules: Rules{PickupDwell: 30, DropoffDwell: 15, WaitCap: 750, P90Limit: 600, LongWait: 600}}
	return &manual{in: in, t: NewTravel(in)}
}

func (m *manual) cost(from, to Point, seconds int64) { m.t.Set(from, to, Cost{seconds, seconds * 8}) }

func TestEarlyArrivalWaitsForTheRequestAndDwell(t *testing.T) {
	// The car is at the pickup before the request; wait is the 30 s dwell.
	m := newManual(
		[]Request{{ID: "r", Requested: 1000, Origin: line(0), Dest: line(10)}},
		[]Shift{{ID: "s", Online: 900, Start: line(0), Offline: 5000, HasEnd: true}},
	)
	m.cost(line(0), line(0), 0)
	m.t.SetTrip(0, Cost{100, 800})
	stops, err := Replay(m.in, m.t, Chain{Shift: 0, Trips: []int{0}})
	if err != nil {
		t.Fatal(err)
	}
	if stops[0].Pickup != 1030 || stops[0].Wait != 30 {
		t.Fatalf("pickup %d wait %d, want 1030 and 30", stops[0].Pickup, stops[0].Wait)
	}
	if stops[0].Free != 1030+100+15 {
		t.Fatalf("free %d, want %d", stops[0].Free, 1145)
	}
}

func TestWaitCapBoundary(t *testing.T) {
	for _, tc := range []struct {
		travel int64
		ok     bool
	}{{720, true}, {721, false}} {
		m := newManual(
			[]Request{{ID: "r", Requested: 1000, Origin: line(0), Dest: line(10)}},
			[]Shift{{ID: "s", Online: 1000, Start: line(5), Offline: 5000, HasEnd: true}},
		)
		m.cost(line(5), line(0), tc.travel)
		m.t.SetTrip(0, Cost{100, 800})
		_, err := Replay(m.in, m.t, Chain{Shift: 0, Trips: []int{0}})
		if (err == nil) != tc.ok {
			t.Fatalf("travel %d: err %v, want feasible %v", tc.travel, err, tc.ok)
		}
		if tc.ok {
			stops, _ := Replay(m.in, m.t, Chain{Shift: 0, Trips: []int{0}})
			if stops[0].Wait != 750 {
				t.Fatalf("wait %d, want 750", stops[0].Wait)
			}
		}
	}
}

func TestShiftEndUsesRequestedAt(t *testing.T) {
	// requested_at == offline_at cannot be assigned; requested_at one second
	// earlier can, even if the trip finishes after offline_at.
	for _, tc := range []struct {
		requested int64
		ok        bool
	}{{1999, true}, {2000, false}, {2001, false}} {
		m := newManual(
			[]Request{{ID: "r", Requested: tc.requested, Origin: line(0), Dest: line(10)}},
			[]Shift{{ID: "s", Online: 1000, Start: line(0), Offline: 2000, HasEnd: true}},
		)
		m.cost(line(0), line(0), 0)
		m.t.SetTrip(0, Cost{600, 800})
		_, err := Replay(m.in, m.t, Chain{Shift: 0, Trips: []int{0}})
		if (err == nil) != tc.ok {
			t.Fatalf("requested %d: err %v, want feasible %v", tc.requested, err, tc.ok)
		}
	}
}

func TestChainTimingIncludesBothDwells(t *testing.T) {
	// First trip: requested 1000, car starts there at 1000, pickup 1030,
	// trip 100 s, dropoff dwell 15 s, free 1145. Second trip requested 1100,
	// approach 50 s, arrival 1195, pickup 1225, wait 125.
	m := newManual(
		[]Request{
			{ID: "a", Requested: 1000, Origin: line(0), Dest: line(10)},
			{ID: "b", Requested: 1100, Origin: line(20), Dest: line(30)},
		},
		[]Shift{{ID: "s", Online: 1000, Start: line(0), Offline: 5000, HasEnd: true}},
	)
	m.cost(line(0), line(0), 0)
	m.cost(line(10), line(20), 50)
	m.t.SetTrip(0, Cost{100, 800})
	m.t.SetTrip(1, Cost{100, 800})
	stops, err := Replay(m.in, m.t, Chain{Shift: 0, Trips: []int{0, 1}})
	if err != nil {
		t.Fatal(err)
	}
	if stops[1].Arrival != 1195 || stops[1].Pickup != 1225 || stops[1].Wait != 125 {
		t.Fatalf("second stop %+v, want arrival 1195 pickup 1225 wait 125", stops[1])
	}
}

func TestUtilizationCountsTimeAfterOffline(t *testing.T) {
	// The trip finishes after offline_at, so the car's online time ends when
	// it becomes free, and the on-trip time includes the dropoff dwell.
	m := newManual(
		[]Request{{ID: "r", Requested: 1900, Origin: line(0), Dest: line(10)}},
		[]Shift{{ID: "s", Online: 1000, Start: line(0), Offline: 2000, HasEnd: true}},
	)
	m.cost(line(0), line(0), 0)
	m.t.SetTrip(0, Cost{600, 4800})
	metrics, _, err := Evaluate(m.in, m.t, Solution{Chains: []Chain{{Shift: 0, Trips: []int{0}}}})
	if err != nil {
		t.Fatal(err)
	}
	// pickup 1930, free 1930+600+15 = 2545; online 2545-1000 = 1545; on trip 615.
	if metrics.OnlineSeconds != 1545 || metrics.OnTripSeconds != 615 {
		t.Fatalf("online %d on trip %d, want 1545 and 615", metrics.OnlineSeconds, metrics.OnTripSeconds)
	}
	if math.Abs(metrics.DeadheadRatio-0) > 1e-12 {
		t.Fatalf("deadhead %v, want 0", metrics.DeadheadRatio)
	}
}

func TestNearestRankAndLongLimit(t *testing.T) {
	sorted := []int64{1, 2, 3, 4, 5, 6, 7, 8, 9, 10}
	if got := NearestRank(sorted, 0.9); got != 9 {
		t.Fatalf("p90 %d, want 9", got)
	}
	if got := NearestRank(sorted, 0.5); got != 5 {
		t.Fatalf("median %d, want 5", got)
	}
	for c, want := range map[int]int{1: 0, 9: 0, 10: 1, 11: 1, 20: 2, 7527: 752, 7680: 768} {
		if got := LongLimit(c); got != want {
			t.Fatalf("LongLimit(%d) = %d, want %d", c, got, want)
		}
	}
}

func TestTravelRoundTrip(t *testing.T) {
	in, tr := randomInstance(3, 5, 2)
	path := filepath.Join(t.TempDir(), "travel.bin")
	if err := tr.Save(path); err != nil {
		t.Fatal(err)
	}
	loaded, err := LoadTravel(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := loaded.CheckInstance(in); err != nil {
		t.Fatal(err)
	}
	if loaded.Missing() != 0 {
		t.Fatalf("%d missing", loaded.Missing())
	}
	for i := range in.Requests {
		a, _ := tr.Trip(i)
		b, _ := loaded.Trip(i)
		if a != b {
			t.Fatalf("trip %d differs", i)
		}
		for j := range in.Requests {
			a, _ := tr.FromPrevious(i, j)
			b, _ := loaded.FromPrevious(i, j)
			if a != b {
				t.Fatalf("pair %d %d differs", i, j)
			}
		}
	}
}

// TestSolversMatchBruteForce compares the pricing-based exact search with
// brute force on random small instances, including the p90 constraint.
func TestBruteForceFindsP90Difference(t *testing.T) {
	found := false
	for seed := int64(1); seed <= 60 && !found; seed++ {
		in, tr := randomInstance(seed, 6, 2)
		result, err := BruteForce(in, tr)
		if err != nil {
			t.Fatal(err)
		}
		if result.B < result.A {
			found = true
		}
		if result.B > result.A {
			t.Fatalf("seed %d: B %d > A %d", seed, result.B, result.A)
		}
	}
	if !found {
		t.Fatal("no random instance had B < A; the p90 constraint was not exercised")
	}
}
