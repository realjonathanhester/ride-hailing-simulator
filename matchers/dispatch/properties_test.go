package dispatch

import (
	"fmt"
	"math"
	"reflect"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/matching"
	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
)

// gridLandmarks is a 6 x 6 grid of points about 700 m apart in San Francisco.
func gridLandmarks() []model.Location {
	var out []model.Location
	for i := 0; i < 6; i++ {
		for j := 0; j < 6; j++ {
			out = append(out, model.Location{Lat: 37.770 + float64(i)*0.0063, Lng: -122.440 + float64(j)*0.0080})
		}
	}
	return out
}

// gridRouter fills a fake router with every directed pair of the grid: an
// asymmetric road factor of 1.0 to 1.5 over the straight line at 10 m/s.
func gridRouter(t *testing.T, points []model.Location) *fakeRouter {
	f := newFakeRouter(t)
	for a, from := range points {
		for b, to := range points {
			factor := 1 + float64((7*a+3*b)%6)/10
			if a == b {
				factor = 1
			}
			meters := float64(routing.HaversineMeters(from, to)) * factor
			f.set(from, to, int64(math.Round(meters/10)), int64(math.Round(meters)))
		}
	}
	return f
}

// propertyInputs is the fixed table of 50 MatchInputs on the grid: 5 to 40
// cars and 1 to 10 open requests. No car starts on a pickup. Two in three
// cars are on a trip with one dropoff (eta_at consistent with the router
// table), and half of those drop off at a pickup. No random numbers.
func propertyInputs(points []model.Location, router *fakeRouter) []model.MatchInput {
	now := T + 600
	var out []model.MatchInput
	for k := 0; k < 50; k++ {
		in := model.MatchInput{Now: now, Trigger: model.TriggerRequest, Settings: testSettings(), Router: router}
		origins := map[int]bool{}
		for q := 0; q < 1+k%10; q++ {
			o := (k*11 + q*17) % 36
			d := (o + 5 + q) % 36
			origins[o] = true
			in.Requests = append(in.Requests, openRequest(fmt.Sprintf("request_%02d", q), points[o], points[d], T+int64(q)))
		}
		// Cars start off the pickups, so every choice needs a leg; busy cars
		// may drop off anywhere, pickups included.
		cars := 5 + (k*7)%36
		for i, p := 0, k*5; i < cars; i, p = i+1, p+13 {
			for origins[p%36] {
				p++
			}
			at := points[p%36]
			id := fmt.Sprintf("car_%02d", i)
			if i%3 != 0 {
				drop := points[(k+i*7+1)%36]
				if i%3 == 2 {
					drop = in.Requests[i%len(in.Requests)].Origin
				}
				leg := router.table[LegPair{From: at, To: drop}]
				in.Supplies = append(in.Supplies, onTripCar(id, at, fmt.Sprintf("rider_of_%s", id), drop, now+leg.DurationSeconds))
			} else {
				in.Supplies = append(in.Supplies, idleCar(id, at))
			}
		}
		out = append(out, in)
	}
	return out
}

// firstRequestOnly keeps one open request.
func firstRequestOnly(in model.MatchInput) model.MatchInput {
	in.Requests = in.Requests[:1]
	return in
}

func TestCostZeroEqualsExhaustive(t *testing.T) {
	points := gridLandmarks()
	router := gridRouter(t, points)
	config := readConfig(t, "exact_fixed_supply_scale.toml")
	for k, in := range propertyInputs(points, router) {
		in = firstRequestOnly(in)
		r := in.Requests[0]
		want, bestJ, bestWait := "", math.Inf(1), int64(0)
		for _, s := range in.Supplies {
			var wait, deadhead int64
			if len(s.Plan) == 0 {
				wait = router.table[LegPair{From: s.Location, To: r.Origin}].DurationSeconds
				deadhead = wait
			} else {
				last := s.Plan[len(s.Plan)-1]
				deadhead = router.table[LegPair{From: last.Location, To: r.Origin}].DurationSeconds
				wait = last.EtaAt - in.Now + deadhead
			}
			j := 20*float64(wait)/3600 + 6*float64(deadhead)/3600
			if j < bestJ || (j == bestJ && wait < bestWait) {
				want, bestJ, bestWait = s.SupplyID, j, wait
			}
		}
		if got := assignedTo(initMatcher(t, config, in).Match(in), r.RequestID); got != want {
			t.Errorf("input %d: assigned to %q, want %q (J $%.4f)", k, got, want, bestJ)
		}
	}
}

func TestRaisingCostNeverIncreasesCalls(t *testing.T) {
	points := gridLandmarks()
	base := readConfig(t, "loose_estimate_detour.toml")
	for k := range propertyInputs(points, gridRouter(t, points)) {
		previous := math.MaxInt
		for _, cost := range []string{"0.0", "0.001", "0.005", "0.05", "inf"} {
			router := gridRouter(t, points)
			in := firstRequestOnly(propertyInputs(points, router)[k])
			initMatcher(t, withSetting(base, "routing_call_cost", cost), in).Match(in)
			if router.elements > previous {
				t.Errorf("input %d: routing_call_cost %s charged %d elements, more than %d at the lower cost", k, cost, router.elements, previous)
			}
			previous = router.elements
		}
	}
}

func TestZeroDriverCostMatchesGreedy(t *testing.T) {
	points := gridLandmarks()
	router := gridRouter(t, points)
	config := readConfig(t, "zero_driver_cost.toml")
	for k, in := range propertyInputs(points, router) {
		in = firstRequestOnly(in)
		got := initMatcher(t, config, in).Match(in)
		want := matching.NewGreedy().Match(in)
		if !reflect.DeepEqual(got, want) {
			t.Errorf("input %d: dispatch %+v, greedy %+v", k, got, want)
		}
	}
}

func TestDeterministicMatch(t *testing.T) {
	points := gridLandmarks()
	config := readConfig(t, "base_dispatch.toml")
	routers := []*fakeRouter{gridRouter(t, points), gridRouter(t, points)}
	inputs := [][]model.MatchInput{propertyInputs(points, routers[0]), propertyInputs(points, routers[1])}
	for k := range inputs[0] {
		a := initMatcher(t, config, inputs[0][k]).Match(inputs[0][k])
		b := initMatcher(t, config, inputs[1][k]).Match(inputs[1][k])
		if !reflect.DeepEqual(a, b) {
			t.Errorf("input %d: %+v differs from %+v", k, a, b)
		}
		if routers[0].calls() != routers[1].calls() || routers[0].elements != routers[1].elements {
			t.Errorf("input %d: router counts differ: %d/%d calls, %d/%d elements", k, routers[0].calls(), routers[1].calls(), routers[0].elements, routers[1].elements)
		}
	}
}
