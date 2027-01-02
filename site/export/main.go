// Command export writes the hosted site into a directory: the viewer UI, an
// index page, and every response the UI needs from each published run, taken
// from the viewer's own HTTP handlers. See site/README.md.
package main

import (
	"crypto/sha256"
	"encoding/json"
	"flag"
	"fmt"
	"hash/fnv"
	"html"
	"io"
	"io/fs"
	"log"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/realjonathanhester/ride-hailing-simulator/viewer"
)

const (
	root = "ride-hailing-simulator"
	// Cloudflare's limit for one Workers static asset.
	maximumFileBytes = 25 << 20
	// Target size of one file of trip or car detail pages.
	shardBytes = 1 << 20
)

type level struct {
	RequestsPerMinute int    `json:"requests_per_minute"`
	Slug              string `json:"slug"`
	// Published levels are exported; others are listed on the index page as not yet available.
	Published bool `json:"published"`
	FleetSize int  `json:"fleet_size,omitempty"`
	// RunDirectory is the run's output directory, relative to -runs-root unless absolute.
	RunDirectory string            `json:"run_directory,omitempty"`
	SHA256       map[string]string `json:"sha256,omitempty"`
	// Label, when set, names the run on the index page and in its page title
	// instead of "<requests_per_minute> requests per minute".
	Label string `json:"label,omitempty"`
	// Note, when set, is one line shown above every view of the run.
	Note string `json:"note,omitempty"`
	// Beside, when set, is the slug of the level this run is listed next to.
	Beside string `json:"beside,omitempty"`
}

func (l level) name() string {
	if l.Label != "" {
		return l.Label
	}
	return fmt.Sprintf("%d requests per minute", l.RequestsPerMinute)
}

type manifest struct {
	Levels []level `json:"levels"`
}

func main() {
	log.SetFlags(0)
	site := flag.String("site", "site", "the site source directory")
	runsRoot := flag.String("runs-root", "", "directory the manifest's run_directory paths are relative to (required)")
	out := flag.String("out", "site/dist", "output directory; its ride-hailing-simulator folder is replaced")
	flag.Parse()
	if *runsRoot == "" {
		flag.Usage()
		os.Exit(2)
	}
	if err := export(*site, *runsRoot, *out); err != nil {
		log.Fatal("export: ", err)
	}
}

func export(site, runsRoot, out string) error {
	var m manifest
	data, err := os.ReadFile(filepath.Join(site, "manifest.json"))
	if err != nil {
		return err
	}
	if err := json.Unmarshal(data, &m); err != nil {
		return fmt.Errorf("manifest.json: %w", err)
	}
	// Read and verify the comparison before replacing any existing export.
	comparison, err := loadComparison(site, m.Levels)
	if err != nil {
		return fmt.Errorf("matching comparison: %w", err)
	}
	target := filepath.Join(out, root)
	if err := os.RemoveAll(target); err != nil {
		return err
	}

	// The UI, from the same files rhs view embeds.
	ui := filepath.Join(site, "..", "viewer", "ui")
	for name, source := range map[string]string{
		"app.js": filepath.Join(ui, "app.js"), "style.css": filepath.Join(ui, "style.css"), "hosted.js": filepath.Join(site, "web", "hosted.js"),
	} {
		contents, err := os.ReadFile(source)
		if err != nil {
			return err
		}
		if err := write(filepath.Join(target, "static", name), contents); err != nil {
			return err
		}
	}
	shell, err := os.ReadFile(filepath.Join(ui, "index.html"))
	if err != nil {
		return err
	}

	besideRuns = map[string][]level{}
	for _, l := range m.Levels {
		if l.Beside != "" && l.Published {
			besideRuns[l.Beside] = append(besideRuns[l.Beside], l)
		}
	}

	var rows strings.Builder
	row := func(l level) {
		if !l.Published {
			fmt.Fprintf(&rows, "<tr><td>%d</td><td>-</td><td>not yet published</td></tr>\n", l.RequestsPerMinute)
			return
		}
		base := "/" + root + "/" + l.Slug
		first := strconv.Itoa(l.RequestsPerMinute)
		if l.Label != "" {
			first = html.EscapeString(l.Label)
		}
		fmt.Fprintf(&rows, `<tr><td><a href="%[1]s/">%[2]s</a></td><td>%[3]d</td><td><a href="%[1]s/">Dashboard</a> · <a href="%[1]s/playback">Playback</a> · <a href="%[1]s/trips">Trips</a> · <a href="%[1]s/supply">Supply</a></td></tr>`+"\n",
			html.EscapeString(base), first, l.FleetSize)
	}
	for _, l := range m.Levels {
		if l.Beside != "" {
			continue
		}
		row(l)
		for _, other := range m.Levels {
			if other.Beside == l.Slug {
				row(other)
			}
		}
	}
	for _, l := range m.Levels {
		if !l.Published {
			continue
		}
		page, err := levelPage(string(shell), l)
		if err != nil {
			return err
		}
		if err := write(filepath.Join(target, l.Slug, "index.html"), []byte(page)); err != nil {
			return err
		}
		directory := l.RunDirectory
		if !filepath.IsAbs(directory) {
			directory = filepath.Join(runsRoot, directory)
		}
		if err := exportRun(l, directory, filepath.Join(target, "data", l.Slug)); err != nil {
			return fmt.Errorf("%d requests per minute: %w", l.RequestsPerMinute, err)
		}
		log.Printf("exported %d requests per minute", l.RequestsPerMinute)
	}
	index, err := os.ReadFile(filepath.Join(site, "web", "index.html"))
	if err != nil {
		return err
	}
	if err := write(filepath.Join(target, "index.html"), []byte(strings.Replace(string(index), "<!-- levels -->\n", rows.String(), 1))); err != nil {
		return err
	}
	if err := exportComparison(site, target, comparison); err != nil {
		return err
	}
	return report(out)
}

// levelPage turns the viewer's index.html into the page for one demand level.
// besideRuns maps a level slug to the runs listed next to it in the manifest.
var besideRuns = map[string][]level{}

func levelPage(shell string, l level) (string, error) {
	base := "/" + root + "/" + l.Slug
	name := l.name()
	replacements := [][2]string{
		{"<title>ride-hailing-simulator viewer</title>", "<title>" + name + " · ride-hailing simulator</title>"},
		{`href="/static/style.css"`, `href="/` + root + `/static/style.css"`},
		{"<strong>rhs view</strong>", `<a href="/` + root + `/">All densities</a> <strong>` + name + "</strong>"},
		{`<a href="/">Dashboard</a>`, `<a href="` + base + `/">Dashboard</a>`},
		{`<a href="/trips">`, `<a href="` + base + `/trips">`},
		{`<a href="/supply">`, `<a href="` + base + `/supply">`},
		{`<a href="/playback">`, `<a href="` + base + `/playback">`},
		{`<a href="/compare" id="compare-link">`, `<a href="` + base + `/compare" id="compare-link">`},
		{`<script src="/static/app.js"></script>`, `<script src="/` + root + `/static/hosted.js"></script>` + "\n" + `<script src="/` + root + `/static/app.js"></script>`},
	}
	for _, r := range replacements {
		if strings.Count(shell, r[0]) != 1 {
			return "", fmt.Errorf("viewer/ui/index.html no longer has exactly one %q", r[0])
		}
		shell = strings.Replace(shell, r[0], r[1], 1)
	}
	if l.Beside != "" {
		const marker = "<span id=\"tz-label\">"
		if strings.Count(shell, marker) != 1 {
			return "", fmt.Errorf("viewer/ui/index.html no longer has exactly one %q", marker)
		}
		beside := "/" + root + "/" + l.Beside
		shell = strings.Replace(shell, marker, "<a href='"+beside+"/playback'>"+fmt.Sprintf("%d requests per minute", l.RequestsPerMinute)+" matcher playback</a> "+marker, 1)
	} else if l.RequestsPerMinute == 64 && l.Label == "" {
		const marker = "<span id=\"tz-label\">"
		if strings.Count(shell, marker) != 1 {
			return "", fmt.Errorf("viewer/ui/index.html no longer has exactly one %q", marker)
		}
		link := ""
		for _, other := range besideRuns[l.Slug] {
			link += "<a href='/" + root + "/" + other.Slug + "/playback'>" + html.EscapeString(other.name()) + " playback</a> "
		}
		shell = strings.Replace(shell, marker, link+marker, 1)
	}
	if l.RequestsPerMinute == 64 {
		const marker = "<span id=\"tz-label\">"
		if strings.Count(shell, marker) != 1 {
			return "", fmt.Errorf("viewer/ui/index.html no longer has exactly one %q", marker)
		}
		link := "<a href=\"" + "/" + root + "/" + comparisonSlug + "/\">Matching comparison</a> " + marker
		shell = strings.Replace(shell, marker, link, 1)
	}
	if l.Note != "" {
		const marker = "</nav>"
		if strings.Count(shell, marker) != 1 {
			return "", fmt.Errorf("viewer/ui/index.html no longer has exactly one %q", marker)
		}
		shell = strings.Replace(shell, marker, marker+"\n"+"<p class='run-note'>"+html.EscapeString(l.Note)+"</p>", 1)
	}
	return shell, nil
}

func verifyInputs(l level, directory string) error {
	if len(l.SHA256) == 0 {
		return fmt.Errorf("manifest entry has no sha256 of its run files")
	}
	for name, want := range l.SHA256 {
		f, err := os.Open(filepath.Join(directory, name))
		if err != nil {
			return err
		}
		h := sha256.New()
		_, err = io.Copy(h, f)
		f.Close()
		if err != nil {
			return err
		}
		if got := fmt.Sprintf("%x", h.Sum(nil)); got != want {
			return fmt.Errorf("%s: sha256 %s, manifest says %s", name, got, want)
		}
	}
	return nil
}

// newServer builds the server rhs view would, without a Maps key.
func newServer(directory string) (*viewer.Server, *viewer.Run, error) {
	run, err := viewer.LoadRun(viewer.CSVTableReader{Directory: directory})
	if err != nil {
		return nil, nil, err
	}
	config := viewer.Config{Run: run}
	if config.Timezone, config.TimezoneSource, err = viewer.ResolveTimezone("", "", run); err != nil {
		return nil, nil, err
	}
	return viewer.NewServer(config), run, nil
}

func exportRun(l level, directory, out string) error {
	if err := verifyInputs(l, directory); err != nil {
		return err
	}
	server, run, err := newServer(directory)
	if err != nil {
		return err
	}
	get := func(path string) ([]byte, error) {
		response := httptest.NewRecorder()
		server.ServeHTTP(response, httptest.NewRequest(http.MethodGet, path, nil))
		if response.Code != http.StatusOK {
			return nil, fmt.Errorf("GET %s: %d %s", path, response.Code, response.Body.String())
		}
		return response.Body.Bytes(), nil
	}
	save := func(name, path string) error {
		body, err := get(path)
		if err != nil {
			return err
		}
		return write(filepath.Join(out, name+".json"), body)
	}
	for _, name := range []string{"config", "dashboard", "decisions"} {
		if err := save(name, "/api/"+name); err != nil {
			return err
		}
	}

	// Full lists; hosted.js filters, sorts and pages them.
	for _, name := range []string{"trips", "supply"} {
		var rows []json.RawMessage
		for page := 1; ; page++ {
			body, err := get("/api/" + name + "?page_size=1000&page=" + strconv.Itoa(page))
			if err != nil {
				return err
			}
			var result viewer.Page[json.RawMessage]
			if err := json.Unmarshal(body, &result); err != nil {
				return err
			}
			rows = append(rows, result.Rows...)
			if len(rows) >= result.Total {
				break
			}
		}
		if err := writeJSON(filepath.Join(out, name+".json"), map[string]any{"rows": rows}); err != nil {
			return err
		}
	}

	var tripIDs, supplyIDs []string
	for _, row := range run.Trips {
		tripIDs = append(tripIDs, row["request_id"])
	}
	for _, row := range run.SupplySummary {
		supplyIDs = append(supplyIDs, row["supply_id"])
	}
	tripShards, err := writeShards(get, "/api/trips/", tripIDs, filepath.Join(out, "trip-shards"))
	if err != nil {
		return err
	}
	supplyShards, err := writeShards(get, "/api/supply/", supplyIDs, filepath.Join(out, "supply-shards"))
	if err != nil {
		return err
	}

	start, err := strconv.ParseInt(run.Metadata["simulation_start_at"], 10, 64)
	if err != nil {
		return err
	}
	end, err := strconv.ParseInt(run.Metadata["simulation_end_at"], 10, 64)
	if err != nil {
		return err
	}
	chunk, err := writePlayback(get, start, end, filepath.Join(out, "playback"))
	if err != nil {
		return err
	}
	// The view also asks for the first hour, only to fit the map to where the
	// requests are (fitActivity in app.js). Its cars are never read, and with
	// them it would be far over the asset size limit, so they are left out.
	body, err := get(fmt.Sprintf("/api/playback?from=%d&to=%d", start, end))
	if err != nil {
		return err
	}
	var overview viewer.Playback
	if err := json.Unmarshal(body, &overview); err != nil {
		return err
	}
	overview.Cars = []viewer.PlaybackCar{}
	if err := writeJSON(filepath.Join(out, "playback", "overview.json"), overview); err != nil {
		return err
	}
	return writeJSON(filepath.Join(out, "meta.json"), map[string]any{
		"start_at": start, "end_at": end, "chunk_seconds": chunk,
		"window_seconds": viewer.DefaultPlaybackWindowSeconds, "maximum_window_seconds": viewer.MaxPlaybackWindowSeconds,
		"trip_shards": tripShards, "supply_shards": supplyShards,
	})
}

// writePlayback saves consecutive intervals of playback and returns their
// length in seconds: the view's own window when every file fits the asset size
// limit, otherwise the longest shorter one that does (hosted.js joins them).
func writePlayback(get func(string) ([]byte, error), start, end int64, out string) (int64, error) {
	var err error
	for _, chunk := range []int64{viewer.DefaultPlaybackWindowSeconds, 300, 150, 60} {
		if err = os.RemoveAll(out); err != nil {
			return 0, err
		}
		for from := start; from <= end && err == nil; from += chunk {
			var body []byte
			if body, err = get(fmt.Sprintf("/api/playback?from=%d&to=%d", from, min(from+chunk, end))); err == nil {
				err = write(filepath.Join(out, strconv.FormatInt((from-start)/chunk, 10)+".json"), body)
			}
		}
		if err == nil {
			return chunk, nil
		}
	}
	return 0, err
}

// writeShards groups the per-id responses into files of about shardBytes, so
// that a run does not need one asset per trip and car.
func writeShards(get func(string) ([]byte, error), prefix string, ids []string, out string) (int, error) {
	views := map[string]json.RawMessage{}
	total := 0
	for _, id := range ids {
		body, err := get(prefix + url.PathEscape(id))
		if err != nil {
			return 0, err
		}
		views[id] = body
		total += len(body)
	}
	count := total/shardBytes + 1
	shards := make([]map[string]json.RawMessage, count)
	for i := range shards {
		shards[i] = map[string]json.RawMessage{}
	}
	for id, body := range views {
		h := fnv.New32a()
		h.Write([]byte(id))
		shards[int(h.Sum32()%uint32(count))][id] = body
	}
	for i, shard := range shards {
		if err := writeJSON(filepath.Join(out, strconv.Itoa(i)+".json"), shard); err != nil {
			return 0, err
		}
	}
	return count, nil
}

func writeJSON(path string, value any) error {
	data, err := json.Marshal(value)
	if err != nil {
		return err
	}
	return write(path, data)
}

func write(path string, data []byte) error {
	if len(data) > maximumFileBytes {
		return fmt.Errorf("%s is %d bytes, over the %d byte asset limit", path, len(data), maximumFileBytes)
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o644)
}

// report prints what a deploy would publish: totals per folder and the largest files.
func report(out string) error {
	type file struct {
		path string
		size int64
	}
	var files []file
	folders := map[string][2]int64{}
	err := filepath.WalkDir(out, func(path string, entry fs.DirEntry, err error) error {
		if err != nil || entry.IsDir() {
			return err
		}
		info, err := entry.Info()
		if err != nil {
			return err
		}
		relative, err := filepath.Rel(out, path)
		if err != nil {
			return err
		}
		files = append(files, file{relative, info.Size()})
		parts := strings.Split(filepath.ToSlash(relative), "/")
		key := strings.Join(parts[:min(len(parts)-1, 3)], "/")
		folders[key] = [2]int64{folders[key][0] + 1, folders[key][1] + info.Size()}
		return nil
	})
	if err != nil {
		return err
	}
	var names []string
	var total int64
	for name, value := range folders {
		names = append(names, name)
		total += value[1]
	}
	sort.Strings(names)
	for _, name := range names {
		fmt.Printf("%s: %d files, %d bytes\n", name, folders[name][0], folders[name][1])
	}
	fmt.Printf("total: %d files, %d bytes\nlargest files:\n", len(files), total)
	sort.Slice(files, func(i, j int) bool { return files[i].size > files[j].size })
	for _, f := range files[:min(10, len(files))] {
		fmt.Printf("  %d %s\n", f.size, f.path)
	}
	return nil
}
