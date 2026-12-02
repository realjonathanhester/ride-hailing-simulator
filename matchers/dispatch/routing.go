package dispatch

import (
	"fmt"
	"math"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// LegPair is one origin to destination leg asked of the router: one element.
type LegPair struct{ From, To model.Location }

// LegCost is the router's answer for one element.
type LegCost struct {
	DurationSeconds int64
	DistanceMeters  int64
}

// MeteredRouter is how the matcher reaches the router. Every uncached
// element is charged; cached elements are free.
type MeteredRouter interface {
	Legs(pairs []LegPair, departAt int64) ([]LegCost, error)
}

// Ledger counts routing spend over the run. Elements are charged (uncached)
// elements, Requests are router calls, Charged is dollars.
type Ledger struct {
	Elements, Requests, CacheHits int64
	Charged                       float64
}

type cacheKey struct {
	fromLat, fromLng, toLat, toLng int64
	bucket                         int64
}

// meteredRouter wraps the run's model.Router with the cache and the ledger.
type meteredRouter struct {
	router model.Router
	config *Config
	cache  map[cacheKey]LegCost
	ledger Ledger
}

func newMeteredRouter(config *Config) *meteredRouter {
	return &meteredRouter{config: config, cache: map[cacheKey]LegCost{}}
}

func roundCoordinate(v float64) int64 { return int64(math.Round(v * 1e5)) }

func (m *meteredRouter) key(p LegPair, departAt int64) cacheKey {
	k := cacheKey{roundCoordinate(p.From.Lat), roundCoordinate(p.From.Lng), roundCoordinate(p.To.Lat), roundCoordinate(p.To.Lng), 0}
	if bucket := m.config.CacheTimeBucketSeconds; bucket > 0 {
		k.bucket = departAt / bucket
	}
	return k
}

// cached reports whether a leg is free.
func (m *meteredRouter) cached(p LegPair, departAt int64) bool {
	_, ok := m.cache[m.key(p, departAt)]
	return ok
}

// callCost is the dollar charge to fetch these legs now.
func (m *meteredRouter) callCost(pairs []LegPair, departAt int64) float64 {
	var elements int64
	for _, p := range pairs {
		if !m.cached(p, departAt) {
			elements++
		}
	}
	if elements == 0 {
		return 0
	}
	return float64(m.config.RoutingCallCost)*float64(elements) + m.config.RoutingRequestCost*float64(elements)
}

// Legs implements MeteredRouter. v1 asks one element per router call, using
// LegEstimator.Estimate when the router has it.
func (m *meteredRouter) Legs(pairs []LegPair, departAt int64) ([]LegCost, error) {
	out := make([]LegCost, len(pairs))
	for i, p := range pairs {
		k := m.key(p, departAt)
		if cost, ok := m.cache[k]; ok {
			m.ledger.CacheHits++
			out[i] = cost
			continue
		}
		legs, err := routeOne(m.router, p, departAt)
		if err != nil {
			return nil, err
		}
		m.ledger.Elements++
		m.ledger.Requests++
		m.ledger.Charged += float64(m.config.RoutingCallCost) + m.config.RoutingRequestCost
		m.cache[k] = legs
		out[i] = legs
	}
	return out, nil
}

// routeOne asks the router for one leg, outside the ledger and the cache.
func routeOne(router model.Router, p LegPair, departAt int64) (LegCost, error) {
	if router == nil {
		return LegCost{}, fmt.Errorf("dispatch: no router")
	}
	route := router.Route
	if estimator, ok := router.(model.LegEstimator); ok {
		route = estimator.Estimate
	}
	legs, err := route(p.From, []model.Location{p.To}, departAt)
	if err != nil {
		return LegCost{}, err
	}
	if len(legs) != 1 {
		return LegCost{}, fmt.Errorf("dispatch: router returned %d legs for one waypoint", len(legs))
	}
	return LegCost{DurationSeconds: legs[0].DurationSeconds, DistanceMeters: legs[0].DistanceMeters}, nil
}
