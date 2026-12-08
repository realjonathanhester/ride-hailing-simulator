package tests

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	_ "github.com/realjonathanhester/ride-hailing-simulator/matchers/dispatch"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
	"github.com/realjonathanhester/ride-hailing-simulator/viewer"
)

// Comparison labels and the effective settings diff (docs/tooling_spec.md,
// section 4).

type compareSettingsResponse struct {
	LabelA         string `json:"label_a"`
	LabelB         string `json:"label_b"`
	SettingsDiffer bool   `json:"settings_differ"`
	SettingsDiff   []struct {
		Name string `json:"name"`
		A    string `json:"a"`
		B    string `json:"b"`
	} `json:"settings_diff"`
}

func (c compareSettingsResponse) row(name string) (string, string, bool) {
	for _, d := range c.SettingsDiff {
		if d.Name == name {
			return d.A, d.B, true
		}
	}
	return "", "", false
}

// simulateNamedRun runs a fixture into <parent>/<name> so the run's label is name.
func simulateNamedRun(t *testing.T, parent, name, settings string) string {
	t.Helper()
	directory := filepath.Join(parent, name)
	if err := os.MkdirAll(directory, 0o755); err != nil {
		t.Fatal(err)
	}
	_, err := runner.RunFiles(filepath.Join("fixtures", "settings", settings+".toml"), runner.Paths{
		Supply:          filepath.Join("fixtures", "supply", "one_car_at_kezar_stadium.csv"),
		Requests:        filepath.Join("fixtures", "demand", "simple_pool.csv"),
		OutputDirectory: directory,
	})
	if err != nil {
		t.Fatalf("simulation failed: %v", err)
	}
	return directory
}

func writeDispatchSettings(t *testing.T, matchingConfig string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "settings.toml")
	text := `[simulation]
pooling_enabled = false
reassignment_enabled = true
batch_matching_interval_seconds = 30
default_num_requested_seats = 1
default_num_available_seats = 4
average_speed_meters_per_second = 10.0

[hooks]
matching = "dispatch"
routing = "straight_line"
`
	if matchingConfig != "" {
		text += "matching_config = \"" + matchingConfig + "\"\n"
	}
	if err := os.WriteFile(path, []byte(text), 0o644); err != nil {
		t.Fatal(err)
	}
	return path
}

// simulateDispatchRun runs the dispatch matcher into <parent>/<name>.
func simulateDispatchRun(t *testing.T, parent, name, dispatchConfig string) string {
	t.Helper()
	directory := filepath.Join(parent, name)
	if err := os.MkdirAll(directory, 0o755); err != nil {
		t.Fatal(err)
	}
	matchingConfig := ""
	if dispatchConfig != "" {
		matchingConfig = filepath.Join(t.TempDir(), "dispatch.toml")
		if err := os.WriteFile(matchingConfig, []byte(dispatchConfig), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	_, err := runner.RunFiles(writeDispatchSettings(t, matchingConfig), runner.Paths{
		Supply:          filepath.Join("fixtures", "supply", "one_car_at_kezar_stadium.csv"),
		Requests:        filepath.Join("fixtures", "demand", "simple_pool.csv"),
		OutputDirectory: directory,
	})
	if err != nil {
		t.Fatalf("simulation failed: %v", err)
	}
	return directory
}

func loadNamedRun(t *testing.T, directory string) *viewer.Run {
	t.Helper()
	run, err := viewer.LoadRun(viewer.CSVTableReader{Directory: directory})
	if err != nil {
		t.Fatalf("loading outputs failed: %v", err)
	}
	return run
}

func compareRuns(t *testing.T, a, b string) (compareSettingsResponse, map[string]any) {
	t.Helper()
	server := serve(t, viewer.Config{Run: loadNamedRun(t, a), Compare: loadNamedRun(t, b)})
	var comparison compareSettingsResponse
	get(t, server.URL+"/api/compare", &comparison)
	var config map[string]any
	get(t, server.URL+"/api/config", &config)
	return comparison, config
}

func TestCompareLabelsRunsWithTheirOutputDirectoryNames(t *testing.T) {
	parent := t.TempDir()
	a := simulateNamedRun(t, parent, "peak_under_tune_reposition", "base_default")
	b := simulateNamedRun(t, parent, "peak_under_tune", "base_default")
	comparison, config := compareRuns(t, a, b+"/")
	assertEquals(t, comparison.LabelA, "peak_under_tune_reposition")
	assertEquals(t, comparison.LabelB, "peak_under_tune")
	assertEquals(t, config["label_a"].(string), "peak_under_tune_reposition")
	assertEquals(t, config["label_b"].(string), "peak_under_tune")
	if comparison.SettingsDiffer || len(comparison.SettingsDiff) != 0 {
		t.Errorf("identical runs should have no settings diff, got %v", comparison.SettingsDiff)
	}
}

func TestCompareShowsDispatchRepositionAndBatchSettingsAtTheirDefaults(t *testing.T) {
	parent := t.TempDir()
	off := simulateDispatchRun(t, parent, "dispatch_default", "")
	on := simulateDispatchRun(t, parent, "dispatch_reposition", "[dispatch]\nreposition_enabled = true\n")
	batch := simulateDispatchRun(t, parent, "dispatch_batch", "[dispatch]\nbatch_assignment_enabled = true\n")

	comparison, _ := compareRuns(t, off, on)
	if !comparison.SettingsDiffer {
		t.Fatalf("reposition_enabled differs, so settings_differ should be true")
	}
	a, b, ok := comparison.row("dispatch.reposition_enabled")
	if !ok {
		t.Fatalf("no dispatch.reposition_enabled row: %v", comparison.SettingsDiff)
	}
	assertEquals(t, a, "false")
	assertEquals(t, b, "true")
	if _, _, ok := comparison.row("matcher_config_sha256"); !ok {
		t.Errorf("no matcher_config_sha256 row: %v", comparison.SettingsDiff)
	}

	comparison, _ = compareRuns(t, off, batch)
	a, b, ok = comparison.row("dispatch.batch_assignment_enabled")
	if !ok {
		t.Fatalf("no dispatch.batch_assignment_enabled row: %v", comparison.SettingsDiff)
	}
	assertEquals(t, a, "false")
	assertEquals(t, b, "true")
}

func TestCompareHandlesARunWithoutADispatchConfigFile(t *testing.T) {
	parent := t.TempDir()
	off := simulateDispatchRun(t, parent, "dispatch_default", "")
	on := simulateDispatchRun(t, parent, "dispatch_reposition", "[dispatch]\nreposition_enabled = true\n")
	if err := os.Remove(filepath.Join(off, "dispatch_config.json")); err != nil {
		t.Fatal(err)
	}
	comparison, _ := compareRuns(t, off, on)
	if !comparison.SettingsDiffer {
		t.Errorf("matcher_config_sha256 differs, so settings_differ should be true")
	}
	if _, _, ok := comparison.row("matcher_config_sha256"); !ok {
		t.Errorf("no matcher_config_sha256 row: %v", comparison.SettingsDiff)
	}
}

// TestCompareFallsBackToARawMatcherConfigDiff covers a matcher other than
// dispatch: its config keys are compared as written, and a key missing on one
// side shows "(not recorded)".
func TestCompareFallsBackToARawMatcherConfigDiff(t *testing.T) {
	parent := t.TempDir()
	a := simulateNamedRun(t, parent, "other_matcher_a", "base_default")
	b := simulateNamedRun(t, parent, "other_matcher_b", "base_default")
	for directory, files := range map[string]map[string]string{
		a: {"matcher_summary.json": `{"matcher": "other_matcher"}`, "other_matcher_config.json": `{"shared": 1, "only_a": 2}`},
		b: {"matcher_summary.json": `{"matcher": "other_matcher"}`, "other_matcher_config.json": `{"shared": 1, "only_b": 3}`},
	} {
		for name, content := range files {
			if err := os.WriteFile(filepath.Join(directory, name), []byte(content), 0o644); err != nil {
				t.Fatal(err)
			}
		}
	}
	comparison, _ := compareRuns(t, a, b)
	if !comparison.SettingsDiffer {
		t.Fatalf("matcher config keys differ, so settings_differ should be true")
	}
	x, y, ok := comparison.row("other_matcher.only_a")
	if !ok {
		t.Fatalf("no other_matcher.only_a row: %v", comparison.SettingsDiff)
	}
	assertEquals(t, x, "2")
	assertEquals(t, y, "(not recorded)")
	x, y, ok = comparison.row("other_matcher.only_b")
	if !ok {
		t.Fatalf("no other_matcher.only_b row: %v", comparison.SettingsDiff)
	}
	assertEquals(t, x, "(not recorded)")
	assertEquals(t, y, "3")
	if _, _, ok := comparison.row("other_matcher.shared"); ok {
		t.Errorf("equal key shared should not be in the diff")
	}
}

// TestCompareNeverSaysIdenticalWhenMatcherConfigHashesDiffer covers two runs
// whose matcher config files are missing but whose matcher_config_sha256 differ.
func TestCompareNeverSaysIdenticalWhenMatcherConfigHashesDiffer(t *testing.T) {
	parent := t.TempDir()
	a := simulateNamedRun(t, parent, "hash_a", "base_default")
	b := simulateNamedRun(t, parent, "hash_b", "base_default")
	appendMatcherConfigHash(t, a, "aaaa")
	appendMatcherConfigHash(t, b, "bbbb")
	comparison, _ := compareRuns(t, a, b)
	if !comparison.SettingsDiffer {
		t.Fatalf("matcher_config_sha256 differs, so settings_differ should be true")
	}
	x, y, ok := comparison.row("matcher_config_sha256")
	if !ok {
		t.Fatalf("no matcher_config_sha256 row: %v", comparison.SettingsDiff)
	}
	assertEquals(t, x, `"aaaa"`)
	assertEquals(t, y, `"bbbb"`)
}

func appendMatcherConfigHash(t *testing.T, directory, hash string) {
	t.Helper()
	path := filepath.Join(directory, "run_metadata.csv")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	lines := splitLines(string(data))
	lines[0] += ",matcher_config_sha256"
	lines[1] += "," + hash
	if err := os.WriteFile(path, []byte(joinLines(lines)), 0o644); err != nil {
		t.Fatal(err)
	}
}

func splitLines(s string) []string {
	return strings.Split(strings.TrimRight(s, "\n"), "\n")
}

func joinLines(lines []string) string {
	return strings.Join(lines, "\n") + "\n"
}
