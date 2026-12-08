package dispatch

import (
	"bytes"
	"encoding/csv"
	"fmt"
	"math"
	"sort"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// BatchTicksFile is written only when batch assignment is on: one row per
// batch tick, for the batch-size distribution.
const BatchTicksFile = "batch_ticks.csv"

var batchTickColumns = []string{"decided_at", "requests", "cars", "edges", "assigned", "solves", "elements_charged"}

type batchTickRow struct {
	decidedAt                               int64
	requests, cars, edges, assigned, solves int
	elementsCharged                         int64
}

// batchReport accumulates batch ticks over the run.
type batchReport struct {
	rows []batchTickRow
	// failure is the first gating-loop error, reported by Summary.
	failure error
}

// batchRow is one request's working state in a batch solve.
type batchRow struct {
	request      model.RequestView
	context      SupplyContext
	generated    int
	kept         []*Candidate
	edges        []*batchEdge
	bestOpenWait int64
	haveOpen     bool
	ledger       Ledger // routing spent on this request's edges
}

// runGatedAssignment is gatedAssignment; tests replace it to force a failure.
var runGatedAssignment = gatedAssignment

// assignBatch assigns the open requests jointly: one min-cost assignment of
// requests to cars over the generated and pruned candidates, under the
// routing-call gating loop (docs/spec.md, Batch assignment). It applies the
// choices to the working plans and writes one decision row per request.
func (cy *cycle) assignBatch(open []model.RequestView) {
	m := cy.matcher
	byID := append([]model.RequestView(nil), open...)
	sort.Slice(byID, func(i, j int) bool { return byID[i].RequestID < byID[j].RequestID })

	rows := make([]*batchRow, len(byID))
	columnOf := map[string]int{}
	var cars []string
	for i, r := range byID {
		row := &batchRow{request: r, context: m.supply.Context(r.Origin, cy.in.Now)}
		candidates := cy.generate(r, "")
		row.generated = len(candidates)
		row.kept = cy.prune(r, candidates, row.context)
		row.bestOpenWait = math.MaxInt64
		for _, c := range row.kept {
			if c.Kind == KindOpen && c.Estimate.WaitSeconds < row.bestOpenWait {
				row.bestOpenWait, row.haveOpen = c.Estimate.WaitSeconds, true
			}
			if _, ok := columnOf[c.Plans[0].SupplyID]; !ok {
				columnOf[c.Plans[0].SupplyID] = -1
				cars = append(cars, c.Plans[0].SupplyID)
			}
		}
		rows[i] = row
	}
	sort.Strings(cars)
	for j, id := range cars {
		columnOf[id] = j
	}
	var edges []*batchEdge
	for i, row := range rows {
		for _, c := range row.kept {
			e := &batchEdge{Row: i, Column: columnOf[c.Plans[0].SupplyID], Cost: c.boundCost, candidate: c}
			row.edges = append(row.edges, e)
			edges = append(edges, e)
		}
	}

	before := m.router.ledger
	settle := func(e *batchEdge) { cy.settleBatchEdge(rows[e.Row], e) }
	assigned, solves, err := runGatedAssignment(len(rows), len(cars), edges, settle, len(edges)+1)
	if err != nil {
		// Unreachable while every round settles at least one edge. Match
		// can't return an error, so record it and assign nothing on this
		// tick; Summary reports it, and the runner fails the run.
		m.batch.failure = err
		return
	}

	tick := batchTickRow{decidedAt: cy.in.Now, requests: len(rows), cars: len(cars), edges: len(edges), solves: solves,
		elementsCharged: m.router.ledger.Elements - before.Elements}
	chosen := make([]*Candidate, len(rows))
	for i, column := range assigned {
		if column < 0 {
			continue
		}
		for _, e := range rows[i].edges {
			if e.Column == column {
				chosen[i] = e.candidate
			}
		}
		tick.assigned++
	}
	m.batch.rows = append(m.batch.rows, tick)

	// Decision rows in the sequential order: oldest requested_at, then ID.
	order := make([]int, len(rows))
	for i := range order {
		order[i] = i
	}
	sort.Slice(order, func(a, b int) bool {
		ra, rb := rows[order[a]].request, rows[order[b]].request
		if ra.RequestedAt != rb.RequestedAt {
			return ra.RequestedAt < rb.RequestedAt
		}
		return ra.RequestID < rb.RequestID
	})
	for _, i := range order {
		row, c := rows[i], chosen[i]
		decision := decisionRow{
			decidedAt: cy.in.Now, trigger: cy.in.Trigger, requestID: row.request.RequestID, kind: KindNone,
			generated: row.generated, kept: len(row.kept), context: row.context,
			routerEvaluations: row.ledger.Requests, elementsCharged: row.ledger.Elements, cacheHits: row.ledger.CacheHits, routingCost: row.ledger.Charged,
		}
		if c != nil {
			decision.supplyID, decision.kind, decision.fidelity, decision.estimate, decision.cost = c.Plans[0].SupplyID, c.Kind, c.Fidelity, *c.Estimate, c.cost
			decision.waitCost, decision.deadheadCost = m.cost.parts(*c.Estimate, row.context)
			if cy.config.AuditRegret {
				decision.regret = cy.regret(row.request, row.kept, c, row.context)
			}
			cy.apply(row.request, c, "")
		}
		m.report.add(decision)
	}
}

// settleBatchEdge settles one chosen edge under the per-edge dollar rule,
// the batch form of evaluate: spend the routing call only when the
// request's best known J minus the edge's lower bound exceeds the call's
// dollar cost. Cached legs are free and always exacted. A skipped edge keeps
// its tier-1 estimate; an edge whose exact wait misses the pickup deadline,
// or a forward-dispatch edge whose exact wait is too far behind the best
// open car's tier-1 wait, or one the router can't route, becomes infeasible.
func (cy *cycle) settleBatchEdge(row *batchRow, e *batchEdge) {
	m, c, r := cy.matcher, e.candidate, row.request
	best, haveExact := math.Inf(1), false
	for _, other := range row.edges {
		if other.Exact && !other.Infeasible {
			best, haveExact = math.Min(best, other.Cost), true
		}
	}
	if !haveExact {
		for _, other := range row.edges {
			if !other.Infeasible {
				best = math.Min(best, other.candidate.cost)
			}
		}
	}
	plan := c.Plans[0]
	pair := []LegPair{{From: plan.AvailableFrom, To: r.Origin}}
	if !m.router.cached(pair[0], plan.AvailableAt) && !(best-c.boundCost > m.router.callCost(pair, plan.AvailableAt)) {
		c.skipped = true
		e.Cost, e.Settled = c.cost, true
		return
	}
	before := m.router.ledger
	legs, err := m.router.Legs(pair, plan.AvailableAt)
	row.ledger.Elements += m.router.ledger.Elements - before.Elements
	row.ledger.Requests += m.router.ledger.Requests - before.Requests
	row.ledger.CacheHits += m.router.ledger.CacheHits - before.CacheHits
	row.ledger.Charged += m.router.ledger.Charged - before.Charged
	if err != nil {
		c.skipped = true
		e.Settled, e.Infeasible = true, true
		return
	}
	estimate := PlanEstimate{WaitSeconds: plan.AvailableAt - cy.in.Now + legs[0].DurationSeconds, DeadheadSeconds: legs[0].DurationSeconds, DeadheadMeters: legs[0].DistanceMeters, Exact: true}
	c.Estimate, c.Fidelity = &estimate, TierLeg
	c.cost = m.cost.Cost(*c, estimate, row.context)
	e.Cost, e.Settled, e.Exact = c.cost, true, true
	if deadline := cy.pickupArrivalDeadline(r); deadline != nil && estimate.WaitSeconds > *deadline-cy.in.Now {
		e.Infeasible = true
	}
	if c.Kind == KindForwardDispatch && row.haveOpen && estimate.WaitSeconds > row.bestOpenWait+cy.config.ForwardDispatchMaxExtraWaitSeconds {
		e.Infeasible = true
	}
}

// batchTicks is batch_ticks.csv.
func (m *Matcher) batchTicks() ([]byte, error) {
	var out bytes.Buffer
	w := csv.NewWriter(&out)
	w.Write(batchTickColumns)
	for _, row := range m.batch.rows {
		w.Write([]string{integer(row.decidedAt), fmt.Sprint(row.requests), fmt.Sprint(row.cars), fmt.Sprint(row.edges),
			fmt.Sprint(row.assigned), fmt.Sprint(row.solves), integer(row.elementsCharged)})
	}
	w.Flush()
	return out.Bytes(), w.Error()
}
