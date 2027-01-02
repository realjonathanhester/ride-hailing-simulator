package tests

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/matching"
	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// lifecycleMatcher wraps the greedy matcher and records the optional
// lifecycle calls. Tests set its fields through lifecycleProbe before a run.
type lifecycleMatcher struct{ inner model.Matcher }

type lifecycleRecorder struct {
	events             []string
	init               model.MatchInit
	coreFilesAtSummary []string // core CSVs present when Summary ran
	summary            model.MatcherSummary
	summaryError       error
}

var lifecycleProbe lifecycleRecorder

func (m lifecycleMatcher) Match(input model.MatchInput) []model.PlanChange {
	if len(lifecycleProbe.events) == 0 || lifecycleProbe.events[len(lifecycleProbe.events)-1] != "match" {
		lifecycleProbe.events = append(lifecycleProbe.events, "match")
	}
	return m.inner.Match(input)
}

func (m lifecycleMatcher) Init(init model.MatchInit) error {
	lifecycleProbe.events = append(lifecycleProbe.events, "init")
	lifecycleProbe.init = init
	return nil
}

func (m lifecycleMatcher) Summary() (model.MatcherSummary, error) {
	lifecycleProbe.events = append(lifecycleProbe.events, "summary")
	for _, name := range []string{runner.TripsFile, runner.SupplyEventsFile, runner.SupplySummaryFile, runner.RunSummaryFile, runner.RunMetadataFile} {
		if _, err := os.Stat(filepath.Join(lifecycleProbe.init.Simulation.OutputDirectory, name)); err == nil {
			lifecycleProbe.coreFilesAtSummary = append(lifecycleProbe.coreFilesAtSummary, name)
		}
	}
	return lifecycleProbe.summary, lifecycleProbe.summaryError
}

func init() {
	err := runner.RegisterMatcher("lifecycle_test_matcher", func() (model.Matcher, error) {
		return lifecycleMatcher{inner: matching.NewGreedy()}, nil
	})
	if err != nil {
		panic(err)
	}
}

// lifecycleSettings writes the base fixture with the lifecycle matcher and an
// optional [hooks] matching_config line.
func lifecycleSettings(t *testing.T, matcher, configPath string) string {
	t.Helper()
	path := settingsWithMatcher(t, matcher)
	if configPath != "" {
		text, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		text = []byte(strings.Replace(string(text), "[hooks]\n", "[hooks]\nmatching_config = \""+configPath+"\"\n", 1))
		if err := os.WriteFile(path, text, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return path
}

func runLifecycle(t *testing.T, settings, demand string) (string, error) {
	t.Helper()
	directory := t.TempDir()
	_, err := runner.RunFiles(settings, runner.Paths{
		Supply:          filepath.Join("fixtures", "supply", "one_car_at_kezar_stadium.csv"),
		Requests:        demand,
		OutputDirectory: directory,
	})
	return directory, err
}

func singleTripDemand() string { return filepath.Join("fixtures", "demand", "single_trip.csv") }

func readOutput(t *testing.T, directory, name string) string {
	t.Helper()
	data, err := os.ReadFile(filepath.Join(directory, name))
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func TestMatcherLifecycleOrderAndInit(t *testing.T) {
	lifecycleProbe = lifecycleRecorder{}
	configPath := filepath.Join(t.TempDir(), "matcher.toml")
	if err := os.WriteFile(configPath, []byte("[dispatch]\nwindow = 5\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	directory, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", configPath), singleTripDemand())
	if err != nil {
		t.Fatal(err)
	}
	if got, want := lifecycleProbe.events, []string{"init", "match", "summary"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("lifecycle order = %v, want %v", got, want)
	}
	if got, want := len(lifecycleProbe.coreFilesAtSummary), 5; got != want {
		t.Fatalf("core CSVs present at Summary = %v, want all %d", lifecycleProbe.coreFilesAtSummary, want)
	}
	init := lifecycleProbe.init
	if string(init.Config) != "[dispatch]\nwindow = 5\n" {
		t.Fatalf("config bytes = %q", init.Config)
	}
	if init.Settings.MatchingHook != "lifecycle_test_matcher" || init.Settings.MatchingConfigPath != configPath {
		t.Fatalf("settings = %+v", init.Settings)
	}
	want := model.SimulationInfo{
		StartAt: T + 60, HorizonAt: T + 60, DurationSeconds: 0, RequestCount: 1, SupplyCount: 1, OutputDirectory: directory,
		Bounds: model.Bounds{
			Min: model.Location{Lat: 37.767263, Lng: -122.456743},
			Max: model.Location{Lat: 37.802395, Lng: -122.405822},
		},
	}
	if init.Simulation != want {
		t.Fatalf("simulation info = %+v, want %+v", init.Simulation, want)
	}
}

func TestMatcherLifecycleDurationAndHorizon(t *testing.T) {
	lifecycleProbe = lifecycleRecorder{}
	demand := filepath.Join(t.TempDir(), "demand.csv")
	rows := "request_id,requested_at,origin_lat,origin_lng,destination_lat,destination_lng,num_requested_seats,max_request_to_assignment_seconds,max_request_to_pickup_seconds\n" +
		"a,1767225900,37.767263,-122.456743,37.802395,-122.405822,1,,\n" +
		"b,1767225660,37.770000,-122.450000,37.780000,-122.400000,1,,\n"
	if err := os.WriteFile(demand, []byte(rows), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), demand); err != nil {
		t.Fatal(err)
	}
	info := lifecycleProbe.init.Simulation
	if info.StartAt != T+60 || info.HorizonAt != T+300 || info.DurationSeconds != 240 || info.RequestCount != 2 {
		t.Fatalf("simulation info = %+v", info)
	}
	if lifecycleProbe.init.Config != nil {
		t.Fatalf("config without matching_config = %q, want nil", lifecycleProbe.init.Config)
	}
}

func TestMatcherSummaryNotCalledWhenRunFails(t *testing.T) {
	lifecycleProbe = lifecycleRecorder{}
	demand := filepath.Join(t.TempDir(), "demand.csv")
	row := "a,1767225660,37.767263,-122.456743,37.802395,-122.405822,1,,\n"
	header := "request_id,requested_at,origin_lat,origin_lng,destination_lat,destination_lng,num_requested_seats,max_request_to_assignment_seconds,max_request_to_pickup_seconds\n"
	if err := os.WriteFile(demand, []byte(header+row+row), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), demand); err == nil {
		t.Fatal("expected the duplicate request_id to fail the run")
	}
	if got, want := lifecycleProbe.events, []string{"init"}; !reflect.DeepEqual(got, want) {
		t.Fatalf("events = %v, want only %v", got, want)
	}
}

func TestMatcherConfigPathMustBeReadable(t *testing.T) {
	lifecycleProbe = lifecycleRecorder{}
	missing := filepath.Join(t.TempDir(), "missing.toml")
	if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", missing), singleTripDemand()); err == nil {
		t.Fatal("expected an error for an unreadable matching_config")
	}
	if len(lifecycleProbe.events) != 0 {
		t.Fatalf("events = %v, want none", lifecycleProbe.events)
	}
}

func TestMatcherSummaryWritesFilesAndConfigHash(t *testing.T) {
	lifecycleProbe = lifecycleRecorder{summary: model.MatcherSummary{
		ConfigSHA256: "abc123",
		Fields:       map[string]string{"windows": "3"},
		Files:        []model.MatcherFile{{Name: "dispatch_windows.csv", Data: []byte("a,b\n1,2\n")}},
	}}
	directory, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), singleTripDemand())
	if err != nil {
		t.Fatal(err)
	}
	var fields map[string]string
	if err := json.Unmarshal([]byte(readOutput(t, directory, runner.MatcherSummaryFile)), &fields); err != nil {
		t.Fatal(err)
	}
	if want := (map[string]string{"windows": "3", "config_sha256": "abc123"}); !reflect.DeepEqual(fields, want) {
		t.Fatalf("matcher_summary.json = %v, want %v", fields, want)
	}
	assertEquals(t, readOutput(t, directory, "dispatch_windows.csv"), "a,b\n1,2\n")

	o := outputs{files: map[string]string{runner.RunMetadataFile: readOutput(t, directory, runner.RunMetadataFile)}, t: t}
	metadata := o.runMetadata()
	assertEquals(t, metadata["matcher_config_sha256"], "abc123")
	header := strings.SplitN(o.files[runner.RunMetadataFile], "\n", 2)[0]
	if !strings.HasSuffix(header, ",simulation_end_at,matcher_config_sha256") {
		t.Fatalf("run_metadata header = %q", header)
	}
}

func TestMatcherSummaryRejectsBadFileNames(t *testing.T) {
	for _, name := range []string{"", ".", "..", "a/b.csv", `a\b.csv`, "../escape.csv", runner.TripsFile, runner.TripLegsFile,
		runner.RunMetadataFile, runner.MatcherSummaryFile} {
		lifecycleProbe = lifecycleRecorder{summary: model.MatcherSummary{Files: []model.MatcherFile{{Name: name, Data: []byte("x")}}}}
		if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), singleTripDemand()); err == nil {
			t.Errorf("file name %q was accepted", name)
		}
	}
	lifecycleProbe = lifecycleRecorder{summary: model.MatcherSummary{Files: []model.MatcherFile{{Name: "x.csv"}, {Name: "x.csv"}}}}
	if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), singleTripDemand()); err == nil {
		t.Error("duplicate file names were accepted")
	}
	lifecycleProbe = lifecycleRecorder{summary: model.MatcherSummary{ConfigSHA256: "x", Fields: map[string]string{"config_sha256": "y"}}}
	if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), singleTripDemand()); err == nil {
		t.Error("a config_sha256 field was accepted next to ConfigSHA256")
	}
}

func TestMatcherSummaryErrorFailsTheRun(t *testing.T) {
	lifecycleProbe = lifecycleRecorder{summaryError: errors.New("boom")}
	if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), singleTripDemand()); err == nil || !strings.Contains(err.Error(), "boom") {
		t.Fatalf("err = %v, want the summary error", err)
	}
}

// Matchers without the optional interfaces, and lifecycle matchers that report
// no config hash, keep every output byte and the settings hash they had.
func TestMatcherLifecycleLeavesExistingOutputsUnchanged(t *testing.T) {
	configPath := filepath.Join(t.TempDir(), "unused.toml")
	if err := os.WriteFile(configPath, []byte("[dispatch]\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	baseline, err := runLifecycle(t, lifecycleSettings(t, "reference_test_matcher", ""), singleTripDemand())
	if err != nil {
		t.Fatal(err)
	}
	baselineMetadata := readOutput(t, baseline, runner.RunMetadataFile)
	if strings.Contains(baselineMetadata, "matcher_config_sha256") || strings.Contains(baselineMetadata, "matching_config") {
		t.Fatalf("baseline run_metadata mentions the lifecycle: %s", baselineMetadata)
	}
	cases := map[string]string{
		"plain matcher with matching_config":      lifecycleSettings(t, "reference_test_matcher", configPath),
		"lifecycle matcher without a config hash": lifecycleSettings(t, "lifecycle_test_matcher", configPath),
	}
	for name, settings := range cases {
		lifecycleProbe = lifecycleRecorder{}
		directory, err := runLifecycle(t, settings, singleTripDemand())
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		for _, file := range []string{runner.TripsFile, runner.SupplyEventsFile, runner.SupplySummaryFile} {
			assertEquals(t, readOutput(t, directory, file), readOutput(t, baseline, file))
		}
		got := outputs{files: map[string]string{runner.RunSummaryFile: readOutput(t, directory, runner.RunSummaryFile)}, t: t}
		want := outputs{files: map[string]string{runner.RunSummaryFile: readOutput(t, baseline, runner.RunSummaryFile)}, t: t}
		assertEquals(t, got.runSummaryWithoutTimings(), want.runSummaryWithoutTimings())
		metadata := outputs{files: map[string]string{runner.RunMetadataFile: readOutput(t, directory, runner.RunMetadataFile)}, t: t}.runMetadata()
		base := outputs{files: map[string]string{runner.RunMetadataFile: baselineMetadata}, t: t}.runMetadata()
		// The matcher name is part of the settings, so compare columns and
		// the settings hash only where the settings are the same.
		if strings.HasPrefix(name, "plain") {
			assertEquals(t, readOutput(t, directory, runner.RunMetadataFile), baselineMetadata)
			assertEquals(t, metadata["settings_sha256"], base["settings_sha256"])
		}
		if _, ok := metadata["matcher_config_sha256"]; ok {
			t.Fatalf("%s: run_metadata has a matcher_config_sha256 column", name)
		}
	}
}

func TestMatcherFileSourcePathMovedToOutput(t *testing.T) {
	srcDir := t.TempDir()
	srcFile := filepath.Join(srcDir, "streamed.tmp")
	want := "col1,col2\n1,2\n"
	if err := os.WriteFile(srcFile, []byte(want), 0o644); err != nil {
		t.Fatal(err)
	}
	lifecycleProbe = lifecycleRecorder{
		summary: model.MatcherSummary{
			Files: []model.MatcherFile{{Name: "streamed.csv", SourcePath: srcFile}},
		},
	}
	directory, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), singleTripDemand())
	if err != nil {
		t.Fatal(err)
	}
	if got := readOutput(t, directory, "streamed.csv"); got != want {
		t.Fatalf("streamed.csv = %q, want %q", got, want)
	}
	if _, err := os.Stat(srcFile); !os.IsNotExist(err) {
		t.Fatalf("expected source temp file %s to be removed after move, err=%v", srcFile, err)
	}

	// Setting both Data and SourcePath must be rejected.
	lifecycleProbe = lifecycleRecorder{
		summary: model.MatcherSummary{
			Files: []model.MatcherFile{{Name: "bad.csv", Data: []byte("x"), SourcePath: srcFile}},
		},
	}
	if _, err := runLifecycle(t, lifecycleSettings(t, "lifecycle_test_matcher", ""), singleTripDemand()); err == nil || !strings.Contains(err.Error(), "both Data and SourcePath") {
		t.Fatalf("expected error when both Data and SourcePath are set, got %v", err)
	}
}
