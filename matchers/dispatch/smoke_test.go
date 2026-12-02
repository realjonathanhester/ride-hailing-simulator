package dispatch

import (
	"encoding/csv"
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// TestDispatchSmokeRunsThroughSimulator is the one simulation-level test.
func TestDispatchSmokeRunsThroughSimulator(t *testing.T) {
	output := t.TempDir()
	_, err := runner.RunFiles(filepath.Join("testdata", "smoke", "settings.toml"), runner.Paths{
		Requests: filepath.Join("testdata", "smoke", "requests.csv"), Supply: filepath.Join("testdata", "smoke", "supply.csv"), OutputDirectory: output,
	})
	if err != nil {
		t.Fatal(err)
	}

	file, err := os.Open(filepath.Join(output, runner.TripsFile))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	rows, err := csv.NewReader(file).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	status := -1
	for i, column := range rows[0] {
		if column == "status" {
			status = i
		}
	}
	if status < 0 || len(rows) != 3 {
		t.Fatalf("trips.csv: want a status column and 2 trips, got %v", rows)
	}
	for _, row := range rows[1:] {
		if row[status] != "completed" && row[status] != "canceled" {
			t.Errorf("trip %v has status %q", row[0], row[status])
		}
	}

	data, err := os.ReadFile(filepath.Join(output, runner.MatcherSummaryFile))
	if err != nil {
		t.Fatal(err)
	}
	var summary map[string]string
	if err := json.Unmarshal(data, &summary); err != nil {
		t.Fatal(err)
	}
	for _, field := range []string{"elements_charged", "router_calls", "cache_hits", "objective_dollars", "wait_cost_dollars", "deadhead_cost_dollars", "routing_spend_dollars"} {
		value, err := strconv.ParseFloat(summary[field], 64)
		if err != nil || value < 0 {
			t.Errorf("matcher_summary.json %s = %q, want a non-negative number", field, summary[field])
		}
	}
	if len(summary["config_sha256"]) != 64 {
		t.Errorf("matcher_summary.json config_sha256 = %q, want a SHA-256", summary["config_sha256"])
	}
}
