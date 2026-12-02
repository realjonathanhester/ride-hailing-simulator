package dispatch

import "github.com/realjonathanhester/ride-hailing-simulator/model"

// CandidateKind says how a candidate serves its request.
type CandidateKind string

const (
	KindOpen            CandidateKind = "open"
	KindForwardDispatch CandidateKind = "forward_dispatch"
	KindNone            CandidateKind = "none" // decision rows only: no car chosen
)

// Tier is the fidelity of a plan estimate.
type Tier int

const (
	TierBound    Tier = 0 // haversine / lower_bound_speed; admissible, free
	TierEstimate Tier = 1 // haversine x detour / estimate_speed; free, not admissible
	TierLeg      Tier = 2 // router legs for the new pieces only (v1: 1 element)
	TierPlan     Tier = 3 // whole changed plan (pooling; unused in v1)
)

// Candidate is one way to serve the request. v1 has one request and one
// car plan.
type Candidate struct {
	Kind     CandidateKind
	Requests []string
	Plans    []CarPlan
	Bound    PlanEstimate  // tier 0
	Estimate *PlanEstimate // best fidelity reached so far
	Fidelity Tier

	current   bool // the request's current car (free exact J from its plan)
	move      bool // M = 1: the request leaves its current car
	boundCost float64
	cost      float64 // J of Estimate
	skipped   bool    // not exacted under the stopping rule
}

// CarPlan is the plan change a candidate makes to one car.
type CarPlan struct {
	SupplyID      string
	Before, After []model.Stop // After is what PlanChange carries
	AvailableAt   int64
	AvailableFrom model.Location
	Insert        *Insertion // nil in v1: append at the end
}

// Insertion places a request inside an existing plan (pooling, later).
type Insertion struct {
	RequestID                 string
	PickupIndex, DropoffIndex int
}

// PlanEstimate is the marginal effect of a plan, After minus Before.
type PlanEstimate struct {
	WaitSeconds, DeadheadSeconds, DeadheadMeters int64
	OtherRiderDelaySeconds                       int64 // 0 in v1
	Exact                                        bool
}

// SupplyContext is the free local supply picture at a pickup.
type SupplyContext struct {
	OpenSupply, Demand, Ratio float64
	DriverCostPerHour         float64 // effective, after supply scaling
}

// CostModel turns a plan estimate into dollars.
type CostModel interface {
	Cost(c Candidate, e PlanEstimate, s SupplyContext) float64
}

// TwoRateCost is the v1 cost model: rider wait and other-rider delay at the
// rider value, deadhead at the supply-scaled driver rate, plus hysteresis
// when the request moves away from its current car.
type TwoRateCost struct {
	RiderValuePerHour, DriverCostPerHour float64
	ReassignmentHysteresisDollars        float64
}

// Cost implements CostModel. The DriverCostPerHour field is the reference
// rate; the effective rate comes from the supply context.
func (m TwoRateCost) Cost(c Candidate, e PlanEstimate, s SupplyContext) float64 {
	wait, deadhead := m.parts(e, s)
	j := wait + deadhead + m.RiderValuePerHour*float64(e.OtherRiderDelaySeconds)/3600
	if c.move {
		j += m.ReassignmentHysteresisDollars
	}
	return j
}

// parts returns the wait and deadhead dollars of an estimate.
func (m TwoRateCost) parts(e PlanEstimate, s SupplyContext) (wait, deadhead float64) {
	return m.RiderValuePerHour * float64(e.WaitSeconds) / 3600, s.DriverCostPerHour * float64(e.DeadheadSeconds) / 3600
}
