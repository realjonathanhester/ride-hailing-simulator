package viewer

import (
	"encoding/json"
	"sort"
)

// MetricDelta is one row of the comparison table.
type MetricDelta struct {
	Name         string   `json:"name"`
	Group        string   `json:"group"`
	Better       string   `json:"better"`
	Definition   string   `json:"definition_url"`
	A            *float64 `json:"a"`
	B            *float64 `json:"b"`
	Delta        *float64 `json:"delta"`
	PercentDelta *float64 `json:"percent_delta"`
	Verdict      string   `json:"verdict"` // "better", "worse", "same" or "" (neutral or n/a)
}

// SettingDiff is one setting whose value differs between runs.
type SettingDiff struct {
	Name string `json:"name"`
	A    string `json:"a"`
	B    string `json:"b"`
}

// SupplyDelta joins one car's summary across runs.
type SupplyDelta struct {
	SupplyID         string   `json:"supply_id"`
	UtilizationA     *float64 `json:"utilization_a"`
	UtilizationB     *float64 `json:"utilization_b"`
	UtilizationDelta *float64 `json:"utilization_delta"`
	TotalMetersA     *float64 `json:"total_meters_a"`
	TotalMetersB     *float64 `json:"total_meters_b"`
	TotalMetersDelta *float64 `json:"total_meters_delta"`
}

// Comparison is the run comparison page.
type Comparison struct {
	// LabelA and LabelB name the runs: their output directory names.
	LabelA          string                         `json:"label_a"`
	LabelB          string                         `json:"label_b"`
	Paired          bool                           `json:"paired"`
	SettingsDiffer  bool                           `json:"settings_differ"`
	VersionMismatch bool                           `json:"version_mismatch"`
	MetadataA       Row                            `json:"metadata_a"`
	MetadataB       Row                            `json:"metadata_b"`
	SettingsDiff    []SettingDiff                  `json:"settings_diff"`
	Metrics         []MetricDelta                  `json:"metrics"`
	Distributions   map[string]map[string][]Bucket `json:"distributions"`
	Fleet           []SupplyDelta                  `json:"fleet"`
	// RidepoolTypes are each run's dashboard ridepool type breakdown.
	RidepoolTypes map[string][]RidepoolCount `json:"ridepool_types"`
}

func subtract(a, b *float64) *float64 {
	if a == nil || b == nil {
		return nil
	}
	return value(*b - *a)
}

// Compare builds the comparison of baseline a against candidate b.
func Compare(a, b *Run) Comparison {
	c := Comparison{
		Paired:          a.Metadata["requests_sha256"] == b.Metadata["requests_sha256"] && a.Metadata["supply_sha256"] == b.Metadata["supply_sha256"],
		VersionMismatch: a.Metadata["simulator_version"] != b.Metadata["simulator_version"],
		MetadataA:       withoutSettings(a.Metadata), MetadataB: withoutSettings(b.Metadata),
		SettingsDiff: []SettingDiff{}, Distributions: map[string]map[string][]Bucket{}, Fleet: []SupplyDelta{},
	}
	c.LabelA, c.LabelB = a.Label, b.Label
	c.SettingsDiff = settingsDiff(a, b)
	c.SettingsDiffer = len(c.SettingsDiff) > 0

	dashboardA, dashboardB := a.Dashboard(), b.Dashboard()
	metricsB := metricMap(dashboardB.Metrics)
	for _, m := range dashboardA.Metrics {
		other := metricsB[m.Name]
		row := MetricDelta{Name: m.Name, Group: m.Group, Better: m.Better, Definition: m.Definition, A: m.Value, B: other.Value, Delta: subtract(m.Value, other.Value)}
		if row.Delta != nil && *m.Value != 0 {
			row.PercentDelta = value(*row.Delta / *m.Value * 100)
		}
		if row.Delta != nil && m.Better != "" {
			switch {
			case *row.Delta == 0:
				row.Verdict = "same"
			case (*row.Delta > 0) == (m.Better == "higher"):
				row.Verdict = "better"
			default:
				row.Verdict = "worse"
			}
		}
		c.Metrics = append(c.Metrics, row)
	}
	c.RidepoolTypes = map[string][]RidepoolCount{"a": dashboardA.RidepoolTypes, "b": dashboardB.RidepoolTypes}
	for _, name := range []string{"wait_seconds", "detour_ratio", "utilization"} {
		c.Distributions[name] = map[string][]Bucket{"a": dashboardA.Distributions[name], "b": dashboardB.Distributions[name]}
	}
	ids := map[string]bool{}
	for _, id := range a.supplyIDs {
		ids[id] = true
	}
	for _, id := range b.supplyIDs {
		ids[id] = true
	}
	var sorted []string
	for id := range ids {
		sorted = append(sorted, id)
	}
	sort.Strings(sorted)
	for _, id := range sorted {
		row := SupplyDelta{SupplyID: id}
		if s, ok := a.supplyByID[id]; ok {
			if u, ok := decimal(s, "utilization"); ok {
				row.UtilizationA = value(u)
			}
			row.TotalMetersA = value(float64(totalMeters(s)))
		}
		if s, ok := b.supplyByID[id]; ok {
			if u, ok := decimal(s, "utilization"); ok {
				row.UtilizationB = value(u)
			}
			row.TotalMetersB = value(float64(totalMeters(s)))
		}
		row.UtilizationDelta = subtract(row.UtilizationA, row.UtilizationB)
		row.TotalMetersDelta = subtract(row.TotalMetersA, row.TotalMetersB)
		c.Fleet = append(c.Fleet, row)
	}
	return c
}

func withoutSettings(metadata Row) Row {
	out := Row{}
	for k, v := range metadata {
		if k != "settings" {
			out[k] = v
		}
	}
	return out
}

// PairedTrip joins one request across both runs.
type PairedTrip struct {
	RequestID               string   `json:"request_id"`
	StatusA                 string   `json:"status_a"`
	StatusB                 string   `json:"status_b"`
	StatusChanged           bool     `json:"status_changed"`
	WaitSecondsDelta        *float64 `json:"wait_seconds_delta"`
	TripDistanceMetersDelta *float64 `json:"trip_distance_meters_delta"`
	DetourRatioDelta        *float64 `json:"detour_ratio_delta"`
	Link                    string   `json:"link"`
}

func cell(row Row, field string, asDecimal bool) *float64 {
	if asDecimal {
		if v, ok := decimal(row, field); ok {
			return value(v)
		}
		return nil
	}
	if v, ok := integer(row, field); ok {
		return value(float64(v))
	}
	return nil
}

// PairedTrips joins Trips on request_id; call only when the runs are paired.
func PairedTrips(a, b *Run) []PairedTrip {
	var out []PairedTrip
	for _, tripA := range a.Trips {
		id := tripA["request_id"]
		tripB, ok := b.tripByID[id]
		if !ok {
			continue
		}
		row := PairedTrip{RequestID: id, StatusA: tripA["status"], StatusB: tripB["status"], StatusChanged: tripA["status"] != tripB["status"],
			WaitSecondsDelta: subtract(cell(tripA, "wait_seconds", false), cell(tripB, "wait_seconds", false)), Link: "/compare/trips/" + id}
		if tripA["status"] == "completed" && tripB["status"] == "completed" {
			row.TripDistanceMetersDelta = subtract(cell(tripA, "trip_distance_meters", false), cell(tripB, "trip_distance_meters", false))
			row.DetourRatioDelta = subtract(cell(tripA, "detour_ratio", true), cell(tripB, "detour_ratio", true))
		}
		out = append(out, row)
	}
	return out
}

const notRecorded = "(not recorded)"

// coreSettingDefaults are core settings left out of the settings JSON when
// they have their default (omitempty), with that default.
var coreSettingDefaults = map[string]any{
	"driver_behavior_hook":      "simple",
	"max_candidate_cars":        0,
	"handoffs_enabled":          false,
	"max_handoff_wait_seconds":  nil,
	"max_rider_path_ratio":      0,
	"max_insertion_evaluations": 0,
	"transfers_enabled":         nil,
}

func formatSetting(v any) string {
	data, err := json.Marshal(v)
	if err != nil {
		return ""
	}
	return string(data)
}

// effectiveSettings merges a run's core settings (with omitempty defaults
// filled in), its matcher settings (prefixed with the matcher name) and its
// matcher_config_sha256.
func effectiveSettings(run *Run) map[string]string {
	settings := map[string]string{}
	for key, value := range run.Settings {
		settings[key] = formatSetting(value)
	}
	for key, value := range coreSettingDefaults {
		if _, ok := run.Settings[key]; !ok {
			settings[key] = formatSetting(value)
		}
	}
	prefix := run.MatcherName
	if prefix == "" {
		prefix = "matcher"
	}
	for key, value := range run.MatcherConfig {
		settings[prefix+"."+key] = formatSetting(value)
	}
	if sha := run.Metadata["matcher_config_sha256"]; sha != "" {
		settings["matcher_config_sha256"] = formatSetting(sha)
	}
	return settings
}

// settingsDiff lists every effective setting whose value differs. A key
// recorded by only one run shows "(not recorded)" on the other side. Dispatch
// runs are resolved to full defaults, so their matcher keys are never missing.
// The matcher_config_sha256 row appears whenever the two hashes differ, even
// when neither run's matcher config file could be read.
func settingsDiff(a, b *Run) []SettingDiff {
	settingsA := effectiveSettings(a)
	settingsB := effectiveSettings(b)
	keys := map[string]bool{}
	for k := range settingsA {
		keys[k] = true
	}
	for k := range settingsB {
		keys[k] = true
	}
	diff := []SettingDiff{}
	for key := range keys {
		x, inA := settingsA[key]
		y, inB := settingsB[key]
		if !inA {
			x = notRecorded
		}
		if !inB {
			y = notRecorded
		}
		if x != y {
			diff = append(diff, SettingDiff{key, x, y})
		}
	}
	sort.Slice(diff, func(i, j int) bool { return diff[i].Name < diff[j].Name })
	return diff
}
