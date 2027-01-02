package dispatch

import (
	"bytes"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

func sampleDecisionRows() []decisionRow {
	return []decisionRow{
		{
			decidedAt: 100, trigger: model.TriggerRequest, requestID: "req_1", kind: KindNone,
			generated: 5, kept: 3, routerEvaluations: 1, elementsCharged: 1, cacheHits: 2, routingCost: 0.001,
			context: SupplyContext{OpenSupply: 2.5, Demand: 4.0, Ratio: 0.625, DriverCostPerHour: 6.0},
		},
		{
			decidedAt: 105, trigger: model.TriggerSupplyOnline, requestID: "req_1", supplyID: "car_1",
			kind: KindOpen, generated: 4, kept: 2, routerEvaluations: 2, elementsCharged: 1, cacheHits: 1, routingCost: 0.001,
			fidelity: TierLeg, estimate: PlanEstimate{WaitSeconds: 180, DeadheadSeconds: 150},
			context:  SupplyContext{OpenSupply: 3.0, Demand: 4.0, Ratio: 0.75, DriverCostPerHour: 6.0},
			waitCost: 1.0, deadheadCost: 0.25, cost: 1.25, regret: 0.125,
		},
		{
			decidedAt: 110, trigger: model.TriggerSupplyOnline, requestID: "req_2", supplyID: "car_2",
			kind: KindForwardDispatch, previousSupplyID: "car_3", generated: 6, kept: 4,
			routerEvaluations: 3, elementsCharged: 2, cacheHits: 1, routingCost: 0.002,
			fidelity: TierEstimate, estimate: PlanEstimate{WaitSeconds: 240, DeadheadSeconds: 90},
			context:  SupplyContext{OpenSupply: 1.0, Demand: 5.0, Ratio: 0.2, DriverCostPerHour: 6.0},
			waitCost: 1.333333, deadheadCost: 0.15, cost: 1.483333, regret: 0.5,
		},
	}
}

func TestReportStreamingMatchesInMemory(t *testing.T) {
	for _, auditRegret := range []bool{false, true} {
		cfgBytes := []byte("[dispatch]\naudit_regret = false\n")
		if auditRegret {
			cfgBytes = []byte("[dispatch]\naudit_regret = true\n")
		}
		rows := sampleDecisionRows()

		inMem := New()
		if err := inMem.Init(model.MatchInit{Config: cfgBytes}); err != nil {
			t.Fatal(err)
		}
		for _, r := range rows {
			inMem.report.add(r)
		}
		inMemSummary, err := inMem.Summary()
		if err != nil {
			t.Fatal(err)
		}

		dir := t.TempDir()
		streamed := New()
		if err := streamed.Init(model.MatchInit{
			Config:     cfgBytes,
			Simulation: model.SimulationInfo{OutputDirectory: dir},
		}); err != nil {
			t.Fatal(err)
		}
		defer streamed.Close()
		for _, r := range rows {
			streamed.report.add(r)
		}
		if len(streamed.report.rows) != 0 {
			t.Fatalf("auditRegret=%v: streaming matcher retained %d rows in memory, want 0", auditRegret, len(streamed.report.rows))
		}
		streamSummary, err := streamed.Summary()
		if err != nil {
			t.Fatal(err)
		}

		if !reflect.DeepEqual(inMemSummary.Fields, streamSummary.Fields) {
			t.Fatalf("auditRegret=%v: summary fields differ:\ninMem:  %v\nstream: %v", auditRegret, inMemSummary.Fields, streamSummary.Fields)
		}
		var inMemData []byte
		for _, f := range inMemSummary.Files {
			if f.Name == DecisionsFile {
				inMemData = f.Data
			}
		}
		var streamPath string
		for _, f := range streamSummary.Files {
			if f.Name == DecisionsFile {
				if len(f.Data) != 0 {
					t.Fatalf("auditRegret=%v: streamed MatcherFile should not carry in-memory Data", auditRegret)
				}
				streamPath = f.SourcePath
			}
		}
		if streamPath == "" {
			t.Fatalf("auditRegret=%v: missing streamed SourcePath", auditRegret)
		}
		streamData, err := os.ReadFile(streamPath)
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(inMemData, streamData) {
			t.Fatalf("auditRegret=%v: streamed decisions CSV differs from in-memory:\n--- inMem ---\n%s\n--- stream ---\n%s", auditRegret, inMemData, streamData)
		}
	}
}

func TestReportStreamingCloseCleansUpTempFile(t *testing.T) {
	dir := t.TempDir()
	m := New()
	if err := m.Init(model.MatchInit{Simulation: model.SimulationInfo{OutputDirectory: dir}}); err != nil {
		t.Fatal(err)
	}
	m.report.add(sampleDecisionRows()[0])
	if err := m.Close(); err != nil {
		t.Fatal(err)
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	if len(entries) != 0 {
		t.Fatalf("Close left files behind in %s: %v", filepath.Base(dir), entries)
	}
}
