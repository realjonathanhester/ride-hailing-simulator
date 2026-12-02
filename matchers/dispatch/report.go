package dispatch

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"strconv"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// Matcher output file names, written by the runner after Summary.
const (
	ConfigFile    = "dispatch_config.json"
	DecisionsFile = "dispatch_decisions.csv"
)

var decisionColumns = []string{
	"decided_at", "trigger", "request_id", "supply_id", "candidate_kind", "previous_supply_id",
	"candidates_generated", "candidates_kept", "router_evaluations", "elements_charged", "cache_hits", "routing_cost",
	"fidelity_of_choice", "wait_estimate_seconds", "deadhead_estimate_seconds", "local_open_supply", "local_demand",
	"supply_ratio", "driver_cost_per_hour_effective", "wait_cost_dollars", "deadhead_cost_dollars", "cost", "regret",
}

// decisionRow is one dispatch_decisions.csv row: a request assigned, moved,
// or left unassigned (candidate_kind none) in one cycle.
type decisionRow struct {
	decidedAt                                     int64
	trigger, requestID, supplyID                  string
	kind                                          CandidateKind
	previousSupplyID                              string
	generated, kept                               int
	routerEvaluations, elementsCharged, cacheHits int64
	routingCost                                   float64
	fidelity                                      Tier
	estimate                                      PlanEstimate
	context                                       SupplyContext
	waitCost, deadheadCost, cost, regret          float64
}

// report accumulates decisions and dollar totals over the run.
type report struct {
	matchCalls                                 int64
	rows                                       []decisionRow
	assignments, forwardDispatches, reassigned int64
	objective, waitCost, deadheadCost          float64
}

func (r *report) add(row decisionRow) {
	r.rows = append(r.rows, row)
	if row.kind == KindNone {
		return
	}
	r.assignments++
	if row.kind == KindForwardDispatch {
		r.forwardDispatches++
	}
	if row.previousSupplyID != "" {
		r.reassigned++
	}
	r.objective += row.cost
	r.waitCost += row.waitCost
	r.deadheadCost += row.deadheadCost
}

func dollars(v float64) string { return strconv.FormatFloat(v, 'f', 6, 64) }
func integer(v int64) string   { return strconv.FormatInt(v, 10) }

// Summary implements model.MatcherReporter: the ledger and dollar totals for
// matcher_summary.json, plus dispatch_config.json and dispatch_decisions.csv.
func (m *Matcher) Summary() (model.MatcherSummary, error) {
	if !m.configured {
		m.setup(DefaultConfig())
	}
	ledger, rep := m.router.ledger, m.report
	fields := map[string]string{
		"matcher":                      Name,
		"match_calls":                  integer(rep.matchCalls),
		"decisions":                    integer(int64(len(rep.rows))),
		"assignments":                  integer(rep.assignments),
		"forward_dispatch_assignments": integer(rep.forwardDispatches),
		"reassignments":                integer(rep.reassigned),
		"elements_charged":             integer(ledger.Elements),
		"router_calls":                 integer(ledger.Requests),
		"cache_hits":                   integer(ledger.CacheHits),
		"objective_dollars":            dollars(rep.objective),
		"wait_cost_dollars":            dollars(rep.waitCost),
		"deadhead_cost_dollars":        dollars(rep.deadheadCost),
		"routing_spend_dollars":        dollars(ledger.Charged),
	}
	config, err := json.MarshalIndent(m.config, "", "  ")
	if err != nil {
		return model.MatcherSummary{}, err
	}
	var decisions bytes.Buffer
	w := csv.NewWriter(&decisions)
	w.Write(decisionColumns)
	for _, row := range rep.rows {
		regret := ""
		if m.config.AuditRegret && row.kind != KindNone {
			regret = dollars(row.regret)
		}
		record := []string{
			integer(row.decidedAt), row.trigger, row.requestID, row.supplyID, string(row.kind), row.previousSupplyID,
			strconv.Itoa(row.generated), strconv.Itoa(row.kept), integer(row.routerEvaluations), integer(row.elementsCharged), integer(row.cacheHits), dollars(row.routingCost),
			"", "", "", dollars(row.context.OpenSupply), dollars(row.context.Demand),
			dollars(row.context.Ratio), dollars(row.context.DriverCostPerHour), "", "", "", regret,
		}
		if row.kind != KindNone {
			record[12], record[13], record[14] = strconv.Itoa(int(row.fidelity)), integer(row.estimate.WaitSeconds), integer(row.estimate.DeadheadSeconds)
			record[19], record[20], record[21] = dollars(row.waitCost), dollars(row.deadheadCost), dollars(row.cost)
		}
		w.Write(record)
	}
	w.Flush()
	if err := w.Error(); err != nil {
		return model.MatcherSummary{}, err
	}
	return model.MatcherSummary{
		ConfigSHA256: m.config.sha256(),
		Fields:       fields,
		Files: []model.MatcherFile{
			{Name: ConfigFile, Data: append(config, '\n')},
			{Name: DecisionsFile, Data: decisions.Bytes()},
		},
	}, nil
}
