package optimal

import "testing"

// exhaustiveSingleTrips counts the feasible single trips on every shift, the
// single-trip columns the starting set used to list.
func exhaustiveSingleTrips(in *Instance, t *Travel) int {
	count := 0
	for s := range in.Shifts {
		for j := range in.Requests {
			if _, err := Replay(in, t, Chain{Shift: s, Trips: []int{j}}); err == nil {
				count++
			}
		}
	}
	return count
}

func TestInitialColumnsKeepAtMostOneSingleTripPerRequest(t *testing.T) {
	exhaustive := 0
	kept := 0
	for seed := int64(1); seed <= 20; seed++ {
		in, tr := randomInstance(seed, 7, 3)
		cols, err := InitialColumns(in, tr)
		if err != nil {
			t.Fatal(err)
		}
		singles := map[int]int{}
		keys := map[string]bool{}
		for _, c := range cols.Columns {
			if _, err := ColumnOf(in, tr, Chain{Shift: c.Shift, Trips: c.Trips}); err != nil {
				t.Fatalf("seed %d: infeasible initial column %+v: %v", seed, c, err)
			}
			key := keyOf(Chain{Shift: c.Shift, Trips: c.Trips})
			if keys[key] {
				t.Fatalf("seed %d: duplicate initial column %+v", seed, c)
			}
			keys[key] = true
			if len(c.Trips) == 1 {
				singles[c.Trips[0]]++
				kept++
			}
		}
		for j, count := range singles {
			if count > 1 {
				t.Fatalf("seed %d: request %d has %d single-trip columns, want at most 1", seed, j, count)
			}
		}
		exhaustive += exhaustiveSingleTrips(in, tr)
	}
	if kept >= exhaustive {
		t.Fatalf("kept %d single-trip columns, exhaustive listing has %d; want fewer", kept, exhaustive)
	}
}

func TestInitialColumnsAreDeterministic(t *testing.T) {
	in, tr := randomInstance(3, 7, 3)
	first, err := InitialColumns(in, tr)
	if err != nil {
		t.Fatal(err)
	}
	second, err := InitialColumns(in, tr)
	if err != nil {
		t.Fatal(err)
	}
	if len(first.Columns) != len(second.Columns) {
		t.Fatalf("column counts differ: %d and %d", len(first.Columns), len(second.Columns))
	}
	for i := range first.Columns {
		a, b := first.Columns[i], second.Columns[i]
		if keyOf(Chain{Shift: a.Shift, Trips: a.Trips}) != keyOf(Chain{Shift: b.Shift, Trips: b.Trips}) {
			t.Fatalf("column %d differs: %+v and %+v", i, a, b)
		}
	}
}

func TestInitialColumnsCoverRequestsTheGreedyChainsMiss(t *testing.T) {
	// Two requests at the same time and place, one shift that can serve
	// either but not both: the greedy chain serves one, and the other must
	// still get a single-trip column.
	m := newManual(
		[]Request{
			{ID: "a", Requested: 1000, Origin: line(0), Dest: line(10)},
			{ID: "b", Requested: 1000, Origin: line(0), Dest: line(10)},
		},
		[]Shift{
			{ID: "s0", Online: 900, Start: line(0), Offline: 5000, HasEnd: true},
			{ID: "s1", Online: 900, Start: line(0), Offline: 5000, HasEnd: true},
		},
	)
	for _, p := range []Point{line(0), line(10)} {
		m.cost(p, line(0), 0)
		m.cost(p, line(10), 0)
	}
	m.t.SetTrip(0, Cost{100, 800})
	m.t.SetTrip(1, Cost{100, 800})
	cols, err := InitialColumns(m.in, m.t)
	if err != nil {
		t.Fatal(err)
	}
	covered := map[int]bool{}
	for _, c := range cols.Columns {
		for _, j := range c.Trips {
			covered[j] = true
		}
	}
	if !covered[0] || !covered[1] {
		t.Fatalf("covered %v, want both requests; columns %+v", covered, cols.Columns)
	}
}
