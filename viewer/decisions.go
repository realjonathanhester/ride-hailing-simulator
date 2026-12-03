package viewer

import (
	"sort"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// CurrentDropoff is a dropoff stop of a rider already aboard that the car
// serves before it reaches a new request's pickup.
type CurrentDropoff struct {
	RequestID string  `json:"request_id"`
	Lat       float64 `json:"lat"`
	Lng       float64 `json:"lng"`
	EtaAt     int64   `json:"eta_at"`
}

// currentDropoffs lists, in plan order, the dropoff stops that come before
// requestID's pickup and belong to riders already aboard: riders whose own
// pickup is not in the plan. It is empty when the car goes straight to the
// pickup, and for a request that is not in the plan.
func currentDropoffs(plan []PlanStop, requestID string) []CurrentDropoff {
	stops := []CurrentDropoff{}
	picksUp := map[string]bool{}
	for _, stop := range plan {
		if stop.Type == "pickup" {
			picksUp[stop.RequestID] = true
		}
	}
	for _, stop := range plan {
		if stop.RequestID == requestID && stop.Type == "pickup" {
			return stops
		}
		if stop.Type == "dropoff" && !picksUp[stop.RequestID] {
			stops = append(stops, CurrentDropoff{RequestID: stop.RequestID, Lat: stop.Lat, Lng: stop.Lng, EtaAt: stop.EtaAt})
		}
	}
	return []CurrentDropoff{}
}

// Decision is one matching decision: a car given a request it did not have in
// its plan before. See docs/tooling_spec.md section 5.
type Decision struct {
	Index     int    `json:"index"` // 1-based position in the time-ordered list
	At        int64  `json:"at"`
	SupplyID  string `json:"supply_id"`
	RequestID string `json:"request_id"`
	// Car is where the car was when the plan was updated.
	Car     *model.Location `json:"car,omitempty"`
	Pickup  model.Location  `json:"pickup"`
	Dropoff model.Location  `json:"dropoff"`
	// ForwardDispatch is true when the car had riders aboard and serves their
	// dropoffs (CurrentDropoffs) before this request's pickup.
	ForwardDispatch bool             `json:"forward_dispatch"`
	CurrentDropoffs []CurrentDropoff `json:"current_dropoffs"`
	// ReassignedFrom is the car that held the request before, when this
	// decision moves it from one car to another.
	ReassignedFrom string `json:"reassigned_from,omitempty"`
}

// Decisions lists every matching decision of the run in time order.
func (r *Run) Decisions() []Decision {
	r.decisionsOnce.Do(func() { r.decisionList = r.buildDecisions() })
	return r.decisionList
}

// buildDecisions walks the supply event log in time order. A plan_updated row
// lists the car's whole remaining plan, so each request in it that was not in
// the car's previous plan is one decision. A request leaves a car's plan when
// it is dropped off or removed (stop_removed), so handing it back to the same
// car later is a new decision.
func (r *Run) buildDecisions() []Decision {
	order := make([]int, len(r.Events))
	for i := range order {
		order[i] = i
	}
	sort.SliceStable(order, func(a, b int) bool {
		x, _ := integer(r.Events[order[a]], "at")
		y, _ := integer(r.Events[order[b]], "at")
		return x < y
	})
	inPlan := map[string]map[string]bool{} // supply_id -> request_ids in its plan
	lastCar := map[string]string{}         // request_id -> car of its latest decision
	decisions := []Decision{}
	for _, i := range order {
		event := r.Events[i]
		car := event["supply_id"]
		switch event["action"] {
		case "stop_removed", "dropoff":
			delete(inPlan[car], event["request_id"])
		case "plan_updated":
			plan := parsePlan(event["plan"])
			next := map[string]bool{}
			for _, stop := range plan {
				next[stop.RequestID] = true
			}
			for _, stop := range plan {
				if !next[stop.RequestID] || inPlan[car][stop.RequestID] {
					continue
				}
				next[stop.RequestID] = false // one decision per request, even with two stops
				d := Decision{At: mustInteger(event, "at"), SupplyID: car, RequestID: stop.RequestID, Car: location(event)}
				for _, s := range plan {
					if s.RequestID != stop.RequestID {
						continue
					}
					if s.Type == "pickup" {
						d.Pickup = model.Location{Lat: s.Lat, Lng: s.Lng}
					} else {
						d.Dropoff = model.Location{Lat: s.Lat, Lng: s.Lng}
					}
				}
				d.CurrentDropoffs = currentDropoffs(plan, stop.RequestID)
				d.ForwardDispatch = len(d.CurrentDropoffs) > 0
				if previous := lastCar[stop.RequestID]; previous != "" && previous != car {
					d.ReassignedFrom = previous
				}
				lastCar[stop.RequestID] = car
				decisions = append(decisions, d)
			}
			// Remember the whole plan, including requests that were already in it.
			remembered := map[string]bool{}
			for _, stop := range plan {
				remembered[stop.RequestID] = true
			}
			inPlan[car] = remembered
		}
	}
	for i := range decisions {
		decisions[i].Index = i + 1
	}
	return decisions
}

func mustInteger(row Row, field string) int64 {
	v, _ := integer(row, field)
	return v
}
