package main

import (
	"encoding/csv"
	"flag"
	"fmt"
	"os"
	"strconv"

	"github.com/realjonathanhester/ride-hailing-simulator/optimal"
)

// runCheck replays a solution's chains against the saved travel times and
// confirms every timing, shift rule, cap and wait, then compares the replay
// with the written assignments and metrics.
func runCheck(args []string) error {
	fs := flag.NewFlagSet("check", flag.ExitOnError)
	var c common
	c.flags(fs)
	solution := fs.String("solution", "", "solution JSON")
	assignments := fs.String("assignments", "", "assignments CSV written for the solution")
	metricsPath := fs.String("metrics", "", "metrics JSON written for the solution")
	requireP90 := fs.Bool("require-p90", false, "also require the nearest-rank p90 wait to be at most the p90 limit")
	fs.Parse(args)
	in, t, err := c.load()
	if err != nil {
		return err
	}
	var sol solutionFile
	if err := optimal.ReadJSON(*solution, &sol); err != nil {
		return err
	}
	metrics, replayed, err := optimal.Evaluate(in, t, optimal.Solution{Chains: sol.Chains})
	if err != nil {
		return fmt.Errorf("check failed: %w", err)
	}
	if *requireP90 && metrics.Completed > 0 && metrics.P90Wait > in.Rules.P90Limit {
		return fmt.Errorf("check failed: p90 wait %d s is above %d s", metrics.P90Wait, in.Rules.P90Limit)
	}
	if *assignments != "" {
		f, err := os.Open(*assignments)
		if err != nil {
			return err
		}
		rows, err := csv.NewReader(f).ReadAll()
		f.Close()
		if err != nil {
			return err
		}
		if len(rows)-1 != len(replayed) {
			return fmt.Errorf("check failed: assignments file has %d rows, replay has %d", len(rows)-1, len(replayed))
		}
		for k, a := range replayed {
			row := rows[k+1]
			pickup, err1 := strconv.ParseInt(row[2], 10, 64)
			wait, err2 := strconv.ParseInt(row[3], 10, 64)
			if err1 != nil || err2 != nil || row[0] != a.Request || row[1] != a.Shift || pickup != a.Pickup || wait != a.Wait {
				return fmt.Errorf("check failed: assignment row %d is %v, replay gives %s %s %d %d", k+2, row, a.Request, a.Shift, a.Pickup, a.Wait)
			}
		}
	}
	if *metricsPath != "" {
		var written optimal.Metrics
		if err := optimal.ReadJSON(*metricsPath, &written); err != nil {
			return err
		}
		if written != metrics {
			return fmt.Errorf("check failed: written metrics %+v differ from replay %+v", written, metrics)
		}
	}
	fmt.Printf("check passed: %d completed, completion %.6f, median %d, mean %.3f, p90 %d, utilization %.6f, deadhead %.6f\n",
		metrics.Completed, metrics.CompletionRate, metrics.MedianWait, metrics.MeanWait, metrics.P90Wait, metrics.FleetUtilization, metrics.DeadheadRatio)
	return nil
}
