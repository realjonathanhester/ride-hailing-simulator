package dispatch

import "github.com/realjonathanhester/ride-hailing-simulator/model"

// isOpen reports whether a car can take a request with an empty plan:
// idle or repositioning, nothing planned, untouched this cycle.
func (cy *cycle) isOpen(car model.SupplyView) bool {
	return (car.State == model.StateIdle || car.State == model.StateRepositioning) &&
		len(cy.work[car.SupplyID]) == 0 && !cy.changed[car.SupplyID]
}

// availability returns when and where a busy car frees up: the last planned
// dropoff's ETA plus the dropoff dwell, read from the plan (no router call).
// ok is false for cars that are not busy-shaped: not en_route or on_trip,
// an empty plan, a plan ending in a pickup, a plan with handoff stops, or a
// plan already changed this cycle.
func (cy *cycle) availability(car model.SupplyView) (availableAt int64, from model.Location, ok bool) {
	if car.State != model.StateEnRoute && car.State != model.StateOnTrip {
		return 0, model.Location{}, false
	}
	if len(car.Plan) == 0 || cy.changed[car.SupplyID] || cy.hasHandoffStop(car) {
		return 0, model.Location{}, false
	}
	last := car.Plan[len(car.Plan)-1]
	if last.Type != model.Dropoff {
		return 0, model.Location{}, false
	}
	availableAt = last.EtaAt
	if availableAt < cy.in.Now {
		availableAt = cy.in.Now
	}
	return availableAt + cy.in.Settings.DropoffDwellSeconds, last.Location, true
}

// hasHandoffStop reports whether a plan holds a handoff stop: a dropoff away
// from the rider's destination, or a pickup of a rider being handed off.
// With handoffs enabled, a dropoff of a rider who is not in the request view
// (already aboard) can't be checked against its destination, so it counts
// as a possible handoff and the car is left alone.
func (cy *cycle) hasHandoffStop(car model.SupplyView) bool {
	for _, w := range car.Plan {
		r, inView := cy.requestByID[w.RequestID]
		switch {
		case w.Type == model.Pickup && inView && r.HandoffLocation != nil:
			return true
		case w.Type == model.Dropoff && inView && w.Location != r.Destination:
			return true
		case w.Type == model.Dropoff && !inView && cy.in.Settings.HandoffsEnabled:
			return true
		}
	}
	return false
}

// forwardEligible applies the forward-dispatch eligibility rules except the
// radius, which generation checks.
func (cy *cycle) forwardEligible(car model.SupplyView) (availableAt int64, from model.Location, ok bool) {
	c := cy.config
	if !c.ForwardDispatchEnabled {
		return 0, model.Location{}, false
	}
	availableAt, from, ok = cy.availability(car)
	if !ok || availableAt-cy.in.Now > c.ForwardDispatchMaxRemainingSeconds {
		return 0, model.Location{}, false
	}
	// A queued pickup is one that sits behind another rider's dropoff. The
	// car's own current pickup (en_route) is not queued.
	queued := 0
	for _, w := range car.Plan {
		if w.Type == model.Pickup && forwardDispatched(car, w.RequestID) {
			queued++
		}
	}
	return availableAt, from, queued < c.ForwardDispatchMaxChain
}

// forwardDispatched reports whether the request's pickup waits behind another
// rider's dropoff in its car's plan.
func forwardDispatched(car model.SupplyView, requestID string) bool {
	for _, w := range car.Plan {
		if w.RequestID == requestID && w.Type == model.Pickup {
			return false
		}
		if w.RequestID != requestID && w.Type == model.Dropoff {
			return true
		}
	}
	return false
}
