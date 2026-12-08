package tests

import (
	"os"
	"path/filepath"
	"strconv"
	"testing"
	"time"

	"github.com/realjonathanhester/ride-hailing-simulator/runner"
)

// A request that asks for more seats than any car has, with no deadline, and a
// car that never goes offline: batch ticks must not keep the run going forever.
// After one tick interval in which nothing changes, ticks stop counting the
// unresolved request. See docs/spec.md, step 7.
func TestBatchTicksStopForAnUnservableRequestWithNoDeadline(t *testing.T) {
	// Not the simulate helper: it rejects a trip left in status requested.
	directory := t.TempDir()
	done := make(chan error, 1)
	go func() {
		_, err := runner.RunFiles(filepath.Join("fixtures", "settings", "greedy_batch_every_60_seconds.toml"), runner.Paths{
			Supply:          filepath.Join("fixtures", "supply", "one_car_at_union_square.csv"),
			Requests:        filepath.Join("fixtures", "demand", "unservable_six_seat_request_without_deadlines.csv"),
			OutputDirectory: directory,
		})
		done <- err
	}()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(20 * time.Second):
		t.Fatal("the run did not terminate: batch ticks kept going for an unservable request")
	}
	o := outputs{files: map[string]string{}, t: t}
	for _, name := range []string{runner.TripsFile, runner.RunSummaryFile} {
		content, err := os.ReadFile(filepath.Join(directory, name))
		if err != nil {
			t.Fatal(err)
		}
		o.files[name] = string(content)
	}
	trips := o.rows("trips.csv")
	if len(trips) != 1 || trips[0]["status"] != "requested" {
		t.Fatalf("trips = %v, want the unservable request not completed", trips)
	}
	summary := o.rows("run_summary.csv")[0]
	ticks, err := strconv.Atoi(summary["matcher_calls_batch_tick"])
	if err != nil {
		t.Fatal(err)
	}
	if ticks > 3 {
		t.Errorf("matcher_calls_batch_tick = %d, want at most 3", ticks)
	}
}
