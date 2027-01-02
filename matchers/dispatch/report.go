package dispatch

import (
	"bufio"
	"bytes"
	"encoding/csv"
	"encoding/json"
	"errors"
	"os"
	"strconv"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// Matcher output file names, written by the runner after Summary.
const (
	ConfigFile              = "dispatch_config.json"
	DecisionsFile           = "dispatch_decisions.csv"
	RepositionDecisionsFile = "reposition_decisions.csv"
)

const decisionStreamBufferBytes = 256 * 1024

var repositionColumns = []string{
	"decided_at", "trigger", "supply_id", "source_zone", "target_zone", "target_lat", "target_lng",
	"source_supply", "source_demand", "target_supply", "target_demand", "target_gap", "travel_seconds_estimate",
	"value_dollars", "cost_dollars", "driver_cost_per_hour_effective", "latest_requested_at_used",
}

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

// report accumulates decisions and dollar totals over the run. When an output
// directory is supplied to Init, decision rows stream directly to a temporary
// CSV file in that directory so memory stays bounded on large congested runs;
// otherwise rows stay in memory for unit tests that call Summary directly.
type report struct {
	matchCalls                                 int64
	decisions                                  int64
	rows                                       []decisionRow
	assignments, forwardDispatches, reassigned int64
	objective, waitCost, deadheadCost          float64

	auditRegret bool
	streamPath  string
	streamFile  *os.File
	streamBuf   *bufio.Writer
	streamCSV   *csv.Writer
	streamErr   error
	streamDone  bool
}

func (r *report) openStream(dir string, auditRegret bool) error {
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	f, err := os.CreateTemp(dir, ".dispatch_decisions-*.csv.tmp")
	if err != nil {
		return err
	}
	buf := bufio.NewWriterSize(f, decisionStreamBufferBytes)
	w := csv.NewWriter(buf)
	if err := w.Write(decisionColumns); err != nil {
		f.Close()
		os.Remove(f.Name())
		return err
	}
	r.auditRegret = auditRegret
	r.streamPath = f.Name()
	r.streamFile = f
	r.streamBuf = buf
	r.streamCSV = w
	r.streamErr = nil
	r.streamDone = false
	return nil
}

func (r *report) finishStream() (string, error) {
	if r.streamDone {
		return r.streamPath, r.streamErr
	}
	r.streamDone = true
	var errs []error
	if r.streamErr != nil {
		errs = append(errs, r.streamErr)
	}
	if r.streamCSV != nil {
		r.streamCSV.Flush()
		if err := r.streamCSV.Error(); err != nil {
			errs = append(errs, err)
		}
	}
	if r.streamBuf != nil {
		if err := r.streamBuf.Flush(); err != nil {
			errs = append(errs, err)
		}
	}
	if r.streamFile != nil {
		if err := r.streamFile.Close(); err != nil {
			errs = append(errs, err)
		}
	}
	r.streamCSV, r.streamBuf, r.streamFile = nil, nil, nil
	r.streamErr = errors.Join(errs...)
	return r.streamPath, r.streamErr
}

func (r *report) close() error {
	var errs []error
	if r.streamFile != nil {
		if err := r.streamFile.Close(); err != nil {
			errs = append(errs, err)
		}
		r.streamFile = nil
	}
	r.streamCSV, r.streamBuf = nil, nil
	if r.streamPath != "" {
		if err := os.Remove(r.streamPath); err != nil && !errors.Is(err, os.ErrNotExist) {
			errs = append(errs, err)
		}
		r.streamPath = ""
	}
	return errors.Join(errs...)
}

func formatDecisionRow(row decisionRow, auditRegret bool) []string {
	regret := ""
	if auditRegret && row.kind != KindNone {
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
	return record
}

func (r *report) add(row decisionRow) {
	r.decisions++
	if r.streamCSV != nil {
		if r.streamErr == nil {
			r.streamErr = r.streamCSV.Write(formatDecisionRow(row, r.auditRegret))
		}
	} else {
		r.rows = append(r.rows, row)
	}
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
	if m.batch.failure != nil {
		return model.MatcherSummary{}, m.batch.failure
	}
	ledger, rep := m.router.ledger, &m.report
	fields := map[string]string{
		"matcher":                      Name,
		"match_calls":                  integer(rep.matchCalls),
		"decisions":                    integer(rep.decisions),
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
	var decisionsFile model.MatcherFile
	if rep.streamPath != "" {
		path, err := rep.finishStream()
		if err != nil {
			return model.MatcherSummary{}, err
		}
		decisionsFile = model.MatcherFile{Name: DecisionsFile, SourcePath: path}
	} else {
		var decisions bytes.Buffer
		w := csv.NewWriter(&decisions)
		w.Write(decisionColumns)
		for _, row := range rep.rows {
			w.Write(formatDecisionRow(row, m.config.AuditRegret))
		}
		w.Flush()
		if err := w.Error(); err != nil {
			return model.MatcherSummary{}, err
		}
		decisionsFile = model.MatcherFile{Name: DecisionsFile, Data: decisions.Bytes()}
	}
	files := []model.MatcherFile{
		{Name: ConfigFile, Data: append(config, '\n')},
		decisionsFile,
	}
	if m.config.RepositionEnabled {
		fields["reposition_decisions"] = integer(int64(len(m.reposition.rows)))
		data, err := m.repositionDecisions()
		if err != nil {
			return model.MatcherSummary{}, err
		}
		files = append(files, model.MatcherFile{Name: RepositionDecisionsFile, Data: data})
	}
	if m.config.BatchAssignmentEnabled {
		var ticks, withRequests, requests, solves, largest int64
		for _, row := range m.batch.rows {
			ticks++
			requests += int64(row.requests)
			solves += int64(row.solves)
			if row.requests > 0 {
				withRequests++
			}
			largest = max(largest, int64(row.requests))
		}
		fields["batch_ticks"] = integer(ticks)
		fields["batch_ticks_with_requests"] = integer(withRequests)
		fields["batch_requests"] = integer(requests)
		fields["batch_largest_requests"] = integer(largest)
		fields["batch_solves"] = integer(solves)
		data, err := m.batchTicks()
		if err != nil {
			return model.MatcherSummary{}, err
		}
		files = append(files, model.MatcherFile{Name: BatchTicksFile, Data: data})
	}
	return model.MatcherSummary{ConfigSHA256: m.config.sha256(), Fields: fields, Files: files}, nil
}

// repositionDecisions is reposition_decisions.csv: one row per reposition
// the matcher sent, written only when repositioning is on.
func (m *Matcher) repositionDecisions() ([]byte, error) {
	var out bytes.Buffer
	w := csv.NewWriter(&out)
	w.Write(repositionColumns)
	zone := func(k zoneKey) string { return integer(k[0]) + ":" + integer(k[1]) }
	coordinate := func(v float64) string { return strconv.FormatFloat(v, 'f', 6, 64) }
	for _, row := range m.reposition.rows {
		w.Write([]string{
			integer(row.decidedAt), row.trigger, row.supplyID, zone(row.sourceZone), zone(row.targetZone), coordinate(row.target.Lat), coordinate(row.target.Lng),
			dollars(row.sourceSupply), dollars(row.sourceDemand), dollars(row.targetSupply), dollars(row.targetDemand), dollars(row.targetDemand - row.targetSupply),
			integer(row.travelSeconds), dollars(row.valueDollars), dollars(row.costDollars), dollars(row.driverCostPerHour), integer(row.latestRequestedAt),
		})
	}
	w.Flush()
	return out.Bytes(), w.Error()
}
