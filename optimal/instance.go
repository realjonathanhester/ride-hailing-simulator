// Package optimal is an offline optimal solver for one saved simulator run.
//
// It answers, for the same requests, shifts and OSRM travel times the run
// used, how many trips a fleet with perfect foresight could complete under a
// hard wait cap, and how many it could complete while also keeping the
// nearest-rank p90 wait at or below a limit. See
// benchmarks/optimal_solver_64.md for the model and why the method is exact.
package optimal

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"math"
	"os"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/plugins/csvio"
)

// Point is a location rounded to 1e-5 degrees, as routing/osrm rounds it.
type Point struct{ Lat, Lng int64 }

// RoundPoint rounds a location to 1e-5 degrees, halves away from zero, as
// routing/osrm does before it sends a point to OSRM or uses it as a cache key.
func RoundPoint(l model.Location) Point {
	return Point{int64(math.Round(l.Lat * 1e5)), int64(math.Round(l.Lng * 1e5))}
}

// Request is one rider request.
type Request struct {
	ID        string
	Requested int64
	Origin    Point
	Dest      Point
}

// Shift is one car's shift.
type Shift struct {
	ID      string
	Online  int64
	Start   Point
	Offline int64
	HasEnd  bool
}

// Instance is the input of one solve.
type Instance struct {
	Requests []Request
	Shifts   []Shift
	Rules    Rules
}

// Rules are the timing and service rules of the model.
type Rules struct {
	PickupDwell  int64
	DropoffDwell int64
	WaitCap      int64 // a counted trip has wait <= WaitCap
	P90Limit     int64 // solve B keeps the nearest-rank p90 wait <= P90Limit
	LongWait     int64 // a trip is long when its wait > LongWait
}

// LoadInstance reads requests and supply with the simulator's own CSV reader.
func LoadInstance(requestsPath, supplyPath string, rules Rules) (*Instance, error) {
	requests, err := csvio.RequestReader{Path: requestsPath}.ReadRequests()
	if err != nil {
		return nil, err
	}
	supplies, err := csvio.SupplyReader{Path: supplyPath}.ReadSupply()
	if err != nil {
		return nil, err
	}
	in := &Instance{Rules: rules}
	seen := map[string]bool{}
	for _, r := range requests {
		if seen[r.RequestID] {
			return nil, fmt.Errorf("duplicate request_id %s", r.RequestID)
		}
		seen[r.RequestID] = true
		in.Requests = append(in.Requests, Request{ID: r.RequestID, Requested: r.RequestedAt, Origin: RoundPoint(r.Origin), Dest: RoundPoint(r.Destination)})
	}
	seen = map[string]bool{}
	for _, s := range supplies {
		if seen[s.SupplyID] {
			return nil, fmt.Errorf("duplicate supply_id %s", s.SupplyID)
		}
		seen[s.SupplyID] = true
		shift := Shift{ID: s.SupplyID, Online: s.OnlineAt, Start: RoundPoint(s.OnlineLocation)}
		if s.OfflineAt != nil {
			shift.Offline, shift.HasEnd = *s.OfflineAt, true
		}
		in.Shifts = append(in.Shifts, shift)
	}
	return in, nil
}

// FileSHA256 returns the hex SHA-256 of a file's bytes.
func FileSHA256(path string) (string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:]), nil
}
