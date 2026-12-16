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

// TestCachedCostsWithoutShapesAndNoServerStopTheRun reproduces the silent
// reject: a cache that holds the costs of the legs but not their road
// shapes, and no OSRM server. Before, the run finished with exit 0 and
// logged plan_rejected for the plans it could not route. Now it must fail.
func TestCachedCostsWithoutShapesAndNoServerStopTheRun(t *testing.T) {
	server := fakeOSRMServer(t)
	cache := filepath.Join(t.TempDir(), "cache.jsonl")
	settings := osrmSettings(t, "url = \""+server.URL+"\"\ncache_path = \""+cache+"\"\n")
	if _, err := runFiles(t, settings, "one_car_at_kezar_stadium", "single_trip"); err != nil {
		t.Fatalf("warm-up run failed: %v", err)
	}
	content, err := os.ReadFile(cache)
	if err != nil {
		t.Fatal(err)
	}
	var kept []string
	costs, shapes := 0, 0
	for _, line := range strings.Split(strings.TrimSpace(string(content)), "\n") {
		if strings.HasPrefix(line, `{"k":"g"`) {
			shapes++
			continue
		}
		if strings.HasPrefix(line, `{"k":"c"`) {
			costs++
		}
		kept = append(kept, line)
	}
	if costs == 0 || shapes == 0 {
		t.Fatalf("cache after the warm-up run: %d costs, %d shapes; want both", costs, shapes)
	}
	os.WriteFile(cache, []byte(strings.Join(kept, "\n")+"\n"), 0o644)
	server.Close()

	directory, err := runFiles(t, settings, "one_car_at_kezar_stadium", "single_trip")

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
			"-supply", filepath.Join("fixtures", "supply", "one_car_at_kezar_stadium.csv"),
			"-requests", filepath.Join("fixtures", "demand", "single_trip.csv"),
			"-output", output, "-progress=false")
	}
	if out, err := command(t.TempDir()).CombinedOutput(); err != nil {
		t.Fatalf("warm-up run failed: %v\n%s", err, out)
	}
	content, _ := os.ReadFile(cache)
	var kept []string
	for _, line := range strings.Split(strings.TrimSpace(string(content)), "\n") {
		if !strings.HasPrefix(line, `{"k":"g"`) {
			kept = append(kept, line)
		}
	}
	os.WriteFile(cache, []byte(strings.Join(kept, "\n")+"\n"), 0o644)
	server.Close()

	out, err := command(t.TempDir()).CombinedOutput()

	exit, ok := err.(*exec.ExitError)
	if !ok || exit.ExitCode() == 0 {
		t.Fatalf("exit error = %v; want a nonzero exit\n%s", err, out)
	}
	assertEquals(t, strconv.FormatBool(strings.Contains(string(out), "no OSRM server")), "true")
}
