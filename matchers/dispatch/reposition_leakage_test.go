package dispatch

import (
	"encoding/csv"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// Leakage tests for repositioning (docs/test_specs.md, Repositioning
// leakage): the policy may use a request only once requested_at <= now. They
// run the 100-request Austin benchmark on straight lines with repositioning
// on, cut at the median requested_at.

const leakageBenchmark = "../../benchmarks/austin_weekday_100"

type leakageRun struct {
	decisions [][]string // reposition_decisions.csv rows
	started   [][]string // reposition_started rows of the supply event log
	columns   map[string]int
	events    map[string]int
}

func readCSV(t *testing.T, path string) ([]string, [][]string) {
	t.Helper()
	file, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	records, err := csv.NewReader(file).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	return records[0], records[1:]
}

func index(header []string) map[string]int {
	out := map[string]int{}
	for i, column := range header {
		out[column] = i
	}
	return out
}

// runLeakage simulates the benchmark supply against the given request rows.
func runLeakage(t *testing.T, header []string, requests [][]string) leakageRun {
	t.Helper()
	directory := t.TempDir()
	config := filepath.Join(directory, "dispatch.toml")
	settings := filepath.Join(directory, "settings.toml")
	requestsPath := filepath.Join(directory, "requests.csv")
	if err := os.WriteFile(config, repositionOn, 0o644); err != nil {
		t.Fatal(err)
	}
	body := `[simulation]
pooling_enabled = false
reassignment_enabled = true
max_request_to_assignment_seconds = 300
max_request_to_pickup_seconds = 1200
pickup_dwell_seconds = 30
dropoff_dwell_seconds = 15
default_num_requested_seats = 1
default_num_available_seats = 4
average_speed_meters_per_second = 8.0

[hooks]
matching = "dispatch"
matching_config = "` + config + `"
routing = "straight_line"
`
	if err := os.WriteFile(settings, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
	file, err := os.Create(requestsPath)
	if err != nil {
		t.Fatal(err)
	}
	w := csv.NewWriter(file)
	w.Write(header)
	w.WriteAll(requests)
	file.Close()
	output := filepath.Join(directory, "out")
	if _, err := runner.RunFiles(settings, runner.Paths{Requests: requestsPath, Supply: filepath.Join(leakageBenchmark, "supply.csv"), OutputDirectory: output}); err != nil {
		t.Fatal(err)
	}
	run := leakageRun{}
	decisionHeader, decisions := readCSV(t, filepath.Join(output, RepositionDecisionsFile))
	run.columns, run.decisions = index(decisionHeader), decisions
	eventHeader, events := readCSV(t, filepath.Join(output, runner.SupplyEventsFile))
	run.events = index(eventHeader)
	for _, row := range events {
		if row[run.events["action"]] == "reposition_started" {
			run.started = append(run.started, row)
		}
	}
	return run
}

// upTo keeps rows whose time column is at or before cut, as text lines.
func upTo(rows [][]string, column int, cut int64) []string {
	var out []string
	for _, row := range rows {
		if at, _ := strconv.ParseInt(row[column], 10, 64); at <= cut {
			out = append(out, strings.Join(row, ","))
		}
	}
	return out
}

func leakageInputs(t *testing.T) ([]string, [][]string, int, int64) {
	header, requests := readCSV(t, filepath.Join(leakageBenchmark, "requests.csv"))
	at := index(header)["requested_at"]
	times := make([]int64, len(requests))
	for i, row := range requests {
		times[i], _ = strconv.ParseInt(row[at], 10, 64)
	}
	sort.Slice(times, func(i, j int) bool { return times[i] < times[j] })
	return header, requests, at, times[len(times)/2]
}

func assertSameUpTo(t *testing.T, full, other leakageRun, cut int64) {
	t.Helper()
	a, b := upTo(full.decisions, full.columns["decided_at"], cut), upTo(other.decisions, other.columns["decided_at"], cut)
	if len(a) == 0 {
		t.Fatal("no reposition decisions before the cut; the test proves nothing")
	}
	if strings.Join(a, "\n") != strings.Join(b, "\n") {
		t.Errorf("reposition decisions up to the cut differ: %d vs %d rows", len(a), len(b))
	}
	a, b = upTo(full.started, full.events["at"], cut), upTo(other.started, other.events["at"], cut)
	if len(a) == 0 || strings.Join(a, "\n") != strings.Join(b, "\n") {
		t.Errorf("reposition_started rows up to the cut differ: %d vs %d rows", len(a), len(b))
	}
}

// Every decision's latest requested_at used is at or before decided_at.
func assertNoFutureRequests(t *testing.T, run leakageRun) {
	t.Helper()
	for _, row := range run.decisions {
		decided, _ := strconv.ParseInt(row[run.columns["decided_at"]], 10, 64)
		latest, _ := strconv.ParseInt(row[run.columns["latest_requested_at_used"]], 10, 64)
		if latest > decided {
			t.Fatalf("decision at %d used a request from %d", decided, latest)
		}
	}
}

func TestRepositionLeakageTruncation(t *testing.T) {
	header, requests, at, cut := leakageInputs(t)
	var truncated [][]string
	for _, row := range requests {
		if v, _ := strconv.ParseInt(row[at], 10, 64); v <= cut {
			truncated = append(truncated, row)
		}
	}
	full := runLeakage(t, header, requests)
	short := runLeakage(t, header, truncated)
	assertSameUpTo(t, full, short, cut)
	assertNoFutureRequests(t, full)
	assertNoFutureRequests(t, short)
}

func TestRepositionLeakagePerturbation(t *testing.T) {
	header, requests, at, cut := leakageInputs(t)
	columns := index(header)
	var perturbed [][]string
	later := 0
	for _, row := range requests {
		if v, _ := strconv.ParseInt(row[at], 10, 64); v <= cut {
			perturbed = append(perturbed, row)
			continue
		}
		later++
		switch later % 3 {
		case 0: // deleted
		case 1: // moved about 1 km north
			moved := append([]string(nil), row...)
			lat, _ := strconv.ParseFloat(row[columns["origin_lat"]], 64)
			moved[columns["origin_lat"]] = strconv.FormatFloat(lat+0.01, 'f', 6, 64)
			perturbed = append(perturbed, moved)
		case 2: // kept, plus an added copy under a new id
			perturbed = append(perturbed, row)
			added := append([]string(nil), row...)
			added[columns["request_id"]] = fmt.Sprintf("added_%d", later)
			perturbed = append(perturbed, added)
		}
	}
	full := runLeakage(t, header, requests)
	changed := runLeakage(t, header, perturbed)
	assertSameUpTo(t, full, changed, cut)
	assertNoFutureRequests(t, changed)
	// The perturbation must matter after the cut, or the test proves nothing.
	if strings.Join(upTo(full.decisions, full.columns["decided_at"], 1<<62), "\n") == strings.Join(upTo(changed.decisions, changed.columns["decided_at"], 1<<62), "\n") {
		t.Error("perturbing later requests changed no decision at all")
	}
}
