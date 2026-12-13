package dispatch

import (
	"fmt"
	"math"
	"math/rand"
	"sort"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/routing"
)

// candidateKey is what generate decides for one candidate.
type candidateKey struct {
	kind        CandidateKind
	supplyID    string
	availableAt int64
	from        model.Location
}

func keysOf(candidates []*Candidate) []candidateKey {
	var keys []candidateKey
	for _, c := range candidates {
		keys = append(keys, candidateKey{c.Kind, c.Plans[0].SupplyID, c.Plans[0].AvailableAt, c.Plans[0].AvailableFrom})
	}
	return keys
}

// referenceGenerate is generate before the ring search: collect every car
// in nearIndexes(location grid) within the radius, sort by distance then
// supply_id, and truncate. allCars uses every car instead of the grid's
// superset (pure brute force).
func referenceGenerate(cy *cycle, r model.RequestView, current string, allCars bool) []candidateKey {
	c := cy.config
	p := r.Origin
	type ranked struct {
		index    int
		distance int64
	}
	var open, busy []ranked
	usable := func(car model.SupplyView) bool {
		return car.SupplyID != current && car.NumAvailableSeats >= r.NumRequestedSeats
	}
	openNear, busyNear := cy.carGrid.near(p, c.CandidateRadiusMeters), cy.availabilityGrid.near(p, c.CandidateRadiusMeters)
	if allCars {
		openNear, busyNear = nil, nil
		for i := range cy.supplies {
			openNear, busyNear = append(openNear, i), append(busyNear, i)
		}
	}
	if current != "" && cy.reassignOnlyCar != "" {
		openNear, busyNear = nil, nil
		if i, ok := cy.supplyIndex(cy.reassignOnlyCar); ok {
			openNear, busyNear = []int{i}, []int{i}
		}
	}
	for _, i := range openNear {
		car := cy.supplies[i]
		if usable(car) && cy.isOpen(car) {
			if d := routing.HaversineMeters(car.Location, p); d <= c.CandidateRadiusMeters {
				open = append(open, ranked{i, d})
			}
		}
	}
	for _, i := range busyNear {
		car := cy.supplies[i]
		if !usable(car) {
			continue
		}
		if _, from, ok := cy.forwardEligible(car); ok {
			if d := routing.HaversineMeters(from, p); d <= c.CandidateRadiusMeters {
				busy = append(busy, ranked{i, d})
			}
		}
	}
	var out []candidateKey
	for _, set := range []struct {
		cars  []ranked
		limit int
		kind  CandidateKind
	}{{open, c.OpenCandidateLimit, KindOpen}, {busy, c.BusyCandidateLimit, KindForwardDispatch}} {
		sort.Slice(set.cars, func(i, j int) bool {
			if set.cars[i].distance != set.cars[j].distance {
				return set.cars[i].distance < set.cars[j].distance
			}
			return cy.supplies[set.cars[i].index].SupplyID < cy.supplies[set.cars[j].index].SupplyID
		})
		if len(set.cars) > set.limit {
			set.cars = set.cars[:set.limit]
		}
		for _, entry := range set.cars {
			car := cy.supplies[entry.index]
			availableAt, from := cy.in.Now, car.Location
			if set.kind == KindForwardDispatch {
				availableAt, from, _ = cy.forwardEligible(car)
			}
			out = append(out, candidateKey{set.kind, car.SupplyID, availableAt, from})
		}
	}
	return out
}

// randomWorld is a fleet and open requests scattered around a center, with
// many cars sharing exact locations (distance ties) and busy cars whose
// dropoff is far from where they are now.
func randomWorld(random *rand.Rand, center model.Location, spreadMeters float64, cars, requests int) model.MatchInput {
	cosLat := math.Cos(center.Lat * math.Pi / 180)
	point := func() model.Location {
		dy, dx := (random.Float64()*2-1)*spreadMeters, (random.Float64()*2-1)*spreadMeters
		l := model.Location{Lat: center.Lat + dy/metersPerDegree, Lng: center.Lng + dx/(metersPerDegree*cosLat)}
		if l.Lng > 180 { // wrap around the antimeridian
			l.Lng -= 360
		}
		return l
	}
	var shared []model.Location
	for i := 0; i < 8; i++ {
		shared = append(shared, point())
	}
	place := func() model.Location {
		if random.Intn(4) == 0 {
			return shared[random.Intn(len(shared))]
		}
		return point()
	}
	now := int64(1_000_000)
	in := model.MatchInput{Now: now, Trigger: model.TriggerRequest, Settings: testSettings()}
	in.Settings.DropoffDwellSeconds = 30
	for _, n := range random.Perm(cars) {
		id := fmt.Sprintf("car_%05d", n)
		seats := 1 + random.Intn(4)
		switch random.Intn(4) {
		case 0:
			car := idleCar(id, place())
			car.NumAvailableSeats = seats
			in.Supplies = append(in.Supplies, car)
		case 1:
			car := idleCar(id, place())
			car.State, car.NumAvailableSeats = model.StateRepositioning, seats
			in.Supplies = append(in.Supplies, car)
		case 2:
			car := onTripCar(id, place(), "rider_"+id, place(), now+int64(random.Intn(1200))-100)
			car.NumAvailableSeats = seats
			in.Supplies = append(in.Supplies, car)
		default:
			car := enRouteCar(id, place(), "rider_"+id, place(), now+60, place(), now+int64(random.Intn(1500)))
			car.NumAvailableSeats = seats
			in.Supplies = append(in.Supplies, car)
		}
	}
	for n := 0; n < requests; n++ {
		r := openRequest(fmt.Sprintf("request_%05d", n), place(), place(), now-int64(random.Intn(600)))
		r.NumRequestedSeats = 1 + random.Intn(3)
		in.Requests = append(in.Requests, r)
	}
	return in
}

func newTestCycle(config Config, in model.MatchInput, bounds bool) *cycle {
	m := New()
	m.setup(config)
	if bounds && len(in.Supplies) > 0 {
		m.info.Bounds = model.Bounds{Min: in.Supplies[0].Location, Max: in.Supplies[0].Location}
		for _, s := range in.Supplies {
			l := s.Location
			m.info.Bounds.Min.Lat, m.info.Bounds.Max.Lat = math.Min(m.info.Bounds.Min.Lat, l.Lat), math.Max(m.info.Bounds.Max.Lat, l.Lat)
		}
	}
	cy := m.newCycle(in)
	m.supply.cycle = cy
	return cy
}

// TestRingSearchMatchesCollectSortTruncate compares generate with the
// collect-sort-truncate it replaced, and with brute force over every car,
// over random fleets: dense and sparse grids, ties, small and large limits
// and radii, latitudes from the equator to 80 degrees, and cars taken or
// changed earlier in the cycle.
func TestRingSearchMatchesCollectSortTruncate(t *testing.T) {
	random := rand.New(rand.NewSource(7))
	type world struct {
		center               model.Location
		spread               float64
		cars, requests       int
		openLimit, busyLimit int
		radius, cell         int64
		bounds               bool
		realistic            bool // the old grid superset is valid here
	}
	worlds := []world{
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 20000, 3000, 60, 12, 6, 15000, 500, true, true},
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 3000, 1500, 60, 12, 6, 15000, 500, true, true},
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 40000, 200, 60, 12, 6, 15000, 500, true, true},
		{model.Location{Lat: 37.7749, Lng: -122.4194}, 8000, 800, 60, 3, 2, 2000, 250, false, true},
		{model.Location{Lat: 37.7749, Lng: -122.4194}, 8000, 800, 60, 40, 30, 50000, 500, true, true},
		{model.Location{Lat: 37.7749, Lng: -122.4194}, 8000, 800, 60, 0, 6, 15000, 500, true, true},
		{model.Location{Lat: 0.001, Lng: 0.001}, 10000, 800, 60, 12, 6, 15000, 500, true, true},
		{model.Location{Lat: 60, Lng: 10}, 15000, 800, 60, 12, 6, 15000, 500, true, false},
		{model.Location{Lat: 80, Lng: 15}, 15000, 800, 60, 12, 6, 15000, 500, false, false},
		{model.Location{Lat: -45, Lng: 170}, 6000, 30, 30, 12, 6, 15000, 500, true, false},
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 5000, 3000, 60, 1, 1, 0, 500, true, true},
		{model.Location{Lat: -17, Lng: 179.95}, 15000, 800, 60, 12, 6, 15000, 500, true, false}, // across the antimeridian
	}
	for w, spec := range worlds {
		for trial := 0; trial < 3; trial++ {
			in := randomWorld(random, spec.center, spec.spread, spec.cars, spec.requests)
			config := DefaultConfig()
			config.OpenCandidateLimit, config.BusyCandidateLimit = spec.openLimit, spec.busyLimit
			config.CandidateRadiusMeters, config.GridCellMeters = spec.radius, spec.cell
			cy := newTestCycle(config, in, spec.bounds)
			// Cars taken or changed earlier in the cycle stay in the grids
			// but are no longer eligible.
			for _, s := range cy.supplies {
				switch random.Intn(10) {
				case 0:
					cy.changed[s.SupplyID] = true
				case 1:
					cy.work[s.SupplyID] = []model.Stop{{RequestID: "taken", Type: model.Pickup}}
				}
			}
			for _, r := range cy.requests {
				current := ""
				if random.Intn(5) == 0 {
					current = cy.supplies[random.Intn(len(cy.supplies))].SupplyID
				}
				var got []candidateKey
				for _, c := range keysOf(cy.generate(r, current)) {
					if c.supplyID != current || current == "" {
						got = append(got, c)
					}
				}
				want := referenceGenerate(cy, r, current, true)
				if fmt.Sprint(got) != fmt.Sprint(want) {
					t.Fatalf("world %d trial %d request %s: ring search\n%v\nbrute force\n%v", w, trial, r.RequestID, got, want)
				}
				if spec.realistic {
					if old := referenceGenerate(cy, r, current, false); fmt.Sprint(got) != fmt.Sprint(old) {
						t.Fatalf("world %d trial %d request %s: ring search\n%v\ncollect-sort-truncate\n%v", w, trial, r.RequestID, got, old)
					}
				}
			}
		}
	}
}

// TestRingSearchUsesBusyCarAvailabilityCell checks a busy car filed in the
// availability grid at its dropoff, in a different cell from where it is
// now: it is found from the dropoff, and its current position does not
// count.
func TestRingSearchUsesBusyCarAvailabilityCell(t *testing.T) {
	center := model.Location{Lat: 30.2672, Lng: -97.7431}
	at := func(northMeters float64) model.Location {
		return model.Location{Lat: center.Lat + northMeters/metersPerDegree, Lng: center.Lng}
	}
	now := int64(1_000_000)
	in := model.MatchInput{Now: now, Trigger: model.TriggerRequest, Settings: testSettings()}
	in.Supplies = []model.SupplyView{
		// Now next to the pickup, but frees up 6 km north.
		onTripCar("busy_near_now_far_later", at(50), "rider_a", at(6000), now+120),
		// Now 6 km south, but frees up 300 m from the pickup.
		onTripCar("busy_far_now_near_later", at(-6000), "rider_b", at(300), now+120),
	}
	pickup := openRequest("pickup", at(0), at(2000), now)
	in.Requests = []model.RequestView{pickup}
	config := DefaultConfig()
	config.BusyCandidateLimit = 1
	cy := newTestCycle(config, in, true)
	i, _ := cy.supplyIndex("busy_far_now_near_later")
	car := cy.supplies[i]
	if cy.carGrid.key(car.Location) == cy.availabilityGrid.key(at(300)) {
		t.Fatal("test setup: the car's position and dropoff share a cell")
	}
	got := keysOf(cy.generate(pickup, ""))
	want := []candidateKey{{KindForwardDispatch, "busy_far_now_near_later", now + 120 + in.Settings.DropoffDwellSeconds, at(300)}}
	if fmt.Sprint(got) != fmt.Sprint(want) {
		t.Fatalf("got %v, want %v", got, want)
	}
	if brute := referenceGenerate(cy, pickup, "", true); fmt.Sprint(got) != fmt.Sprint(brute) {
		t.Fatalf("got %v, brute force %v", got, brute)
	}
	// With the radius below the far car's dropoff distance but above its
	// current one, only the dropoff counts, so nothing is found.
	cy.config.CandidateRadiusMeters = 200
	if got := keysOf(cy.generate(pickup, "")); len(got) != 0 {
		t.Fatalf("radius 200 m: got %v, want nothing", got)
	}
}

// referenceContext is gridSupply.Context before history bucketing: every
// arrival in the window is checked with HaversineMeters.
func referenceContext(s *gridSupply, at model.Location, now int64) SupplyContext {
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

// TestBucketedHistoryMatchesFullScan compares Context with the full
// history scan it replaced across many Observe calls, cycles and radii,
// including arrivals requested after now and pickups outside the history.
func TestBucketedHistoryMatchesFullScan(t *testing.T) {
	random := rand.New(rand.NewSource(11))
	for n, spec := range []struct {
		center model.Location
		spread float64
		radius int64
		window int64
	}{
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 15000, 1500, 900},
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 2000, 1500, 900},
		{model.Location{Lat: 37.7749, Lng: -122.4194}, 30000, 5000, 900},
		{model.Location{Lat: 70, Lng: 20}, 10000, 1500, 900},
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 10000, 0, 900},
		{model.Location{Lat: 30.2672, Lng: -97.7431}, 10000, 1500, 60}, // most arrivals expire: buckets get rebuilt
		{model.Location{Lat: -17, Lng: 179.99}, 10000, 1500, 900},      // across the antimeridian
	} {
		config := DefaultConfig()
		config.SupplyRadiusMeters, config.DemandHistorySeconds = spec.radius, spec.window
		m := New()
		m.setup(config)
		if n > 0 {
			// Fixed bounds keep the grid projection from cycle to cycle, so
			// buckets are kept and updated; without them (n = 0) the
			// reference latitude is the first car's and buckets are rebuilt.
			m.info.Bounds = model.Bounds{Min: spec.center, Max: spec.center}
		}
		now := int64(1_000_000)
		for call := 0; call < 60; call++ {
			now += int64(random.Intn(120))
			in := randomWorld(random, spec.center, spec.spread, 200, 80)
			in.Now = now
			for i := range in.Requests {
				in.Requests[i].RequestID = fmt.Sprintf("request_%d_%d", call, i)
				in.Requests[i].RequestedAt = now - int64(random.Intn(1200)) + 60 // some after now
			}
			cy := m.newCycle(in)
			m.supply.Observe(in)
			m.supply.cycle = cy
			for q := 0; q < 50; q++ {
				at := in.Requests[random.Intn(len(in.Requests))].Origin
				if q%5 == 0 {
					at = model.Location{Lat: at.Lat + 0.2, Lng: at.Lng} // far from everything
				}
				if got, want := m.supply.Context(at, now), referenceContext(m.supply, at, now); got != want {
					t.Fatalf("call %d query %d at %+v: bucketed %+v, full scan %+v", call, q, at, got, want)
				}
			}
		}
	}
}
