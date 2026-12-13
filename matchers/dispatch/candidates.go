package dispatch

import (
	"math"
	"sort"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
)

// CandidateGenerator, Pruner and Assigner name the steps of a match cycle.
// v1 implements them as cycle methods (sequential assignment); batch
// assignment can replace Assigner later.
type (
	CandidateGenerator interface {
		Generate(cy *cycle, r model.RequestView) []Candidate
	}
	Pruner interface {
		Prune(cy *cycle, r model.RequestView, cs []Candidate) []Candidate
	}
	Assigner interface {
		Assign(cy *cycle, requests []model.RequestView) []model.PlanChange
	}
)

// generate returns the open cars and forward-dispatch cars nearest the
// pickup (each up to its limit, within candidate_radius_meters, ties to the
// lower supply_id), plus the request's current car when it has one.
func (cy *cycle) generate(r model.RequestView, current string) []*Candidate {
	c := cy.config
	p := r.Origin
	type ranked struct {
		index    int
		distance int64
	}
	var open, busy []ranked
	usable := func(car model.SupplyView) bool {
		return car.SupplyID != current && car.NumAvailableSeats >= r.NumRequestedSeats
	}
	radius := c.CandidateRadiusMeters
	cosP := routing.CosLatitude(p)
	openNearest, busyNearest := newNearestDistances(c.OpenCandidateLimit, radius), newNearestDistances(c.BusyCandidateLimit, radius)
	visitOpen := func(indexes []int) {
		for _, i := range indexes {
			car := cy.supplies[i]
			if usable(car) && cy.isOpen(car) {
				if d := routing.HaversineMetersWithCosines(car.Location, p, cy.locationCos(i), cosP); d <= radius {
					open = append(open, ranked{i, d})
					openNearest.add(d)
				}
			}
		}
	}
	visitBusy := func(indexes []int) {
		for _, i := range indexes {
			car := cy.supplies[i]
			if !usable(car) {
				continue
			}
			if _, from, ok := cy.forwardEligible(car); ok {
				if d := routing.HaversineMetersWithCosines(from, p, cy.availabilityCos(i, from), cosP); d <= radius {
					busy = append(busy, ranked{i, d})
					busyNearest.add(d)
				}
			}
		}
	}
	if current != "" && cy.reassignOnlyCar != "" {
		// new_car_only: the one car that just came online, found by supply_id.
		if i, ok := cy.supplyIndex(cy.reassignOnlyCar); ok {
			visitOpen([]int{i})
			visitBusy([]int{i})
		}
	} else {
		// Search outward ring by ring until no unseen car can be among the
		// nearest limit (or within the radius). The sort below then picks
		// exactly what sorting every car within the radius would.
		if c.OpenCandidateLimit > 0 {
			cy.carGrid.rings(p, openNearest.bound, visitOpen)
		}
		if c.BusyCandidateLimit > 0 {
			cy.availabilityGrid.rings(p, busyNearest.bound, visitBusy)
		}
	}
	var out []*Candidate
	for _, set := range []struct {
		cars  []ranked
		limit int
		kind  CandidateKind
	}{{open, c.OpenCandidateLimit, KindOpen}, {busy, c.BusyCandidateLimit, KindForwardDispatch}} {
		sort.Slice(set.cars, func(i, j int) bool {
			if set.cars[i].distance != set.cars[j].distance {
				return set.cars[i].distance < set.cars[j].distance
			}
			return cy.supplies[set.cars[i].index].SupplyID < cy.supplies[set.cars[j].index].SupplyID
		})
		if len(set.cars) > set.limit {
			set.cars = set.cars[:set.limit]
		}
		for _, entry := range set.cars {
			car := cy.supplies[entry.index]
			availableAt, from := cy.in.Now, car.Location
			if set.kind == KindForwardDispatch {
				availableAt, from, _ = cy.forwardEligible(car)
			}
			before := cy.work[car.SupplyID]
			after := append(append([]model.Stop(nil), before...),
				model.Stop{RequestID: r.RequestID, Type: model.Pickup}, model.Stop{RequestID: r.RequestID, Type: model.Dropoff})
			out = append(out, &Candidate{
				Kind: set.kind, Requests: []string{r.RequestID}, move: current != "",
				Plans: []CarPlan{{SupplyID: car.SupplyID, Before: before, After: after, AvailableAt: availableAt, AvailableFrom: from}},
			})
		}
	}
	if current != "" {
		if candidate := cy.currentCandidate(r, current); candidate != nil {
			out = append(out, candidate)
		}
	}
	return out
}

// nearestDistances tracks the limit smallest distances seen. bound is the
// largest distance an unseen car could have and still be kept: the radius,
// or, once limit cars are found, the limit-th smallest distance (a car at
// exactly that distance can still win the supply_id tie-break).
type nearestDistances struct {
	limit  int
	radius int64
	best   []int64 // ascending, at most limit long
}

func newNearestDistances(limit int, radius int64) *nearestDistances {
	return &nearestDistances{limit: limit, radius: radius, best: make([]int64, 0, max(limit, 0))}
}

func (n *nearestDistances) add(d int64) {
	if n.limit <= 0 || (len(n.best) == n.limit && d >= n.best[n.limit-1]) {
		return
	}
	if len(n.best) < n.limit {
		n.best = append(n.best, d)
	} else {
		n.best[n.limit-1] = d
	}
	for j := len(n.best) - 1; j > 0 && n.best[j] < n.best[j-1]; j-- {
		n.best[j], n.best[j-1] = n.best[j-1], n.best[j]
	}
}

func (n *nearestDistances) bound() int64 {
	if n.limit > 0 && len(n.best) == n.limit {
		return min(n.radius, n.best[n.limit-1])
	}
	return n.radius
}

// locationCos is the cosine of car i's latitude, computed once per cycle.
func (cy *cycle) locationCos(i int) float64 {
	if cy.carCos[i] == 0 { // zero only when unset (or at a pole, where it is recomputed)
		cy.carCos[i] = routing.CosLatitude(cy.supplies[i].Location)
	}
	return cy.carCos[i]
}

// availabilityCos is the cosine of the latitude car i frees up at, computed
// once per cycle; from is fixed for the cycle (availability reads the car's
// input plan).
func (cy *cycle) availabilityCos(i int, from model.Location) float64 {
	if cy.fromCos[i] == 0 {
		cy.fromCos[i] = routing.CosLatitude(from)
	}
	return cy.fromCos[i]
}

// supplyIndex is the position of a car in cy.supplies (sorted by supply_id).
func (cy *cycle) supplyIndex(supplyID string) (int, bool) {
	i := sort.Search(len(cy.supplies), func(i int) bool { return cy.supplies[i].SupplyID >= supplyID })
	return i, i < len(cy.supplies) && cy.supplies[i].SupplyID == supplyID
}

// currentCandidate prices keeping the request on its car, for free, from
// the pickup eta_at in the car's plan.
func (cy *cycle) currentCandidate(r model.RequestView, current string) *Candidate {
	car, ok := cy.byID[current]
	if !ok {
		return nil
	}
	for _, w := range car.Plan {
		if w.RequestID == r.RequestID && w.Type == model.Pickup {
			kind := KindOpen
			if forwardDispatched(car, r.RequestID) {
				kind = KindForwardDispatch
			}
			wait := w.EtaAt - cy.in.Now
			if wait < 0 {
				wait = 0
			}
			estimate := PlanEstimate{WaitSeconds: wait, Exact: true}
			return &Candidate{
				Kind: kind, Requests: []string{r.RequestID}, current: true,
				Plans:    []CarPlan{{SupplyID: current, Before: cy.work[current], After: cy.work[current], AvailableAt: cy.in.Now, AvailableFrom: car.Location}},
				Bound:    estimate,
				Estimate: &estimate,
				Fidelity: TierLeg,
			}
		}
	}
	return nil
}

// estimateFor returns the tier-0 bound or the tier-1 estimate of a
// candidate: the time until the car is free plus one leg to the pickup.
func (cy *cycle) estimateFor(candidate *Candidate, p model.Location, tier Tier) PlanEstimate {
	c := cy.config
	plan := candidate.Plans[0]
	distance := float64(routing.HaversineMeters(plan.AvailableFrom, p))
	var leg, meters int64
	if tier == TierBound {
		leg = int64(math.Floor(distance / c.LowerBoundSpeedMetersPerSecond))
		meters = int64(distance)
	} else {
		leg = int64(math.Round(distance * c.EstimateDetourFactor / c.EstimateSpeedMetersPerSecond))
		meters = int64(math.Round(distance * c.EstimateDetourFactor))
	}
	return PlanEstimate{WaitSeconds: plan.AvailableAt - cy.in.Now + leg, DeadheadSeconds: leg, DeadheadMeters: meters}
}

// prune bounds every candidate, then drops those the rider would cancel on
// and forward-dispatch cars too far behind the best open car, and sorts the
// rest by bound, then supply_id.
func (cy *cycle) prune(r model.RequestView, candidates []*Candidate, context SupplyContext) []*Candidate {
	c := cy.config
	bestOpenWait, haveOpen := int64(math.MaxInt64), false
	for _, candidate := range candidates {
		if candidate.current {
			candidate.boundCost = cy.matcher.cost.Cost(*candidate, candidate.Bound, context)
			candidate.cost = candidate.boundCost
			continue
		}
		candidate.Bound = cy.estimateFor(candidate, r.Origin, TierBound)
		estimate := cy.estimateFor(candidate, r.Origin, TierEstimate)
		candidate.Estimate, candidate.Fidelity = &estimate, TierEstimate
		candidate.boundCost = cy.matcher.cost.Cost(*candidate, candidate.Bound, context)
		candidate.cost = cy.matcher.cost.Cost(*candidate, estimate, context)
		if candidate.Kind == KindOpen && estimate.WaitSeconds < bestOpenWait {
			bestOpenWait, haveOpen = estimate.WaitSeconds, true
		}
	}
	var kept []*Candidate
	for _, candidate := range candidates {
		if !candidate.current {
			if deadline := cy.pickupArrivalDeadline(r); deadline != nil && candidate.Bound.WaitSeconds > *deadline-cy.in.Now {
				continue
			}
			if candidate.Kind == KindForwardDispatch && haveOpen && candidate.Bound.WaitSeconds > bestOpenWait+c.ForwardDispatchMaxExtraWaitSeconds {
				continue
			}
		}
		kept = append(kept, candidate)
	}
	sort.SliceStable(kept, func(i, j int) bool {
		if kept[i].boundCost != kept[j].boundCost {
			return kept[i].boundCost < kept[j].boundCost
		}
		return kept[i].Plans[0].SupplyID < kept[j].Plans[0].SupplyID
	})
	return kept
}

// pickupDeadline is the latest pickup before the rider cancels, or nil when
// unknown. An assigned request's cancel_at is its pickup deadline. An open
// request's cancel_at may be its assignment deadline instead, which assigning
// it now meets, so its pickup deadline is requested_at plus the core
// max_request_to_pickup_seconds when that is set.
func (cy *cycle) pickupDeadline(r model.RequestView) *int64 {
	if r.Status != model.StatusRequested {
		return r.CancelAt
	}
	if limit := cy.in.Settings.MaxRequestToPickupSeconds; limit != nil {
		deadline := r.RequestedAt + *limit
		return &deadline
	}
	return nil
}

// pickupArrivalDeadline is the latest driver arrival that still leaves
// pickup_dwell_seconds to board before the pickup deadline. The core cancels
// a rider still in driver_arrived at requested_at + max_request_to_pickup.
func (cy *cycle) pickupArrivalDeadline(r model.RequestView) *int64 {
	deadline := cy.pickupDeadline(r)
	if deadline == nil {
		return nil
	}
	at := *deadline - cy.in.Settings.PickupDwellSeconds
	return &at
}
