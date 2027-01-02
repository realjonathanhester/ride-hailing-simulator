// Package model holds the shared records and hook interfaces from docs/spec.md.
package model

// Location is a WGS84 point in signed decimal degrees.
type Location struct {
	Lat float64 `json:"lat"`
	Lng float64 `json:"lng"`
}

// Settings is the resolved settings object with defaults filled in.
type Settings struct {
	MaxRequestToAssignmentSeconds *int64  `json:"max_request_to_assignment_seconds"`
	MaxRequestToPickupSeconds     *int64  `json:"max_request_to_pickup_seconds"`
	PoolingEnabled                bool    `json:"pooling_enabled"`
	ReassignmentEnabled           bool    `json:"reassignment_enabled"`
	BatchMatchingIntervalSeconds  *int64  `json:"batch_matching_interval_seconds"`
	PickupDwellSeconds            int64   `json:"pickup_dwell_seconds"`
	DropoffDwellSeconds           int64   `json:"dropoff_dwell_seconds"`
	DefaultNumRequestedSeats      int     `json:"default_num_requested_seats"`
	DefaultNumAvailableSeats      int     `json:"default_num_available_seats"`
	AverageSpeedMetersPerSecond   float64 `json:"average_speed_meters_per_second"`
	// StopWhenRequestsResolved ends the simulation as soon as every request
	// has arrived and is completed or canceled; cars still online then go
	// offline at that time. The TOML reader defaults it to true. False keeps
	// running until the event queue drains (the old behavior).
	StopWhenRequestsResolved bool `json:"stop_when_requests_resolved"`

	MatchingHook string `json:"matching_hook"`
	// DriverBehaviorHook names the driver behavior plugin. Empty means the
	// default "simple" plugin; it is left out of the settings JSON so runs with
	// the default keep the settings hash they had before the plugin existed.
	DriverBehaviorHook string `json:"driver_behavior_hook,omitempty"`
	RoutingHook        string `json:"routing_hook"`
	// MaxCandidateCars is the [matching] max_candidate_cars limit: how many
	// cars, closest by straight-line distance to the pickup, the matcher
	// prices per request in each candidate set. Zero means no limit; it is
	// left out of the settings JSON then so existing settings hashes don't
	// change.
	MaxCandidateCars int `json:"max_candidate_cars,omitempty"`
	// HandoffsEnabled turns on generic mid-trip handoff primitives: optional
	// stop locations, waiting_for_handoff, batch validation and trip_legs
	// output. False (the default) is left out of the settings JSON so existing
	// settings hashes stay the same.
	HandoffsEnabled bool `json:"handoffs_enabled,omitempty"`
	// MaxHandoffWaitSeconds is an optional deadline from each handoff dropoff
	// until the next actual pickup (covering waiting_for_handoff and the
	// assigned / driver_arrived onward states). Nil means off.
	MaxHandoffWaitSeconds *int64 `json:"max_handoff_wait_seconds,omitempty"`
	// MaxRiderPathRatio is an optional transfer-matcher path-ratio cap recorded
	// in run metadata. Zero is left out of the settings JSON.
	MaxRiderPathRatio float64 `json:"max_rider_path_ratio,omitempty"`
	// MaxInsertionEvaluations is an optional per-Match TOTAL insertion-evaluation
	// budget for the transfer matcher (greedy + transfer + onward), recorded in
	// run metadata. Zero is left out. One evaluation is one candidate scoring
	// operation including its path-distance measurement.
	MaxInsertionEvaluations int `json:"max_insertion_evaluations,omitempty"`
	// TransfersEnabled is an experiment-only switch for experiments/transfermatcher.
	// Nil defaults to true when the transfer matcher runs. False keeps built-in
	// greedy ordinary assignments even with handoffs_enabled, while still allowing
	// onward rematch for waiting_for_handoff riders. Recorded when non-nil.
	TransfersEnabled *bool `json:"transfers_enabled,omitempty"`
	// Timezone is an optional IANA zone name for showing simulated times as
	// local wall-clock times. It never affects the simulation; it is left out
	// of the settings JSON when empty so existing settings hashes don't change.
	Timezone string `json:"timezone,omitempty"`
	// Router describes the road data behind a non-default router (for
	// example OSRM's version and map extract). It is left nil for the
	// straight-line router so existing settings hashes don't change.
	Router *RouterMetadata `json:"router,omitempty"`
	OSRM   OSRMSettings    `json:"-"`
	IO     IOSettings      `json:"-"`
	// MatchingConfigPath is the optional [hooks] matching_config file. Like
	// the other I/O paths it is left out of the settings JSON, so it never
	// changes settings_sha256.
	MatchingConfigPath string `json:"-"`
}

// OSRMSettings holds the [osrm] options of the osrm routing hook.
type OSRMSettings struct {
	URL                 string
	Profile             string
	CachePath           string
	DatasetMetadataPath string
	DatasetName         string
	DatasetDate         string
	DatasetSHA256       string
}

// RouterMetadata identifies the routing engine and road data of a run. It
// is written to run_metadata inside the settings JSON.
type RouterMetadata struct {
	Name          string `json:"name"`
	Profile       string `json:"profile,omitempty"`
	EngineVersion string `json:"engine_version,omitempty"`
	DatasetName   string `json:"dataset_name,omitempty"`
	DatasetDate   string `json:"dataset_date,omitempty"`
	DatasetSHA256 string `json:"dataset_sha256,omitempty"`
}

// IOSettings names the reader and writer plugins and their options.
type IOSettings struct {
	Reader          string
	Writer          string
	RequestsPath    string
	SupplyPath      string
	OutputDirectory string
}

// Request is one ride request input record.
type Request struct {
	RequestID                     string
	RequestedAt                   int64
	Origin                        Location
	Destination                   Location
	NumRequestedSeats             *int
	MaxRequestToAssignmentSeconds *int64
	MaxRequestToPickupSeconds     *int64
}

// Supply is one car input record.
type Supply struct {
	SupplyID          string
	OnlineAt          int64
	OnlineLocation    Location
	OfflineAt         *int64
	NumAvailableSeats *int
}

// Segment is a piece of a leg driven at constant speed, unless it carries
// per-edge road speeds.
type Segment struct {
	Polyline        []Location
	DistanceMeters  int64
	DurationSeconds int64
	// EdgeSeconds and EdgeMeters, when set, are the road duration and
	// distance of each edge between consecutive Polyline points, one entry
	// per edge (len(Polyline)-1). They let a router report that the speed
	// varies along the segment. Empty means constant speed along it.
	EdgeSeconds []float64
	EdgeMeters  []float64
}

// Leg connects two consecutive stops.
type Leg struct {
	Segments        []Segment
	DistanceMeters  int64
	DurationSeconds int64
}

// Router is the routing hook.
type Router interface {
	Route(start Location, waypoints []Location, departAt int64) ([]Leg, error)
}

// LegEstimator is an optional Router extension. Estimate returns the same
// leg durations and distances Route would, but may leave out polylines, so a
// matcher can price candidate plans cheaply. Routers that don't implement it
// are called through Route.
type LegEstimator interface {
	Estimate(start Location, waypoints []Location, departAt int64) ([]Leg, error)
}

// LegPrefetcher is an optional Router extension. Prefetch is a hint that the
// caller is about to ask for legs from each source to each destination, so a
// router can fetch them in one many-to-many request. It must not change any
// result Route or Estimate returns.
type LegPrefetcher interface {
	Prefetch(sources, destinations []Location, departAt int64) error
}

// RouterMetadataProvider is an optional Router extension that describes the
// router for run_metadata.
type RouterMetadataProvider interface {
	RouterMetadata() *RouterMetadata
}

// StopType is pickup or dropoff.
type StopType string

const (
	Pickup  StopType = "pickup"
	Dropoff StopType = "dropoff"
)

// Stop is what the matcher sends: an ordered stop with no route data.
// Location is optional. When nil, the simulator resolves pickup to the
// request origin and dropoff to the destination (byte-identical to runs
// that never set it). An explicit dropoff location that differs from the
// destination is a handoff; an explicit pickup of a waiting_for_handoff
// rider must match that rider's current handoff location.
type Stop struct {
	RequestID string    `json:"request_id"`
	Type      StopType  `json:"type"`
	Location  *Location `json:"location,omitempty"`
}

// StopKey is the identity of a stop in a plan: request and type, ignoring
// any explicit location override.
func StopKey(s Stop) Stop {
	return Stop{RequestID: s.RequestID, Type: s.Type}
}

// SameStop reports whether two matcher stops are equal, comparing location
// by value when set.
func SameStop(a, b Stop) bool {
	if a.RequestID != b.RequestID || a.Type != b.Type {
		return false
	}
	return SameLocation(a.Location, b.Location)
}

// SameLocation compares optional locations by value.
func SameLocation(a, b *Location) bool {
	if a == nil || b == nil {
		return a == b
	}
	return *a == *b
}

// Waypoint is a stop in a supply's current plan, with its ETA.
type Waypoint struct {
	RequestID         string   `json:"request_id"`
	Type              StopType `json:"type"`
	Location          Location `json:"location"`
	EtaAt             int64    `json:"eta_at"`
	NumRequestedSeats int      `json:"num_requested_seats"`
}

// SupplyView is the matcher's view of one online supply.
type SupplyView struct {
	SupplyID          string
	Location          Location
	State             string
	NumAvailableSeats int
	SeatsInUse        int
	Plan              []Waypoint
	// RepositionTarget is where the car is driving while State is
	// repositioning, whether its driver behavior or a matcher chose it. Nil
	// in every other state. Read-only for matchers.
	RepositionTarget *Location
	// OfflineAt is the supply input's offline_at, nil when it has none.
	// Read-only for matchers.
	OfflineAt *int64
}

// RequestView is the matcher's view of one open request.
type RequestView struct {
	RequestID         string
	RequestedAt       int64
	Origin            Location
	Destination       Location
	NumRequestedSeats int
	Status            string
	SupplyID          string
	AssignedAt        *int64
	CancelAt          *int64
	// HandoffLocation is set when status is waiting_for_handoff: the place
	// the rider was dropped and must be picked up again.
	HandoffLocation *Location
	// RealizedAboardDistanceMeters is the sum of completed trip-leg distances
	// so far. After the first handoff dropoff it is the exact O→…→H driven.
	// Read-only for matchers; zero when no leg has completed yet.
	RealizedAboardDistanceMeters int64
}

// MatchInput is everything the matcher sees on one call.
type MatchInput struct {
	Now     int64
	Trigger string
	// TriggerSupplyID is the car that just came online when Trigger is
	// supply_online, and empty for every other trigger. Matchers that do not
	// need it ignore it.
	TriggerSupplyID string
	Settings        Settings
	Supplies        []SupplyView  // sorted by supply_id
	Requests        []RequestView // sorted by request_id
	Router          Router
}

// PlanChange replaces one supply's plan, or sends a car with an empty plan
// somewhere with no request attached.
type PlanChange struct {
	SupplyID string
	Plan     []Stop
	// Reposition, when set, asks a car whose plan is empty (idle or already
	// repositioning) to drive to this location. Plan must then be empty. Nil,
	// as every matcher that doesn't reposition leaves it, changes nothing.
	// See docs/spec.md, Matcher repositioning.
	Reposition *Location
}

// Matcher is the matching hook.
type Matcher interface {
	Match(input MatchInput) []PlanChange
}

// MatcherInitializer is an optional Matcher extension. The runner calls Init
// once, after inputs are loaded and the simulator is built, immediately
// before the run. Matchers that don't implement it are unchanged.
type MatcherInitializer interface {
	Init(init MatchInit) error
}

// MatchInit is what a MatcherInitializer receives.
type MatchInit struct {
	// Settings are the resolved core settings, with flag path overrides
	// applied and Router metadata filled in when the router provides it.
	Settings Settings
	// Config is the raw contents of the [hooks] matching_config file. Nil or
	// empty means the matcher's defaults.
	Config     []byte
	Simulation SimulationInfo
}

// SimulationInfo describes the inputs of the run about to start.
type SimulationInfo struct {
	// StartAt is the first requested_at; run_metadata.simulation_start_at.
	StartAt int64
	// HorizonAt is the largest requested_at, online_at or offline_at.
	HorizonAt int64
	// DurationSeconds is HorizonAt - StartAt, the planned span. The realized
	// simulation_end_at is unknown until the run finishes.
	DurationSeconds int64
	// Bounds is the axis-aligned box around every request origin and
	// destination and every supply online location.
	Bounds          Bounds
	RequestCount    int
	SupplyCount     int
	OutputDirectory string
}

// Bounds is an axis-aligned box in degrees.
type Bounds struct{ Min, Max Location }

// MatcherReporter is an optional Matcher extension. The runner calls Summary
// once after a successful run, after the core CSVs are written. It is not
// called when the run fails.
type MatcherReporter interface {
	Summary() (MatcherSummary, error)
}

// MatcherSummary is what a MatcherReporter returns.
type MatcherSummary struct {
	// ConfigSHA256 is the SHA-256 of the matcher's resolved config as
	// canonical JSON. When non-empty the runner adds the optional
	// matcher_config_sha256 column to run_metadata.csv.
	ConfigSHA256 string
	// Fields are recorded in matcher_summary.json.
	Fields map[string]string
	// Files are extra artifacts written to the output directory.
	Files []MatcherFile
}

// MatcherFile is an extra output file. Name must be a plain file name.
type MatcherFile struct {
	Name string
	Data []byte
}

// Triggers.
const (
	TriggerRequest       = "request"
	TriggerSupplyOnline  = "supply_online"
	TriggerSupplyOffline = "supply_offline"
	TriggerBatchTick     = "batch_tick"
)

// Request statuses.
const (
	StatusRequested         = "requested"
	StatusAssigned          = "assigned"
	StatusDriverArrived     = "driver_arrived"
	StatusOnTrip            = "on_trip"
	StatusWaitingForHandoff = "waiting_for_handoff"
	StatusCompleted         = "completed"
	StatusCanceled          = "canceled"
)

// Supply states.
const (
	StateOffline      = "offline"
	StateIdle         = "idle"
	StateEnRoute      = "en_route"
	StateOnTrip       = "on_trip"
	StateGoingOffline = "going_offline"
	// StateRepositioning is an empty-plan car driving to a target its driver
	// behavior chose. It is assignable and counts as idle time and distance.
	StateRepositioning = "repositioning"
)

// DriverState is what a driver behavior sees about one car at one moment.
type DriverState struct {
	Now               int64
	SupplyID          string
	State             string
	Location          Location // current, interpolated position
	OnlineLocation    Location // online_lat and online_lng from the supply input
	OnlineAt          int64
	OfflineAt         *int64
	NumAvailableSeats int
	SeatsInUse        int
	Plan              []Waypoint // current plan with ETAs
}

// DriverBehavior is the driver behavior hook. It decides what a driver does
// on their own, outside the matcher's plans. Implementations must be
// deterministic: the same inputs give the same answers.
type DriverBehavior interface {
	// OnAssignmentOffered is called before a matcher plan change that adds at
	// least one new pickup is applied. Returning false declines the whole
	// change; the car keeps its previous plan and logs plan_declined.
	OnAssignmentOffered(car DriverState, plan []Stop) bool
	// OnIdle is called whenever the car's plan becomes empty while it is
	// online and not going offline (after a dropoff, a cancellation, an
	// unassignment, or arriving at a reposition target). A non-nil result
	// starts a reposition to that location; nil stays put.
	OnIdle(car DriverState) *Location
}

// RepositionResponder is an optional DriverBehavior extension. Plugins that
// don't implement it accept every matcher reposition.
type RepositionResponder interface {
	// OnRepositionOffered is called before a valid matcher reposition is
	// applied. Returning target accepts it; nil or the car's current location
	// declines it (the car logs plan_declined and keeps doing what it was
	// doing); any other location overrides it, and the car drives there
	// instead.
	OnRepositionOffered(car DriverState, target Location) *Location
}

// SettingsReader returns validated settings.
type SettingsReader interface {
	ReadSettings() (Settings, error)
}

// RequestReader yields ride requests.
type RequestReader interface {
	ReadRequests() ([]Request, error)
}

// SupplyReader yields supply records.
type SupplyReader interface {
	ReadSupply() ([]Supply, error)
}

// OutputWriter writes one output stream.
type OutputWriter interface {
	Open(columns []string) error
	Write(values []string) error
	Close() error
}
