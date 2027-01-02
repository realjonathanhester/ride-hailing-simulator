package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"html/template"
	"io"
	"os"
	"path/filepath"
	"strconv"
)

const comparisonSlug = "matching-comparison"

type comparisonSources struct {
	Requests         string            `json:"requests_file"`
	Supply           string            `json:"supply_file"`
	Naive            string            `json:"naive_directory"`
	AllImprovements  string            `json:"all_improvements_directory"`
	PerfectForesight string            `json:"perfect_foresight_directory"`
	SHA256           map[string]string `json:"source_sha256"`
}

type comparisonConfiguration struct {
	Number          int    `json:"number,omitempty"`
	Name            string `json:"name"`
	Completed       int    `json:"completed"`
	MedianWait      int    `json:"median_wait_seconds"`
	P90Wait         int    `json:"p90_wait_seconds"`
	OnTripSeconds   int    `json:"on_trip_seconds"`
	OnlineSeconds   int    `json:"online_seconds"`
	EmptyMeters     int    `json:"empty_meters"`
	PassengerMeters int    `json:"passenger_meters"`
	Requests        int    `json:"requests"`
}

func comma(n int) string {
	s := strconv.Itoa(n)
	if n < 0 {
		return "-" + comma(-n)
	}
	for i := len(s) - 3; i > 0; i -= 3 {
		s = s[:i] + "," + s[i:]
	}
	return s
}

func (c comparisonConfiguration) Completion() float64 {
	return 100 * float64(c.Completed) / float64(c.Requests)
}
func (c comparisonConfiguration) Utilization() float64 {
	return 100 * float64(c.OnTripSeconds) / float64(c.OnlineSeconds)
}
func (c comparisonConfiguration) TripsPerHour() float64 {
	return float64(c.Completed) / (float64(c.OnlineSeconds) / 3600)
}
func (c comparisonConfiguration) EmptyShare() float64 {
	return 100 * float64(c.EmptyMeters) / float64(c.EmptyMeters+c.PassengerMeters)
}
func (c comparisonConfiguration) MeetsBar() bool {
	return c.Completion() >= 98 && c.P90Wait <= 600
}

type comparisonData struct {
	Requests       int
	Shifts         int
	PublishedFleet int
	Gap            int
	UpperBound     int
	Configurations []comparisonConfiguration
	Measures       []comparisonMeasure
	Charts         []comparisonChart
}

type comparisonMeasure struct {
	Name   string
	Values []string
}

type comparisonChart struct {
	Title string
	Bars  []comparisonBar
}

type comparisonBar struct {
	Number int
	Name   string
	Label  string
	Width  float64
}

// eachComparisonRow streams a CSV file, so a supply summary's polylines are not held at once.
func eachComparisonRow(path string, visit func(map[string]string) error) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	r := csv.NewReader(f)
	header, err := r.Read()
	if err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	for line := 2; ; line++ {
		record, err := r.Read()
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return fmt.Errorf("%s: %w", path, err)
		}
		row := make(map[string]string, len(header))
		for i, key := range header {
			row[key] = record[i]
		}
		if err := visit(row); err != nil {
			return fmt.Errorf("%s line %d: %w", path, line, err)
		}
	}
}

func comparisonJSON(path string, value any) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	if err := json.Unmarshal(data, value); err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	return nil
}

func comparisonInteger(value string) (int, error) {
	if value == "" {
		return 0, fmt.Errorf("missing integer")
	}
	return strconv.Atoi(value)
}

func loadComparisonSimulation(directory, name string, requests int) (comparisonConfiguration, map[string]string, error) {
	c := comparisonConfiguration{Name: name, Requests: requests}
	single := func(file string) (map[string]string, error) {
		var result []map[string]string
		err := eachComparisonRow(filepath.Join(directory, file), func(row map[string]string) error {
			result = append(result, row)
			return nil
		})
		if err != nil {
			return nil, err
		}
		if len(result) != 1 {
			return nil, fmt.Errorf("%s: expected one row", filepath.Join(directory, file))
		}
		return result[0], nil
	}
	summary, err := single("run_summary.csv")
	if err != nil {
		return c, nil, err
	}
	metadata, err := single("run_metadata.csv")
	if err != nil {
		return c, nil, err
	}
	for field, target := range map[string]*int{
		"requests_completed": &c.Completed, "median_wait_seconds": &c.MedianWait, "p90_wait_seconds": &c.P90Wait,
	} {
		if *target, err = comparisonInteger(summary[field]); err != nil {
			return c, nil, fmt.Errorf("%s: %s: %w", directory, field, err)
		}
	}
	err = eachComparisonRow(filepath.Join(directory, "supply_summary.csv"), func(row map[string]string) error {
		values := map[string]int{}
		for _, field := range []string{"online_at", "offline_at", "on_trip_seconds", "idle_meters", "en_route_meters", "on_trip_meters"} {
			n, err := comparisonInteger(row[field])
			if err != nil {
				return fmt.Errorf("%s: %w", field, err)
			}
			values[field] = n
		}
		c.OnlineSeconds += values["offline_at"] - values["online_at"]
		c.OnTripSeconds += values["on_trip_seconds"]
		c.EmptyMeters += values["idle_meters"] + values["en_route_meters"]
		c.PassengerMeters += values["on_trip_meters"]
		return nil
	})
	return c, metadata, err
}

const comparisonSnapshotFile = "matching_comparison_snapshot.json"

type comparisonSnapshot struct {
	Requests       int                       `json:"requests"`
	Shifts         int                       `json:"shifts"`
	ReplayVerified bool                      `json:"replay_verified"`
	UpperBound     int                       `json:"upper_bound"`
	Gap            int                       `json:"gap"`
	Configurations []comparisonConfiguration `json:"configurations"`
	SHA256         map[string]string         `json:"source_sha256"`
}

func loadComparisonSnapshot(path string, levels []level) (*comparisonData, error) {
	var snap comparisonSnapshot
	if err := comparisonJSON(path, &snap); err != nil {
		return nil, err
	}
	if !snap.ReplayVerified {
		return nil, fmt.Errorf("%s: perfect-foresight results are not verified", path)
	}
	if snap.Requests <= 0 || snap.Shifts <= 0 || len(snap.Configurations) != 3 {
		return nil, fmt.Errorf("%s: incomplete comparison snapshot", path)
	}
	if len(snap.SHA256) == 0 {
		return nil, fmt.Errorf("%s: missing source_sha256 checksums", path)
	}
	for file, sum := range snap.SHA256 {
		if len(sum) != 64 {
			return nil, fmt.Errorf("%s: invalid sha256 for %s", path, file)
		}
	}
	d := &comparisonData{
		Requests:       snap.Requests,
		Shifts:         snap.Shifts,
		Gap:            snap.Gap,
		UpperBound:     snap.UpperBound,
		Configurations: snap.Configurations,
	}
	for _, l := range levels {
		// The comparison links to the matcher level; runs listed beside it have their own fleets.
		if l.Slug == "64-requests-per-minute" && l.Published && l.Beside == "" {
			d.PublishedFleet = l.FleetSize
		}
	}
	for i := range d.Configurations {
		c := &d.Configurations[i]
		c.Number = i + 1
		if c.Requests != d.Requests || c.Requests <= 0 || c.OnlineSeconds <= 0 || c.EmptyMeters+c.PassengerMeters <= 0 {
			return nil, fmt.Errorf("%s: %s: missing comparison totals", path, c.Name)
		}
	}
	d.prepare()
	return d, nil
}

func loadComparison(site string, levels []level) (*comparisonData, error) {
	snapshotPath := filepath.Join(site, comparisonSnapshotFile)
	if _, err := os.Stat(snapshotPath); err == nil {
		return loadComparisonSnapshot(snapshotPath, levels)
	}
	return loadComparisonFromSources(site, levels)
}

func loadComparisonFromSources(site string, levels []level) (*comparisonData, error) {
	var sources comparisonSources
	if err := comparisonJSON(filepath.Join(site, "matching_comparison.json"), &sources); err != nil {
		return nil, err
	}
	if err := verifyInputs(level{SHA256: sources.SHA256}, "/"); err != nil {
		return nil, err
	}
	d := &comparisonData{}
	for _, item := range []struct {
		path  string
		count *int
	}{{sources.Requests, &d.Requests}, {sources.Supply, &d.Shifts}} {
		if err := eachComparisonRow(item.path, func(map[string]string) error {
			*item.count++
			return nil
		}); err != nil {
			return nil, err
		}
	}
	naive, naiveMetadata, err := loadComparisonSimulation(sources.Naive, "Naive with driver assignment queueing", d.Requests)
	if err != nil {
		return nil, err
	}
	improved, improvedMetadata, err := loadComparisonSimulation(sources.AllImprovements, "All improvements", d.Requests)
	if err != nil {
		return nil, err
	}
	for _, key := range []string{"requests_sha256", "supply_sha256"} {
		if naiveMetadata[key] == "" || naiveMetadata[key] != improvedMetadata[key] {
			return nil, fmt.Errorf("comparison simulations differ in %s", key)
		}
	}

	var metrics struct {
		Requests       int `json:"requests"`
		Completed      int `json:"completed"`
		MedianWait     int `json:"median_wait_seconds"`
		P90Wait        int `json:"p90_wait_seconds"`
		OnTripSeconds  int `json:"on_trip_seconds"`
		OnlineSeconds  int `json:"online_seconds"`
		DeadheadMeters int `json:"deadhead_meters"`
		OnTripMeters   int `json:"on_trip_meters"`
	}
	var solved struct {
		ReplayVerified bool `json:"solve_b_replay_verified"`
		Completed      int  `json:"solve_b_completed"`
		UpperBound     int  `json:"solve_b_upper_bound"`
		Gap            int  `json:"solve_b_proven_gap"`
		Requests       int  `json:"requests"`
	}
	if err := comparisonJSON(filepath.Join(sources.PerfectForesight, "solution_b_metrics.json"), &metrics); err != nil {
		return nil, err
	}
	if err := comparisonJSON(filepath.Join(sources.PerfectForesight, "solve_summary.json"), &solved); err != nil {
		return nil, err
	}
	if !solved.ReplayVerified || solved.Completed != metrics.Completed || metrics.Requests != d.Requests || solved.Requests != d.Requests {
		return nil, fmt.Errorf("perfect-foresight results are not verified or do not match the comparison inputs")
	}
	assigned := 0
	if err := eachComparisonRow(filepath.Join(sources.PerfectForesight, "solution_b_assignments.csv"), func(map[string]string) error {
		assigned++
		return nil
	}); err != nil {
		return nil, err
	}
	if assigned != metrics.Completed {
		return nil, fmt.Errorf("perfect-foresight assignments: %d, metrics say %d", assigned, metrics.Completed)
	}
	foresight := comparisonConfiguration{
		Name: "Perfect foresight", Completed: metrics.Completed, MedianWait: metrics.MedianWait,
		P90Wait: metrics.P90Wait, OnTripSeconds: metrics.OnTripSeconds, OnlineSeconds: metrics.OnlineSeconds,
		EmptyMeters: metrics.DeadheadMeters, PassengerMeters: metrics.OnTripMeters, Requests: d.Requests,
	}
	d.Configurations = []comparisonConfiguration{naive, improved, foresight}
	d.Gap, d.UpperBound = solved.Gap, solved.UpperBound
	for _, l := range levels {
		// The comparison links to the matcher level; runs listed beside it have their own fleets.
		if l.Slug == "64-requests-per-minute" && l.Published && l.Beside == "" {
			d.PublishedFleet = l.FleetSize
		}
	}
	for i := range d.Configurations {
		c := &d.Configurations[i]
		c.Number = i + 1
		if c.Requests <= 0 || c.OnlineSeconds <= 0 || c.EmptyMeters+c.PassengerMeters <= 0 {
			return nil, fmt.Errorf("%s: missing comparison totals", c.Name)
		}
	}
	d.prepare()
	return d, nil
}

func (d *comparisonData) prepare() {
	add := func(name string, value func(comparisonConfiguration) string) {
		m := comparisonMeasure{Name: name}
		for _, c := range d.Configurations {
			m.Values = append(m.Values, value(c))
		}
		d.Measures = append(d.Measures, m)
	}
	add("Completion", func(c comparisonConfiguration) string { return fmt.Sprintf("%.2f%%", c.Completion()) })
	add("Median wait", func(c comparisonConfiguration) string { return comma(c.MedianWait) + " s" })
	add("p90 wait", func(c comparisonConfiguration) string { return comma(c.P90Wait) + " s" })
	add("Meets service bar", func(c comparisonConfiguration) string {
		if c.MeetsBar() {
			return "Yes"
		}
		return "No"
	})
	add("Utilization", func(c comparisonConfiguration) string { return fmt.Sprintf("%.1f%%", c.Utilization()) })
	add("Trips per online car-hour", func(c comparisonConfiguration) string { return fmt.Sprintf("%.2f", c.TripsPerHour()) })
	add("Empty-driving share", func(c comparisonConfiguration) string { return fmt.Sprintf("%.1f%%", c.EmptyShare()) })

	chart := func(title string, maximum float64, value func(comparisonConfiguration) (float64, string)) {
		ch := comparisonChart{Title: title}
		for _, c := range d.Configurations {
			v, _ := value(c)
			if v > maximum {
				maximum = v
			}
		}
		for _, c := range d.Configurations {
			v, label := value(c)
			width := 0.0
			if maximum > 0 {
				width = 100 * v / maximum
			}
			ch.Bars = append(ch.Bars, comparisonBar{Number: c.Number, Name: c.Name, Label: label, Width: width})
		}
		d.Charts = append(d.Charts, ch)
	}
	chart("Utilization", 100, func(c comparisonConfiguration) (float64, string) {
		return c.Utilization(), fmt.Sprintf("%.1f%%", c.Utilization())
	})
	chart("Trips per online car-hour", 5, func(c comparisonConfiguration) (float64, string) {
		return c.TripsPerHour(), fmt.Sprintf("%.2f", c.TripsPerHour())
	})
	chart("Empty-driving share", 100, func(c comparisonConfiguration) (float64, string) {
		return c.EmptyShare(), fmt.Sprintf("%.1f%%", c.EmptyShare())
	})
	chart("Median wait", 1200, func(c comparisonConfiguration) (float64, string) {
		return float64(c.MedianWait), comma(c.MedianWait) + " s"
	})
	chart("p90 wait", 1200, func(c comparisonConfiguration) (float64, string) {
		return float64(c.P90Wait), comma(c.P90Wait) + " s"
	})
	chart("Completion", 100, func(c comparisonConfiguration) (float64, string) {
		return c.Completion(), fmt.Sprintf("%.2f%%", c.Completion())
	})
}

func (d *comparisonData) First() comparisonConfiguration { return d.Configurations[0] }
func (d *comparisonData) Third() comparisonConfiguration { return d.Configurations[2] }
func (d *comparisonData) GapPercent() float64            { return 100 * float64(d.Gap) / float64(d.Requests) }

func renderComparison(site, name string, d *comparisonData) ([]byte, error) {
	t, err := template.New(name).Funcs(template.FuncMap{"comma": comma}).ParseFiles(filepath.Join(site, "web", name))
	if err != nil {
		return nil, err
	}
	var b bytes.Buffer
	if err := t.ExecuteTemplate(&b, name, d); err != nil {
		return nil, err
	}
	return b.Bytes(), nil
}

func exportComparison(site, target string, d *comparisonData) error {
	page, err := renderComparison(site, "matching-comparison.html", d)
	if err != nil {
		return err
	}
	return write(filepath.Join(target, comparisonSlug, "index.html"), page)
}
