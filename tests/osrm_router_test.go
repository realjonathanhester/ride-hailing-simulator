package tests

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// fakeOSRMServer answers /table with straight-line distances at 10 m/s, so
// a run through the OSRM router matches the straight-line fixtures, and
// /route with an empty road shape.
func fakeOSRMServer(t *testing.T) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var points []model.Location
		path := strings.Split(r.URL.Path, "/")
		for _, c := range strings.Split(path[len(path)-1], ";") {
			lng, lat, _ := strings.Cut(c, ",")
			x, _ := strconv.ParseFloat(lng, 64)
			y, _ := strconv.ParseFloat(lat, 64)
			points = append(points, model.Location{Lat: y, Lng: x})
		}
		params := map[string][]int{}
		for _, kv := range strings.Split(r.URL.RawQuery, "&") {
			k, v, _ := strings.Cut(kv, "=")
			for _, s := range strings.Split(v, ";") {
				i, _ := strconv.Atoi(s)
				params[k] = append(params[k], i)
			}
		}
		body := map[string]any{"code": "Ok", "routes": []any{map[string]any{"geometry": ""}}}
		if strings.HasPrefix(r.URL.Path, "/table/") {
			var durations, distances [][]float64
			for _, i := range params["sources"] {
				var du, di []float64
				for _, j := range params["destinations"] {
					meters := float64(routing.HaversineMeters(points[i], points[j]))
					du, di = append(du, meters/10), append(di, meters)
				}
				durations, distances = append(durations, du), append(distances, di)
			}
			body["durations"], body["distances"] = durations, distances
		}
		json.NewEncoder(w).Encode(body)
	}))
	t.Cleanup(server.Close)
	return server
}

// osrmSettings writes base_default.toml with [hooks] routing = "osrm" and
// the given [osrm] section.
func osrmSettings(t *testing.T, osrmSection string) string {
	t.Helper()
	base, err := os.ReadFile(filepath.Join("fixtures", "settings", "base_default.toml"))
	if err != nil {
		t.Fatal(err)
	}
	content := strings.Replace(string(base), `routing = "straight_line"`, `routing = "osrm"`, 1) + "\n[osrm]\n" + osrmSection
	path := filepath.Join(t.TempDir(), "osrm.toml")
	os.WriteFile(path, []byte(content), 0o644)
	return path
}

func simulateWithSettingsFile(t *testing.T, settingsPath, supply, demand string) map[string]string {
	t.Helper()
	directory := t.TempDir()
	_, err := runner.RunFiles(settingsPath, runner.Paths{
		Supply:          filepath.Join("fixtures", "supply", supply+".csv"),
		Requests:        filepath.Join("fixtures", "demand", demand+".csv"),
		OutputDirectory: directory,
	})
	if err != nil {
		t.Fatalf("simulation failed: %v", err)
	}
	o := outputs{files: map[string]string{}, t: t}
	for _, name := range []string{runner.TripsFile, runner.RunMetadataFile} {
		content, _ := os.ReadFile(filepath.Join(directory, name))
		o.files[name] = string(content)
	}
	trip := o.trip("kezar_stadium_to_coit_tower")
	trip["settings"] = o.runMetadata()["settings"]
	return trip
}

func TestOSRMRouterRunsTheSingleTripCase(t *testing.T) {
	server := fakeOSRMServer(t)
	settings := osrmSettings(t, "url = \""+server.URL+"\"\n"+`dataset_name = "test map"`+"\n"+`dataset_sha256 = "abc"`+"\n")

	trip := simulateWithSettingsFile(t, settings, "one_car_at_kezar_stadium", "single_trip")

	assertEquals(t, trip["status"], "completed")
	assertEquals(t, trip["dropoff_at"], at(654))
	assertEquals(t, trip["trip_distance_meters"], "5940")
	assertEquals(t, trip["trip_duration_seconds"], "594")
	assertEquals(t, strconv.FormatBool(strings.Contains(trip["settings"], `"routing_hook":"osrm"`)), "true")
	assertEquals(t, strconv.FormatBool(strings.Contains(trip["settings"], `"router":{"name":"osrm","profile":"car","dataset_name":"test map","dataset_sha256":"abc"}`)), "true")
}

func TestStraightLineRunMetadataHasNoRouterField(t *testing.T) {
	o := simulate(t, "base_default", "one_car_at_kezar_stadium", "single_trip")

	assertEquals(t, strconv.FormatBool(strings.Contains(o.runMetadata()["settings"], `"router"`)), "false")
}

func TestOSRMRouterWithoutAServerFailsFast(t *testing.T) {
	server := fakeOSRMServer(t)
	server.Close()
	settings := osrmSettings(t, "url = \""+server.URL+"\"\n")

	_, err := runner.RunFiles(settings, runner.Paths{
		Supply:          filepath.Join("fixtures", "supply", "one_car_at_kezar_stadium.csv"),
		Requests:        filepath.Join("fixtures", "demand", "single_trip.csv"),
		OutputDirectory: t.TempDir(),
	})

	assertEquals(t, strconv.FormatBool(err != nil && strings.Contains(err.Error(), "no OSRM server")), "true")
}

// runFiles runs the simulator and returns its error and the output directory.
func runFiles(t *testing.T, settingsPath, supply, demand string) (string, error) {
	t.Helper()
	directory := t.TempDir()
	_, err := runner.RunFiles(settingsPath, runner.Paths{
		Supply:          filepath.Join("fixtures", "supply", supply+".csv"),
		Requests:        filepath.Join("fixtures", "demand", demand+".csv"),
		OutputDirectory: directory,
	})
	return directory, err
}

func countAction(t *testing.T, directory, action string) int {
	t.Helper()
	content, err := os.ReadFile(filepath.Join(directory, "supply_event_log.csv"))
	if err != nil {
		return 0
	}
	return strings.Count(string(content), ","+action+",")
}

// tripShapePrefix starts the cache line of the request's own trip shape,
// Kezar Stadium to Coit Tower. Coordinates are rounded to 1e-5 degrees.
const tripShapePrefix = `{"k":"g","f":[3776726,-12245674],"t":[3780239,-12240582]`

// dropShapesExceptTheTripShape removes every cached road shape except the
// request's own trip shape, and returns how many shapes were removed and
// whether the trip shape was kept. The car starts at Union Square, so the
// removed shape is the car's leg to the pickup, which is where the silent
// reject happened: the trip's own shape is found at setup, and the missing
// leg shape then turned plans into plan_rejected while the run exited 0.
func dropShapesExceptTheTripShape(t *testing.T, cache string) {
	t.Helper()
	content, err := os.ReadFile(cache)
	if err != nil {
		t.Fatal(err)
	}
	var kept []string
	removed, tripShapeKept := 0, false
	for _, line := range strings.Split(strings.TrimSpace(string(content)), "\n") {
		if strings.HasPrefix(line, `{"k":"g"`) {
			if strings.HasPrefix(line, tripShapePrefix) {
				tripShapeKept = true
			} else {
				removed++
				continue
			}
		}
		kept = append(kept, line)
	}
	if removed == 0 || !tripShapeKept {
		t.Fatalf("cache after the warm-up run: %d shapes removed, trip shape kept = %v; want a removed leg shape and the trip shape", removed, tripShapeKept)
	}
	os.WriteFile(cache, []byte(strings.Join(kept, "\n")+"\n"), 0o644)
}

// TestCachedCostsWithoutShapesAndNoServerStopTheRun reproduces the silent
// reject: a cache that holds the costs of the legs but not their road
// shapes, and no OSRM server. Before, the run finished with exit 0 and
// logged plan_rejected for the plans it could not route. Now it must fail.
func TestCachedCostsWithoutShapesAndNoServerStopTheRun(t *testing.T) {
	server := fakeOSRMServer(t)
	cache := filepath.Join(t.TempDir(), "cache.jsonl")
	settings := osrmSettings(t, "url = \""+server.URL+"\"\ncache_path = \""+cache+"\"\n")
	if _, err := runFiles(t, settings, "one_car_at_union_square", "single_trip"); err != nil {
		t.Fatalf("warm-up run failed: %v", err)
	}
	dropShapesExceptTheTripShape(t, cache)
	server.Close()

	directory, err := runFiles(t, settings, "one_car_at_union_square", "single_trip")

	if err == nil {
		t.Fatal("run succeeded; want an error because OSRM is down")
	}
	assertEquals(t, strconv.FormatBool(strings.Contains(err.Error(), "no OSRM server")), "true")
	assertEquals(t, strconv.Itoa(countAction(t, directory, "plan_rejected")), "0")
}

// TestSettingsWithoutRoutingUseOSRM checks that OSRM is the default router:
// settings with no routing key fail when no OSRM server answers, instead of
// running straight-line routing.
func TestSettingsWithoutRoutingUseOSRM(t *testing.T) {
	server := fakeOSRMServer(t)
	server.Close()
	base, err := os.ReadFile(filepath.Join("fixtures", "settings", "base_default.toml"))
	if err != nil {
		t.Fatal(err)
	}
	content := strings.Replace(string(base), "routing = \"straight_line\"\n", "", 1) + "\n[osrm]\nurl = \"" + server.URL + "\"\n"
	if strings.Contains(content, "routing =") {
		t.Fatal("routing key still present")
	}
	path := filepath.Join(t.TempDir(), "default.toml")
	os.WriteFile(path, []byte(content), 0o644)

	_, err = runFiles(t, path, "one_car_at_kezar_stadium", "single_trip")

	if err == nil || !strings.Contains(err.Error(), "no OSRM server") {
		t.Fatalf("error = %v; want no OSRM server", err)
	}
}

// TestSettingsWithoutRoutingRunOnOSRMWhenTheServerAnswers is the default
// router succeeding through OSRM.
func TestSettingsWithoutRoutingRunOnOSRMWhenTheServerAnswers(t *testing.T) {
	server := fakeOSRMServer(t)
	base, err := os.ReadFile(filepath.Join("fixtures", "settings", "base_default.toml"))
	if err != nil {
		t.Fatal(err)
	}
	content := strings.Replace(string(base), "routing = \"straight_line\"\n", "", 1) + "\n[osrm]\nurl = \"" + server.URL + "\"\n"
	path := filepath.Join(t.TempDir(), "default.toml")
	os.WriteFile(path, []byte(content), 0o644)

	directory, err := runFiles(t, path, "one_car_at_kezar_stadium", "single_trip")
	if err != nil {
		t.Fatal(err)
	}
	metadata, _ := os.ReadFile(filepath.Join(directory, runner.RunMetadataFile))
	assertEquals(t, strconv.FormatBool(strings.Contains(string(metadata), `routing_hook`)), "true")
	assertEquals(t, strconv.FormatBool(strings.Contains(string(metadata), `osrm`)), "true")
}

// TestMissingRoadShapeDuringARunStopsTheRun: the server answers but cannot
// supply a road shape for a leg the car drives. The run must fail instead of
// rejecting the plan and carrying on.
func TestMissingRoadShapeDuringARunStopsTheRun(t *testing.T) {
	var mu sync.Mutex
	failRoutes := false
	inner := fakeOSRMServer(t)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		fail := failRoutes && strings.HasPrefix(r.URL.Path, "/route/")
		mu.Unlock()
		// The request's own trip (Kezar Stadium to Coit Tower) still gets a
		// shape, so the failure happens when a car's plan is routed.
		fail = fail && !strings.Contains(r.URL.Path, "-122.45674,37.76726;-122.40582,37.80239")
		if fail {
			w.WriteHeader(http.StatusBadRequest)
			w.Write([]byte(`{"code":"NoRoute","message":"no route"}`))
			return
		}
		response, err := http.Get(inner.URL + r.URL.RequestURI())
		if err != nil {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		defer response.Body.Close()
		w.WriteHeader(response.StatusCode)
		io.Copy(w, response.Body)
	}))
	t.Cleanup(proxy.Close)
	settings := osrmSettings(t, "url = \""+proxy.URL+"\"\n")
	mu.Lock()
	failRoutes = true
	mu.Unlock()

	directory, err := runFiles(t, settings, "one_car_at_union_square", "single_trip")

	if err == nil {
		t.Fatal("run succeeded; want an error because a road shape could not be supplied")
	}
	assertEquals(t, strconv.FormatBool(strings.Contains(err.Error(), "routing failed")), "true")
	assertEquals(t, strconv.Itoa(countAction(t, directory, "plan_rejected")), "0")
}

// TestCachedCostsWithoutShapesAndNoServerExitNonzero runs the rhs command
// itself on the silent-reject case and checks that it exits nonzero.
func TestCachedCostsWithoutShapesAndNoServerExitNonzero(t *testing.T) {
	binary := filepath.Join(t.TempDir(), "rhs")
	if out, err := exec.Command("go", "build", "-o", binary, "../cmd/rhs").CombinedOutput(); err != nil {
		t.Fatalf("go build: %v\n%s", err, out)
	}
	server := fakeOSRMServer(t)
	cache := filepath.Join(t.TempDir(), "cache.jsonl")
	settings := osrmSettings(t, "url = \""+server.URL+"\"\ncache_path = \""+cache+"\"\n")
	command := func(output string) *exec.Cmd {
		return exec.Command(binary, "run", "-settings", settings,
			"-supply", filepath.Join("fixtures", "supply", "one_car_at_union_square.csv"),
			"-requests", filepath.Join("fixtures", "demand", "single_trip.csv"),
			"-output", output, "-progress=false")
	}
	if out, err := command(t.TempDir()).CombinedOutput(); err != nil {
		t.Fatalf("warm-up run failed: %v\n%s", err, out)
	}
	dropShapesExceptTheTripShape(t, cache)
	server.Close()

	out, err := command(t.TempDir()).CombinedOutput()

	exit, ok := err.(*exec.ExitError)
	if !ok || exit.ExitCode() == 0 {
		t.Fatalf("exit error = %v; want a nonzero exit\n%s", err, out)
	}
	assertEquals(t, strconv.FormatBool(strings.Contains(string(out), "no OSRM server")), "true")
}

// unroutableTableProxy forwards to the fake OSRM server, but the /table entry
// from one coordinate to another is null (unroutable). It counts the /table
// requests that asked for that pair.
func unroutableTableProxy(t *testing.T, from, to string, asked *int, mu *sync.Mutex) *httptest.Server {
	t.Helper()
	inner := fakeOSRMServer(t)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		response, err := http.Get(inner.URL + r.URL.RequestURI())
		if err != nil {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		defer response.Body.Close()
		body, _ := io.ReadAll(response.Body)
		if strings.HasPrefix(r.URL.Path, "/table/") {
			var parsed map[string]any
			json.Unmarshal(body, &parsed)
			points := strings.Split(r.URL.Path[strings.LastIndex(r.URL.Path, "/")+1:], ";")
			query := map[string][]int{}
			for _, kv := range strings.Split(r.URL.RawQuery, "&") {
				k, v, _ := strings.Cut(kv, "=")
				for _, s := range strings.Split(v, ";") {
					i, _ := strconv.Atoi(s)
					query[k] = append(query[k], i)
				}
			}
			hit := false
			for row, i := range query["sources"] {
				for column, j := range query["destinations"] {
					if points[i] != from || points[j] != to {
						continue
					}
					hit = true
					for _, key := range []string{"durations", "distances"} {
						rows, _ := parsed[key].([]any)
						if row < len(rows) {
							if cells, ok := rows[row].([]any); ok && column < len(cells) {
								cells[column] = nil
							}
						}
					}
				}
			}
			if hit {
				mu.Lock()
				*asked++
				mu.Unlock()
			}
			body, _ = json.Marshal(parsed)
		}
		w.Header().Set("Content-Type", "application/json")
		w.Write(body)
	}))
	t.Cleanup(proxy.Close)
	return proxy
}

func buildRHS(t *testing.T) string {
	t.Helper()
	binary := filepath.Join(t.TempDir(), "rhs")
	if out, err := exec.Command("go", "build", "-o", binary, "../cmd/rhs").CombinedOutput(); err != nil {
		t.Fatalf("go build: %v\n%s", err, out)
	}
	return binary
}

// dispatchOSRMSettings writes settings with the dispatch matcher and OSRM routing.
func dispatchOSRMSettings(t *testing.T, url string) string {
	t.Helper()
	settings := osrmSettings(t, "url = \""+url+"\"\n")
	content, err := os.ReadFile(settings)
	if err != nil {
		t.Fatal(err)
	}
	config, err := filepath.Abs(filepath.Join("..", "matchers", "dispatch", "testdata", "dispatch", "base_dispatch.toml"))
	if err != nil {
		t.Fatal(err)
	}
	text := strings.Replace(string(content), `matching = "reference_test_matcher"`,
		"matching = \"dispatch\"\nmatching_config = \""+config+"\"", 1)
	os.WriteFile(settings, []byte(text), 0o644)
	return settings
}

const (
	kezarStadiumCoordinate  = "-122.45674,37.76726"
	ferryBuildingCoordinate = "-122.39368,37.79549"
	unionSquareCoordinate   = "-122.40744,37.78799"
	coitTowerCoordinate     = "-122.40582,37.80239"
)

// TestPrefetchMissForAnUnusedCandidateContinues runs dispatch, which
// prefetches the legs of candidate cars. The Ferry Building car and the Union
// Square car are both candidates for the trip from Kezar Stadium, and the
// Union Square car takes it. OSRM cannot route the Ferry Building car to the
// pickup, a candidate leg that is never used, so the run must finish normally.
func TestPrefetchMissForAnUnusedCandidateContinues(t *testing.T) {
	var mu sync.Mutex
	asked := 0
	// The prefetch also asks for the Ferry Building car's leg to the dropoff,
	// which no plan uses.
	proxy := unroutableTableProxy(t, ferryBuildingCoordinate, coitTowerCoordinate, &asked, &mu)
	settings := osrmSettings(t, "url = \""+proxy.URL+"\"\n")
	binary := buildRHS(t)

	out, err := exec.Command(binary, "run", "-settings", settings,
		"-supply", filepath.Join("fixtures", "supply", "kezar_ferry_and_union_rematch.csv"),
		"-requests", filepath.Join("fixtures", "demand", "single_trip.csv"),
		"-output", t.TempDir(), "-progress=false").CombinedOutput()
	t.Logf("table requests for the unused pair: %d", asked)
	if err != nil {
		t.Fatalf("run failed: %v\n%s", err, out)
	}
	if asked == 0 {
		t.Fatal("the unused candidate leg was never asked for, so the prefetch miss was not exercised")
	}
}

func TestPrefetchMissForALegUsedLaterExitsNonzero(t *testing.T) {
	var mu sync.Mutex
	asked := 0
	proxy := unroutableTableProxy(t, unionSquareCoordinate, kezarStadiumCoordinate, &asked, &mu)
	settings := osrmSettings(t, "url = \""+proxy.URL+"\"\n")
	binary := buildRHS(t)

	out, err := exec.Command(binary, "run", "-settings", settings,
		"-supply", filepath.Join("fixtures", "supply", "one_car_at_union_square.csv"),
		"-requests", filepath.Join("fixtures", "demand", "single_trip.csv"),
		"-output", t.TempDir(), "-progress=false").CombinedOutput()

	exit, ok := err.(*exec.ExitError)
	if !ok || exit.ExitCode() == 0 {
		t.Fatalf("exit error = %v; want a nonzero exit\n%s", err, out)
	}
	assertEquals(t, strconv.FormatBool(strings.Contains(string(out), "routing failed")), "true")
}
