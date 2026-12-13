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
	// maxAbsLat is the largest |latitude| added and minLng, maxLng the
	// longitude range (valid when points > 0); the ring search uses them.
	maxAbsLat, minLng, maxLng float64
	points                    int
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
	g.extend(l)
}

// extend records a point for the ring search's latitude and longitude range.
func (g *grid) extend(l model.Location) {
	if lat := math.Abs(l.Lat); lat > g.maxAbsLat {
		g.maxAbsLat = lat
	}
	if g.points == 0 || l.Lng < g.minLng {
		g.minLng = l.Lng
	}
	if g.points == 0 || l.Lng > g.maxLng {
		g.maxLng = l.Lng
	}
	g.points++
}

// ringLowerBound is a lower bound, in meters, on the HaversineMeters
// distance from a point in the center cell to any point k or more rings out
// (Chebyshev cell distance), where cosMin is the cosine of the largest
// |latitude| of either point. It assumes the two longitudes differ by at
// most 180 degrees (ringCells checks this), and it never decreases with k.
//
// Two points whose cells are k apart in y differ by more than (k-1)*cell
// meters of latitude*metersPerDegree, and the great-circle distance is at
// least R*|dLat|. Cells k apart in x differ by more than
// dLng = (k-1)*cell/(R*cosLat) radians of longitude (and by at most pi), and
// the haversine term is at least cosMin^2*sin^2(dLng/2), so the distance is
// at least 2*R*cosMin*sin(dLng/2); when dLng >= pi no such point exists. The
// result is shrunk by a relative 1e-9 and 2 meters to absorb floating-point
// error in the cell keys, the distance and its rounding to whole meters.
func (g *grid) ringLowerBound(k int64, cosMin float64) float64 {
	gap := float64(k-1) * g.cell
	if gap <= 0 {
		return math.Inf(-1)
	}
	longitude := math.Inf(1)
	if dLng := gap / (routing.EarthRadiusMeters * g.cosLat); dLng < math.Pi {
		longitude = 2 * routing.EarthRadiusMeters * cosMin * math.Sin(dLng/2)
	}
	return math.Min(longitude, gap)*(1-1e-9) - 2
}

// rings calls visit with the indexes in each non-empty cell, ring by ring
// outward from the cell of p, and stops before the first ring whose every
// point is provably more than bound() meters from p; see ringCells.
func (g *grid) rings(p model.Location, bound func() int64, visit func(indexes []int)) {
	g.ringCells(p, len(g.cells),
		func(k [2]int64) bool { _, ok := g.cells[k]; return ok },
		func(yield func([2]int64)) {
			for k := range g.cells {
				yield(k)
			}
		},
		bound, func(k [2]int64) { visit(g.cells[k]) })
}

// ringCells calls visit for non-empty cells (has reports which), ring by
// ring outward from the cell of p, and stops before the first ring whose
// every point is provably more than bound() meters from p (strictly, after
// rounding to whole meters). bound is read before each ring, so it can
// shrink as visit finds points. Every non-empty cell holding a point within
// bound() of p is visited, once; others may be too. When looking up the
// rings left would cost more than walking the non-empty cells not yet
// visited (all lists them), it walks those instead, skipping cells the
// bound rules out.
func (g *grid) ringCells(p model.Location, cells int, has func([2]int64) bool, all func(yield func([2]int64)), bound func() int64, visit func([2]int64)) {
	if cells == 0 {
		return
	}
	if math.Max(g.maxLng, p.Lng)-math.Min(g.minLng, p.Lng) > 180 {
		all(visit) // longitudes may wrap around: no ring bound, visit every cell
		return
	}
	center := g.key(p)
	cosMin := math.Cos(math.Max(g.maxAbsLat, math.Abs(p.Lat)) * math.Pi / 180)
	// last is the outermost ring the starting bound allows (capped).
	last := int64(1)
	for limit := float64(bound()); last < 1<<20 && g.ringLowerBound(last+1, cosMin) <= limit; last++ {
	}
	left := int64(cells)
	for k := int64(0); left > 0 && k <= last; k++ {
		if g.ringLowerBound(k, cosMin) > float64(bound()) {
			return
		}
		inner := 2*k - 1
		if k == 0 {
			inner = 0
		}
		if lookups := (2*last+1)*(2*last+1) - inner*inner; lookups > 2*left {
			all(func(key [2]int64) {
				dx, dy := key[0]-center[0], key[1]-center[1]
				ring := max(dx, -dx, dy, -dy)
				if ring >= k && g.ringLowerBound(ring, cosMin) <= float64(bound()) {
					visit(key)
				}
			})
			return
		}
		for dx := -k; dx <= k; dx++ {
			step := int64(1)
			if dx != -k && dx != k {
				step = 2 * k // interior columns: only the top and bottom cells
			}
			for dy := -k; dy <= k; dy += step {
				if key := [2]int64{center[0] + dx, center[1] + dy}; has(key) {
					left--
					visit(key)
				}
				if k == 0 {
					break
				}
			}
		}
	}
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
	history []arrival // in arrival order; reposition sums over it in this order
	cycle   *cycle
	// records parallels history; pending holds records not yet bucketed.
	// buckets holds every bucketed record by grid cell (in the cycle grids'
	// projection, bucketCell and bucketCosLat); records pruned from history
	// are marked dead and dropped from their bucket lazily.
	records      []*arrivalRecord
	pending      []*arrivalRecord
	buckets      map[[2]int64][]*arrivalRecord
	bucketed     int // records in buckets, dead ones included
	bucketCell   float64
	bucketCosLat float64
	bucketRange  grid // only the latitude and longitude range of bucketed records
}

// arrivalRecord is one history arrival with its latitude's cosine.
type arrivalRecord struct {
	arrival
	cosLat float64
	dead   bool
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
			a := arrival{r.RequestedAt, r.Origin}
			record := &arrivalRecord{arrival: a, cosLat: routing.CosLatitude(a.origin)}
			s.history = append(s.history, a)
			s.records = append(s.records, record)
			s.pending = append(s.pending, record)
		}
	}
	window := s.config.DemandHistorySeconds
	kept, keptRecords := s.history[:0], s.records[:0]
	for i, a := range s.history {
		if window > 0 && a.requestedAt > in.Now-window {
			kept = append(kept, a)
			keptRecords = append(keptRecords, s.records[i])
		} else {
			s.records[i].dead = true
		}
	}
	clear(s.records[len(keptRecords):])
	s.history, s.records = kept, keptRecords
}

// historyBuckets files pending records in the cycle grids' cells and
// returns the buckets. Dead records are dropped when more than half of the
// bucketed records are dead.
func (s *gridSupply) historyBuckets() *grid {
	reference := s.cycle.carGrid
	if s.buckets == nil || s.bucketCell != reference.cell || s.bucketCosLat != reference.cosLat || s.bucketed > 2*len(s.records)+1024 {
		s.buckets, s.bucketed, s.bucketRange = map[[2]int64][]*arrivalRecord{}, 0, grid{}
		s.bucketCell, s.bucketCosLat = reference.cell, reference.cosLat
		s.pending = append(s.pending[:0], s.records...)
	}
	g := &grid{cell: s.bucketCell, cosLat: s.bucketCosLat}
	for _, record := range s.pending {
		if record.dead {
			continue
		}
		k := g.key(record.origin)
		s.buckets[k] = append(s.buckets[k], record)
		s.bucketed++
		s.bucketRange.extend(record.origin)
	}
	clear(s.pending)
	s.pending = s.pending[:0]
	g.maxAbsLat, g.minLng, g.maxLng, g.points = s.bucketRange.maxAbsLat, s.bucketRange.minLng, s.bucketRange.maxLng, s.bucketRange.points
	return g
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
		// Arrivals are whole counts, so the order cells are visited in does
		// not change the sum.
		var arrivals float64
		cosAt := routing.CosLatitude(at)
		g := s.historyBuckets()
		has := func(k [2]int64) bool { _, ok := s.buckets[k]; return ok }
		all := func(yield func([2]int64)) {
			for k := range s.buckets {
				yield(k)
			}
		}
		g.ringCells(at, len(s.buckets), has, all, func() int64 { return radius }, func(k [2]int64) {
			bucket := s.buckets[k]
			live := bucket[:0]
			for _, record := range bucket {
				if record.dead {
					s.bucketed--
					continue
				}
				live = append(live, record)
				if record.requestedAt <= now && routing.HaversineMetersWithCosines(record.origin, at, record.cosLat, cosAt) <= radius {
					arrivals++
				}
			}
			clear(bucket[len(live):])
			if len(live) == 0 {
				delete(s.buckets, k)
			} else {
				s.buckets[k] = live
			}
		})
		demand += arrivals * float64(c.DemandHorizonSeconds) / float64(window)
	}
	ratio := supply / demand
	scale := c.SupplyScaleMax
	if ratio > 0 {
		scale = math.Min(math.Max(math.Pow(c.SupplyRatioReference/ratio, c.SupplyRatioExponent), c.SupplyScaleMin), c.SupplyScaleMax)
	}
	return SupplyContext{OpenSupply: supply, Demand: demand, Ratio: ratio, DriverCostPerHour: c.DriverCostPerHour * scale}
}
