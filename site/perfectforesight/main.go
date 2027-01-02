// Command perfectforesight writes the viewer output tables of a
// perfect-foresight (optimal solver) schedule, so that site/export can publish
// its dashboard, trips, cars and playback like a simulator run. See
// site/README.md, "Perfect-foresight playback".
package main

import (
	"encoding/csv"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"math"
	"os"
	"path/filepath"
	"strconv"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/optimal"
	"github.com/realjonathanhester/ride-hailing-simulator/plugins/csvio"
	"github.com/realjonathanhester/ride-hailing-simulator/plugins/tomlsettings"
	"github.com/realjonathanhester/ride-hailing-simulator/polyline"
	"github.com/realjonathanhester/ride-hailing-simulator/routing/osrm"
)

type solutionFile struct {
	Chains []optimal.Chain `json:"chains"`
}

// event is one supply event log row.
type event struct {
	at       int64
	action   string
	at_      model.Location
	state    string
	request  string
	planID   string
	seats    int
	odometer int64
	driven   string
	profile  string
	plan     string
	order    int
}

type leg struct {
	points  []model.Location
	seconds []float64 // per edge
	meters  []float64
}

var spacing int64 = 1 << 30

func main() {
	log.SetFlags(0)
	requests := flag.String("requests", "", "requests CSV")
	supply := flag.String("supply", "", "supply CSV")
	settingsPath := flag.String("settings", "", "settings TOML, for the dwell times")
	travelPath := flag.String("travel", "", "saved travel-time table the solver used")
	solutionPath := flag.String("solution", "", "solution JSON with the chains")
	assignmentsPath := flag.String("assignments", "", "assignments CSV written for the solution, checked against the replay")
	osrmURL := flag.String("osrm-url", "http://127.0.0.1:5000", "OSRM server")
	cache := flag.String("osrm-cache", "", "private OSRM cache file (never the shared cache)")
	metadata := flag.String("dataset-metadata", "", "OSRM dataset metadata JSON")
	out := flag.String("output", "", "output directory for the viewer tables")
	startAt := flag.Int64("start-at", 0, "simulation_start_at (default: the first request)")
	spacingFlag := flag.Int64("spacing-seconds", 1<<30, "road-time spacing of the position rows written along each leg; the default writes one row per leg, with its road timing")
	flag.Parse()
	spacing = *spacingFlag
	if err := run(*requests, *supply, *settingsPath, *travelPath, *solutionPath, *assignmentsPath, *osrmURL, *cache, *metadata, *out, *startAt); err != nil {
		log.Fatal("perfectforesight: ", err)
	}
}

func run(requestsPath, supplyPath, settingsPath, travelPath, solutionPath, assignmentsPath, osrmURL, cache, metadata, out string, startAt int64) error {
	settings, err := tomlsettings.Reader{Path: settingsPath}.ReadSettings()
	if err != nil {
		return err
	}
	rules := optimal.Rules{PickupDwell: settings.PickupDwellSeconds, DropoffDwell: settings.DropoffDwellSeconds, WaitCap: 750, P90Limit: 600, LongWait: 600}
	in, err := optimal.LoadInstance(requestsPath, supplyPath, rules)
	if err != nil {
		return err
	}
	travel, err := optimal.LoadTravel(travelPath)
	if err != nil {
		return err
	}
	if err := travel.CheckInstance(in); err != nil {
		return err
	}
	var solution solutionFile
	if err := optimal.ReadJSON(solutionPath, &solution); err != nil {
		return err
	}
	metrics, assignments, err := optimal.Evaluate(in, travel, optimal.Solution{Chains: solution.Chains})
	if err != nil {
		return err
	}
	if assignmentsPath != "" {
		if err := checkAssignments(assignmentsPath, assignments); err != nil {
			return err
		}
	}
	requestRows, err := csvio.RequestReader{Path: requestsPath}.ReadRequests()
	if err != nil {
		return err
	}
	dataset, err := osrm.ReadDatasetMetadata(metadata)
	if err != nil {
		return err
	}
	router, err := osrm.New(osrm.Options{URL: osrmURL, Profile: "car", CachePath: cache, Dataset: dataset})
	if err != nil {
		return err
	}
	defer router.Close()

	location := func(p optimal.Point) model.Location {
		return model.Location{Lat: float64(p.Lat) / 1e5, Lng: float64(p.Lng) / 1e5}
	}
	route := func(from, to model.Location) (leg, optimal.Cost, error) {
		legs, err := router.Route(from, []model.Location{to}, 0)
		if err != nil {
			return leg{}, optimal.Cost{}, err
		}
		segment := legs[0].Segments[0]
		l := leg{points: segment.Polyline, seconds: segment.EdgeSeconds, meters: segment.EdgeMeters}
		if len(l.points) == 0 {
			l.points = []model.Location{from, to}
		}
		return l, optimal.Cost{Duration: legs[0].DurationSeconds, Distance: legs[0].DistanceMeters}, nil
	}

	chains := map[int]optimal.Chain{}
	for _, c := range solution.Chains {
		chains[c.Shift] = c
	}
	served := map[int]optimal.Stop{}
	servedBy := map[int]int{}
	eventsByShift := map[int][]event{}
	type supplySummary struct {
		offline int64
		seconds [3]int64 // idle, en route, on trip
		meters  [3]int64
		served  int
		full    []model.Location
	}
	summaries := make([]supplySummary, len(in.Shifts))
	endAt := int64(math.MinInt64)
	routes, missingProfiles, costMismatches := 0, 0, 0
	pickupDistance := map[int]int64{}
	arrivedAt := map[int]int64{}
	departedAt := map[int]int64{}

	for s := range in.Shifts {
		shift := in.Shifts[s]
		position := location(shift.Start)
		events := []event{{at: shift.Online, action: "online", at_: position, state: "idle"}}
		summary := &summaries[s]
		summary.full = []model.Location{position}
		clock := shift.Online
		odometer := int64(0)
		add := func(e event) { events = append(events, e) }
		chain, has := chains[s]
		previous := -1
		if has {
			stops, err := optimal.Replay(in, travel, chain)
			if err != nil {
				return err
			}
			for k, stop := range stops {
				j := stop.Request
				req := in.Requests[j]
				origin, destination := location(req.Origin), location(req.Dest)
				var approach optimal.Cost
				if previous < 0 {
					approach, _ = travel.FromShift(s, j)
				} else {
					approach, _ = travel.FromPrevious(previous, j)
				}
				trip, _ := travel.Trip(j)
				plan := planJSON(in, chain.Trips[k:], location)
				planID := fmt.Sprintf("%s_plan_%d", shift.ID, k+1)
				depart := clock
				departedAt[j] = depart
				add(event{at: depart, action: "plan_updated", at_: position, state: "en_route", planID: planID, plan: plan, odometer: odometer})
				// Drive to the pickup.
				arrival := depart + approach.Duration
				if approach.Duration > 0 || position != origin {
					l, cost, err := route(position, origin)
					if err != nil {
						return err
					}
					routes++
					if len(l.seconds) == 0 {
						missingProfiles++
					}
					if cost != approach {
						costMismatches++
					}
					samples := roadTimeSamples(l, depart, arrival, spacing)
					for _, sample := range samples {
						add(event{at: sample.at, action: "position", at_: sample.at_, state: "en_route", planID: planID, odometer: odometer + sample.meters, driven: sample.driven, profile: sample.profile})
						summary.full = append(summary.full, sample.passed...)
					}
					odometer += approach.Distance
				}
				summary.meters[1] += approach.Distance
				summary.seconds[1] += arrival - depart
				add(event{at: arrival, action: "arrived_pickup", at_: origin, state: "en_route", request: req.ID, planID: planID, odometer: odometer})
				arrivedAt[j] = arrival
				pickupDistance[j] = approach.Distance
				// Wait for the rider if early, then the pickup dwell.
				add(event{at: stop.Pickup, action: "pickup", at_: origin, state: "on_trip", request: req.ID, planID: planID, seats: 1, odometer: odometer})
				summary.seconds[1] += stop.Pickup - arrival
				position = origin
				// Drive the trip.
				dropArrival := stop.Pickup + trip.Duration
				if trip.Duration > 0 || origin != destination {
					l, cost, err := route(origin, destination)
					if err != nil {
						return err
					}
					routes++
					if len(l.seconds) == 0 {
						missingProfiles++
					}
					if cost != trip {
						costMismatches++
					}
					for _, sample := range roadTimeSamples(l, stop.Pickup, dropArrival, spacing) {
						add(event{at: sample.at, action: "position", at_: sample.at_, state: "on_trip", planID: planID, seats: 1, odometer: odometer + sample.meters, driven: sample.driven, profile: sample.profile})
						summary.full = append(summary.full, sample.passed...)
					}
					odometer += trip.Distance
				}
				summary.meters[2] += trip.Distance
				summary.seconds[2] += stop.Free - stop.Pickup
				add(event{at: dropArrival, action: "arrived_dropoff", at_: destination, state: "on_trip", request: req.ID, planID: planID, seats: 1, odometer: odometer})
				next := "en_route"
				if k+1 == len(stops) {
					next = "idle"
				}
				add(event{at: stop.Free, action: "dropoff", at_: destination, state: next, request: req.ID, planID: planID, odometer: odometer})
				position = destination
				clock = stop.Free
				previous = j
				served[j] = stop
				servedBy[j] = s
				summary.served++
			}
		}
		offline := shift.Offline
		if has && clock > offline {
			offline = clock
		}
		if offline > clock {
			summary.seconds[0] += offline - clock
			events[len(events)-1].state = "idle"
		}
		add(event{at: offline, action: "offline", at_: position, state: "offline", odometer: odometer})
		summary.offline = offline
		if offline > endAt {
			endAt = offline
		}
		eventsByShift[s] = events
	}

	if startAt == 0 {
		for _, r := range in.Requests {
			if startAt == 0 || r.Requested < startAt {
				startAt = r.Requested
			}
		}
	}
	for _, r := range in.Requests {
		if r.Requested+rules.WaitCap > endAt {
			endAt = r.Requested + rules.WaitCap
		}
	}

	if err := os.MkdirAll(out, 0o755); err != nil {
		return err
	}
	// Supply event log, grouped by car in supply order, as the simulator writes it.
	eventRows := [][]string{{"supply_id", "at", "action", "lat", "lng", "state_after", "request_id", "plan_id", "seats_in_use", "odometer_meters", "driven_polyline", "driven_edge_seconds", "planned_polyline", "plan"}}
	// Unserved requests are listed in the plan of the first car's online row,
	// which playback reads for request origins and destinations.
	var unservedPlan []planCell
	for j, r := range in.Requests {
		if _, ok := served[j]; ok {
			continue
		}
		unservedPlan = append(unservedPlan,
			planCell{RequestID: r.ID, Type: "pickup", Lat: float64(r.Origin.Lat) / 1e5, Lng: float64(r.Origin.Lng) / 1e5},
			planCell{RequestID: r.ID, Type: "dropoff", Lat: float64(r.Dest.Lat) / 1e5, Lng: float64(r.Dest.Lng) / 1e5})
	}
	unservedJSON, _ := json.Marshal(unservedPlan)
	firstShift := 0
	for s := range in.Shifts {
		if in.Shifts[s].Online < in.Shifts[firstShift].Online {
			firstShift = s
		}
	}
	for s := range in.Shifts {
		for i, e := range eventsByShift[s] {
			plan := e.plan
			if s == firstShift && i == 0 && len(unservedPlan) > 0 {
				plan = string(unservedJSON)
			}
			eventRows = append(eventRows, []string{in.Shifts[s].ID, strconv.FormatInt(e.at, 10), e.action, coord(e.at_.Lat), coord(e.at_.Lng), e.state,
				e.request, e.planID, strconv.Itoa(e.seats), strconv.FormatInt(e.odometer, 10), e.driven, e.profile, "", plan})
		}
	}
	if err := writeCSV(filepath.Join(out, "supply_event_log.csv"), eventRows); err != nil {
		return err
	}

	tripRows := [][]string{{"request_id", "status", "requested_at", "num_requested_seats", "first_assigned_at", "assigned_at", "supply_id", "reassign_count", "ridepool_type", "eta_at_assignment_seconds", "driver_arrived_at", "pickup_at", "dropoff_at", "wait_seconds", "trip_distance_meters", "trip_duration_seconds", "direct_distance_meters", "direct_duration_seconds", "detour_ratio", "pickup_distance_meters", "max_co_riders", "canceled_at", "cancel_reason"}}
	for j, r := range in.Requests {
		seats := "1"
		if requestRows[j].NumRequestedSeats != nil {
			seats = strconv.Itoa(*requestRows[j].NumRequestedSeats)
		}
		row := []string{r.ID, "unserved", strconv.FormatInt(r.Requested, 10), seats, "", "", "", "0", "", "", "", "", "", "", "", "",
			"", "", "", "", "", "", ""}
		if stop, ok := served[j]; ok {
			trip, _ := travel.Trip(j)
			dropArrival := stop.Pickup + trip.Duration
			ratio := 1.0
			row = []string{r.ID, "completed", strconv.FormatInt(r.Requested, 10), seats, strconv.FormatInt(departedAt[j], 10), strconv.FormatInt(departedAt[j], 10),
				in.Shifts[servedBy[j]].ID, "0", "p0d0", strconv.FormatInt(arrivedAt[j]-departedAt[j], 10), strconv.FormatInt(arrivedAt[j], 10),
				strconv.FormatInt(stop.Pickup, 10), strconv.FormatInt(dropArrival, 10), strconv.FormatInt(stop.Wait, 10),
				strconv.FormatInt(trip.Distance, 10), strconv.FormatInt(dropArrival-stop.Pickup, 10), strconv.FormatInt(trip.Distance, 10), strconv.FormatInt(trip.Duration, 10),
				strconv.FormatFloat(ratio, 'f', 6, 64), strconv.FormatInt(pickupDistance[j], 10), "0", "", ""}
		}
		tripRows = append(tripRows, row)
	}
	if err := writeCSV(filepath.Join(out, "trips.csv"), tripRows); err != nil {
		return err
	}

	summaryRows := [][]string{{"supply_id", "online_at", "offline_at", "idle_seconds", "en_route_seconds", "on_trip_seconds", "idle_meters", "en_route_meters", "on_trip_meters", "requests_served", "utilization", "deadhead_ratio", "full_polyline"}}
	for s := range in.Shifts {
		m := summaries[s]
		total := m.seconds[0] + m.seconds[1] + m.seconds[2]
		utilization, deadhead := 0.0, 0.0
		if total > 0 {
			utilization = float64(m.seconds[2]) / float64(total)
		}
		if m.meters[1]+m.meters[2] > 0 {
			deadhead = float64(m.meters[1]) / float64(m.meters[1]+m.meters[2])
		}
		summaryRows = append(summaryRows, []string{in.Shifts[s].ID, strconv.FormatInt(in.Shifts[s].Online, 10), strconv.FormatInt(m.offline, 10),
			strconv.FormatInt(m.seconds[0], 10), strconv.FormatInt(m.seconds[1], 10), strconv.FormatInt(m.seconds[2], 10),
			strconv.FormatInt(m.meters[0], 10), strconv.FormatInt(m.meters[1], 10), strconv.FormatInt(m.meters[2], 10), strconv.Itoa(m.served),
			strconv.FormatFloat(utilization, 'f', 6, 64), strconv.FormatFloat(deadhead, 'f', 6, 64), polyline.Encode(m.full)})
	}
	if err := writeCSV(filepath.Join(out, "supply_summary.csv"), summaryRows); err != nil {
		return err
	}

	unserved := metrics.Requests - metrics.Completed
	if err := writeCSV(filepath.Join(out, "run_summary.csv"), [][]string{
		{"requests_completed", "requests_canceled", "requests_canceled_max_request_to_assignment", "requests_canceled_max_request_to_pickup", "requests_unserved", "median_wait_seconds", "p90_wait_seconds", "mean_detour_ratio", "fleet_utilization", "matcher_calls_request", "matcher_calls_supply_online", "matcher_calls_supply_offline", "matcher_calls_batch_tick", "matcher_duration_microseconds", "router_duration_microseconds"},
		{strconv.Itoa(metrics.Completed), "0", "0", "0", strconv.Itoa(unserved), strconv.FormatInt(metrics.MedianWait, 10), strconv.FormatInt(metrics.P90Wait, 10), "1.000000",
			strconv.FormatFloat(metrics.FleetUtilization, 'f', 6, 64), "0", "0", "0", "0", "0", "0"},
	}); err != nil {
		return err
	}
	settingsJSON, _ := json.Marshal(map[string]any{
		"pickup_dwell_seconds": settings.PickupDwellSeconds, "dropoff_dwell_seconds": settings.DropoffDwellSeconds,
		"pooling_enabled": false, "reassignment_enabled": false, "matching_hook": "perfect_foresight", "routing_hook": "osrm",
		"timezone": settings.Timezone, "wait_cap_seconds": rules.WaitCap,
	})
	requestsSHA, _ := optimal.FileSHA256(requestsPath)
	supplySHA, _ := optimal.FileSHA256(supplyPath)
	if err := writeCSV(filepath.Join(out, "run_metadata.csv"), [][]string{
		{"simulator_version", "requests_sha256", "supply_sha256", "settings_sha256", "settings", "simulation_start_at", "simulation_end_at", "timezone", "matcher_config_sha256"},
		{"perfect-foresight playback", requestsSHA, supplySHA, "", string(settingsJSON), strconv.FormatInt(startAt, 10), strconv.FormatInt(endAt, 10), settings.Timezone, ""},
	}); err != nil {
		return err
	}
	table, routeRequests := router.RequestCounts()
	fmt.Printf("completed %d, unserved %d, p90 wait %d s, simulation %d..%d\n", metrics.Completed, unserved, metrics.P90Wait, startAt, endAt)
	fmt.Printf("routes %d, without road profile %d, route cost differing from saved travel table %d, OSRM table requests %d, route requests %d\n", routes, missingProfiles, costMismatches, table, routeRequests)
	return nil
}

type planCell struct {
	RequestID string  `json:"request_id"`
	Type      string  `json:"type"`
	Lat       float64 `json:"lat"`
	Lng       float64 `json:"lng"`
	EtaAt     int64   `json:"eta_at"`
}

func planJSON(in *optimal.Instance, trips []int, location func(optimal.Point) model.Location) string {
	cells := []planCell{}
	for _, j := range trips {
		r := in.Requests[j]
		o, d := location(r.Origin), location(r.Dest)
		cells = append(cells, planCell{RequestID: r.ID, Type: "pickup", Lat: o.Lat, Lng: o.Lng}, planCell{RequestID: r.ID, Type: "dropoff", Lat: d.Lat, Lng: d.Lng})
	}
	data, _ := json.Marshal(cells)
	return string(data)
}

type sample struct {
	at      int64
	at_     model.Location
	meters  int64
	driven  string
	profile string
	passed  []model.Location
}

// roadTimeSamples splits a driven leg into pieces that each take about one
// second of road time. Playback moves a car along a piece's path in
// proportion to elapsed time, so short pieces timed by OSRM's per-edge road
// durations place the car where the fixed simulator places it: by road time.
// Each sample carries the road geometry driven since the previous one.
func roadTimeSamples(l leg, start, end, spacing int64) []sample {
	duration := end - start
	points := l.points
	n := len(points) - 1
	seconds := make([]float64, n)
	meters := make([]float64, n)
	total := 0.0
	profiled := len(l.seconds) == n && len(l.meters) == n && n > 0
	for i := 0; i < n; i++ {
		if profiled {
			seconds[i], meters[i] = l.seconds[i], l.meters[i]
		} else {
			meters[i] = polyline.HaversineMeters(points[i], points[i+1])
			seconds[i] = meters[i]
		}
		total += seconds[i]
	}
	var samples []sample
	if duration <= 0 || total <= 0 || n <= 0 {
		return []sample{{at: end, at_: points[len(points)-1], driven: polyline.Encode(points), passed: points}}
	}
	scale := float64(duration) / total
	// Walk the leg, cutting at whole seconds of the leg clock.
	piece := []model.Location{points[0]}
	pieceSeconds := []float64{}
	pieceFrom := 0.0
	metersBefore := 0.0
	edge := 0
	edgeStart := 0.0 // road seconds before the current edge
	if spacing < 1 {
		spacing = 1
	}
	nextCut := start + spacing
	for nextCut < end {
		target := float64(nextCut-start) / float64(duration) * total
		for edge < n-1 && edgeStart+seconds[edge] <= target {
			edgeStart += seconds[edge]
			metersBefore += meters[edge]
			edge++
			if points[edge] != piece[len(piece)-1] {
				piece = append(piece, points[edge])
				pieceSeconds = append(pieceSeconds, (edgeStart-pieceFrom)*scale)
				pieceFrom = edgeStart
			}
		}
		p := points[edge]
		g := 0.0
		if seconds[edge] > 0 {
			g = (target - edgeStart) / seconds[edge]
		}
		if g > 1 {
			g = 1
		}
		if g < 0 {
			g = 0
		}
		cut := model.Location{Lat: p.Lat + (points[edge+1].Lat-p.Lat)*g, Lng: p.Lng + (points[edge+1].Lng-p.Lng)*g}
		if cut != piece[len(piece)-1] {
			piece = append(piece, cut)
		}
		cutAt := edgeStart + seconds[edge]*g
		if cut != piece[len(piece)-1] {
			pieceSeconds = append(pieceSeconds, (cutAt-pieceFrom)*scale)
		}
		samples = append(samples, sample{at: nextCut, at_: cut, meters: int64(math.Round(metersBefore + meters[edge]*g)), driven: polyline.Encode(piece), profile: profileJSON(piece, pieceSeconds), passed: piece})
		piece = []model.Location{cut}
		pieceSeconds = []float64{}
		pieceFrom = cutAt
		nextCut += spacing
	}
	walked := 0.0
	for i := edge + 1; i <= n; i++ {
		walked = edgeStart
		for k := edge; k < i; k++ {
			walked += seconds[k]
		}
		if points[i] != piece[len(piece)-1] {
			piece = append(piece, points[i])
			pieceSeconds = append(pieceSeconds, (walked-pieceFrom)*scale)
			pieceFrom = walked
		}
	}
	samples = append(samples, sample{at: end, at_: points[n], meters: 0, driven: polyline.Encode(piece), profile: profileJSON(piece, pieceSeconds), passed: piece})
	return samples
}

func coord(v float64) string { return strconv.FormatFloat(v, 'f', 6, 64) }

func writeCSV(path string, rows [][]string) error {
	f, err := os.Create(path)
	if err != nil {
		return err
	}
	w := csv.NewWriter(f)
	if err := w.WriteAll(rows); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}

func checkAssignments(path string, replayed []optimal.Assignment) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil {
		return err
	}
	if len(rows)-1 != len(replayed) {
		return fmt.Errorf("%s has %d rows, replay has %d", path, len(rows)-1, len(replayed))
	}
	for k, a := range replayed {
		row := rows[k+1]
		if row[0] != a.Request || row[1] != a.Shift || row[2] != strconv.FormatInt(a.Pickup, 10) || row[3] != strconv.FormatInt(a.Wait, 10) {
			return fmt.Errorf("%s row %d is %v, replay gives %s %s %d %d", path, k+2, row, a.Request, a.Shift, a.Pickup, a.Wait)
		}
	}
	return nil
}

// profileJSON lists, for each point of a piece after its first, the road
// seconds from the previous point. Empty when the piece has no bends.
func profileJSON(piece []model.Location, seconds []float64) string {
	if len(piece) <= 2 || len(seconds) != len(piece)-1 {
		return ""
	}
	rounded := make([]float64, len(seconds))
	for i, v := range seconds {
		rounded[i] = math.Round(v*1000) / 1000
	}
	data, _ := json.Marshal(rounded)
	return string(data)
}
