package dispatch

import (
	"encoding/csv"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

const rampedBenchmark = "../../benchmarks/peak_under_tune"

// Edge-only ramped supply (benchmarks/ramp_supply.py) changes no rider outcome
// on peak_under_tune with the dispatch matcher: the trips table is byte
// identical to the canonical supply and utilization rises. The offline
// steady-state tool reproduces the simulator's own full-run numbers. See
// docs/test_specs.md, Ramped supply.
func TestEdgeOnlyRampedSupplyKeepsRiderOutcomes(t *testing.T) {
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Skip("python3 is not installed")
	}
	settings := filepath.Join(t.TempDir(), "settings.toml")
	body := "[simulation]\npooling_enabled = false\nreassignment_enabled = true\nmax_request_to_assignment_seconds = 300\n" +
		"max_request_to_pickup_seconds = 1200\npickup_dwell_seconds = 30\ndropoff_dwell_seconds = 15\naverage_speed_meters_per_second = 8.0\n" +
		"timezone = \"America/Chicago\"\n\n[hooks]\nmatching = \"dispatch\"\ndriver_behavior = \"simple\"\nrouting = \"straight_line\"\n"
	if err := os.WriteFile(settings, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
	run := func(supply string) string {
		directory := t.TempDir()
		_, err := runner.RunFiles(settings, runner.Paths{
			Supply: filepath.Join(rampedBenchmark, supply), Requests: filepath.Join(rampedBenchmark, "requests.csv"), OutputDirectory: directory,
		})
		if err != nil {
			t.Fatal(err)
		}
		return directory
	}
	canonical, ramped := run("supply.csv"), run("supply_ramped.csv")
	read := func(directory, name string) string {
		content, err := os.ReadFile(filepath.Join(directory, name))
		if err != nil {
			t.Fatal(err)
		}
		return string(content)
	}
	if read(ramped, runner.TripsFile) != read(canonical, runner.TripsFile) {
		t.Fatal("trips.csv differs between canonical and edge-only ramped supply")
	}
	utilization := func(directory string) float64 {
		file, err := os.Open(filepath.Join(directory, runner.RunSummaryFile))
		if err != nil {
			t.Fatal(err)
		}
		defer file.Close()
		records, err := csv.NewReader(file).ReadAll()
		if err != nil {
			t.Fatal(err)
		}
		for column, name := range records[0] {
			if name == "fleet_utilization" {
				value, err := strconv.ParseFloat(records[1][column], 64)
				if err != nil {
					t.Fatal(err)
				}
				return value
			}
		}
		t.Fatal("fleet_utilization column missing")
		return 0
	}
	if utilization(ramped) <= utilization(canonical) {
		t.Fatalf("ramped utilization %v should be above canonical %v", utilization(ramped), utilization(canonical))
	}
	command := exec.Command(python, filepath.Join("..", "..", "benchmarks", "steady_state_metrics.py"),
		"--requests", filepath.Join(rampedBenchmark, "requests.csv"), "--run", "canonical="+canonical, "--run", "ramped="+ramped, "--verify")
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("steady-state tool failed: %v\n%s", err, output)
	}
}
