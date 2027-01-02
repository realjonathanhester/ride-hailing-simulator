// Package dispatch is the supply-aware dispatch matcher described in
// docs/spec.md. It ranks candidate cars by a dollar objective (rider wait
// plus supply-scaled deadhead), spends routing calls only when their bounded
// gain exceeds their cost, and can forward-dispatch a request to a busy car
// that frees up near the pickup. Select it with [hooks] matching = "dispatch"
// and configure it through [hooks] matching_config.
package dispatch

import (
	"fmt"
	"math"
	"sort"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// Name is the matching hook name.
const Name = "dispatch"

// Matcher is the dispatch matcher. It implements model.Matcher,
// model.MatcherInitializer and model.MatcherReporter.
type Matcher struct {
	config     Config
	configured bool
	info       model.SimulationInfo
	cost       TwoRateCost
	router     *meteredRouter
	supply     *gridSupply
	reposition *repositioner
	report     report
	batch      batchReport
}

// New returns a matcher with the default config until Init is called.
func New() *Matcher { return &Matcher{} }

// Init implements model.MatcherInitializer: it reads the [dispatch] table
// from the matching_config bytes.
func (m *Matcher) Init(init model.MatchInit) error {
	config, err := parseConfig(init.Config)
	if err != nil {
		return err
	}
	if config.BatchAssignmentEnabled && init.Settings.BatchMatchingIntervalSeconds == nil {
		return fmt.Errorf("dispatch config: batch_assignment_enabled needs the core setting batch_matching_interval_seconds, which sets the batch window")
	}
	m.report.close()
	m.setup(config)
	m.info = init.Simulation
	if init.Simulation.OutputDirectory != "" {
		if err := m.report.openStream(init.Simulation.OutputDirectory, m.config.AuditRegret); err != nil {
			return err
		}
	}
	return nil
}

// Close releases any streaming decision-log file and removes an unconsumed
// temporary file if the run ended before Summary completed.
func (m *Matcher) Close() error {
	return m.report.close()
}

func (m *Matcher) setup(config Config) {
	m.config = config
	m.configured = true
	m.cost = TwoRateCost{RiderValuePerHour: config.RiderValuePerHour, DriverCostPerHour: config.DriverCostPerHour, ReassignmentHysteresisDollars: config.ReassignmentHysteresisDollars}
	m.router = newMeteredRouter(&m.config)
	m.supply = newGridSupply(&m.config)
	m.reposition = newRepositioner(&m.config)
	m.report = report{}
	m.batch = batchReport{}
}

// cycle is the working state of one Match call.
type cycle struct {
	matcher          *Matcher
	config           *Config
	in               model.MatchInput
	supplies         []model.SupplyView // by supply_id
	byID             map[string]model.SupplyView
	work, original   map[string][]model.Stop
	changed          map[string]bool // plan changed this cycle: no further candidate use
	requests         []model.RequestView
	requestByID      map[string]model.RequestView
	unassigned       map[string]bool // status requested and not yet taken this cycle
	carGrid          *grid
	availabilityGrid *grid
	requestGrid      *grid
	// carCos and fromCos cache the cosine of each car's latitude and of its
	// availability location's latitude (0 until first used).
	carCos, fromCos []float64
	// reassignOnlyCar, when set, limits the candidates of an already assigned
	// request to this one car (new_car_only on supply_online).
	reassignOnlyCar string
}

// Match implements model.Matcher. One call is one cycle: observe, select
// work, decide each request in order, then emit plan changes.
func (m *Matcher) Match(in model.MatchInput) []model.PlanChange {
	if !m.configured {
		m.setup(DefaultConfig())
	}
	m.report.matchCalls++
	if m.config.CacheScope == "cycle" {
		m.router.cache = map[cacheKey]LegCost{}
	}
	m.router.router = in.Router
	if m.config.BatchAssignmentEnabled && in.Trigger != model.TriggerBatchTick {
		// Batch assignment: every call between ticks only observes, so
		// requests wait for the next tick.
		m.supply.Observe(in)
		return nil
	}
	cy := m.newCycle(in)
	m.supply.Observe(in)
	m.supply.cycle = cy

	order := func(list []model.RequestView) {
		sort.Slice(list, func(i, j int) bool {
			if list[i].RequestedAt != list[j].RequestedAt {
				return list[i].RequestedAt < list[j].RequestedAt
			}
			return list[i].RequestID < list[j].RequestID
		})
	}
	var open, assigned []model.RequestView
	reassign := in.Settings.ReassignmentEnabled && (in.Trigger == model.TriggerSupplyOnline || in.Trigger == model.TriggerBatchTick)
	for _, r := range cy.requests {
		switch {
		case r.Status == model.StatusRequested:
			open = append(open, r)
		case r.Status == model.StatusAssigned && reassign:
			assigned = append(assigned, r)
		}
	}
	order(open)
	order(assigned)
	// new_car_only: on supply_online an assigned request is only compared with
	// the car that just came online. An empty TriggerSupplyID (a core that does
	// not set it) falls back to re-deciding against every car.
	newCarOnly := reassign && in.Trigger == model.TriggerSupplyOnline && m.config.ReassignmentMode == ReassignmentNewCarOnly && in.TriggerSupplyID != ""
	if m.config.BatchAssignmentEnabled {
		cy.assignBatch(open)
		open = nil
	}
	for _, r := range open {
		cy.decide(r)
	}
	if newCarOnly {
		cy.reassignOnlyCar = in.TriggerSupplyID
	}
	for _, r := range assigned {
		cy.decide(r)
	}
	cy.reassignOnlyCar = ""
	var changes []model.PlanChange
	for _, s := range cy.supplies {
		if !equalPlans(cy.work[s.SupplyID], cy.original[s.SupplyID]) {
			changes = append(changes, model.PlanChange{SupplyID: s.SupplyID, Plan: cy.work[s.SupplyID]})
		}
	}
	if m.config.RepositionEnabled {
		changes = append(changes, m.reposition.reposition(cy)...)
	}
	return changes
}

func (m *Matcher) newCycle(in model.MatchInput) *cycle {
	referenceLat := (m.info.Bounds.Min.Lat + m.info.Bounds.Max.Lat) / 2
	if referenceLat == 0 && len(in.Supplies) > 0 {
		referenceLat = in.Supplies[0].Location.Lat
	}
	cy := &cycle{
		matcher: m, config: &m.config, in: in,
		byID: map[string]model.SupplyView{}, work: map[string][]model.Stop{}, original: map[string][]model.Stop{},
		changed: map[string]bool{}, requestByID: map[string]model.RequestView{}, unassigned: map[string]bool{},
		carGrid: newGrid(m.config.GridCellMeters, referenceLat), availabilityGrid: newGrid(m.config.GridCellMeters, referenceLat),
		requestGrid: newGrid(m.config.GridCellMeters, referenceLat),
	}
	cy.requests = append([]model.RequestView(nil), in.Requests...)
	sort.Slice(cy.requests, func(i, j int) bool { return cy.requests[i].RequestID < cy.requests[j].RequestID })
	for i, r := range cy.requests {
		cy.requestByID[r.RequestID] = r
		if r.Status == model.StatusRequested {
			cy.unassigned[r.RequestID] = true
			cy.requestGrid.add(r.Origin, i)
		}
	}
	cy.supplies = append([]model.SupplyView(nil), in.Supplies...)
	cy.carCos, cy.fromCos = make([]float64, len(cy.supplies)), make([]float64, len(cy.supplies))
	sort.Slice(cy.supplies, func(i, j int) bool { return cy.supplies[i].SupplyID < cy.supplies[j].SupplyID })
	for i, s := range cy.supplies {
		cy.byID[s.SupplyID] = s
		var plan []model.Stop
		for _, w := range s.Plan {
			location := w.Location
			plan = append(plan, model.Stop{RequestID: w.RequestID, Type: w.Type, Location: &location})
		}
		cy.work[s.SupplyID], cy.original[s.SupplyID] = plan, plan
		cy.carGrid.add(s.Location, i)
		if _, from, ok := cy.availability(s); ok {
			cy.availabilityGrid.add(from, i)
		}
	}
	return cy
}

// decide generates, bounds, prunes, evaluates and chooses for one request,
// then applies the choice to the working plans.
func (cy *cycle) decide(r model.RequestView) {
	m := cy.matcher
	current := ""
	if r.Status == model.StatusAssigned {
		current = r.SupplyID
		car, ok := cy.byID[current]
		if !ok || (m.config.LockForwardDispatch && forwardDispatched(car, r.RequestID)) {
			return
		}
	}
	before := m.router.ledger
	var context SupplyContext
	var candidates []*Candidate
	if current != "" && cy.reassignOnlyCar != "" {
		// new_car_only: with no candidate besides the current car nothing can
		// change (the request stays, which is not a decision), so skip the
		// supply context, which is the expensive part.
		candidates = cy.generate(r, current)
		if len(candidates) == 0 || (len(candidates) == 1 && candidates[0].current) {
			return
		}
		context = m.supply.Context(r.Origin, cy.in.Now)
	} else {
		context = m.supply.Context(r.Origin, cy.in.Now)
		candidates = cy.generate(r, current)
	}
	kept := cy.prune(r, candidates, context)
	cy.evaluate(r, kept, context)
	chosen := cy.choose(r, kept)
	if current != "" && (chosen == nil || chosen.current) {
		return // the request stays where it is; not a decision
	}
	row := decisionRow{
		decidedAt: cy.in.Now, trigger: cy.in.Trigger, requestID: r.RequestID, kind: KindNone, previousSupplyID: current,
		generated: len(candidates), kept: len(kept), context: context,
		routerEvaluations: m.router.ledger.Requests - before.Requests, elementsCharged: m.router.ledger.Elements - before.Elements,
		cacheHits: m.router.ledger.CacheHits - before.CacheHits, routingCost: m.router.ledger.Charged - before.Charged,
	}
	if chosen != nil {
		row.supplyID, row.kind, row.fidelity, row.estimate, row.cost = chosen.Plans[0].SupplyID, chosen.Kind, chosen.Fidelity, *chosen.Estimate, chosen.cost
		row.waitCost, row.deadheadCost = m.cost.parts(*chosen.Estimate, context)
		if m.config.AuditRegret {
			row.regret = cy.regret(r, kept, chosen, context)
		}
		cy.apply(r, chosen, current)
	}
	m.report.add(row)
}

// evaluate exacts candidates in bound order under the routing-cost stopping
// rule: spend a call only when J* minus the bound exceeds the call's dollar
// cost. Cached legs are free and always exacted.
func (cy *cycle) evaluate(r model.RequestView, kept []*Candidate, context SupplyContext) {
	m := cy.matcher
	best, haveExact := math.Inf(1), false
	for _, c := range kept {
		if c.current {
			best, haveExact = math.Min(best, c.cost), true
		}
	}
	if !haveExact {
		for _, c := range kept {
			best = math.Min(best, c.cost)
		}
	}
	stopped := false
	for _, c := range kept {
		if c.current {
			continue
		}
		plan := c.Plans[0]
		pair := []LegPair{{From: plan.AvailableFrom, To: r.Origin}}
		if !m.router.cached(pair[0], plan.AvailableAt) && (stopped || !(best-c.boundCost > m.router.callCost(pair, plan.AvailableAt))) {
			stopped, c.skipped = true, true
			continue
		}
		legs, err := m.router.Legs(pair, plan.AvailableAt)
		if err != nil {
			c.skipped = true
			continue
		}
		estimate := PlanEstimate{WaitSeconds: plan.AvailableAt - cy.in.Now + legs[0].DurationSeconds, DeadheadSeconds: legs[0].DurationSeconds, DeadheadMeters: legs[0].DistanceMeters, Exact: true}
		c.Estimate, c.Fidelity = &estimate, TierLeg
		c.cost = m.cost.Cost(*c, estimate, context)
		if !haveExact {
			best, haveExact = c.cost, true
		} else {
			best = math.Min(best, c.cost)
		}
	}
}

// choose picks the minimum exact J among candidates that meet the pickup
// deadline and the forward-dispatch extra-wait cap, or the minimum tier-1 J
// when nothing was exacted. Ties go to lower wait, then lower supply_id.
func (cy *cycle) choose(r model.RequestView, kept []*Candidate) *Candidate {
	bestOpenWait, haveOpen := int64(math.MaxInt64), false
	for _, c := range kept {
		if c.Kind == KindOpen && !c.current && c.Estimate.WaitSeconds < bestOpenWait {
			bestOpenWait, haveOpen = c.Estimate.WaitSeconds, true
		}
	}
	allowed := func(c *Candidate) bool {
		if c.current {
			return true
		}
		if deadline := cy.pickupArrivalDeadline(r); deadline != nil && c.Estimate.WaitSeconds > *deadline-cy.in.Now {
			return false
		}
		return c.Kind != KindForwardDispatch || !haveOpen || c.Estimate.WaitSeconds <= bestOpenWait+cy.config.ForwardDispatchMaxExtraWaitSeconds
	}
	pick := func(exactOnly bool) *Candidate {
		var best *Candidate
		for _, c := range kept {
			if (exactOnly && !c.Estimate.Exact) || !allowed(c) {
				continue
			}
			if best == nil || better(c, best) {
				best = c
			}
		}
		return best
	}
	if chosen := pick(true); chosen != nil {
		return chosen
	}
	return pick(false)
}

func better(a, b *Candidate) bool {
	if a.cost != b.cost {
		return a.cost < b.cost
	}
	if a.Estimate.WaitSeconds != b.Estimate.WaitSeconds {
		return a.Estimate.WaitSeconds < b.Estimate.WaitSeconds
	}
	return a.Plans[0].SupplyID < b.Plans[0].SupplyID
}

// regret (audit_regret only) prices every kept candidate exactly, outside
// the ledger and the cache, and returns the chosen J minus the best J.
func (cy *cycle) regret(r model.RequestView, kept []*Candidate, chosen *Candidate, context SupplyContext) float64 {
	exactCost := func(c *Candidate) (float64, int64, bool) {
		if c.Estimate.Exact {
			return c.cost, c.Estimate.WaitSeconds, true
		}
		plan := c.Plans[0]
		leg, err := routeOne(cy.in.Router, LegPair{From: plan.AvailableFrom, To: r.Origin}, plan.AvailableAt)
		if err != nil {
			return 0, 0, false
		}
		e := PlanEstimate{WaitSeconds: plan.AvailableAt - cy.in.Now + leg.DurationSeconds, DeadheadSeconds: leg.DurationSeconds, Exact: true}
		return cy.matcher.cost.Cost(*c, e, context), e.WaitSeconds, true
	}
	chosenCost, _, ok := exactCost(chosen)
	if !ok {
		return 0
	}
	best, deadline := chosenCost, cy.pickupArrivalDeadline(r)
	for _, c := range kept {
		if cost, wait, ok := exactCost(c); ok && cost < best && (deadline == nil || c.current || wait <= *deadline-cy.in.Now) {
			best = cost
		}
	}
	return chosenCost - best
}

// apply moves the request onto the chosen car's working plan.
func (cy *cycle) apply(r model.RequestView, chosen *Candidate, current string) {
	if current != "" {
		var kept []model.Stop
		for _, stop := range cy.work[current] {
			if stop.RequestID != r.RequestID {
				kept = append(kept, stop)
			}
		}
		cy.work[current], cy.changed[current] = kept, true
	}
	plan := chosen.Plans[0]
	cy.work[plan.SupplyID], cy.changed[plan.SupplyID] = plan.After, true
	delete(cy.unassigned, r.RequestID)
}

func equalPlans(a, b []model.Stop) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if !model.SameStop(a[i], b[i]) {
			return false
		}
	}
	return true
}
