// Package simulator is the deterministic discrete-event core.
package simulator

import (
	"container/heap"
	"fmt"
	"math"
	"sort"
	"time"

	"github.com/realjonathanhester/ride-hailing-simulator/driverbehavior"
	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

const (
	phaseNone = iota
	phaseDriving
	phaseDwelling
	phaseRepositioning // empty plan, driving to repositionTarget
)

// Activity classes used for the supply summary.
const (
	classIdle = iota
	classEnRoute
	classOnTrip
)

type planStop struct {
	model.Stop
	location    model.Location
	seats       int
	etaAt       int64
	legDistance int64 // from the previous stop (or the plan start)
	legDuration int64
	// path is the leg's road geometry after its start point, ending at
	// location (just [location] for a straight line).
	path []model.Location
	// profile is the road timing of path: profile[i] is the edge from the
	// previous point (or the leg start) to path[i]. Nil means constant speed.
	profile []pathEdge
}

// pathEdge is one edge of a leg's geometry, with the road time and distance
// the router gives it.
type pathEdge struct {
	seconds float64
	meters  float64
}

type request struct {
	arrived               bool
	input                 model.Request
	seats                 int
	status                string
	supplyID              string
	previousSupplyID      string
	firstAssignedAt       *int64
	assignedAt            *int64
	reassignCount         int
	etaAtAssignment       *int64
	driverArrivedAt       *int64
	pickupAt              *int64
	dropoffAt             *int64
	canceledAt            *int64
	cancelReason          string
	actionIndexAtAssign   int
	odometerAtAssign      int64
	odometerAtPickup      int64
	odometerAtDropoff     int64
	directDistanceMeters  int64
	directDurationSeconds int64
	maxCoRiders           int
	ridepoolType          string
	assignmentDeadline    *int64
	pickupDeadline        *int64

	// Handoff state. handoffLocation is set after a handoff dropoff and cleared
	// on the next actual pickup (or on cancel). handoffDeadline covers waiting
	// and the assigned / driver_arrived onward states until that pickup.
	handoffLocation         *model.Location
	handoffDroppedAt        *int64
	handoffDeadline         *int64
	handoffCount            int
	totalHandoffWaitSeconds int64
	legs                    []tripLeg
	legOdometerAtPickup     int64
}

type car struct {
	input        model.Supply
	capacity     int
	online       bool
	offline      bool
	goingOffline bool
	offlineAt    *int64

	baseLocation model.Location
	baseAt       int64
	baseOdometer int64
	phase        int
	legRemaining int64 // meters from base to stops[0] while driving
	// legPath is the rest of the current leg's geometry after baseLocation,
	// ending at the leg's target. Empty means a straight line to the target.
	legPath []model.Location
	// legProfile is the road timing of the current leg's geometry from
	// baseLocation: legProfile[i] is the edge from the previous point (or
	// baseLocation) to legPath[i]. Nil means constant speed along the leg.
	legProfile []pathEdge
	// trail holds geometry points passed (and reroute points) since the last
	// supply event row, for driven_polyline.
	trail []model.Location
	// trailProfile is the road timing of trail, one edge per trail point,
	// starting from the previous row's location. Nil when unknown.
	trailProfile      []pathEdge
	trailProfileKnown bool
	legEndAt          int64
	dwellEndAt        int64
	// repositionTarget is where the car drives while phaseRepositioning.
	repositionTarget model.Location
	stops            []planStop
	version          int64

	aboard     map[string]int
	seatsInUse int

	planID    string
	planCount int

	lastRowLocation model.Location
	path            []model.Location
	// pathStops marks the indexes in path where the car reached a stop, so
	// thinning full_polyline keeps them.
	pathStops map[int]bool
	actions   []model.Stop

	accountedAt  int64
	classSeconds [3]int64
	classMeters  [3]int64
	served       int
}

// Simulator runs one simulation.
type Simulator struct {
	settings model.Settings
	router   model.Router
	matcher  model.Matcher
	behavior model.DriverBehavior

	requests     map[string]*request
	requestOrder []string
	cars         map[string]*car
	carOrder     []string

	queue    eventQueue
	sequence int64
	now      int64
	startAt  int64
	endAt    int64

	eventRows      [][]string
	matcherCalls   map[string]int
	matcherElapsed time.Duration
	routerElapsed  time.Duration

	// Progress reporting (display only; never affects results).
	progress       func(Progress)
	progressEvery  time.Duration
	lastProgressAt time.Time
	horizonAt      int64

	// resolvedRequests counts requests that reached completed or canceled.
	resolvedRequests int

	// activity counts applied non-tick events and plan and reposition changes;
	// activityAtTick is its value when the last batch tick was processed, and
	// ticksSeen counts processed ticks.
	activity, activityAtTick, ticksSeen int
}

// New creates a simulator with the given hooks.
func New(settings model.Settings, router model.Router, matcher model.Matcher) *Simulator {
	return &Simulator{settings: settings, router: router, matcher: matcher, behavior: driverbehavior.Simple{},
		requests: map[string]*request{}, cars: map[string]*car{},
		matcherCalls: map[string]int{model.TriggerRequest: 0, model.TriggerSupplyOnline: 0, model.TriggerSupplyOffline: 0, model.TriggerBatchTick: 0}}
}

// SetDriverBehavior replaces the default simple driver behavior.
func (s *Simulator) SetDriverBehavior(behavior model.DriverBehavior) {
	s.behavior = behavior
}

// Progress is a read-only snapshot of a running simulation for display.
// Building one never changes simulation state.
type Progress struct {
	Now       int64
	StartAt   int64
	HorizonAt int64

	DriversOnline        int
	DriversIdle          int
	DriversEnRoute       int
	DriversOnTrip        int
	DriversRepositioning int

	RequestsWaiting   int
	RequestsAssigned  int
	RequestsCompleted int
	RequestsCanceled  int
	RequestsTotal     int
}

// SetProgress asks the simulator to call fn about every interval of wall
// time while Run executes. A nil fn turns reporting off. The callback must
// not call back into the simulator. Interval values at or below zero mean
// 250 milliseconds.
func (s *Simulator) SetProgress(fn func(Progress), interval time.Duration) {
	s.progress = fn
	if interval <= 0 {
		interval = 250 * time.Millisecond
	}
	s.progressEvery = interval
}

func (s *Simulator) snapshot() Progress {
	p := Progress{Now: s.now, StartAt: s.startAt, HorizonAt: s.horizonAt, RequestsTotal: len(s.requests)}
	for _, id := range s.carOrder {
		c := s.cars[id]
		if !c.online || c.offline {
			continue
		}
		p.DriversOnline++
		switch c.state() {
		case model.StateIdle:
			p.DriversIdle++
		case model.StateEnRoute:
			p.DriversEnRoute++
		case model.StateOnTrip:
			p.DriversOnTrip++
		case model.StateRepositioning:
			p.DriversRepositioning++
		}
	}
	for _, id := range s.requestOrder {
		r := s.requests[id]
		if !r.arrived {
			continue
		}
		switch r.status {
		case model.StatusRequested, model.StatusWaitingForHandoff:
			p.RequestsWaiting++
		case model.StatusAssigned, model.StatusDriverArrived, model.StatusOnTrip:
			p.RequestsAssigned++
		case model.StatusCompleted:
			p.RequestsCompleted++
		case model.StatusCanceled:
			p.RequestsCanceled++
		}
	}
	return p
}

func (s *Simulator) reportProgress(force bool) {
	if s.progress == nil {
		return
	}
	now := time.Now()
	if !force && !s.lastProgressAt.IsZero() && now.Sub(s.lastProgressAt) < s.progressEvery {
		return
	}
	s.lastProgressAt = now
	s.progress(s.snapshot())
}

func validate(settings model.Settings, requests []model.Request, supplies []model.Supply) error {
	seen := map[string]bool{}
	for _, r := range requests {
		if r.RequestID == "" || seen[r.RequestID] {
			return fmt.Errorf("request_id %q is empty or not unique", r.RequestID)
		}
		seen[r.RequestID] = true
		if r.NumRequestedSeats != nil && *r.NumRequestedSeats < 1 {
			return fmt.Errorf("request %s: num_requested_seats must be at least 1", r.RequestID)
		}
	}
	seen = map[string]bool{}
	for _, s := range supplies {
		if s.SupplyID == "" || seen[s.SupplyID] {
			return fmt.Errorf("supply_id %q is empty or not unique", s.SupplyID)
		}
		seen[s.SupplyID] = true
		if s.NumAvailableSeats != nil && *s.NumAvailableSeats < 1 {
			return fmt.Errorf("supply %s: num_available_seats must be at least 1", s.SupplyID)
		}
		if s.OfflineAt != nil && *s.OfflineAt < s.OnlineAt {
			return fmt.Errorf("supply %s: offline_at is before online_at", s.SupplyID)
		}
	}
	if settings.DefaultNumRequestedSeats < 1 || settings.DefaultNumAvailableSeats < 1 {
		return fmt.Errorf("default seat counts must be at least 1")
	}
	if settings.BatchMatchingIntervalSeconds != nil && *settings.BatchMatchingIntervalSeconds <= 0 {
		return fmt.Errorf("batch_matching_interval_seconds must be positive")
	}
	return nil
}

func (s *Simulator) route(start model.Location, waypoints []model.Location) ([]model.Leg, error) {
	began := time.Now()
	legs, err := s.router.Route(start, waypoints, s.now)
	s.routerElapsed += time.Since(began)
	if err == nil && len(legs) != len(waypoints) {
		err = fmt.Errorf("router returned %d legs for %d waypoints", len(legs), len(waypoints))
	}
	return legs, err
}

// Run executes the simulation and returns every output.
func (s *Simulator) Run(requests []model.Request, supplies []model.Supply) (*Result, error) {
	if err := validate(s.settings, requests, supplies); err != nil {
		return nil, err
	}
	if len(requests) == 0 {
		return nil, fmt.Errorf("no ride requests")
	}
	s.startAt = math.MaxInt64
	for _, in := range requests {
		r := &request{input: in, seats: s.settings.DefaultNumRequestedSeats, status: model.StatusRequested}
		if in.NumRequestedSeats != nil {
			r.seats = *in.NumRequestedSeats
		}
		if in.RequestedAt < s.startAt {
			s.startAt = in.RequestedAt
		}
		s.now = in.RequestedAt
		legs, err := s.route(in.Origin, []model.Location{in.Destination})
		if err != nil {
			return nil, fmt.Errorf("request %s: %w", in.RequestID, err)
		}
		r.directDistanceMeters, r.directDurationSeconds = legs[0].DistanceMeters, legs[0].DurationSeconds
		s.requests[in.RequestID] = r
		s.requestOrder = append(s.requestOrder, in.RequestID)
		s.push(&event{at: in.RequestedAt, priority: priorityRequest, id: in.RequestID, kind: eventRequest})
	}
	sort.Strings(s.requestOrder)
	for _, in := range supplies {
		c := &car{input: in, capacity: s.settings.DefaultNumAvailableSeats, aboard: map[string]int{}}
		if in.NumAvailableSeats != nil {
			c.capacity = *in.NumAvailableSeats
		}
		s.cars[in.SupplyID] = c
		s.carOrder = append(s.carOrder, in.SupplyID)
		s.push(&event{at: in.OnlineAt, priority: prioritySupplyOnline, id: in.SupplyID, kind: eventSupplyOnline})
		if in.OfflineAt != nil {
			s.push(&event{at: *in.OfflineAt, priority: priorityOffline, id: in.SupplyID, kind: eventSupplyOffline})
		}
	}
	sort.Strings(s.carOrder)
	s.horizonAt = s.startAt
	for _, in := range requests {
		if in.RequestedAt > s.horizonAt {
			s.horizonAt = in.RequestedAt
		}
	}
	for _, in := range supplies {
		if in.OfflineAt != nil && *in.OfflineAt > s.horizonAt {
			s.horizonAt = *in.OfflineAt
		} else if in.OnlineAt > s.horizonAt {
			s.horizonAt = in.OnlineAt
		}
	}
	if interval := s.settings.BatchMatchingIntervalSeconds; interval != nil {
		s.push(&event{at: s.startAt + *interval, priority: priorityBatchTick, id: "batch_tick", kind: eventBatchTick})
	}
	s.endAt = s.startAt
	stoppedEarly := false

	for s.queue.Len() > 0 {
		e := heap.Pop(&s.queue).(*event)
		if e.kind == eventBatchTick {
			if !s.hasLiveWork() {
				break
			}
		} else if !s.isLive(e) {
			continue
		}
		s.now = e.at
		if e.kind != eventBatchTick && e.at > s.endAt {
			s.endAt = e.at
		}
		if e.kind != eventBatchTick {
			s.activity++
		}
		s.apply(e)
		if failure, ok := s.router.(interface{ RoutingFailure() error }); ok {
			if err := failure.RoutingFailure(); err != nil {
				return nil, fmt.Errorf("routing failed, so the run stopped: %w", err)
			}
		}
		if e.kind == eventBatchTick {
			s.ticksSeen++
			s.activityAtTick = s.activity
		}
		s.reportProgress(false)
		if s.settings.StopWhenRequestsResolved && s.allRequestsResolved() {
			stoppedEarly = true
			break
		}
	}
	s.reportProgress(true)
	for _, id := range s.carOrder {
		if c := s.cars[id]; c.online && !c.offline {
			s.now = s.endAt
			if stoppedEarly {
				s.goOffline(c) // close out supply at the early end
			} else {
				s.sync(c)
			}
		}
	}
	result := s.result()
	result.RunMetadata = s.runMetadata(requests, supplies)
	return result, nil
}

func (s *Simulator) isLive(e *event) bool {
	switch e.kind {
	case eventArrive, eventDwellDone:
		return s.cars[e.id].version == e.version
	case eventAssignmentDeadline:
		return s.requests[e.id].status == model.StatusRequested || s.requests[e.id].status == model.StatusAssigned || s.requests[e.id].status == model.StatusDriverArrived
	case eventPickupDeadline:
		r := s.requests[e.id]
		// After a handoff dropoff, only max_handoff_wait_seconds governs; the
		// original request-to-pickup deadline must not cancel later legs.
		if r.handoffLocation != nil {
			return false
		}
		st := r.status
		return st == model.StatusRequested || st == model.StatusAssigned || st == model.StatusDriverArrived
	case eventHandoffDeadline:
		r := s.requests[e.id]
		if r.handoffDeadline == nil || *r.handoffDeadline != e.at {
			return false
		}
		st := r.status
		return st == model.StatusWaitingForHandoff || st == model.StatusAssigned || st == model.StatusDriverArrived
	case eventSupplyOffline:
		return !s.cars[e.id].offline
	}
	return true
}

// allRequestsResolved reports whether every request has arrived and is
// completed or canceled, so nothing can happen to riders any more. Both
// statuses are final and only reached after arrival, so a counter suffices.
func (s *Simulator) allRequestsResolved() bool {
	return s.resolvedRequests == len(s.requests)
}

func (s *Simulator) hasLiveWork() bool {
	for _, e := range s.queue {
		if e.kind != eventBatchTick && s.isLive(e) {
			return true
		}
	}
	// A request that arrived between ticks and is still unassigned, with no
	// deadline and no other events, can only be assigned on a later tick.
	// Ticks keep going for it while a car is online to take it; without an
	// online car nothing can serve it, so ticks alone don't keep the run going.
	if s.allRequestsResolved() {
		return false
	}
	// One whole tick interval that changed nothing (no assignment, no plan
	// change, no other event) means the unresolved requests cannot be served.
	if s.ticksSeen > 0 && s.activity == s.activityAtTick {
		return false
	}
	for _, c := range s.cars {
		if c.online && !c.offline {
			return true
		}
	}
	return false
}

func (s *Simulator) apply(e *event) {
	switch e.kind {
	case eventRequest:
		r := s.requests[e.id]
		r.arrived = true
		if limit := pick(r.input.MaxRequestToAssignmentSeconds, s.settings.MaxRequestToAssignmentSeconds); limit != nil {
			at := r.input.RequestedAt + *limit
			r.assignmentDeadline = &at
			s.push(&event{at: at, priority: priorityCancellation, id: r.input.RequestID, kind: eventAssignmentDeadline})
		}
		if limit := pick(r.input.MaxRequestToPickupSeconds, s.settings.MaxRequestToPickupSeconds); limit != nil {
			at := r.input.RequestedAt + *limit
			r.pickupDeadline = &at
			s.push(&event{at: at, priority: priorityCancellation, id: r.input.RequestID, kind: eventPickupDeadline})
		}
		s.match(model.TriggerRequest)
	case eventSupplyOnline:
		c := s.cars[e.id]
		c.online = true
		c.baseLocation, c.baseAt, c.accountedAt = c.input.OnlineLocation, s.now, s.now
		c.lastRowLocation = c.baseLocation
		c.path = []model.Location{c.baseLocation}
		c.pathStops = map[int]bool{}
		s.log(c, "online", "", nil)
		s.matchTriggeredBy(model.TriggerSupplyOnline, e.id)
	case eventSupplyOffline:
		c := s.cars[e.id]
		if !c.online {
			c.offline = true // never came online
			return
		}
		if len(c.stops) == 0 {
			s.goOffline(c)
		} else {
			s.sync(c)
			c.goingOffline = true
			s.dropOnwardPickupsForOffline(c)
		}
		s.match(model.TriggerSupplyOffline)
	case eventArrive:
		if c := s.cars[e.id]; c.phase == phaseRepositioning {
			s.arriveReposition(c)
		} else {
			s.arrive(c)
		}
	case eventDwellDone:
		s.finishStop(s.cars[e.id])
	case eventAssignmentDeadline:
		if r := s.requests[e.id]; r.status == model.StatusRequested {
			s.cancel(r, "max_request_to_assignment")
		}
	case eventPickupDeadline:
		s.cancel(s.requests[e.id], "max_request_to_pickup")
	case eventHandoffDeadline:
		s.cancel(s.requests[e.id], "max_handoff_wait")
	case eventBatchTick:
		s.match(model.TriggerBatchTick)
		s.push(&event{at: e.at + *s.settings.BatchMatchingIntervalSeconds, priority: priorityBatchTick, id: "batch_tick", kind: eventBatchTick})
	}
}

func pick(override, setting *int64) *int64 {
	if override != nil {
		return override
	}
	return setting
}

// position returns where the car is now and its odometer, without committing.
func (s *Simulator) position(c *car) (model.Location, int64) {
	location, odometer, _, _ := s.traverse(c)
	return location, odometer
}

// traverse returns where the car is now, its odometer, the leg geometry
// points it has passed since baseLocation, and the geometry still ahead
// (after the returned location), without committing. With a road profile
// the car moves by elapsed time along the road's own edge durations, so a
// slow first half and a fast second half put it where the road speeds do.
// Without one it moves along the leg geometry by the driven fraction of the
// leg distance; with a single straight segment this is plain linear
// interpolation.
func (s *Simulator) traverse(c *car) (model.Location, int64, []model.Location, []model.Location) {
	location, odometer, passed, rest, _, _ := s.traverseProfile(c)
	return location, odometer, passed, rest
}

// traverseProfile is traverse, also returning the road timing of the passed
// edges and of the edges still ahead (the first ahead edge starts at the
// returned location). Both are nil when the leg has no road profile.
func (s *Simulator) traverseProfile(c *car) (model.Location, int64, []model.Location, []model.Location, []pathEdge, []pathEdge) {
	if c.phase != phaseDriving && c.phase != phaseRepositioning {
		return c.baseLocation, c.baseOdometer, nil, c.legPath, nil, c.legProfile
	}
	to := c.repositionTarget
	if c.phase == phaseDriving {
		to = c.stops[0].location
	}
	tail := c.legPath
	if len(tail) == 0 {
		tail = []model.Location{to}
	}
	if s.now >= c.legEndAt || c.legRemaining == 0 {
		if s.now >= c.legEndAt {
			return to, c.baseOdometer + c.legRemaining, tail[:len(tail)-1], nil, c.legProfile, nil
		}
		return c.baseLocation, c.baseOdometer, nil, tail, nil, c.legProfile
	}
	elapsed := s.now - c.baseAt
	duration := c.legEndAt - c.baseAt
	if profile := c.legProfile; len(profile) == len(tail) && duration > 0 {
		location, index, driven, edgeFraction := alongProfile(c.baseLocation, tail, profile, float64(elapsed)/float64(duration), c.legRemaining)
		rest := append([]model.Location{}, tail[index:]...)
		restProfile := append([]pathEdge{}, profile[index:]...)
		if edgeFraction > 0 && index < len(tail) {
			// Split the edge the car is on at its current location.
			restProfile[0] = pathEdge{seconds: profile[index].seconds * (1 - edgeFraction), meters: profile[index].meters * (1 - edgeFraction)}
		}
		passedProfile := append([]pathEdge{}, profile[:index]...)
		if edgeFraction > 0 && index < len(profile) {
			passedProfile = append(passedProfile, pathEdge{seconds: profile[index].seconds * edgeFraction, meters: profile[index].meters * edgeFraction})
		}
		return location, c.baseOdometer + driven, tail[:index], rest, passedProfile, restProfile
	}
	driven := int64(math.Round(float64(c.legRemaining) * float64(elapsed) / float64(duration)))
	fraction := float64(driven) / float64(c.legRemaining)
	location, index := alongPath(c.baseLocation, tail, fraction)
	return location, c.baseOdometer + driven, tail[:index], tail[index:], nil, nil
}

// alongProfile places a car that has spent timeFraction of its remaining
// leg time on the road, walking the edges by their road durations. It
// returns the location, how many tail points lie before it, the distance
// driven (scaled to the leg's remaining distance) and how far along its
// edge the car is (0 when it is exactly on a tail point).
func alongProfile(start model.Location, tail []model.Location, profile []pathEdge, timeFraction float64, legRemaining int64) (model.Location, int, int64, float64) {
	totalSeconds, totalMeters := 0.0, 0.0
	for _, edge := range profile {
		totalSeconds += edge.seconds
		totalMeters += edge.meters
	}
	if totalSeconds <= 0 {
		driven := int64(math.Round(float64(legRemaining) * timeFraction))
		location, index := alongPath(start, tail, float64(driven)/float64(legRemaining))
		return location, index, driven, 0
	}
	if timeFraction <= 0 {
		return start, 0, 0, 0
	}
	target := timeFraction * totalSeconds
	from := start
	metersBefore := 0.0
	for i, edge := range profile {
		if edge.seconds > 0 && target < edge.seconds {
			g := target / edge.seconds
			location := model.Location{Lat: from.Lat + (tail[i].Lat-from.Lat)*g, Lng: from.Lng + (tail[i].Lng-from.Lng)*g}
			driven := metersBefore + edge.meters*g
			return location, i, scaleMeters(driven, totalMeters, legRemaining), g
		}
		target -= edge.seconds
		metersBefore += edge.meters
		from = tail[i]
	}
	return tail[len(tail)-1], len(tail) - 1, legRemaining, 0
}

func scaleMeters(meters, totalMeters float64, legRemaining int64) int64 {
	if totalMeters <= 0 {
		return 0
	}
	driven := int64(math.Round(float64(legRemaining) * meters / totalMeters))
	return min(max(driven, 0), legRemaining)
}

// alongPath returns the point at fraction of the length of the path
// start, tail..., and how many tail points lie before it.
func alongPath(start model.Location, tail []model.Location, fraction float64) (model.Location, int) {
	lerp := func(a, b model.Location, f float64) model.Location {
		return model.Location{Lat: a.Lat + (b.Lat-a.Lat)*f, Lng: a.Lng + (b.Lng-a.Lng)*f}
	}
	if len(tail) == 1 {
		return lerp(start, tail[0], fraction), 0
	}
	lengths := make([]float64, len(tail))
	total := 0.0
	from := start
	for i, to := range tail {
		lengths[i] = planarMeters(from, to)
		total += lengths[i]
		from = to
	}
	target := fraction * total
	from = start
	for i, to := range tail {
		if lengths[i] > 0 && target <= lengths[i] {
			return lerp(from, to, target/lengths[i]), i
		}
		target -= lengths[i]
		from = to
	}
	return tail[len(tail)-1], len(tail) - 1
}

// planarMeters is an equirectangular distance, used only to split a leg's
// distance along its geometry.
func planarMeters(a, b model.Location) float64 {
	const metersPerDegree = 111319.49
	x := (b.Lng - a.Lng) * math.Cos((a.Lat+b.Lat)/2*math.Pi/180) * metersPerDegree
	y := (b.Lat - a.Lat) * metersPerDegree
	return math.Hypot(x, y)
}

// legGeometry returns a routed leg's geometry after from, ending at to.
func legGeometry(from, to model.Location, leg model.Leg) []model.Location {
	points, _ := legGeometryProfile(from, to, leg)
	return points
}

// legGeometryProfile is legGeometry plus the road timing of each edge of the
// returned path, or nil when the leg carries no per-edge road speeds.
func legGeometryProfile(from, to model.Location, leg model.Leg) ([]model.Location, []pathEdge) {
	var points []model.Location
	var profile []pathEdge
	profiled := false
	for _, segment := range leg.Segments {
		if len(segment.EdgeSeconds) > 0 && len(segment.EdgeSeconds) == len(segment.Polyline)-1 && len(segment.EdgeMeters) == len(segment.EdgeSeconds) {
			profiled = true
		}
	}
	previous := from
	for _, segment := range leg.Segments {
		annotated := len(segment.EdgeSeconds) > 0 && len(segment.EdgeSeconds) == len(segment.Polyline)-1 && len(segment.EdgeMeters) == len(segment.EdgeSeconds)
		for j, p := range segment.Polyline {
			if len(points) == 0 && p == from {
				previous = p
				continue
			}
			if len(points) > 0 && points[len(points)-1] == p {
				continue
			}
			points = append(points, p)
			edge := pathEdge{}
			if annotated && j > 0 {
				edge = pathEdge{seconds: segment.EdgeSeconds[j-1], meters: segment.EdgeMeters[j-1]}
			} else if !annotated {
				edge = pathEdge{seconds: float64(segment.DurationSeconds), meters: planarMeters(previous, p)}
			}
			profile = append(profile, edge)
			previous = p
		}
	}
	if len(points) == 0 || points[len(points)-1] != to {
		points = append(points, to)
		profile = append(profile, pathEdge{})
	}
	if !profiled {
		return points, nil
	}
	return points, profile
}

// plannedGeometry is start followed by every routed leg's geometry.
func plannedGeometry(start model.Location, waypoints []model.Location, legs []model.Leg) ([]model.Location, [][]model.Location) {
	planned, paths, _ := plannedGeometryProfiles(start, waypoints, legs)
	return planned, paths
}

func plannedGeometryProfiles(start model.Location, waypoints []model.Location, legs []model.Leg) ([]model.Location, [][]model.Location, [][]pathEdge) {
	planned := []model.Location{start}
	paths := make([][]model.Location, len(waypoints))
	profiles := make([][]pathEdge, len(waypoints))
	from := start
	for i, to := range waypoints {
		paths[i], profiles[i] = legGeometryProfile(from, to, legs[i])
		planned = append(planned, paths[i]...)
		from = to
	}
	return planned, paths, profiles
}

// startLeg begins driving a leg from the car's (synced) base location.
func (c *car) startLeg(distance, endAt int64, path []model.Location, profile []pathEdge) {
	c.legRemaining, c.legEndAt, c.legPath = distance, endAt, path
	c.legProfile = profile
	if len(profile) != len(path) {
		c.legProfile = nil
	}
	if n := len(c.trail); n == 0 || c.trail[n-1] != c.baseLocation {
		c.trail = append(c.trail, c.baseLocation) // a turn point when rerouting mid-leg
		c.trailProfile = append(c.trailProfile, pathEdge{})
	}
}

func (c *car) class() int {
	if c.seatsInUse > 0 {
		return classOnTrip
	}
	if len(c.stops) > 0 && c.stops[0].Type == model.Pickup {
		return classEnRoute
	}
	return classIdle
}

func (c *car) state() string {
	switch {
	case c.offline || !c.online:
		return model.StateOffline
	case c.goingOffline:
		return model.StateGoingOffline
	case c.seatsInUse > 0:
		return model.StateOnTrip
	case len(c.stops) > 0 && c.stops[0].Type == model.Pickup:
		return model.StateEnRoute
	case len(c.stops) > 0:
		return model.StateOnTrip
	case c.phase == phaseRepositioning:
		return model.StateRepositioning
	}
	return model.StateIdle
}

// sync commits the car's movement and time up to now.
func (s *Simulator) sync(c *car) {
	location, odometer, passed, rest, passedProfile, restProfile := s.traverseProfile(c)
	class := c.class()
	c.classMeters[class] += odometer - c.baseOdometer
	c.classSeconds[class] += s.now - c.accountedAt
	c.accountedAt = s.now
	if c.phase == phaseDriving || c.phase == phaseRepositioning {
		c.legRemaining -= odometer - c.baseOdometer
		before := len(c.trail)
		c.trail = append(c.trail, passed...)
		if c.legProfile != nil && passedProfile != nil {
			c.trailProfile = append(c.trailProfile, passedProfile...)
		} else if len(passed) > 0 {
			c.trailProfileKnown = false
		}
		_ = before
		c.legPath = rest
		if c.legProfile != nil {
			c.legProfile = restProfile
			if len(restProfile) != len(rest) {
				c.legProfile = nil
			}
		}
	}
	c.baseLocation, c.baseAt, c.baseOdometer = location, s.now, odometer
}

func (s *Simulator) dwell(t model.StopType) int64 {
	if t == model.Pickup {
		return s.settings.PickupDwellSeconds
	}
	return s.settings.DropoffDwellSeconds
}

// keepsActiveLeg reports whether a synced car is driving toward a first stop
// that the new plan leaves unchanged, so the rest of that leg stays valid.
func (s *Simulator) keepsActiveLeg(c *car, newStops []planStop) bool {
	return c.phase == phaseDriving && len(c.stops) > 0 && len(newStops) > 0 &&
		model.StopKey(newStops[0].Stop) == model.StopKey(c.stops[0].Stop) &&
		newStops[0].location == c.stops[0].location
}

// replan installs new stops on a synced car, routing from its current location
// (or from the stop it is dwelling at, which stays first, or from the first
// stop it is driving toward when the new plan keeps that stop first).
func (s *Simulator) replan(c *car, stops []model.Stop) ([]model.Location, error) {
	if c.phase == phaseRepositioning {
		c.phase = phaseNone // any plan change ends a reposition where the car is
	}
	newStops := make([]planStop, len(stops))
	for i, stop := range stops {
		r := s.requests[stop.RequestID]
		newStops[i] = planStop{Stop: stop, location: s.stopLocation(r, stop), seats: r.seats}
	}
	start := c.baseLocation
	routed := newStops
	clock := s.now
	keepActiveLeg := false
	if c.phase == phaseDwelling {
		newStops[0] = c.stops[0]
		start, routed, clock = newStops[0].location, newStops[1:], c.dwellEndAt
	} else if s.keepsActiveLeg(c, newStops) {
		// Mid-leg with an unchanged first stop: the car keeps driving the
		// active leg it is on. Re-routing from the interpolated position
		// would replace the leg's road travel time with one measured from a
		// point placed by distance fraction, which ignores road speeds.
		keepActiveLeg = true
		newStops[0] = c.stops[0]
		start, routed, clock = newStops[0].location, newStops[1:], c.legEndAt+s.dwell(newStops[0].Type)
	}
	waypoints := make([]model.Location, len(routed))
	for i, stop := range routed {
		waypoints[i] = stop.location
	}
	legs, err := s.route(start, waypoints)
	if err != nil {
		return nil, err
	}
	planned, paths, profiles := plannedGeometryProfiles(start, waypoints, legs)
	if keepActiveLeg {
		// The planned route starts where the car is and follows the rest of
		// the active leg to its first stop.
		remaining := append([]model.Location{c.baseLocation}, c.legPath...)
		if len(c.legPath) == 0 {
			remaining = append(remaining, newStops[0].location)
		}
		if remaining[len(remaining)-1] == planned[0] {
			planned = append(remaining, planned[1:]...)
		} else {
			planned = append(remaining, planned...)
		}
	}
	for i := range routed {
		routed[i].legDistance, routed[i].legDuration = legs[i].DistanceMeters, legs[i].DurationSeconds
		routed[i].path = paths[i]
		routed[i].profile = profiles[i]
		clock += legs[i].DurationSeconds
		routed[i].etaAt = clock
		clock += s.dwell(routed[i].Type)
	}
	c.stops = newStops
	c.version++
	if len(newStops) == 0 {
		c.phase, c.planID = phaseNone, ""
	} else {
		c.planCount++
		c.planID = fmt.Sprintf("%s_plan_%d", c.input.SupplyID, c.planCount)
	}
	if c.phase != phaseDwelling && !keepActiveLeg && len(newStops) > 0 {
		c.phase = phaseDriving
		c.startLeg(newStops[0].legDistance, s.now+newStops[0].legDuration, newStops[0].path, newStops[0].profile)
	}
	s.schedule(c)
	return planned, nil
}

func (s *Simulator) schedule(c *car) {
	switch c.phase {
	case phaseDriving:
		priority := priorityPickup
		if c.stops[0].Type == model.Dropoff {
			priority = priorityDropoff
		}
		s.push(&event{at: c.legEndAt, priority: priority, id: c.input.SupplyID, kind: eventArrive, version: c.version})
	case phaseDwelling:
		priority := priorityPickup
		if c.stops[0].Type == model.Dropoff {
			priority = priorityDropoff
		}
		s.push(&event{at: c.dwellEndAt, priority: priority, id: c.input.SupplyID, kind: eventDwellDone, version: c.version})
	}
}

func (s *Simulator) arrive(c *car) {
	s.sync(c)
	stop := c.stops[0]
	c.baseLocation = stop.location
	c.phase, c.dwellEndAt, c.legRemaining = phaseDwelling, s.now+s.dwell(stop.Type), 0
	r := s.requests[stop.RequestID]
	if stop.Type == model.Pickup {
		at := s.now
		if r.driverArrivedAt == nil {
			r.driverArrivedAt = &at
		}
		r.status = model.StatusDriverArrived
		s.log(c, "arrived_pickup", stop.RequestID, nil)
	} else {
		r.odometerAtDropoff = c.baseOdometer
		s.log(c, "arrived_dropoff", stop.RequestID, nil)
	}
	if c.dwellEndAt == s.now {
		s.finishStop(c)
		return
	}
	c.version++
	s.schedule(c)
}

func (s *Simulator) finishStop(c *car) {
	s.sync(c)
	stop := c.stops[0]
	c.stops = c.stops[1:]
	r := s.requests[stop.RequestID]
	at := s.now
	c.actions = append(c.actions, stop.Stop)
	if r.status == model.StatusCanceled {
		if stop.Type == model.Pickup {
			// Canceled before boarding; seats unchanged.
		} else if c.aboard[stop.RequestID] > 0 {
			delete(c.aboard, stop.RequestID)
			c.seatsInUse -= stop.seats
		}
		c.version++
		if len(c.stops) > 0 {
			next := c.stops[0]
			c.phase = phaseDriving
			c.startLeg(next.legDistance, s.now+next.legDuration, next.path, next.profile)
			s.schedule(c)
			return
		}
		c.phase, c.planID = phaseNone, ""
		s.becameEmpty(c)
		return
	}
	if stop.Type == model.Pickup {
		c.aboard[stop.RequestID] = stop.seats
		c.seatsInUse += stop.seats
		for id := range c.aboard {
			if other := s.requests[id]; len(c.aboard)-1 > other.maxCoRiders {
				other.maxCoRiders = len(c.aboard) - 1
			}
		}
		if r.pickupAt == nil {
			r.pickupAt, r.odometerAtPickup = &at, c.baseOdometer
		}
		if r.handoffDroppedAt != nil {
			r.totalHandoffWaitSeconds += at - *r.handoffDroppedAt
			r.handoffDroppedAt = nil
		}
		r.handoffLocation, r.handoffDeadline = nil, nil
		r.status = model.StatusOnTrip
		r.legOdometerAtPickup = c.baseOdometer
		start := stop.location
		r.legs = append(r.legs, tripLeg{supplyID: c.input.SupplyID, start: start, pickupAt: &at})
		s.log(c, "pickup", stop.RequestID, nil)
	} else if s.isHandoffDropoff(r, stop.Stop) {
		delete(c.aboard, stop.RequestID)
		c.seatsInUse -= stop.seats
		loc := stop.location
		r.handoffLocation, r.handoffDroppedAt = &loc, &at
		r.handoffCount++
		r.status, r.supplyID = model.StatusWaitingForHandoff, ""
		r.assignedAt, r.etaAtAssignment = nil, nil
		if len(r.legs) > 0 {
			leg := &r.legs[len(r.legs)-1]
			leg.end, leg.dropoffAt = stop.location, &at
			leg.distanceMeters = c.baseOdometer - r.legOdometerAtPickup
			leg.durationSeconds = at - *leg.pickupAt
		}
		if limit := s.settings.MaxHandoffWaitSeconds; limit != nil {
			deadline := at + *limit
			r.handoffDeadline = &deadline
			s.push(&event{at: deadline, priority: priorityCancellation, id: r.input.RequestID, kind: eventHandoffDeadline})
		}
		s.log(c, "dropoff", stop.RequestID, nil)
		// v1: install onward only after the handoff dropoff, via a matcher call now
		// that the rider is waiting_for_handoff (no deferred/opaque pending plans).
		s.match(model.TriggerBatchTick)
	} else {
		delete(c.aboard, stop.RequestID)
		c.seatsInUse -= stop.seats
		r.dropoffAt, r.status = &at, model.StatusCompleted
		s.resolvedRequests++
		r.odometerAtDropoff = c.baseOdometer
		r.ridepoolType = ridepoolType(c.actions[r.actionIndexAtAssign:], stop.RequestID)
		if len(r.legs) > 0 {
			leg := &r.legs[len(r.legs)-1]
			leg.end, leg.dropoffAt = stop.location, &at
			leg.distanceMeters = c.baseOdometer - r.legOdometerAtPickup
			leg.durationSeconds = at - *leg.pickupAt
		}
		c.served++
		s.log(c, "dropoff", stop.RequestID, nil)
	}
	c.version++
	if len(c.stops) > 0 {
		next := c.stops[0]
		c.phase = phaseDriving
		c.startLeg(next.legDistance, s.now+next.legDuration, next.path, next.profile)
		s.schedule(c)
		return
	}
	c.phase, c.planID = phaseNone, ""
	s.becameEmpty(c)
}

func (s *Simulator) becameEmpty(c *car) {
	if c.goingOffline {
		s.goOffline(c)
	} else {
		s.log(c, "idle", "", nil)
		s.reposition(c)
	}
}

// driverState is the driver behavior's view of a synced car.
func (s *Simulator) driverState(c *car) model.DriverState {
	location, _ := s.position(c)
	state := model.DriverState{Now: s.now, SupplyID: c.input.SupplyID, State: c.state(), Location: location,
		OnlineLocation: c.input.OnlineLocation, OnlineAt: c.input.OnlineAt, OfflineAt: c.input.OfflineAt,
		NumAvailableSeats: c.capacity, SeatsInUse: c.seatsInUse}
	for _, stop := range c.stops {
		state.Plan = append(state.Plan, model.Waypoint{RequestID: stop.RequestID, Type: stop.Type, Location: stop.location, EtaAt: stop.etaAt, NumRequestedSeats: stop.seats})
	}
	return state
}

// reposition asks the driver behavior where an idle, synced car should go
// and, if it names somewhere else, starts driving there.
func (s *Simulator) reposition(c *car) {
	if !c.online || c.offline || c.goingOffline || len(c.stops) > 0 {
		return
	}
	target := s.behavior.OnIdle(s.driverState(c))
	if target == nil || *target == c.baseLocation {
		return
	}
	s.startReposition(c, *target)
}

// startReposition routes a synced car with an empty plan from where it is to
// target and starts driving there, for the driver behavior's on_idle and for
// matcher repositions alike. A car already repositioning is redirected from
// its current position. If the router fails, the car logs
// reposition_rejected and keeps its previous state (standing still, or its
// earlier reposition).
func (s *Simulator) startReposition(c *car, target model.Location) {
	legs, err := s.route(c.baseLocation, []model.Location{target})
	if err != nil {
		s.log(c, "reposition_rejected", "", nil)
		return
	}
	c.phase, c.repositionTarget = phaseRepositioning, target
	planned, paths := plannedGeometry(c.baseLocation, []model.Location{target}, legs)
	_, repositionProfiles := legGeometryProfile(c.baseLocation, target, legs[0])
	c.startLeg(legs[0].DistanceMeters, s.now+legs[0].DurationSeconds, paths[0], repositionProfiles)
	c.version++
	s.push(&event{at: c.legEndAt, priority: priorityDropoff, id: c.input.SupplyID, kind: eventArrive, version: c.version})
	s.activity++
	s.log(c, "reposition_started", "", planned)
}

func (s *Simulator) arriveReposition(c *car) {
	s.sync(c)
	c.baseLocation = c.repositionTarget
	c.phase, c.legRemaining = phaseNone, 0
	c.version++
	s.log(c, "reposition_arrived", "", nil)
	s.reposition(c)
}

func (s *Simulator) goOffline(c *car) {
	s.sync(c)
	at := s.now
	c.offline, c.goingOffline, c.offlineAt, c.phase = true, false, &at, phaseNone
	c.version++
	s.log(c, "offline", "", nil)
}

func ridepoolType(actions []model.Stop, requestID string) string {
	numbers := map[string]int{requestID: 0}
	next := 1
	out := ""
	for _, a := range actions {
		n, ok := numbers[a.RequestID]
		if !ok {
			n = next
			numbers[a.RequestID] = n
			next++
		}
		letter := "p"
		if a.Type == model.Dropoff {
			letter = "d"
		}
		out += fmt.Sprintf("%s%d", letter, n)
	}
	return out
}

func (s *Simulator) cancel(r *request, reason string) {
	at := s.now
	previous := r.status
	supplyID := r.supplyID
	r.status, r.canceledAt, r.cancelReason = model.StatusCanceled, &at, reason
	s.resolvedRequests++
	r.handoffDeadline = nil
	r.handoffLocation = nil
	r.supplyID = ""
	if previous != model.StatusAssigned && previous != model.StatusDriverArrived && previous != model.StatusWaitingForHandoff {
		return
	}
	if supplyID == "" {
		return
	}
	c := s.cars[supplyID]
	s.sync(c)
	var remaining []model.Stop
	for _, stop := range c.stops {
		if stop.RequestID != r.input.RequestID {
			remaining = append(remaining, stop.Stop)
			continue
		}
		// Never strip an aboard rider's dropoff (pooled handoff / later leg).
		if stop.Type == model.Dropoff && c.aboard[stop.RequestID] > 0 {
			remaining = append(remaining, stop.Stop)
			continue
		}
		// Drop the pending onward pickup and any non-aboard dropoff for this request.
	}
	if c.phase == phaseDwelling && len(c.stops) > 0 && c.stops[0].RequestID == r.input.RequestID {
		c.phase = phaseNone // the car leaves from the stop it was dwelling at
	}
	planned, err := s.replan(c, remaining)
	s.log(c, "stop_removed", r.input.RequestID, nil)
	if err != nil {
		return
	}
	if len(remaining) == 0 {
		s.becameEmpty(c)
	} else {
		s.log(c, "plan_updated", "", planned)
	}
}
