package optimal

import (
	"bytes"
	"container/heap"
	"math"
	"math/rand"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"
)

// randomInstance builds a small instance with Euclidean travel times at a
// fixed speed, rounded to whole seconds.
func randomInstance(seed int64, requests, shifts int) (*Instance, *Travel) {
	rng := rand.New(rand.NewSource(seed))
	in := &Instance{Rules: Rules{PickupDwell: 30, DropoffDwell: 15, WaitCap: 750, P90Limit: 600, LongWait: 600}}
	point := func() Point { return Point{int64(rng.Intn(400)), int64(rng.Intn(400))} }
	for i := 0; i < requests; i++ {
		in.Requests = append(in.Requests, Request{ID: "r" + string(rune('a'+i)), Requested: int64(rng.Intn(1500)), Origin: point(), Dest: point()})
	}
	for s := 0; s < shifts; s++ {
		online := int64(rng.Intn(600))
		in.Shifts = append(in.Shifts, Shift{ID: "s" + string(rune('a'+s)), Online: online, Start: point(), Offline: online + 400 + int64(rng.Intn(1200)), HasEnd: true})
	}
	t := NewTravel(in)
	dist := func(a, b Point) Cost {
		dx, dy := float64(a.Lat-b.Lat), float64(a.Lng-b.Lng)
		d := math.Hypot(dx, dy)
		return Cost{Duration: int64(math.Round(d / 1.5)), Distance: int64(math.Round(d * 10))}
	}
	points := map[Point]bool{}
	for _, r := range in.Requests {
		points[r.Origin] = true
		points[r.Dest] = true
	}
	for _, s := range in.Shifts {
		points[s.Start] = true
	}
	for a := range points {
		for b := range points {
			t.Set(a, b, dist(a, b))
		}
	}
	for i, r := range in.Requests {
		t.SetTrip(i, dist(r.Origin, r.Dest))
	}
	return in, t
}

// nonMetricInstance builds a small instance with arbitrary asymmetric,
// non-metric travel times where triangle inequality does not hold.
func nonMetricInstance(seed int64, requests, shifts int) (*Instance, *Travel) {
	rng := rand.New(rand.NewSource(seed))
	in := &Instance{Rules: Rules{PickupDwell: 20, DropoffDwell: 10, WaitCap: 600, P90Limit: 300, LongWait: 300}}
	for i := 0; i < requests; i++ {
		in.Requests = append(in.Requests, Request{
			ID:        "r" + string(rune('a'+i)),
			Requested: int64(rng.Intn(900)),
			Origin:    Point{int64(i * 2), 1},
			Dest:      Point{int64(i*2 + 1), 2},
		})
	}
	for s := 0; s < shifts; s++ {
		online := int64(rng.Intn(300))
		in.Shifts = append(in.Shifts, Shift{
			ID:      "s" + string(rune('a'+s)),
			Online:  online,
			Start:   Point{int64(100 + s), 3},
			Offline: online + 400 + int64(rng.Intn(800)),
			HasEnd:  rng.Intn(2) == 0,
		})
	}
	t := NewTravel(in)
	points := map[Point]bool{}
	for _, r := range in.Requests {
		points[r.Origin] = true
		points[r.Dest] = true
	}
	for _, s := range in.Shifts {
		points[s.Start] = true
	}
	for a := range points {
		for b := range points {
			if a == b {
				t.Set(a, b, Cost{Duration: 0, Distance: 0})
			} else {
				// Wide range including very short shortcuts and very long direct legs.
				dur := int64(rng.Intn(900))
				if rng.Intn(3) == 0 {
					dur = int64(rng.Intn(40))
				}
				t.Set(a, b, Cost{Duration: dur, Distance: dur * 10})
			}
		}
	}
	for i := range in.Requests {
		dur := int64(10 + rng.Intn(200))
		t.SetTrip(i, Cost{Duration: dur, Distance: dur * 10})
	}
	return in, t
}

func unitWeights(n int) Weights {
	w := Weights{Short: make([]float64, n), Long: make([]float64, n)}
	for i := 0; i < n; i++ {
		w.Short[i], w.Long[i] = 1, 1
	}
	return w
}

func TestPricingMatchesBruteForceChains(t *testing.T) {
	for seed := int64(1); seed <= 60; seed++ {
		in, tr := randomInstance(seed, 6, 2)
		p, err := NewPricer(in, tr)
		if err != nil {
			t.Fatal(err)
		}
		rng := rand.New(rand.NewSource(seed * 7))
		w := Weights{Short: make([]float64, 6), Long: make([]float64, 6)}
		for i := 0; i < 6; i++ {
			switch rng.Intn(4) {
			case 0:
				w.Short[i] = 0
			case 1:
				w.Short[i] = -float64(1 + rng.Intn(16))
			case 2:
				w.Short[i] = 1 + rng.Float64()*4 // simulates forced-request duals
			default:
				w.Short[i] = rng.Float64()*3 - 1
			}
			w.Long[i] = w.Short[i] - rng.Float64()
		}
		for s := range in.Shifts {
			got, err := p.PriceShift(s, w)
			if err != nil {
				t.Fatal(err)
			}
			want := bruteChain(in, tr, s, w, nil)
			if math.Abs(got.Weight-want) > 1e-9 {
				t.Fatalf("seed %d shift %d: priced %v, brute force %v, chain %v", seed, s, got.Weight, want, got.Chain.Trips)
			}
			if _, err := Replay(in, tr, got.Chain); err != nil {
				t.Fatalf("seed %d shift %d: priced chain infeasible: %v", seed, s, err)
			}
		}
	}
}

func TestPricingMatchesBruteForceNonMonotoneLongWeights(t *testing.T) {
	for seed := int64(1); seed <= 40; seed++ {
		in, tr := randomInstance(1000+seed, 6, 2)
		p, err := NewPricer(in, tr)
		if err != nil {
			t.Fatal(err)
		}
		rng := rand.New(rand.NewSource(seed * 13))
		w := Weights{Short: make([]float64, 6), Long: make([]float64, 6)}
		for i := 0; i < 6; i++ {
			w.Short[i] = rng.Float64()*3 - 1
			// Deliberately allow Long > Short to test the safe same-offset fallback.
			w.Long[i] = w.Short[i] + rng.Float64()*3 - 1
		}
		for s := range in.Shifts {
			got, err := p.PriceShift(s, w)
			if err != nil {
				t.Fatal(err)
			}
			want := bruteChain(in, tr, s, w, nil)
			if math.Abs(got.Weight-want) > 1e-9 {
				t.Fatalf("seed %d shift %d (non-monotone): priced %v, brute force %v, chain %v", seed, s, got.Weight, want, got.Chain.Trips)
			}
			if _, err := Replay(in, tr, got.Chain); err != nil {
				t.Fatalf("seed %d shift %d: priced chain infeasible: %v", seed, s, err)
			}
		}
	}
}

func TestPricingMatchesBruteForceNonMetricAndForbidden(t *testing.T) {
	for seed := int64(1); seed <= 50; seed++ {
		in, tr := nonMetricInstance(2000+seed, 6, 2)
		rng := rand.New(rand.NewSource(seed * 19))
		req := PriceRequest{
			Short: make([]float64, 6),
			Long:  make([]float64, 6),
		}
		for i := 0; i < 6; i++ {
			switch rng.Intn(3) {
			case 0:
				req.Short[i] = 0
			case 1:
				req.Short[i] = -rng.Float64() * 5
			default:
				req.Short[i] = rng.Float64() * 4
			}
			req.Long[i] = req.Short[i] - rng.Float64()
		}
		forbiddenMap := map[int]bool{}
		if seed%2 == 0 {
			f := rng.Intn(6)
			req.Forbidden = append(req.Forbidden, f)
			req.Short[f] = 100 // high weight must still be excluded
			req.Long[f] = 100
			forbiddenMap[f] = true
		}

		resp, err := PriceAllWithOptions(in, tr, req, PriceOptions{Workers: 2})
		if err != nil {
			t.Fatal(err)
		}
		w := Weights{Short: req.Short, Long: req.Long}
		for s, got := range resp.Chains {
			for _, trip := range got.Chain.Trips {
				if forbiddenMap[trip] {
					t.Fatalf("seed %d shift %d: forbidden request %d appeared in chain %v", seed, s, trip, got.Chain.Trips)
				}
			}
			want := bruteChain(in, tr, s, w, forbiddenMap)
			if math.Abs(got.Weight-want) > 1e-9 {
				t.Fatalf("seed %d shift %d (non-metric): priced %v, brute force %v, chain %v", seed, s, got.Weight, want, got.Chain.Trips)
			}
			if _, err := Replay(in, tr, got.Chain); err != nil {
				t.Fatalf("seed %d shift %d: priced chain infeasible: %v", seed, s, err)
			}
		}
	}
}

func TestPricingNonMetricRequiresZeroWeightBridge(t *testing.T) {
	// Explicit non-metric instance where direct 0 -> 2 is too slow (1000 s),
	// while 0 -> 1 -> 2 is feasible and request 1 has weight 0.
	in := &Instance{
		Rules: Rules{PickupDwell: 10, DropoffDwell: 10, WaitCap: 300, P90Limit: 200, LongWait: 200},
		Requests: []Request{
			{ID: "r0", Requested: 0, Origin: Point{0, 0}, Dest: Point{1, 0}},
			{ID: "r1", Requested: 50, Origin: Point{2, 0}, Dest: Point{3, 0}},
			{ID: "r2", Requested: 120, Origin: Point{4, 0}, Dest: Point{5, 0}},
		},
		Shifts: []Shift{
			{ID: "s0", Online: 0, Start: Point{10, 0}, Offline: 1000, HasEnd: true},
		},
	}
	tr := NewTravel(in)
	points := []Point{{0, 0}, {1, 0}, {2, 0}, {3, 0}, {4, 0}, {5, 0}, {10, 0}}
	for _, a := range points {
		for _, b := range points {
			tr.Set(a, b, Cost{Duration: 1000, Distance: 1000})
		}
	}
	tr.Set(Point{10, 0}, Point{0, 0}, Cost{Duration: 0, Distance: 0})
	tr.Set(Point{1, 0}, Point{2, 0}, Cost{Duration: 10, Distance: 10})
	tr.Set(Point{3, 0}, Point{4, 0}, Cost{Duration: 10, Distance: 10})
	tr.SetTrip(0, Cost{Duration: 20, Distance: 20})
	tr.SetTrip(1, Cost{Duration: 20, Distance: 20})
	tr.SetTrip(2, Cost{Duration: 20, Distance: 20})

	req := PriceRequest{
		Short: []float64{1, 0, 1},
		Long:  []float64{1, 0, 1},
	}
	// Positive-only pass misses the zero-weight bridge (gets weight 1).
	posResp, err := PriceAllWithOptions(in, tr, req, PriceOptions{PositiveOnly: true, Workers: 1})
	if err != nil {
		t.Fatal(err)
	}
	if math.Abs(posResp.Chains[0].Weight-1.0) > 1e-9 {
		t.Fatalf("positive-only weight = %v, want 1.0", posResp.Chains[0].Weight)
	}
	// Full exact pass finds 0 -> 1 -> 2 with weight 2.
	exactResp, err := PriceAllWithOptions(in, tr, req, PriceOptions{PositiveOnly: false, Workers: 1})
	if err != nil {
		t.Fatal(err)
	}
	if math.Abs(exactResp.Chains[0].Weight-2.0) > 1e-9 {
		t.Fatalf("exact weight = %v, want 2.0 (chain %v)", exactResp.Chains[0].Weight, exactResp.Chains[0].Chain.Trips)
	}
}

func TestPricingParallelDeterministicAndProgressLogs(t *testing.T) {
	in, tr := randomInstance(4242, 8, 8)
	rng := rand.New(rand.NewSource(99))
	req := PriceRequest{Short: make([]float64, 8), Long: make([]float64, 8)}
	for i := 0; i < 8; i++ {
		req.Short[i] = rng.Float64()*3 - 1
		req.Long[i] = req.Short[i] - rng.Float64()*0.5
	}
	var logBuf bytes.Buffer
	r1, err := PriceAllWithOptions(in, tr, req, PriceOptions{Workers: 1})
	if err != nil {
		t.Fatal(err)
	}
	r4, err := PriceAllWithOptions(in, tr, req, PriceOptions{Workers: 4, Progress: &logBuf, ProgressInterval: time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(r1, r4) {
		t.Fatalf("parallel pricing output differs between 1 and 4 workers")
	}
	logs := logBuf.String()
	if !strings.Contains(logs, "pricing start:") || !strings.Contains(logs, "pricing end:") {
		t.Fatalf("expected pricing start and end logs, got:\n%s", logs)
	}
}

func TestPricingMatchesReferenceOldPricer(t *testing.T) {
	for seed := int64(1); seed <= 20; seed++ {
		in, tr := randomInstance(3000+seed, 7, 3)
		p, err := NewPricer(in, tr)
		if err != nil {
			t.Fatal(err)
		}
		rng := rand.New(rand.NewSource(seed * 31))
		w := Weights{Short: make([]float64, 7), Long: make([]float64, 7)}
		for i := 0; i < 7; i++ {
			w.Short[i] = rng.Float64()*3 - 1
			w.Long[i] = w.Short[i] - rng.Float64()*0.5
		}
		for s := range in.Shifts {
			got, err := p.PriceShift(s, w)
			if err != nil {
				t.Fatal(err)
			}
			ref := priceShiftReference(p, s, w)
			if math.Abs(got.Weight-ref) > 1e-9 {
				t.Fatalf("seed %d shift %d: new=%v ref=%v", seed, s, got.Weight, ref)
			}
		}
	}
}

// priceShiftReference mirrors the previous per-(request, offset) state pricer
// for regression comparison.
func priceShiftReference(p *Pricer, s int, w Weights) float64 {
	in := p.in
	offs := p.offsets
	latest := int64(offs - 1)
	shift := in.Shifts[s]
	type refLabel struct {
		state  int32
		pickup int64
		profit float64
		recent []int32
		dead   bool
	}
	var labels []refLabel
	byState := map[int32][]int32{}
	var pickups []int64
	h := &labelHeap{pickups: &pickups}
	weightOf := func(j, off int) float64 {
		if in.Rules.PickupDwell+int64(off) > in.Rules.LongWait {
			return w.Long[j]
		}
		return w.Short[j]
	}
	recentAfter := func(recent []int32, served int32, free int64) []int32 {
		out := make([]int32, 0, len(recent)+1)
		for _, r := range recent {
			if in.Requests[r].Requested+latest >= free && r != served {
				out = append(out, r)
			}
		}
		out = append(out, served)
		sort.Slice(out, func(a, b int) bool { return out[a] < out[b] })
		return out
	}
	add := func(state int32, pickup int64, profit float64, recent []int32) {
		for _, other := range byState[state] {
			o := labels[other]
			if !o.dead && o.profit >= profit-1e-12 && subset(o.recent, recent) {
				return
			}
		}
		for _, other := range byState[state] {
			o := &labels[other]
			if !o.dead && profit >= o.profit-1e-12 && subset(recent, o.recent) {
				o.dead = true
			}
		}
		id := int32(len(labels))
		labels = append(labels, refLabel{state: state, pickup: pickup, profit: profit, recent: recent})
		byState[state] = append(byState[state], id)
		pickups = append(pickups, pickup)
		heap.Push(h, id)
	}
	for _, c := range p.first[s] {
		j := int(c.j)
		arrival := shift.Online + int64(c.duration)
		off := int64(0)
		if arrival > in.Requests[j].Requested {
			off = arrival - in.Requests[j].Requested
		}
		if off > latest {
			continue
		}
		pickup := in.Requests[j].Requested + in.Rules.PickupDwell + off
		free := pickup + p.trip[j] + in.Rules.DropoffDwell
		add(int32(j*offs+int(off)), pickup, weightOf(j, int(off)), recentAfter(nil, int32(j), free))
	}
	for h.Len() > 0 {
		id := heap.Pop(h).(int32)
		cur := labels[id]
		if cur.dead {
			continue
		}
		i := int(cur.state) / offs
		free := cur.pickup + p.trip[i] + in.Rules.DropoffDwell
		for _, c := range p.successors[i] {
			j := int(c.j)
			if !shiftAllows(shift, in.Requests[j]) || contains(cur.recent, int32(j)) {
				continue
			}
			arrival := free + int64(c.duration)
			nextOff := int64(0)
			if arrival > in.Requests[j].Requested {
				nextOff = arrival - in.Requests[j].Requested
			}
			if nextOff > latest {
				continue
			}
			pickup := in.Requests[j].Requested + in.Rules.PickupDwell + nextOff
			nextFree := pickup + p.trip[j] + in.Rules.DropoffDwell
			add(int32(j*offs+int(nextOff)), pickup, cur.profit+weightOf(j, int(nextOff)), recentAfter(cur.recent, int32(j), nextFree))
		}
	}
	best := 0.0
	for _, l := range labels {
		if l.profit > best+1e-12 {
			best = l.profit
		}
	}
	return best
}

// bruteChain returns the best weight of any feasible chain of shift s.
func bruteChain(in *Instance, tr *Travel, s int, w Weights, forbidden map[int]bool) float64 {
	n := len(in.Requests)
	best := 0.0
	var rec func(trips []int, used []bool)
	rec = func(trips []int, used []bool) {
		stops, err := Replay(in, tr, Chain{Shift: s, Trips: trips})
		if err != nil {
			return
		}
		total := 0.0
		for _, st := range stops {
			if st.Wait > in.Rules.LongWait {
				total += w.Long[st.Request]
			} else {
				total += w.Short[st.Request]
			}
		}
		if total > best {
			best = total
		}
		for j := 0; j < n; j++ {
			if used[j] || forbidden[j] {
				continue
			}
			used[j] = true
			rec(append(trips, j), used)
			used[j] = false
		}
	}
	rec(nil, make([]bool, n))
	return best
}
