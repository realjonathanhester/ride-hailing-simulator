package routing

import (
	"math/rand"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

// TestHaversineMetersWithCosinesMatchesHaversineMeters checks, on a million
// point pairs, that the cached-cosine form returns exactly what
// HaversineMeters returns: city-scale pairs at several latitudes (where the
// matcher uses it), equal points, and pairs anywhere on the globe.
func TestHaversineMetersWithCosinesMatchesHaversineMeters(t *testing.T) {
	random := rand.New(rand.NewSource(20261213))
	centers := []model.Location{{Lat: 30.2672, Lng: -97.7431}, {Lat: 37.7749, Lng: -122.4194}, {Lat: 0, Lng: 0}, {Lat: -33.87, Lng: 151.21}, {Lat: 64.15, Lng: -21.94}, {Lat: 78.22, Lng: 15.65}}
	point := func(center model.Location, spreadDegrees float64) model.Location {
		return model.Location{Lat: center.Lat + (random.Float64()*2-1)*spreadDegrees, Lng: center.Lng + (random.Float64()*2-1)*spreadDegrees}
	}
	const pairs = 1_000_000
	for n := 0; n < pairs; n++ {
		var a, b model.Location
		switch n % 4 {
		case 0, 1: // within about 30 km of a city
			center := centers[n%len(centers)]
			a, b = point(center, 0.3), point(center, 0.3)
		case 2: // the same point, or a point a few meters away
			a = point(centers[n%len(centers)], 0.3)
			b = model.Location{Lat: a.Lat + (random.Float64()*2-1)*1e-4, Lng: a.Lng}
			if n%8 == 2 {
				b = a
			}
		default: // anywhere
			a = model.Location{Lat: random.Float64()*180 - 90, Lng: random.Float64()*360 - 180}
			b = model.Location{Lat: random.Float64()*180 - 90, Lng: random.Float64()*360 - 180}
		}
		want := HaversineMeters(a, b)
		if got := HaversineMetersWithCosines(a, b, CosLatitude(a), CosLatitude(b)); got != want {
			t.Fatalf("pair %d %+v %+v: with cosines %d, HaversineMeters %d", n, a, b, got, want)
		}
	}
}
