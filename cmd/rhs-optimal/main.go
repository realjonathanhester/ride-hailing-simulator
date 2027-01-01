// Command rhs-optimal builds travel times, solves and checks the offline
// optimal schedules of one saved run. See benchmarks/optimal_solver_64.md.
package main

import (
	"flag"
	"fmt"
	"io"
	"os"
	"strings"
	"time"

	"github.com/realjonathanhester/ride-hailing-simulator/optimal"
	"github.com/realjonathanhester/ride-hailing-simulator/plugins/tomlsettings"
)

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: rhs-optimal <travel|price|initial|evaluate|check> [flags]")
		os.Exit(2)
	}
	var err error
	switch os.Args[1] {
	case "travel":
		err = runTravel(os.Args[2:])
	case "price":
		err = runPrice(os.Args[2:])
	case "initial":
		err = runInitial(os.Args[2:])
	case "evaluate":
		err = runEvaluate(os.Args[2:])
	case "check":
		err = runCheck(os.Args[2:])
	case "brute":
		err = runBrute(os.Args[2:])
	default:
		err = fmt.Errorf("unknown command %q", os.Args[1])
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "rhs-optimal:", err)
		os.Exit(1)
	}
}

type common struct {
	requests, supply, settings, travel string
	waitCap, p90Limit                  int64
}

func (c *common) flags(fs *flag.FlagSet) {
	fs.StringVar(&c.requests, "requests", "", "requests CSV")
	fs.StringVar(&c.supply, "supply", "", "supply CSV")
	fs.StringVar(&c.settings, "settings", "", "settings TOML, for the dwell times")
	fs.StringVar(&c.travel, "travel", "", "saved travel-time table")
	fs.Int64Var(&c.waitCap, "wait-cap", 750, "hard cap on wait_seconds")
	fs.Int64Var(&c.p90Limit, "p90-limit", 600, "p90 wait limit of solve B")
}

func (c *common) load() (*optimal.Instance, *optimal.Travel, error) {
	settings, err := tomlsettings.Reader{Path: c.settings}.ReadSettings()
	if err != nil {
		return nil, nil, err
	}
	rules := optimal.Rules{PickupDwell: settings.PickupDwellSeconds, DropoffDwell: settings.DropoffDwellSeconds, WaitCap: c.waitCap, P90Limit: c.p90Limit, LongWait: c.p90Limit}
	in, err := optimal.LoadInstance(c.requests, c.supply, rules)
	if err != nil {
		return nil, nil, err
	}
	t, err := optimal.LoadTravel(c.travel)
	if err != nil {
		return nil, nil, err
	}
	if err := t.CheckInstance(in); err != nil {
		return nil, nil, err
	}
	if missing := t.Missing(); missing > 0 {
		return nil, nil, fmt.Errorf("travel times: %d needed costs are missing", missing)
	}
	return in, t, nil
}

func runPrice(args []string) error {
	fs := flag.NewFlagSet("price", flag.ExitOnError)
	var c common
	c.flags(fs)
	input := fs.String("input", "", "pricing request JSON")
	output := fs.String("output", "", "pricing response JSON")
	workers := fs.Int("workers", 0, "number of parallel pricing workers (0 uses all available cores)")
	positiveOnly := fs.Bool("positive-only", false, "restrict pricing to requests with positive weight")
	progressInterval := fs.Duration("progress-interval", 5*time.Second, "interval for pricing progress logs (0 disables progress logs)")
	fs.Parse(args)
	in, t, err := c.load()
	if err != nil {
		return err
	}
	var req optimal.PriceRequest
	if err := optimal.ReadJSON(*input, &req); err != nil {
		return err
	}
	var progress io.Writer
	if *progressInterval > 0 {
		progress = os.Stdout
	}
	resp, err := optimal.PriceAllWithOptions(in, t, req, optimal.PriceOptions{
		Workers:          *workers,
		Progress:         progress,
		ProgressInterval: *progressInterval,
		PositiveOnly:     *positiveOnly,
	})
	if err != nil {
		return err
	}
	return optimal.WriteJSON(*output, resp)
}

func runInitial(args []string) error {
	fs := flag.NewFlagSet("initial", flag.ExitOnError)
	var c common
	c.flags(fs)
	output := fs.String("output", "", "columns JSON")
	fs.Parse(args)
	in, t, err := c.load()
	if err != nil {
		return err
	}
	cols, err := optimal.InitialColumns(in, t)
	if err != nil {
		return err
	}
	return optimal.WriteJSON(*output, cols)
}

var _ = strings.TrimSpace

func runBrute(args []string) error {
	fs := flag.NewFlagSet("brute", flag.ExitOnError)
	var c common
	c.flags(fs)
	fs.Parse(args)
	in, t, err := c.load()
	if err != nil {
		return err
	}
	if len(in.Requests) > 8 {
		return fmt.Errorf("brute force is only for small instances, got %d requests", len(in.Requests))
	}
	result, err := optimal.BruteForce(in, t)
	if err != nil {
		return err
	}
	fmt.Printf("brute force: A %d, B %d\n", result.A, result.B)
	return nil
}
