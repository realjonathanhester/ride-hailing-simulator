package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"net"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"syscall"
	"time"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
	"github.com/realjonathanhester/ride-hailing-simulator/optimal"
	"github.com/realjonathanhester/ride-hailing-simulator/plugins/csvio"
	"github.com/realjonathanhester/ride-hailing-simulator/plugins/tomlsettings"
	"github.com/realjonathanhester/ride-hailing-simulator/routing/osrm"
)

func haversineMeters(a, b model.Location) float64 {
	rad := math.Pi / 180
	dLat := (b.Lat - a.Lat) * rad
	dLng := (b.Lng - a.Lng) * rad
	h := math.Sin(dLat/2)*math.Sin(dLat/2) + math.Cos(a.Lat*rad)*math.Cos(b.Lat*rad)*math.Sin(dLng/2)*math.Sin(dLng/2)
	return 2 * 6371000 * math.Asin(math.Sqrt(h))
}

func fillStraightLine(in *optimal.Instance, t *optimal.Travel) {
	cost := func(a, b optimal.Point) optimal.Cost {
		meters := haversineMeters(location(a), location(b))
		return optimal.Cost{Duration: int64(math.Round(meters / 8)), Distance: int64(math.Round(meters))}
	}
	var sources []optimal.Point
	for _, r := range in.Requests {
		sources = append(sources, r.Dest)
	}
	for _, s := range in.Shifts {
		sources = append(sources, s.Start)
	}
	for _, a := range sources {
		for _, r := range in.Requests {
			t.Set(a, r.Origin, cost(a, r.Origin))
		}
	}
	for i, r := range in.Requests {
		t.SetTrip(i, cost(r.Origin, r.Dest))
	}
}

func location(p optimal.Point) model.Location {
	return model.Location{Lat: float64(p.Lat) / 1e5, Lng: float64(p.Lng) / 1e5}
}

// runTravel builds the saved travel-time table. It reads optional existing
// OSRM caches without modifying them, asks the OSRM server only for pairs
// still missing, and writes its own cache to a new private file.
func runTravel(args []string) error {
	fs := flag.NewFlagSet("travel", flag.ExitOnError)
	var c common
	c.flags(fs)
	output := fs.String("output", "", "travel-time table to write")
	url := fs.String("osrm-url", "", "OSRM server; default from settings")
	privateCache := fs.String("private-cache", "", "new private OSRM cache file to write")
	seed := fs.String("seed-caches", "", "comma-separated existing OSRM cache files, read only")
	offline := fs.Bool("offline", false, "do not contact OSRM; fail if a needed pair is missing")
	straight := fs.Bool("straight-line", false, "smoke tests only: straight-line costs at 8 m/s instead of OSRM")
	chunk := fs.Int("chunk", 100, "sources and destinations per /table request")
	fs.Parse(args)
	settings, err := tomlsettings.Reader{Path: c.settings}.ReadSettings()
	if err != nil {
		return err
	}
	rules := optimal.Rules{PickupDwell: settings.PickupDwellSeconds, DropoffDwell: settings.DropoffDwellSeconds, WaitCap: c.waitCap, P90Limit: c.p90Limit, LongWait: c.p90Limit}
	in, err := optimal.LoadInstance(c.requests, c.supply, rules)
	if err != nil {
		return err
	}
	t := optimal.NewTravel(in)
	origins := map[optimal.Point][]int{}
	for j, r := range in.Requests {
		origins[r.Origin] = append(origins[r.Origin], j)
	}
	needed := func(from, to optimal.Point) bool {
		_, isOrigin := origins[to]
		return isOrigin
	}
	seeded := 0
	if *seed != "" {
		for _, path := range strings.Split(*seed, ",") {
			err := optimal.ReadOSRMCache(path, func(from, to optimal.Point, cost optimal.Cost) {
				if needed(from, to) {
					t.Set(from, to, cost)
					seeded++
				}
				for _, j := range origins[from] {
					if in.Requests[j].Dest == to {
						t.SetTrip(j, cost)
					}
				}
			})
			if err != nil {
				return err
			}
			fmt.Printf("read seed cache %s\n", path)
		}
	}
	if *straight {
		fillStraightLine(in, t)
	}
	missing := t.Missing()
	fmt.Printf("after seed caches: %d needed costs missing\n", missing)
	if missing > 0 && !*offline {
		if *privateCache == "" {
			return fmt.Errorf("-private-cache is required when OSRM is used")
		}
		for _, forbidden := range strings.Split(*seed, ",") {
			if forbidden != "" && filepath.Clean(forbidden) == filepath.Clean(*privateCache) {
				return fmt.Errorf("the private cache must not be a seed cache: %s", *privateCache)
			}
		}
		if _, err := os.Stat(*privateCache); err == nil {
			return fmt.Errorf("the private cache %s already exists; choose a new file", *privateCache)
		}
		server := *url
		if server == "" {
			server = settings.OSRM.URL
		}
		var dataset osrm.Dataset
		if settings.OSRM.DatasetMetadataPath != "" {
			if dataset, err = osrm.ReadDatasetMetadata(settings.OSRM.DatasetMetadataPath); err != nil {
				return err
			}
		}
		router, err := osrm.New(osrm.Options{URL: server, Profile: settings.OSRM.Profile, CachePath: *privateCache, Dataset: dataset})
		if err != nil {
			return err
		}
		defer router.Close()
		if err := fetchMissing(retryingRouter{router}, in, t, *chunk); err != nil {
			return err
		}
	}
	if missing := t.Missing(); missing > 0 {
		return fmt.Errorf("travel times: %d needed costs are still missing", missing)
	}
	if err := t.Save(*output); err != nil {
		return err
	}
	fmt.Printf("wrote %s\n", *output)
	return nil
}

// fetchMissing asks OSRM for the costs the table still lacks. It requests
// blocks of sources (trip destinations and shift starts) to all origins, and
// the trip legs.
func fetchMissing(router legCostRouter, in *optimal.Instance, t *optimal.Travel, chunk int) error {
	originSet := map[optimal.Point]bool{}
	var originList []optimal.Point
	for _, r := range in.Requests {
		if !originSet[r.Origin] {
			originSet[r.Origin] = true
			originList = append(originList, r.Origin)
		}
	}
	sourceSet := map[optimal.Point]bool{}
	var sourceList []optimal.Point
	for _, r := range in.Requests {
		if !sourceSet[r.Dest] {
			sourceSet[r.Dest] = true
			sourceList = append(sourceList, r.Dest)
		}
	}
	for _, s := range in.Shifts {
		if !sourceSet[s.Start] {
			sourceSet[s.Start] = true
			sourceList = append(sourceList, s.Start)
		}
	}
	blocks := 0
	for a := 0; a < len(sourceList); a += chunk {
		sources := sourceList[a:min(a+chunk, len(sourceList))]
		for b := 0; b < len(originList); b += chunk {
			dests := originList[b:min(b+chunk, len(originList))]
			srcLoc := make([]model.Location, len(sources))
			for i, p := range sources {
				srcLoc[i] = location(p)
			}
			dstLoc := make([]model.Location, len(dests))
			for i, p := range dests {
				dstLoc[i] = location(p)
			}
			if err := router.Prefetch(srcLoc, dstLoc, 0); err != nil {
				return err
			}
			for _, s := range sources {
				for _, d := range dests {
					legs, err := router.Estimate(location(s), []model.Location{location(d)}, 0)
					if err != nil {
						return err
					}
					t.Set(s, d, optimal.Cost{Duration: legs[0].DurationSeconds, Distance: legs[0].DistanceMeters})
				}
			}
			blocks++
			if blocks%50 == 0 {
				fmt.Printf("travel times: %d blocks fetched\n", blocks)
			}
		}
	}
	for i, r := range in.Requests {
		legs, err := router.Estimate(location(r.Origin), []model.Location{location(r.Dest)}, 0)
		if err != nil {
			return err
		}
		t.SetTrip(i, optimal.Cost{Duration: legs[0].DurationSeconds, Distance: legs[0].DistanceMeters})
	}
	return nil
}

type solutionFile struct {
	Chains []optimal.Chain `json:"chains"`
}

func runEvaluate(args []string) error {
	fs := flag.NewFlagSet("evaluate", flag.ExitOnError)
	var c common
	c.flags(fs)
	solution := fs.String("solution", "", "solution JSON")
	output := fs.String("output", "", "directory for metrics and assignments")
	name := fs.String("name", "solution", "name used in output files")
	fs.Parse(args)
	in, t, err := c.load()
	if err != nil {
		return err
	}
	var sol solutionFile
	if err := optimal.ReadJSON(*solution, &sol); err != nil {
		return err
	}
	metrics, assignments, err := optimal.Evaluate(in, t, optimal.Solution{Chains: sol.Chains})
	if err != nil {
		return err
	}
	if err := os.MkdirAll(*output, 0o755); err != nil {
		return err
	}
	if err := optimal.WriteJSON(filepath.Join(*output, *name+"_metrics.json"), metrics); err != nil {
		return err
	}
	w := csvio.Writer{Path: filepath.Join(*output, *name+"_assignments.csv")}
	if err := w.Open([]string{"request_id", "supply_id", "pickup_at", "wait_seconds"}); err != nil {
		return err
	}
	for _, a := range assignments {
		if err := w.Write([]string{a.Request, a.Shift, fmt.Sprint(a.Pickup), fmt.Sprint(a.Wait)}); err != nil {
			return err
		}
	}
	if err := w.Close(); err != nil {
		return err
	}
	data, _ := json.Marshal(metrics)
	fmt.Println(string(data))
	return nil
}

var _ = sort.Ints

// Retries of transient OSRM failures in the travel-time build. A /table
// request that takes longer than the OSRM client's 60 second timeout, or a
// dropped connection, used to end the whole build. The travel-time build now
// asks again a limited number of times after a short pause, and logs each
// retry. routing/osrm is not changed, so the simulator's routing is the same.
const osrmRetries = 3 // retries after the first failed attempt

// osrmRetryPause is the pause before each retry. It is a variable only so
// tests can shorten it.
var osrmRetryPause = 5 * time.Second

// legCostRouter is the part of *osrm.Router that fetchMissing uses.
type legCostRouter interface {
	Prefetch(sources, destinations []model.Location, departAt int64) error
	Estimate(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error)
}

// retryingRouter repeats a Prefetch or Estimate call that failed with a
// transient OSRM error. Any other error, and a transient error that is still
// there after the last retry, is returned as before.
type retryingRouter struct{ inner legCostRouter }

func (r retryingRouter) Prefetch(sources, destinations []model.Location, departAt int64) error {
	return retryTransientOSRM("prefetch", func() error { return r.inner.Prefetch(sources, destinations, departAt) })
}

func (r retryingRouter) Estimate(start model.Location, waypoints []model.Location, departAt int64) ([]model.Leg, error) {
	var legs []model.Leg
	err := retryTransientOSRM("estimate", func() error {
		var err error
		legs, err = r.inner.Estimate(start, waypoints, departAt)
		return err
	})
	return legs, err
}

func retryTransientOSRM(what string, call func() error) error {
	for attempt := 0; ; attempt++ {
		err := call()
		if err == nil || attempt >= osrmRetries || !transientOSRMError(err) {
			if err != nil && attempt > 0 {
				fmt.Printf("travel times: %s failed after %d attempts: %v\n", what, attempt+1, err)
			}
			return err
		}
		fmt.Printf("travel times: %s failed with a transient OSRM error: %v; retry %d of %d in %s\n", what, err, attempt+1, osrmRetries, osrmRetryPause)
		time.Sleep(osrmRetryPause)
	}
}

// transientOSRMError reports whether an OSRM error may go away if the same
// request is sent again: a client timeout, a cancelled or refused connection,
// a reset or closed connection, a temporary network error, or an HTTP 502,
// 503 or 504 answer. Errors about the request itself, such as no route or a
// bad response, are not transient.
func transientOSRMError(err error) bool {
	if err == nil {
		return false
	}
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) ||
		errors.Is(err, syscall.ECONNREFUSED) || errors.Is(err, syscall.ECONNRESET) || errors.Is(err, syscall.EPIPE) {
		return true
	}
	var netErr net.Error
	if errors.As(err, &netErr) && netErr.Timeout() {
		return true
	}
	message := err.Error()
	for _, code := range []string{"osrm: HTTP 502:", "osrm: HTTP 503:", "osrm: HTTP 504:"} {
		if strings.Contains(message, code) {
			return true
		}
	}
	return false
}
