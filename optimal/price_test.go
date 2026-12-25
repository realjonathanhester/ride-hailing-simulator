package optimal

import (
	"math"
	"math/rand"
	"testing"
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

func unitWeights(n int) Weights {
	w := Weights{Short: make([]float64, n), Long: make([]float64, n)}
	for i := 0; i < n; i++ {
		w.Short[i], w.Long[i] = 1, 1
	}
	return w
}

func TestPricingMatchesBruteForceChains(t *testing.T) {
	for seed := int64(1); seed <= 40; seed++ {
		in, tr := randomInstance(seed, 6, 2)
		p, err := NewPricer(in, tr)
		if err != nil {
			t.Fatal(err)
		}
		rng := rand.New(rand.NewSource(seed * 7))
		w := Weights{Short: make([]float64, 6), Long: make([]float64, 6)}
		for i := 0; i < 6; i++ {
			w.Short[i] = rng.Float64()*3 - 1
			w.Long[i] = w.Short[i] - rng.Float64()
		}
		for s := range in.Shifts {
			got, err := p.PriceShift(s, w)
			if err != nil {
				t.Fatal(err)
			}
			want := bruteChain(in, tr, s, w)
			if math.Abs(got.Weight-want) > 1e-9 {
				t.Fatalf("seed %d shift %d: priced %v, brute force %v, chain %v", seed, s, got.Weight, want, got.Chain.Trips)
			}
			if _, err := Replay(in, tr, got.Chain); err != nil {
				t.Fatalf("seed %d shift %d: priced chain infeasible: %v", seed, s, err)
			}
		}
	}
}

// bruteChain returns the best weight of any feasible chain of shift s.
func bruteChain(in *Instance, tr *Travel, s int, w Weights) float64 {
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
			if used[j] {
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
