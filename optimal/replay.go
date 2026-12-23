package optimal

import (
	"fmt"
	"math"
	"sort"
)

// Stop is one served trip in a chain, with the times the replay computed.
type Stop struct {
	Request  int   `json:"request_index"`
	Arrival  int64 `json:"arrival_at"`
	Pickup   int64 `json:"pickup_at"`
	Wait     int64 `json:"wait_seconds"`
	Free     int64 `json:"free_at"` // after the trip and the dropoff dwell
	Approach Cost  `json:"-"`
	Trip     Cost  `json:"-"`
}

// Chain is the trips one shift serves, in order.
type Chain struct {
	Shift int   `json:"shift_index"`
	Trips []int `json:"trips"`
}

// Solution is a set of chains, at most one per shift.
type Solution struct {
	Chains []Chain `json:"chains"`
}

// Replay simulates one chain exactly as the model describes it: the car
// leaves for its next pickup as soon as it is free, never before online_at.
// It returns the stops, or an error naming the first broken rule.
func Replay(in *Instance, t *Travel, c Chain) ([]Stop, error) {
	if c.Shift < 0 || c.Shift >= len(in.Shifts) {
		return nil, fmt.Errorf("shift index %d out of range", c.Shift)
	}
	shift := in.Shifts[c.Shift]
	rules := in.Rules
	free := shift.Online
	previous := -1
	var stops []Stop
	seen := map[int]bool{}
	for position, j := range c.Trips {
		if j < 0 || j >= len(in.Requests) {
			return nil, fmt.Errorf("shift %s: request index %d out of range", shift.ID, j)
		}
		req := in.Requests[j]
		if seen[j] {
			return nil, fmt.Errorf("shift %s: request %s appears twice", shift.ID, req.ID)
		}
		seen[j] = true
		var approach Cost
		var err error
		if previous < 0 {
			approach, err = t.FromShift(c.Shift, j)
		} else {
			approach, err = t.FromPrevious(previous, j)
		}
		if err != nil {
			return nil, err
		}
		trip, err := t.Trip(j)
		if err != nil {
			return nil, err
		}
		if shift.HasEnd && req.Requested >= shift.Offline {
			return nil, fmt.Errorf("shift %s: request %s was requested at %d, not before offline_at %d (position %d)", shift.ID, req.ID, req.Requested, shift.Offline, position)
		}
		arrival := free + approach.Duration
		if arrival > req.Requested+rules.WaitCap-rules.PickupDwell {
			return nil, fmt.Errorf("shift %s: request %s is reached at %d, after the latest arrival %d for a wait of %d s (position %d)", shift.ID, req.ID, arrival, req.Requested+rules.WaitCap-rules.PickupDwell, rules.WaitCap, position)
		}
		pickup := max(arrival, req.Requested) + rules.PickupDwell
		wait := pickup - req.Requested
		if wait > rules.WaitCap {
			return nil, fmt.Errorf("shift %s: request %s has wait %d s, above the cap %d s", shift.ID, req.ID, wait, rules.WaitCap)
		}
		free = pickup + trip.Duration + rules.DropoffDwell
		stops = append(stops, Stop{Request: j, Arrival: arrival, Pickup: pickup, Wait: wait, Free: free, Approach: approach, Trip: trip})
		previous = j
	}
	return stops, nil
}

// Metrics are the summary numbers of one solution, defined as the
// simulator defines them in run_summary and supply_summary.
type Metrics struct {
	Requests         int     `json:"requests"`
	Completed        int     `json:"completed"`
	CompletionRate   float64 `json:"completion_rate"`
	MedianWait       int64   `json:"median_wait_seconds"`
	MeanWait         float64 `json:"mean_wait_seconds"`
	P90Wait          int64   `json:"p90_wait_seconds"`
	LongTrips        int     `json:"trips_with_wait_above_long_limit"`
	FleetUtilization float64 `json:"fleet_utilization"`
	DeadheadRatio    float64 `json:"deadhead_ratio"`
	OnTripSeconds    int64   `json:"on_trip_seconds"`
	OnlineSeconds    int64   `json:"online_seconds"`
	DeadheadMeters   int64   `json:"deadhead_meters"`
	OnTripMeters     int64   `json:"on_trip_meters"`
}

// Assignment is one row of the per-trip output.
type Assignment struct {
	Request string
	Shift   string
	Pickup  int64
	Wait    int64
	Long    bool
}

// NearestRank is the simulator's nearest-rank percentile of sorted values.
func NearestRank(sorted []int64, percentile float64) int64 {
	rank := int(math.Ceil(percentile * float64(len(sorted))))
	if rank < 1 {
		rank = 1
	}
	return sorted[rank-1]
}

// LongLimit is the largest number of completed trips with wait > LongWait
// that keeps the nearest-rank p90 at or below LongWait, for C completed trips:
// C - ceil(0.9 C).
func LongLimit(c int) int {
	return c - int(math.Ceil(0.9*float64(c)-1e-9))
}

// Evaluate replays every chain, checks that trips are not shared between
// chains and that each shift has at most one chain, and computes metrics.
func Evaluate(in *Instance, t *Travel, s Solution) (Metrics, []Assignment, error) {
	usedShift := map[int]bool{}
	usedRequest := map[int]bool{}
	var waits []int64
	var m Metrics
	var assignments []Assignment
	online := make([]int64, len(in.Shifts))
	onTrip := make([]int64, len(in.Shifts))
	served := make([]bool, len(in.Shifts))
	lastFree := make([]int64, len(in.Shifts))
	for _, c := range s.Chains {
		if c.Shift < 0 || c.Shift >= len(in.Shifts) {
			return m, nil, fmt.Errorf("shift index %d out of range", c.Shift)
		}
		if usedShift[c.Shift] {
			return m, nil, fmt.Errorf("shift %s has two chains", in.Shifts[c.Shift].ID)
		}
		usedShift[c.Shift] = true
		stops, err := Replay(in, t, c)
		if err != nil {
			return m, nil, err
		}
		for _, st := range stops {
			if usedRequest[st.Request] {
				return m, nil, fmt.Errorf("request %s is served by two chains", in.Requests[st.Request].ID)
			}
			usedRequest[st.Request] = true
			waits = append(waits, st.Wait)
			if st.Wait > in.Rules.LongWait {
				m.LongTrips++
			}
			onTrip[c.Shift] += st.Trip.Duration + in.Rules.DropoffDwell
			m.DeadheadMeters += st.Approach.Distance
			m.OnTripMeters += st.Trip.Distance
			lastFree[c.Shift] = st.Free
			served[c.Shift] = true
			assignments = append(assignments, Assignment{Request: in.Requests[st.Request].ID, Shift: in.Shifts[c.Shift].ID, Pickup: st.Pickup, Wait: st.Wait, Long: st.Wait > in.Rules.LongWait})
		}
	}
	for s := range in.Shifts {
		shift := in.Shifts[s]
		if !shift.HasEnd {
			return m, nil, fmt.Errorf("shift %s has no offline_at; fleet utilization needs one", shift.ID)
		}
		end := shift.Offline
		if served[s] && lastFree[s] > end {
			end = lastFree[s] // a car busy at offline_at goes offline when it becomes empty
		}
		online[s] = end - shift.Online
		m.OnlineSeconds += online[s]
		m.OnTripSeconds += onTrip[s]
	}
	m.Requests = len(in.Requests)
	m.Completed = len(waits)
	if m.Requests > 0 {
		m.CompletionRate = float64(m.Completed) / float64(m.Requests)
	}
	if len(waits) > 0 {
		sort.Slice(waits, func(i, j int) bool { return waits[i] < waits[j] })
		m.MedianWait = NearestRank(waits, 0.5)
		m.P90Wait = NearestRank(waits, 0.9)
		var sum int64
		for _, w := range waits {
			sum += w
		}
		m.MeanWait = float64(sum) / float64(len(waits))
	}
	if m.OnlineSeconds > 0 {
		m.FleetUtilization = float64(m.OnTripSeconds) / float64(m.OnlineSeconds)
	}
	if total := m.DeadheadMeters + m.OnTripMeters; total > 0 {
		m.DeadheadRatio = float64(m.DeadheadMeters) / float64(total)
	}
	sort.Slice(assignments, func(i, j int) bool { return assignments[i].Request < assignments[j].Request })
	return m, assignments, nil
}
