package tests

import (
	"errors"
	"math"

	"github.com/realjonathanhester/ride-hailing-simulator/driverbehavior"
	"github.com/realjonathanhester/ride-hailing-simulator/matching"
	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

var ferryBuilding = model.Location{Lat: 37.795490, Lng: -122.393680}

// observedSupply is one supply view a reposition test matcher saw on a batch tick.
type observedSupply struct {
	at   int64
	view model.SupplyView
}

// observedSupplies collects every supply view the reposition test matchers
// see on batch ticks. Tests reset it before simulating.
var observedSupplies []observedSupply

// repositionMatcher matches requests with greedy and, on batch ticks, sends
// every idle or repositioning car it hasn't changed to target. With once it
// sends each car at most one time; otherwise it repeats the same target on
// every tick, which the simulator must treat as a no-op.
type repositionMatcher struct {
	greedy *matching.Greedy
	target model.Location
	once   bool
	sent   map[string]bool
}

func (m *repositionMatcher) Match(in model.MatchInput) []model.PlanChange {
	changes := m.greedy.Match(in)
	if in.Trigger != model.TriggerBatchTick {
		return changes
	}
	changed := map[string]bool{}
	for _, c := range changes {
		changed[c.SupplyID] = true
	}
	for _, s := range in.Supplies {
		observedSupplies = append(observedSupplies, observedSupply{in.Now, s})
		if changed[s.SupplyID] || len(s.Plan) > 0 || (m.once && m.sent[s.SupplyID]) {
			continue
		}
		if s.State != model.StateIdle && s.State != model.StateRepositioning {
			continue
		}
		target := m.target
		changes = append(changes, model.PlanChange{SupplyID: s.SupplyID, Reposition: &target})
		m.sent[s.SupplyID] = true
	}
	return changes
}

// invalidRepositionMatcher sends one invalid reposition per batch tick at
// fixed offsets from T, then a valid one at T+900.
type invalidRepositionMatcher struct{ greedy *matching.Greedy }

func (m *invalidRepositionMatcher) Match(in model.MatchInput) []model.PlanChange {
	changes := m.greedy.Match(in)
	if in.Trigger != model.TriggerBatchTick {
		return changes
	}
	const car = "car_at_kezar_stadium"
	to := func(l model.Location) *model.Location { return &l }
	switch in.Now - T {
	case 120: // the car is on its trip
		changes = append(changes, model.PlanChange{SupplyID: car, Reposition: to(unionSquare)})
	case 660: // not a number
		changes = append(changes, model.PlanChange{SupplyID: car, Reposition: to(model.Location{Lat: math.NaN(), Lng: unionSquare.Lng})})
	case 720: // a plan and a reposition together
		changes = append(changes, model.PlanChange{SupplyID: car, Plan: []model.Stop{{RequestID: "kezar_stadium_to_coit_tower", Type: model.Pickup}}, Reposition: to(unionSquare)})
	case 780: // two changes for one car
		changes = append(changes, model.PlanChange{SupplyID: car, Reposition: to(unionSquare)}, model.PlanChange{SupplyID: car, Reposition: to(ferryBuilding)})
	case 840: // latitude off the globe
		changes = append(changes, model.PlanChange{SupplyID: car, Reposition: to(model.Location{Lat: 95, Lng: unionSquare.Lng})})
	case 900:
		changes = append(changes, model.PlanChange{SupplyID: car, Reposition: to(unionSquare)})
	}
	return changes
}

// declineRepositionDriver declines every matcher reposition.
type declineRepositionDriver struct{ driverbehavior.Simple }

func (declineRepositionDriver) OnRepositionOffered(model.DriverState, model.Location) *model.Location {
	return nil
}

// overrideRepositionDriver drives to the Ferry Building whatever the matcher asks.
type overrideRepositionDriver struct{ driverbehavior.Simple }

func (overrideRepositionDriver) OnRepositionOffered(model.DriverState, model.Location) *model.Location {
	target := ferryBuilding
	return &target
}

// failsToFerryBuildingRouter is the straight-line router, except that it
// can't route to the Ferry Building.
type failsToFerryBuildingRouter struct{ model.Router }

func (r failsToFerryBuildingRouter) Route(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error) {
	for _, w := range waypoints {
		if w == ferryBuilding {
			return nil, errors.New("no route to the Ferry Building")
		}
	}
	return r.Router.Route(start, waypoints, departAt)
}

func init() {
	registerReposition := func(name string, target model.Location, once bool) {
		mustRegister(runner.RegisterMatcher(name, func() (model.Matcher, error) {
			return &repositionMatcher{greedy: matching.NewGreedy(), target: target, once: once, sent: map[string]bool{}}, nil
		}))
	}
	registerReposition("reposition_to_union_square_repeating_matcher", unionSquare, false)
	registerReposition("reposition_to_union_square_once_matcher", unionSquare, true)
	registerReposition("reposition_to_ferry_building_once_matcher", ferryBuilding, true)
	registerReposition("reposition_to_kezar_once_matcher", kezarStadium, true)
	mustRegister(runner.RegisterMatcher("invalid_reposition_matcher", func() (model.Matcher, error) {
		return &invalidRepositionMatcher{greedy: matching.NewGreedy()}, nil
	}))
	mustRegister(runner.RegisterDriverBehavior("decline_reposition_driver", func() (model.DriverBehavior, error) {
		return declineRepositionDriver{}, nil
	}))
	mustRegister(runner.RegisterDriverBehavior("override_reposition_to_ferry_building_driver", func() (model.DriverBehavior, error) {
		return overrideRepositionDriver{}, nil
	}))
	mustRegister(runner.RegisterRouter("fails_to_ferry_building_router", func(settings model.Settings) (model.Router, error) {
		straight, err := routing.NewStraightLine(settings.AverageSpeedMetersPerSecond)
		if err != nil {
			return nil, err
		}
		return failsToFerryBuildingRouter{straight}, nil
	}))
}

func mustRegister(err error) {
	if err != nil {
		panic(err)
	}
}
