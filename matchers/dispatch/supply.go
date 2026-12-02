package dispatch

import (
	"math"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
)

// SupplyModel gives the free local supply context at a pickup.
type SupplyModel interface {
	Observe(in model.MatchInput)
	Context(at model.Location, now int64) SupplyContext
}

const metersPerDegree = math.Pi * routing.EarthRadiusMeters / 180

// grid is a spatial index of points in square cells. near returns a superset
// of the points within a radius; callers filter by haversine.
type grid struct {
	cell   float64
	cosLat float64
	cells  map[[2]int64][]int
}

func newGrid(cellMeters int64, referenceLat float64) *grid {
	return &grid{cell: float64(cellMeters), cosLat: math.Max(math.Cos(referenceLat*math.Pi/180), 0.01), cells: map[[2]int64][]int{}}
}

func (g *grid) key(l model.Location) [2]int64 {
	return [2]int64{int64(math.Floor(l.Lng * metersPerDegree * g.cosLat / g.cell)), int64(math.Floor(l.Lat * metersPerDegree / g.cell))}
}

func (g *grid) add(l model.Location, index int) {
	k := g.key(l)
	g.cells[k] = append(g.cells[k], index)
}

// near returns the indexes in every cell a circle of radius meters can touch.
// One extra ring covers the longitude scale differing from the reference
// latitude inside a city.
func (g *grid) near(l model.Location, radiusMeters int64) []int {
	rings := int64(math.Ceil(float64(radiusMeters)/g.cell)) + 1
	center := g.key(l)
	var out []int
	if (2*rings+1)*(2*rings+1) > int64(len(g.cells))*4 {
		for _, indexes := range g.cells { // sparse grid: scanning every cell is cheaper
			out = append(out, indexes...)
		}
		return out
	}
	for dx := -rings; dx <= rings; dx++ {
		for dy := -rings; dy <= rings; dy++ {
			out = append(out, g.cells[[2]int64{center[0] + dx, center[1] + dy}]...)
		}
	}
	return out
}

type arrival struct {
	requestedAt int64
	origin      model.Location
}

// gridSupply is the v1 SupplyModel. It reads the cycle's working state, so
// cars and requests taken earlier in the cycle no longer count.
type gridSupply struct {
	config  *Config
	seen    map[string]bool
	history []arrival
	cycle   *cycle
}

func newGridSupply(config *Config) *gridSupply {
	return &gridSupply{config: config, seen: map[string]bool{}}
}

// Observe records newly seen requests by requested_at and drops arrivals
// older than demand_history_seconds.
func (s *gridSupply) Observe(in model.MatchInput) {
	for _, r := range in.Requests {
		if !s.seen[r.RequestID] {
			s.seen[r.RequestID] = true
			s.history = append(s.history, arrival{r.RequestedAt, r.Origin})
		}
	}
	window := s.config.DemandHistorySeconds
	kept := s.history[:0]
	for _, a := range s.history {
		if window > 0 && a.requestedAt > in.Now-window {
			kept = append(kept, a)
		}
	}
	s.history = kept
}

// Context implements SupplyModel; see docs/spec.md, Supply-aware driver cost.
func (s *gridSupply) Context(at model.Location, now int64) SupplyContext {
	c, cy := s.config, s.cycle
	radius := c.SupplyRadiusMeters
	var open, soon float64
	for _, i := range cy.carGrid.near(at, radius) {
		car := cy.supplies[i]
		if cy.isOpen(car) && routing.HaversineMeters(car.Location, at) <= radius {
			open++
		}
	}
	for _, i := range cy.availabilityGrid.near(at, radius) {
		car := cy.supplies[i]
		availableAt, from, ok := cy.availability(car)
		if ok && availableAt-now <= c.SupplySoonSeconds && routing.HaversineMeters(from, at) <= radius {
			soon++
		}
	}
	supply := open + c.BusySoonWeight*soon
	var waiting float64
	for _, i := range cy.requestGrid.near(at, radius) {
		r := cy.requests[i]
		if cy.unassigned[r.RequestID] && routing.HaversineMeters(r.Origin, at) <= radius {
			waiting++
		}
	}
	demand := math.Max(waiting, 1)
	if window := c.DemandHistorySeconds; window > 0 {
		var arrivals float64
		for _, a := range s.history {
			if a.requestedAt <= now && routing.HaversineMeters(a.origin, at) <= radius {
				arrivals++
			}
		}
		demand += arrivals * float64(c.DemandHorizonSeconds) / float64(window)
	}
	ratio := supply / demand
	scale := c.SupplyScaleMax
	if ratio > 0 {
		scale = math.Min(math.Max(math.Pow(c.SupplyRatioReference/ratio, c.SupplyRatioExponent), c.SupplyScaleMin), c.SupplyScaleMax)
	}
	return SupplyContext{OpenSupply: supply, Demand: demand, Ratio: ratio, DriverCostPerHour: c.DriverCostPerHour * scale}
}
