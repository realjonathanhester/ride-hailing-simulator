package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeComparisonFixture(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestMatchingComparisonFromSources(t *testing.T) {
	directory := t.TempDir()
	site := filepath.Join(directory, "site")
	input := filepath.Join(directory, "input")
	sources := comparisonSources{
		Requests:         filepath.Join(input, "requests.csv"),
		Supply:           filepath.Join(input, "supply.csv"),
		Naive:            filepath.Join(input, "naive"),
		AllImprovements:  filepath.Join(input, "improved"),
		PerfectForesight: filepath.Join(input, "foresight"),
		SHA256:           map[string]string{},
	}
	var requests, assignments strings.Builder
	requests.WriteString("request_id\n")
	assignments.WriteString("request_id,supply_id,pickup_at,wait_seconds\n")
	for i := 1; i <= 100; i++ {
		fmt.Fprintf(&requests, "request_%d\n", i)
		if i <= 99 {
			fmt.Fprintf(&assignments, "request_%d,car_1,%d,90\n", i, 1000+i)
		}
	}
	files := map[string]string{
		sources.Requests: requests.String(),
		sources.Supply:   "supply_id\ncar_1\ncar_2\n",
		filepath.Join(sources.PerfectForesight, "solution_b_metrics.json"):    `{"requests":100,"completed":99,"median_wait_seconds":90,"p90_wait_seconds":450,"on_trip_seconds":4320,"online_seconds":7200,"deadhead_meters":250,"on_trip_meters":750}`,
		filepath.Join(sources.PerfectForesight, "solve_summary.json"):         `{"solve_b_replay_verified":true,"solve_b_completed":99,"solve_b_upper_bound":100,"solve_b_proven_gap":1,"requests":100}`,
		filepath.Join(sources.PerfectForesight, "solution_b_assignments.csv"): assignments.String(),
	}
	for _, run := range []string{sources.Naive, sources.AllImprovements} {
		files[filepath.Join(run, "run_summary.csv")] = "requests_completed,median_wait_seconds,p90_wait_seconds\n98,400,1000\n"
		files[filepath.Join(run, "run_metadata.csv")] = "requests_sha256,supply_sha256\nrequests,supply\n"
		files[filepath.Join(run, "supply_summary.csv")] = "supply_id,online_at,offline_at,on_trip_seconds,idle_meters,en_route_meters,on_trip_meters\ncar_1,0,4000,2000,50,150,550\ncar_2,1000,4200,1600,0,50,250\n"
	}
	save := func() {
		t.Helper()
		for path, content := range files {
			writeComparisonFixture(t, path, content)
			sources.SHA256[path] = fmt.Sprintf("%x", sha256.Sum256([]byte(content)))
		}
		data, err := json.Marshal(sources)
		if err != nil {
			t.Fatal(err)
		}
		writeComparisonFixture(t, filepath.Join(site, "matching_comparison.json"), string(data))
	}
	template, err := os.ReadFile("../web/matching-comparison.html")
	if err != nil {
		t.Fatal(err)
	}
	writeComparisonFixture(t, filepath.Join(site, "web", "matching-comparison.html"), string(template))
	save()
	levels := []level{{RequestsPerMinute: 64, Slug: "64-requests-per-minute", Published: true, FleetSize: 1703}}
	levels = append(levels, level{RequestsPerMinute: 64, Slug: "64-requests-per-minute-perfect-foresight", Beside: "64-requests-per-minute", Label: "Perfect foresight", Published: true, FleetSize: 1532})
	d, err := loadComparison(site, levels)
	if err != nil {
		t.Fatal(err)
	}
	if d.Requests != 100 || d.Shifts != 2 || d.PublishedFleet != 1703 {
		t.Fatalf("unexpected comparison inputs: %+v", d)
	}
	got := map[string]string{}
	for _, m := range d.Measures {
		got[m.Name] = strings.Join(m.Values, " | ")
	}
	want := map[string]string{
		"Completion":                "98.00% | 98.00% | 99.00%",
		"Median wait":               "400 s | 400 s | 90 s",
		"p90 wait":                  "1,000 s | 1,000 s | 450 s",
		"Meets service bar":         "No | No | Yes",
		"Utilization":               "50.0% | 50.0% | 60.0%",
		"Trips per online car-hour": "49.00 | 49.00 | 49.50",
		"Empty-driving share":       "23.8% | 23.8% | 25.0%",
	}
	for name, value := range want {
		if got[name] != value {
			t.Errorf("%s = %q, want %q", name, got[name], value)
		}
	}
	target := filepath.Join(directory, "out")
	if err := exportComparison(site, target, d); err != nil {
		t.Fatal(err)
	}
	page, err := os.ReadFile(filepath.Join(target, comparisonSlug, "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	for _, text := range []string{
		"98.00%", "99.00%", "1,000 s", "The efficiency gap is small; the wait gap is large.",
		"proven lower bound", "not a proven optimum", "up to 1 more requests", "not as a deployable matcher",
		` href="/ride-hailing-simulator/" `,
		` href="/ride-hailing-simulator/64-requests-per-minute/" `,
	} {
		if !strings.Contains(string(page), strings.TrimSpace(text)) {
			t.Errorf("comparison page does not contain %q", text)
		}
	}
	for _, text := range []string{"forward dispatch", "ZgotmplZ", "{{"} {
		if strings.Contains(strings.ToLower(string(page)), strings.ToLower(text)) {
			t.Errorf("comparison page contains unexpected %q", text)
		}
	}

	writeComparisonFixture(t, sources.Requests, requests.String()+"request_101\n")
	if _, err := loadComparison(site, levels); err == nil || !strings.Contains(err.Error(), "sha256") {
		t.Errorf("changed source: got %v, want a sha256 error", err)
	}
	metadata := filepath.Join(sources.AllImprovements, "run_metadata.csv")
	original := files[metadata]
	files[metadata] = "requests_sha256,supply_sha256\nrequests,other\n"
	save()
	if _, err := loadComparison(site, levels); err == nil || !strings.Contains(err.Error(), "supply_sha256") {
		t.Errorf("different supply: got %v, want an error", err)
	}
	files[metadata] = original
	solved := filepath.Join(sources.PerfectForesight, "solve_summary.json")
	files[solved] = strings.Replace(files[solved], `"solve_b_replay_verified":true`, `"solve_b_replay_verified":false`, 1)
	save()
	if _, err := loadComparison(site, levels); err == nil || !strings.Contains(err.Error(), "not verified") {
		t.Errorf("unverified schedule: got %v, want an error", err)
	}
}

func TestMatchingComparisonLinks(t *testing.T) {
	shell, err := os.ReadFile("../../viewer/ui/index.html")
	if err != nil {
		t.Fatal(err)
	}
	link := ` href="/ride-hailing-simulator/matching-comparison/" `
	link = strings.TrimSpace(link)
	index, err := os.ReadFile("../web/index.html")
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(index), link) {
		t.Error("index does not link to the matching comparison")
	}
	for _, rate := range []int{16, 64, 128} {
		page, err := levelPage(string(shell), level{RequestsPerMinute: rate, Slug: fmt.Sprintf("%d-requests-per-minute", rate)})
		if err != nil {
			t.Fatal(err)
		}
		if strings.Contains(page, link) != (rate == 64) {
			t.Errorf("%d requests per minute: unexpected matching comparison link state", rate)
		}
	}
	var sources comparisonSources
	if err := comparisonJSON("../matching_comparison.json", &sources); err != nil {
		t.Fatal(err)
	}
	required := []string{sources.Requests, sources.Supply}
	for _, run := range []string{sources.Naive, sources.AllImprovements} {
		for _, file := range []string{"run_summary.csv", "run_metadata.csv", "supply_summary.csv"} {
			required = append(required, filepath.Join(run, file))
		}
	}
	for _, file := range []string{"solution_b_metrics.json", "solve_summary.json", "solution_b_assignments.csv"} {
		required = append(required, filepath.Join(sources.PerfectForesight, file))
	}
	for _, path := range required {
		if !filepath.IsAbs(path) || len(sources.SHA256[path]) != 64 {
			t.Errorf("matching comparison source %q needs an absolute path and a sha256", path)
		}
	}
}

func TestMatchingComparisonBuildsFromSnapshotWithoutWorkspace(t *testing.T) {
	site := t.TempDir()
	if err := os.MkdirAll(filepath.Join(site, "web"), 0o755); err != nil {
		t.Fatal(err)
	}
	for _, rel := range []string{comparisonSnapshotFile, filepath.Join("web", "matching-comparison.html")} {
		data, err := os.ReadFile(filepath.Join("..", rel))
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(site, rel), data, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	var m manifest
	rawManifest, err := os.ReadFile("../manifest.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(rawManifest, &m); err != nil {
		t.Fatal(err)
	}

	d, err := loadComparison(site, m.Levels)
	if err != nil {
		t.Fatal(err)
	}
	fromSnapshot, err := renderComparison(site, "matching-comparison.html", d)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"98.58%", "97 s", "463 s", "61.7%", "4.21", "26.5%", "1,532"} {
		if !strings.Contains(string(fromSnapshot), want) {
			t.Errorf("rendered snapshot page missing %q", want)
		}
	}

	// When the raw /workspace inputs exist locally, verify the snapshot produces byte-identical HTML.
	if fromSourcesData, err := loadComparisonFromSources("..", m.Levels); err == nil {
		fromSources, err := renderComparison("..", "matching-comparison.html", fromSourcesData)
		if err != nil {
			t.Fatal(err)
		}
		if string(fromSnapshot) != string(fromSources) {
			t.Errorf("snapshot-rendered matching-comparison.html differs from source-rendered page (%d vs %d bytes)", len(fromSnapshot), len(fromSources))
		}
	}
}

func TestMatchingComparisonUsesMatcherFleet(t *testing.T) {
	var m manifest
	raw, err := os.ReadFile("../manifest.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, &m); err != nil {
		t.Fatal(err)
	}
	matcherFleet := 0
	beside := 0
	for _, l := range m.Levels {
		if l.Slug == "64-requests-per-minute" {
			matcherFleet = l.FleetSize
		}
		if l.Beside == "64-requests-per-minute" {
			beside++
		}
	}
	if matcherFleet == 0 || beside == 0 || matcherFleet == 1532 {
		t.Fatalf("unexpected manifest: matcher fleet %d, runs beside it %d", matcherFleet, beside)
	}
	d, err := loadComparison("..", m.Levels)
	if err != nil {
		t.Fatal(err)
	}
	if d.PublishedFleet != matcherFleet {
		t.Errorf("snapshot comparison fleet = %d, want matcher fleet %d", d.PublishedFleet, matcherFleet)
	}
	page, err := renderComparison("..", "matching-comparison.html", d)
	if err != nil {
		t.Fatal(err)
	}
	want := fmt.Sprintf("uses %s car shifts", comma(matcherFleet))
	if !strings.Contains(string(page), want) {
		t.Errorf("comparison page does not contain %q", want)
	}
}
