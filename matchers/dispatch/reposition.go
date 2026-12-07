package dispatch

import (
	"crypto/sha256"
	"encoding/binary"
	"math"
	"sort"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
)

// Supply repositioning (docs/spec.md, Repositioning). When
// reposition_enabled is on, every Match call ends by sending idle cars from
// zones with spare supply toward zones short of it, using only requests the
// matcher has already seen (requested_at <= now).

// zoneKey is a reposition zone: a square cell of reposition_zone_meters.
type zoneKey [2]int64

// zoneStats is one zone's supply and demand in one call.
type zoneStats struct {
	supply, demand float64
	// originLat and originLng sum the demand origins, for the centroid target.
	originLat, originLng float64
	origins              int
	// latestRequestedAt is the latest requested_at counted in demand.
	latestRequestedAt int64
}

func (z *zoneStats) gap() float64 { return z.demand - z.supply }

// repositioner holds what repositioning remembers across calls.
type repositioner struct {
	config *Config
	// cosLat fixes the zone grid. It is set on the first call from the
	// lowest supply_id online then, never from requests, so the zones can't
	// depend on demand the matcher hasn't seen.
	cosLat    float64
	haveZones bool
	// idleSince is when each car was first seen standing idle, since it last
	// wasn't.
	idleSince map[string]int64
	// sent is the target of each car still repositioning on this matcher's
	// orders; endedAt is when such a reposition was last seen to have ended
	// (arrived, interrupted, declined or overridden), for the cooldown.
	sent    map[string]model.Location
	endedAt map[string]int64
	rows    []repositionRow
}

func newRepositioner(config *Config) *repositioner {
	return &repositioner{config: config, idleSince: map[string]int64{}, sent: map[string]model.Location{}, endedAt: map[string]int64{}}
}

// repositionRow is one reposition_decisions.csv row.
type repositionRow struct {
	decidedAt                                    int64
	trigger, supplyID                            string
	sourceZone, targetZone                       zoneKey
	target                                       model.Location
	sourceSupply, sourceDemand                   float64
	targetSupply, targetDemand                   float64
	travelSeconds                                int64
	valueDollars, costDollars, driverCostPerHour float64
	latestRequestedAt                            int64
}

func (r *repositioner) key(l model.Location) zoneKey {
	cell := float64(r.config.RepositionZoneMeters)
	return zoneKey{int64(math.Floor(l.Lng * metersPerDegree * r.cosLat / cell)), int64(math.Floor(l.Lat * metersPerDegree / cell))}
}

// compliant is the deterministic share of drivers who follow repositions:
// the first 8 bytes of SHA-256(supply_id), as a fraction of 2^64, below
// reposition_compliance.
func compliant(supplyID string, compliance float64) bool {
	if compliance >= 1 {
		return true
	}
	sum := sha256.Sum256([]byte(supplyID))
	return float64(binary.BigEndian.Uint64(sum[:8]))/math.Pow(2, 64) < compliance
}

// observe updates idle times and ends reposition orders the car no longer
// follows. It runs on every call, even before zones exist.
func (r *repositioner) observe(cy *cycle) {
	now := cy.in.Now
	for _, s := range cy.supplies {
		id := s.SupplyID
		if s.State == model.StateIdle && len(s.Plan) == 0 {
			if _, ok := r.idleSince[id]; !ok {
				r.idleSince[id] = now
			}
		} else {
			delete(r.idleSince, id)
		}
		if target, ok := r.sent[id]; ok && !(s.State == model.StateRepositioning && s.RepositionTarget != nil && *s.RepositionTarget == target) {
			delete(r.sent, id)
			r.endedAt[id] = now
		}
	}
	if !r.haveZones && len(cy.supplies) > 0 {
		r.cosLat = math.Max(math.Cos(cy.supplies[0].Location.Lat*math.Pi/180), 0.01)
		r.haveZones = true
	}
}

// zones counts supply and demand per zone after this call's assignments:
// open cars where they stand, repositioning cars at their target (inbound),
// busy cars freeing within supply_soon_seconds at their last dropoff
// (weighted by busy_soon_weight), requests still unassigned, and the
// trailing arrivals the supply model has seen scaled to the horizon.
func (r *repositioner) zones(cy *cycle) map[zoneKey]*zoneStats {
	c, now := r.config, cy.in.Now
	stats := map[zoneKey]*zoneStats{}
	at := func(l model.Location) *zoneStats {
		k := r.key(l)
		if stats[k] == nil {
			stats[k] = &zoneStats{latestRequestedAt: math.MinInt64}
		}
		return stats[k]
	}
	for _, s := range cy.supplies {
		switch {
		case cy.changed[s.SupplyID]:
			// Just given work this call: neither open nor freeing soon.
		case s.State == model.StateRepositioning && len(cy.work[s.SupplyID]) == 0 && s.RepositionTarget != nil:
			at(*s.RepositionTarget).supply++
		case s.State == model.StateIdle && len(cy.work[s.SupplyID]) == 0:
			at(s.Location).supply++
		default:
			if availableAt, from, ok := cy.availability(s); ok && availableAt-now <= c.SupplySoonSeconds {
				at(from).supply += c.BusySoonWeight
			}
		}
	}
	addDemand := func(origin model.Location, requestedAt int64, weight float64) {
		z := at(origin)
		z.demand += weight
		z.originLat += origin.Lat
		z.originLng += origin.Lng
		z.origins++
		z.latestRequestedAt = max(z.latestRequestedAt, requestedAt)
	}
	for _, req := range cy.requests {
		if cy.unassigned[req.RequestID] && req.RequestedAt <= now {
			addDemand(req.Origin, req.RequestedAt, 1)
		}
	}
	if window := c.DemandHistorySeconds; window > 0 {
		scale := float64(c.DemandHorizonSeconds) / float64(window)
		for _, a := range cy.matcher.supply.history {
			if a.requestedAt <= now {
				addDemand(a.origin, a.requestedAt, scale)
			}
		}
	}
	return stats
}

// clip01 limits a gap to [0, 1]: one car fills at most one missing car.
func clip01(v float64) float64 { return math.Min(math.Max(v, 0), 1) }

// reposition returns reposition changes for idle cars this call left alone.
// A car assigned, moved or unassigned in this call is never repositioned.
func (r *repositioner) reposition(cy *cycle) []model.PlanChange {
	r.observe(cy)
	c, now := r.config, cy.in.Now
	if !r.haveZones {
		return nil
	}
	stats := r.zones(cy)
	keys := make([]zoneKey, 0, len(stats))
	for k := range stats {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool {
		if keys[i][0] != keys[j][0] {
			return keys[i][0] < keys[j][0]
		}
		return keys[i][1] < keys[j][1]
	})
	perSecond := c.RiderValuePerHour / 3600
	var changes []model.PlanChange
	for _, s := range cy.supplies {
		id := s.SupplyID
		if cy.changed[id] || s.State != model.StateIdle || len(cy.work[id]) > 0 || !compliant(id, c.RepositionCompliance) {
			continue
		}
		if since, ok := r.idleSince[id]; !ok || now-since < c.RepositionMinIdleSeconds {
			continue
		}
		if ended, ok := r.endedAt[id]; ok && now-ended < c.RepositionCooldownSeconds {
			continue
		}
		sourceKey := r.key(s.Location)
		source := stats[sourceKey]
		// Leaving makes the source one car shorter.
		loss := c.RepositionWaitSavedSeconds * clip01(source.gap()+1)
		var best *repositionRow
		var bestNet, bestGap, bestMeters float64
		driverCost := -1.0
		for _, k := range keys {
			z := stats[k]
			if k == sourceKey || z.origins == 0 || z.gap() < c.RepositionMinGapRequests {
				continue
			}
			target := model.Location{Lat: z.originLat / float64(z.origins), Lng: z.originLng / float64(z.origins)}
			meters := float64(routing.HaversineMeters(s.Location, target))
			if meters > float64(c.RepositionMaxMeters) {
				continue
			}
			travel := int64(math.Ceil(meters * c.EstimateDetourFactor / c.EstimateSpeedMetersPerSecond))
			if travel > c.RepositionMaxSeconds {
				continue
			}
			if s.OfflineAt != nil && now+travel > *s.OfflineAt-c.RepositionOfflineBufferSeconds {
				continue
			}
			if driverCost < 0 {
				driverCost = cy.matcher.supply.Context(s.Location, now).DriverCostPerHour
			}
			value := perSecond * (c.RepositionWaitSavedSeconds*clip01(z.gap()) - loss)
			cost := driverCost * float64(travel) / 3600
			net := value - cost
			if net <= c.RepositionHysteresisDollars {
				continue
			}
			if best == nil || net > bestNet || (net == bestNet && (z.gap() > bestGap || (z.gap() == bestGap && meters < bestMeters))) {
				best = &repositionRow{decidedAt: now, trigger: cy.in.Trigger, supplyID: id, sourceZone: sourceKey, targetZone: k, target: target,
					sourceSupply: source.supply, sourceDemand: source.demand, targetSupply: z.supply, targetDemand: z.demand,
					travelSeconds: travel, valueDollars: value, costDollars: cost, driverCostPerHour: driverCost,
					latestRequestedAt: max(z.latestRequestedAt, source.latestRequestedAt)}
				bestNet, bestGap, bestMeters = net, z.gap(), meters
			}
		}
		if best == nil {
			continue
		}
		target := best.target
		changes = append(changes, model.PlanChange{SupplyID: id, Reposition: &target})
		r.sent[id] = target
		r.rows = append(r.rows, *best)
		source.supply--
		stats[best.targetZone].supply++
	}
	return changes
}
