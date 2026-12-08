package viewer

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"

	"github.com/realjonathanhester/ride-hailing-simulator/matchers/dispatch"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// effectiveConfigReaders resolve a matcher's written config file to every
// setting at full default resolution, including keys the file leaves out
// while a feature is off. Matchers without a reader get a raw key-by-key diff.
var effectiveConfigReaders = map[string]func([]byte) (map[string]any, error){
	dispatch.Name: dispatch.EffectiveConfig,
}

// loadDirectory labels the run with its output directory name and reads the
// matcher's config file, if the run has one. Missing or unreadable matcher
// files are not errors: the comparison then relies on matcher_config_sha256.
func (r *Run) loadDirectory(directory string) {
	if directory == "" {
		return
	}
	r.Label = filepath.Base(filepath.Clean(directory))
	r.MatcherName, _ = r.Settings["matching_hook"].(string)
	if summary, err := os.ReadFile(filepath.Join(directory, runner.MatcherSummaryFile)); err == nil {
		var fields map[string]string
		if json.Unmarshal(summary, &fields) == nil && fields["matcher"] != "" {
			r.MatcherName = fields["matcher"]
		}
	}
	if r.MatcherName == "" || strings.ContainsAny(r.MatcherName, `/\`) {
		return
	}
	data, err := os.ReadFile(filepath.Join(directory, r.MatcherName+"_config.json"))
	if err != nil {
		return
	}
	if reader, ok := effectiveConfigReaders[r.MatcherName]; ok {
		if config, err := reader(data); err == nil {
			r.MatcherConfig = config
			return
		}
	}
	var raw map[string]any
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	if decoder.Decode(&raw) == nil {
		r.MatcherConfig = raw
	}
}
