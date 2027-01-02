package runner

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/plugins/csvio"
	"github.com/realjonathanhester/ride-hailing-simulator/simulator"
)

// Optional output written when the matcher implements model.MatcherReporter.
const (
	MatcherSummaryFile      = "matcher_summary.json"
	matcherConfigSHAColumn  = "matcher_config_sha256"
	matcherSummaryConfigSHA = "config_sha256"
)

// matchInit builds the Init argument: the config file bytes plus a summary of
// the inputs. A set but unreadable matching_config path is an error; an unset
// one gives nil bytes, meaning the matcher's defaults.
func matchInit(settings model.Settings, requests []model.Request, supplies []model.Supply) (model.MatchInit, error) {
	var config []byte
	if settings.MatchingConfigPath != "" {
		data, err := os.ReadFile(settings.MatchingConfigPath)
		if err != nil {
			return model.MatchInit{}, fmt.Errorf("matching config: %w", err)
		}
		config = data
	}
	if len(requests) == 0 {
		return model.MatchInit{}, fmt.Errorf("no ride requests")
	}
	info := model.SimulationInfo{
		StartAt: requests[0].RequestedAt, HorizonAt: requests[0].RequestedAt,
		RequestCount: len(requests), SupplyCount: len(supplies),
		OutputDirectory: settings.IO.OutputDirectory,
		Bounds:          model.Bounds{Min: requests[0].Origin, Max: requests[0].Origin},
	}
	grow := func(l model.Location) {
		info.Bounds.Min.Lat, info.Bounds.Min.Lng = min(info.Bounds.Min.Lat, l.Lat), min(info.Bounds.Min.Lng, l.Lng)
		info.Bounds.Max.Lat, info.Bounds.Max.Lng = max(info.Bounds.Max.Lat, l.Lat), max(info.Bounds.Max.Lng, l.Lng)
	}
	for _, r := range requests {
		info.StartAt, info.HorizonAt = min(info.StartAt, r.RequestedAt), max(info.HorizonAt, r.RequestedAt)
		grow(r.Origin)
		grow(r.Destination)
	}
	for _, s := range supplies {
		info.HorizonAt = max(info.HorizonAt, s.OnlineAt)
		if s.OfflineAt != nil {
			info.HorizonAt = max(info.HorizonAt, *s.OfflineAt)
		}
		grow(s.OnlineLocation)
	}
	info.DurationSeconds = info.HorizonAt - info.StartAt
	return model.MatchInit{Settings: settings, Config: config, Simulation: info}, nil
}

// reservedOutputNames are the names a matcher file may not use, whether or
// not this run writes them (trip_legs.csv depends on handoffs_enabled).
var reservedOutputNames = []string{TripsFile, TripLegsFile, SupplyEventsFile, SupplySummaryFile, RunSummaryFile, RunMetadataFile, MatcherSummaryFile}

// checkMatcherFiles rejects names that are empty, are not plain file names,
// repeat, or collide with a core output or matcher_summary.json.
func checkMatcherFiles(files []model.MatcherFile) error {
	seen := map[string]bool{}
	for _, name := range reservedOutputNames {
		seen[name] = true
	}
	for _, f := range files {
		if f.Name == "" || f.Name == "." || f.Name == ".." || strings.ContainsAny(f.Name, `/\`) {
			return fmt.Errorf("matcher file name %q must be a plain file name", f.Name)
		}
		if f.SourcePath != "" && len(f.Data) > 0 {
			return fmt.Errorf("matcher file %q must not set both Data and SourcePath", f.Name)
		}
		if seen[f.Name] {
			return fmt.Errorf("matcher file name %q collides with another output", f.Name)
		}
		seen[f.Name] = true
	}
	return nil
}

// finishMatcherOutputs writes matcher_summary.json and the extra files. When
// the matcher reports a config hash it also rewrites run_metadata.csv with the
// optional matcher_config_sha256 column. The core CSVs are written first so
// the matcher sees a complete output directory; the rewrite happens only for
// matchers that report a hash, so every other run keeps its bytes.
func finishMatcherOutputs(settings model.Settings, result *simulator.Result, summary model.MatcherSummary) error {
	dir := settings.IO.OutputDirectory
	if err := checkMatcherFiles(summary.Files); err != nil {
		return err
	}
	fields := map[string]string{}
	for k, v := range summary.Fields {
		fields[k] = v
	}
	if summary.ConfigSHA256 != "" {
		if _, taken := fields[matcherSummaryConfigSHA]; taken {
			return fmt.Errorf("matcher summary field %q is reserved", matcherSummaryConfigSHA)
		}
		fields[matcherSummaryConfigSHA] = summary.ConfigSHA256
	}
	data, err := json.MarshalIndent(fields, "", "  ") // map keys are sorted
	if err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(dir, MatcherSummaryFile), append(data, '\n'), 0o644); err != nil {
		return err
	}
	for _, f := range summary.Files {
		dest := filepath.Join(dir, f.Name)
		if f.SourcePath != "" {
			if err := moveMatcherFile(f.SourcePath, dest); err != nil {
				return err
			}
			continue
		}
		if err := os.WriteFile(dest, f.Data, 0o644); err != nil {
			return err
		}
	}
	if summary.ConfigSHA256 == "" {
		return nil
	}
	columns := append(append([]string{}, simulator.RunMetadataColumnsFor(settings)...), matcherConfigSHAColumn)
	rows := make([][]string, len(result.RunMetadata))
	for i, row := range result.RunMetadata {
		rows[i] = append(append([]string{}, row...), summary.ConfigSHA256)
	}
	return write(&csvio.Writer{Path: filepath.Join(dir, RunMetadataFile)}, columns, rows)
}

// moveMatcherFile moves a streamed matcher artifact into the output directory,
// falling back to a streaming copy and remove when src and dest are on
// different filesystems.
func moveMatcherFile(src, dest string) error {
	if err := os.Rename(src, dest); err == nil {
		return nil
	}
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	out, err := os.OpenFile(dest, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o644)
	if err != nil {
		in.Close()
		return err
	}
	_, copyErr := io.Copy(out, in)
	inErr := in.Close()
	outErr := out.Close()
	if copyErr != nil {
		return copyErr
	}
	if inErr != nil {
		return inErr
	}
	if outErr != nil {
		return outErr
	}
	return os.Remove(src)
}
