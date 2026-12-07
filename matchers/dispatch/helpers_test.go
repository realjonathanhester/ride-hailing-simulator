package dispatch

import (
	"bytes"
	"encoding/csv"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
)

// T is the base time from the core test_specs.md (2026-01-01 00:00:00 UTC).
const T int64 = 1767225600

// Landmarks from the core test_specs.md.
var (
	kezarStadium  = model.Location{Lat: 37.767263, Lng: -122.456743}
	coitTower     = model.Location{Lat: 37.802395, Lng: -122.405822}
	ferryBuilding = model.Location{Lat: 37.795490, Lng: -122.393680}
	unionSquare   = model.Location{Lat: 37.787994, Lng: -122.407437}
	paintedLadies = model.Location{Lat: 37.776120, Lng: -122.432700}
)

// fakeRouter implements model.Router and model.LegEstimator from a table of
// leg costs. It counts calls and elements and fails the test on a pair that
// is not in the table.
type fakeRouter struct {
	t                         *testing.T
	table                     map[LegPair]LegCost
	routeCalls, estimateCalls int
	elements                  int
}

func newFakeRouter(t *testing.T) *fakeRouter {
	return &fakeRouter{t: t, table: map[LegPair]LegCost{}}
}

// set adds one directed leg.
func (f *fakeRouter) set(from, to model.Location, seconds, meters int64) *fakeRouter {
	f.table[LegPair{From: from, To: to}] = LegCost{DurationSeconds: seconds, DistanceMeters: meters}
	return f
}

// straightLine fills every ordered pair of the points (and each point to
// itself) with true straight-line times at 10 m/s.
func (f *fakeRouter) straightLine(points ...model.Location) *fakeRouter {
	for _, a := range points {
		for _, b := range points {
			meters := routing.HaversineMeters(a, b)
			f.set(a, b, int64(math.Round(float64(meters)/10)), meters)
		}
	}
	return f
}

func (f *fakeRouter) legs(start model.Location, waypoints []model.Location) ([]model.Leg, error) {
	var out []model.Leg
	from := start
	for _, to := range waypoints {
		cost, ok := f.table[LegPair{From: from, To: to}]
		if !ok {
			f.t.Fatalf("fake router: no leg from %v to %v", from, to)
		}
		f.elements++
		out = append(out, model.Leg{DurationSeconds: cost.DurationSeconds, DistanceMeters: cost.DistanceMeters})
		from = to
	}
	return out, nil
}

func (f *fakeRouter) Route(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error) {
	f.routeCalls++
	return f.legs(start, waypoints)
}

func (f *fakeRouter) Estimate(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error) {
	f.estimateCalls++
	return f.legs(start, waypoints)
}

func (f *fakeRouter) calls() int { return f.routeCalls + f.estimateCalls }

// readConfig returns a matcher config file from testdata/dispatch.
func readConfig(t *testing.T, name string) []byte {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "dispatch", name))
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// withSetting replaces one key of a config, or appends it to the [dispatch]
// table (the last table in every config file).
func withSetting(data []byte, key, value string) []byte {
	line := regexp.MustCompile(`(?m)^` + regexp.QuoteMeta(key) + ` = .*$`)
	if line.Match(data) {
		return line.ReplaceAll(data, []byte(key+" = "+value))
	}
	return append(append([]byte{}, data...), []byte(fmt.Sprintf("\n%s = %s\n", key, value))...)
}

// testSettings are the core settings of the Match tests: no dwell, pooling
// off, reassignment on, 10 m/s.
func testSettings() model.Settings {
	return model.Settings{ReassignmentEnabled: true, DefaultNumRequestedSeats: 1, DefaultNumAvailableSeats: 4, AverageSpeedMetersPerSecond: 10}
}

// initMatcher builds a fresh matcher and calls Init with the config and a
// SimulationInfo derived from the input.
func initMatcher(t *testing.T, config []byte, in model.MatchInput) *Matcher {
	t.Helper()
	info := model.SimulationInfo{StartAt: in.Now, HorizonAt: in.Now, RequestCount: len(in.Requests), SupplyCount: len(in.Supplies)}
	first := true
	extend := func(l model.Location) {
		if first {
			info.Bounds = model.Bounds{Min: l, Max: l}
			first = false
		}
		info.Bounds.Min.Lat, info.Bounds.Min.Lng = math.Min(info.Bounds.Min.Lat, l.Lat), math.Min(info.Bounds.Min.Lng, l.Lng)
		info.Bounds.Max.Lat, info.Bounds.Max.Lng = math.Max(info.Bounds.Max.Lat, l.Lat), math.Max(info.Bounds.Max.Lng, l.Lng)
	}
	for _, r := range in.Requests {
		info.StartAt = min(info.StartAt, r.RequestedAt)
		extend(r.Origin)
		extend(r.Destination)
	}
	for _, s := range in.Supplies {
		extend(s.Location)
	}
	info.DurationSeconds = info.HorizonAt - info.StartAt
	m := New()
	if err := m.Init(model.MatchInit{Settings: in.Settings, Config: config, Simulation: info}); err != nil {
		t.Fatal(err)
	}
	return m
}

// match runs Init and Match on a fresh matcher.
func match(t *testing.T, configName string, in model.MatchInput) []model.PlanChange {
	t.Helper()
	return initMatcher(t, readConfig(t, configName), in).Match(in)
}

func idleCar(id string, at model.Location) model.SupplyView {
	return model.SupplyView{SupplyID: id, Location: at, State: model.StateIdle, NumAvailableSeats: 4}
}

// onTripCar is a car with one rider aboard, dropping off at the given place
// and time.
func onTripCar(id string, at model.Location, riderID string, dropoff model.Location, etaAt int64) model.SupplyView {
	return model.SupplyView{SupplyID: id, Location: at, State: model.StateOnTrip, NumAvailableSeats: 4, SeatsInUse: 1,
		Plan: []model.Waypoint{{RequestID: riderID, Type: model.Dropoff, Location: dropoff, EtaAt: etaAt, NumRequestedSeats: 1}}}
}

func openRequest(id string, origin, destination model.Location, requestedAt int64) model.RequestView {
	return model.RequestView{RequestID: id, RequestedAt: requestedAt, Origin: origin, Destination: destination, NumRequestedSeats: 1, Status: model.StatusRequested}
}

// typicalForwardDispatchInput is the test_specs.md input at now = T+264: one
// open request coit_tower_to_ferry_building, a busy Kezar car dropping off at
// Coit Tower at T+594, and an idle car at Union Square 1608 m away.
func typicalForwardDispatchInput(router model.Router) model.MatchInput {
	return model.MatchInput{
		Now: T + 264, Trigger: model.TriggerRequest, Settings: testSettings(), Router: router,
		Supplies: []model.SupplyView{
			onTripCar("car_at_kezar_stadium", paintedLadies, "kezar_stadium_to_coit_tower", coitTower, T+594),
			idleCar("car_at_union_square", unionSquare),
		},
		Requests: []model.RequestView{openRequest("coit_tower_to_ferry_building", coitTower, ferryBuilding, T+264)},
	}
}

// assignedTo returns the car whose plan change picks up the request.
func assignedTo(changes []model.PlanChange, requestID string) string {
	for _, c := range changes {
		for _, stop := range c.Plan {
			if stop.RequestID == requestID && stop.Type == model.Pickup {
				return c.SupplyID
			}
		}
	}
	return ""
}

func changeFor(changes []model.PlanChange, supplyID string) *model.PlanChange {
	for i := range changes {
		if changes[i].SupplyID == supplyID {
			return &changes[i]
		}
	}
	return nil
}

// enRouteCar is a car driving to pick up one rider: plan [pickup A, dropoff A].
func enRouteCar(id string, at model.Location, riderID string, pickup model.Location, pickupEtaAt int64, dropoff model.Location, dropoffEtaAt int64) model.SupplyView {
	return model.SupplyView{SupplyID: id, Location: at, State: model.StateEnRoute, NumAvailableSeats: 4,
		Plan: []model.Waypoint{
			{RequestID: riderID, Type: model.Pickup, Location: pickup, EtaAt: pickupEtaAt, NumRequestedSeats: 1},
			{RequestID: riderID, Type: model.Dropoff, Location: dropoff, EtaAt: dropoffEtaAt, NumRequestedSeats: 1},
		}}
}

// assignedRequest is a request already assigned to a car but not yet picked up.
func assignedRequest(id string, origin, destination model.Location, requestedAt int64, supplyID string) model.RequestView {
	r := openRequest(id, origin, destination, requestedAt)
	r.Status, r.SupplyID = model.StatusAssigned, supplyID
	return r
}

// decisionFor returns the dispatch_decisions.csv row of a request from the
// matcher's Summary files, keyed by column name.
func decisionFor(t *testing.T, summary model.MatcherSummary, requestID string) map[string]string {
	t.Helper()
	for _, f := range summary.Files {
		if f.Name != DecisionsFile {
			continue
		}
		records, err := csv.NewReader(bytes.NewReader(f.Data)).ReadAll()
		if err != nil {
			t.Fatal(err)
		}
		for _, record := range records[1:] {
			row := map[string]string{}
			for i, column := range records[0] {
				row[column] = record[i]
			}
			if row["request_id"] == requestID {
				return row
			}
		}
	}
	t.Fatalf("no %s row for %s", DecisionsFile, requestID)
	return nil
}
