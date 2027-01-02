package tests

import (
	"encoding/json"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"strconv"
	"testing"

	_ "github.com/realjonathanhester/ride-hailing-simulator/matchers/dispatch"
	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

func init() {
	if err := runner.RegisterRouter("two_speed_road", func(model.Settings) (model.Router, error) { return twoSpeedRoad{}, nil }); err != nil {
		panic(err)
	}
}

// twoSpeedRoad drives every leg due east along one road whose first half is
// slow (5 m/s) and whose second half is fast (20 m/s). Distance along the
// leg is then not proportional to time, as on real roads.
type twoSpeedRoad struct{}

const roadLat = 30.25

func (twoSpeedRoad) Route(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error) {
	var legs []model.Leg
	from := start
	for _, to := range waypoints {
		if math.Abs(from.Lat-roadLat) > 1e-9 || math.Abs(to.Lat-roadLat) > 1e-9 {
			return nil, fmt.Errorf("two_speed_road: %v -> %v leaves the road", from, to)
		}
		legs = append(legs, roadLeg(from, to))
		from = to
	}
	return legs, nil
}

// roadSeconds is the time to drive from the road's west end to lng.
func roadSeconds(lng float64) float64 {
	west, middle := -97.80, -97.70
	meters := func(a, b float64) int64 {
		return routing.HaversineMeters(model.Location{Lat: roadLat, Lng: a}, model.Location{Lat: roadLat, Lng: b})
	}
	if lng <= middle {
		return float64(meters(west, lng)) / 5
	}
	return float64(meters(west, middle))/5 + float64(meters(middle, lng))/20
}

func roadLeg(from, to model.Location) model.Leg {
	var segments []model.Segment
	var distance, duration int64
	cuts := []float64{from.Lng}
	if (from.Lng < -97.70 && to.Lng > -97.70) || (from.Lng > -97.70 && to.Lng < -97.70) {
		cuts = append(cuts, -97.70)
	}
	cuts = append(cuts, to.Lng)
	for i := 1; i < len(cuts); i++ {
		a := model.Location{Lat: roadLat, Lng: cuts[i-1]}
		b := model.Location{Lat: roadLat, Lng: cuts[i]}
		d := routing.HaversineMeters(a, b)
		s := int64(math.Round(math.Abs(roadSeconds(cuts[i]) - roadSeconds(cuts[i-1]))))
		segments = append(segments, model.Segment{Polyline: []model.Location{a, b}, DistanceMeters: d, DurationSeconds: s})
		distance += d
		duration += s
	}
	return model.Leg{Segments: segments, DistanceMeters: distance, DurationSeconds: duration}
}

type planEntry struct {
	RequestID string  `json:"request_id"`
	Type      string  `json:"type"`
	Lat       float64 `json:"lat"`
	Lng       float64 `json:"lng"`
}

// leg is one drive from where it started to the stop it heads for.
type leg struct {
	car        string
	startAt    int64
	start      model.Location
	stop       planEntry
	changed    bool // a mid-leg plan_updated changed the first stop
	midUpdates int  // mid-leg plan_updated rows that kept the first stop
	arrivedAt  int64
	arrived    model.Location
	done       bool
}

func sameStop(a, b planEntry) bool {
	return a.RequestID == b.RequestID && a.Type == b.Type && a.Lat == b.Lat && a.Lng == b.Lng
}

// reconstructLegs walks each car's supply events and returns every leg that
// ended at an arrival.
func reconstructLegs(t *testing.T, events [][]string) []*leg {
	t.Helper()
	var legs []*leg
	active := map[string]*leg{}
	plan := map[string][]planEntry{}
	for _, row := range events {
		car, action := row[0], row[2]
		at, _ := strconv.ParseInt(row[1], 10, 64)
		lat, _ := strconv.ParseFloat(row[3], 64)
		lng, _ := strconv.ParseFloat(row[4], 64)
		here := model.Location{Lat: lat, Lng: lng}
		var next []planEntry
		if row[12] != "" {
			if err := json.Unmarshal([]byte(row[12]), &next); err != nil {
				t.Fatal(err)
			}
		}
		switch action {
		case "plan_updated":
			if current := active[car]; current != nil {
				if len(next) > 0 && sameStop(next[0], current.stop) {
					current.midUpdates++
				} else {
					current.changed = true
					if len(next) > 0 {
						current = &leg{car: car, startAt: at, start: here, stop: next[0], changed: true}
						legs = append(legs, current)
						active[car] = current
					}
				}
			} else if len(next) > 0 {
				current = &leg{car: car, startAt: at, start: here, stop: next[0]}
				legs = append(legs, current)
				active[car] = current
			}
			plan[car] = next
		case "pickup", "dropoff":
			rest := plan[car]
			if len(rest) > 0 {
				rest = rest[1:]
			}
			plan[car] = rest
			if len(rest) > 0 {
				current := &leg{car: car, startAt: at, start: here, stop: rest[0]}
				legs = append(legs, current)
				active[car] = current
			} else {
				active[car] = nil
			}
		case "arrived_pickup", "arrived_dropoff":
			if current := active[car]; current != nil {
				current.arrivedAt, current.arrived, current.done = at, here, true
			}
			active[car] = nil
		case "stop_removed":
			if current := active[car]; current != nil {
				current.changed = true
			}
		}
	}
	return legs
}

func writeFile(t *testing.T, dir, name, contents string) string {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte(contents), 0o644); err != nil {
		t.Fatal(err)
	}
	return path
}

// Every leg whose first stop never changed on the way, including legs with a
// mid-leg plan_updated that queued another trip (driver assignment queueing
// on), takes exactly the router leg's duration and ends at that stop.
func TestLegsWithoutRouteChangeMatchRouterLeg(t *testing.T) {
	dir := t.TempDir()
	requests := "request_id,requested_at,origin_lat,origin_lng,destination_lat,destination_lng\n"
	// Cars start at the west end. Early requests send them east; later ones
	// arrive while they are driving, so queueing appends them mid-leg.
	for i, r := range []struct {
		at       int64
		from, to float64
	}{
		{0, -97.76, -97.62}, {20, -97.74, -97.64}, {300, -97.66, -97.61}, {330, -97.65, -97.63},
		{600, -97.72, -97.60}, {640, -97.68, -97.62}, {900, -97.75, -97.65}, {930, -97.67, -97.61},
		{1200, -97.73, -97.63}, {1230, -97.66, -97.60}, {1500, -97.71, -97.62}, {1540, -97.64, -97.61},
	} {
		requests += fmt.Sprintf("r%d,%d,%.2f,%.2f,%.2f,%.2f\n", i, 1800000000+r.at, roadLat, r.from, roadLat, r.to)
	}
	requestsPath := writeFile(t, dir, "requests.csv", requests)
	supply := "supply_id,online_at,online_lat,online_lng,offline_at,num_available_seats\n"
	for i := 0; i < 3; i++ {
		supply += fmt.Sprintf("car%d,%d,%.2f,%.2f,%d,4\n", i, 1799999000, roadLat, -97.79+0.002*float64(i), 1800010000)
	}
	supplyPath := writeFile(t, dir, "supply.csv", supply)
	config := writeFile(t, dir, "dispatch.toml", "[dispatch]\nforward_dispatch_enabled = true\ncandidate_radius_meters = 50000\nsupply_radius_meters = 50000\n")
	settings := writeFile(t, dir, "settings.toml", fmt.Sprintf(`
[simulation]
pooling_enabled = false
reassignment_enabled = false
max_request_to_assignment_seconds = 300
max_request_to_pickup_seconds = 1200
pickup_dwell_seconds = 30
dropoff_dwell_seconds = 15

[hooks]
matching = "dispatch"
matching_config = %q
routing = "two_speed_road"

[io]
output_directory = %q
`, config, filepath.Join(dir, "output")))

	result, err := runner.RunFiles(settings, runner.Paths{Requests: requestsPath, Supply: supplyPath, OutputDirectory: filepath.Join(dir, "output")})
	if err != nil {
		t.Fatal(err)
	}
	legs := reconstructLegs(t, result.SupplyEvents)
	checked, withMidUpdate := 0, 0
	for _, l := range legs {
		if !l.done || l.changed {
			continue
		}
		checked++
		want := roadLeg(l.start, model.Location{Lat: l.stop.Lat, Lng: l.stop.Lng})
		if got := l.arrivedAt - l.startAt; got != want.DurationSeconds {
			t.Errorf("%s leg to %s %s started %d: arrived after %d s, router leg %d s (mid-leg plan updates keeping the stop: %d)",
				l.car, l.stop.RequestID, l.stop.Type, l.startAt, got, want.DurationSeconds, l.midUpdates)
		}
		if math.Abs(l.arrived.Lng-l.stop.Lng) > 1e-6 {
			t.Errorf("%s leg to %s %s arrived at %v", l.car, l.stop.RequestID, l.stop.Type, l.arrived)
		}
		if l.midUpdates > 0 {
			withMidUpdate++
		}
	}
	if withMidUpdate == 0 {
		t.Fatalf("no leg had a mid-leg plan_updated that kept its first stop; checked %d legs of %d", checked, len(legs))
	}
	t.Logf("checked %d legs without a route change, %d of them with a mid-leg plan_updated", checked, withMidUpdate)
}
