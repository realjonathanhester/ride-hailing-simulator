package optimal

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"runtime"
	"sync"
	"sync/atomic"
	"time"
)

// Column is one chain offered to the master problem.
type Column struct {
	Shift int    `json:"shift"`
	Trips []int  `json:"trips"`
	Long  []bool `json:"long"` // per trip, whether its wait exceeds LongWait
}

// ColumnsFile is the set of columns.
type ColumnsFile struct {
	Columns []Column `json:"columns"`
}

// PriceRequest is the input of one pricing round.
type PriceRequest struct {
	Short        []float64 `json:"short"`
	Long         []float64 `json:"long"`
	Forbidden    []int     `json:"forbidden"`               // requests that may not be served
	PositiveOnly bool      `json:"positive_only,omitempty"` // restrict search to requests with a positive weight
}

// PriceOptions configures parallel execution and progress logging for PriceAllWithOptions.
type PriceOptions struct {
	Workers          int           // <= 0 uses runtime.NumCPU()
	Progress         io.Writer     // nil disables progress logging
	ProgressInterval time.Duration // <= 0 defaults to 5s when Progress != nil
	PositiveOnly     bool          // overrides req.PositiveOnly when true
}

// PriceResponse is the best chain of every shift.
type PriceResponse struct {
	Chains []PricedChain `json:"chains"`
}

// ColumnOf replays a chain and records which trips are long.
func ColumnOf(in *Instance, t *Travel, c Chain) (Column, error) {
	stops, err := Replay(in, t, c)
	if err != nil {
		return Column{}, err
	}
	col := Column{Shift: c.Shift, Trips: append([]int(nil), c.Trips...)}
	for _, st := range stops {
		col.Long = append(col.Long, st.Wait > in.Rules.LongWait)
	}
	return col, nil
}

// PriceAll prices every shift using default parallel options and no progress output.
func PriceAll(in *Instance, t *Travel, req PriceRequest) (PriceResponse, error) {
	return PriceAllWithOptions(in, t, req, PriceOptions{})
}

// PriceAllWithOptions prices every shift concurrently and writes chains in
// deterministic shift-index order.
func PriceAllWithOptions(in *Instance, t *Travel, req PriceRequest, opts PriceOptions) (PriceResponse, error) {
	p, err := NewPricer(in, t)
	if err != nil {
		return PriceResponse{}, err
	}
	return p.PriceAll(req, opts)
}

// PriceAll prices every shift on an existing Pricer.
func (p *Pricer) PriceAll(req PriceRequest, opts PriceOptions) (PriceResponse, error) {
	in := p.in
	n := len(in.Requests)
	if len(req.Short) != n || len(req.Long) != n {
		return PriceResponse{}, fmt.Errorf("pricing weights: got %d short and %d long, want %d", len(req.Short), len(req.Long), n)
	}
	w := Weights{Short: append([]float64(nil), req.Short...), Long: append([]float64(nil), req.Long...)}
	var forbidden []bool
	if len(req.Forbidden) > 0 {
		forbidden = make([]bool, n)
		for _, j := range req.Forbidden {
			if j < 0 || j >= n {
				return PriceResponse{}, fmt.Errorf("forbidden request %d out of range", j)
			}
			forbidden[j] = true
			w.Short[j], w.Long[j] = negInf/4, negInf/4
		}
	}

	positiveOnly := opts.PositiveOnly || req.PositiveOnly
	posCount := 0
	var allowed []bool
	if positiveOnly {
		allowed = make([]bool, n)
	}
	for j := 0; j < n; j++ {
		if forbidden != nil && forbidden[j] {
			continue
		}
		if w.Short[j] > 1e-12 || w.Long[j] > 1e-12 {
			posCount++
			if positiveOnly {
				allowed[j] = true
			}
		}
	}

	successors := p.successors
	firstAll := p.first
	if positiveOnly {
		successors = make([][]successor, n)
		for i := 0; i < n; i++ {
			if !allowed[i] {
				continue
			}
			for _, sc := range p.successors[i] {
				if allowed[sc.j] {
					successors[i] = append(successors[i], sc)
				}
			}
		}
		firstAll = make([][]successor, len(in.Shifts))
		for s := range in.Shifts {
			for _, sc := range p.first[s] {
				if allowed[sc.j] {
					firstAll[s] = append(firstAll[s], sc)
				}
			}
		}
	}

	monotone := weightsMonotone(w, forbidden)
	workers := opts.Workers
	if workers <= 0 {
		workers = runtime.NumCPU()
	}
	if workers < 1 {
		workers = 1
	}
	numShifts := len(in.Shifts)
	if numShifts > 0 && workers > numShifts {
		workers = numShifts
	}

	mode := "exact"
	if positiveOnly {
		mode = "positive-only"
	}
	start := time.Now()
	if opts.Progress != nil {
		fmt.Fprintf(opts.Progress, "pricing start: mode %s, shifts %d, workers %d, positive weights %d/%d, monotone %v\n",
			mode, numShifts, workers, posCount, n, monotone)
	}

	out := PriceResponse{Chains: make([]PricedChain, numShifts)}
	var done atomic.Int64
	var totalLabels atomic.Int64
	var totalExpanded atomic.Int64
	var firstErr error
	var errOnce sync.Once
	var stopFlag atomic.Bool

	var progressDone chan struct{}
	var progressStopped chan struct{}
	if opts.Progress != nil && numShifts > 0 {
		interval := opts.ProgressInterval
		if interval <= 0 {
			interval = 5 * time.Second
		}
		progressDone = make(chan struct{})
		progressStopped = make(chan struct{})
		go func() {
			defer close(progressStopped)
			ticker := time.NewTicker(interval)
			defer ticker.Stop()
			for {
				select {
				case <-ticker.C:
					var ms runtime.MemStats
					runtime.ReadMemStats(&ms)
					fmt.Fprintf(opts.Progress, "pricing progress: %d/%d shifts, elapsed %s, labels %d, expanded %d, heap %.1f MiB, sys %.1f MiB\n",
						done.Load(), numShifts, time.Since(start).Round(time.Millisecond),
						totalLabels.Load(), totalExpanded.Load(),
						float64(ms.HeapAlloc)/(1024*1024), float64(ms.Sys)/(1024*1024))
				case <-progressDone:
					return
				}
			}
		}()
	}

	jobs := make(chan int, numShifts)
	for s := 0; s < numShifts; s++ {
		jobs <- s
	}
	close(jobs)

	var wg sync.WaitGroup
	for worker := 0; worker < workers; worker++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for s := range jobs {
				if stopFlag.Load() {
					return
				}
				chain, stats, err := p.priceShift(s, w, forbidden, successors, firstAll[s], monotone)
				if err != nil {
					errOnce.Do(func() {
						firstErr = err
						stopFlag.Store(true)
					})
					return
				}
				out.Chains[s] = chain
				totalLabels.Add(int64(stats.LabelsCreated))
				totalExpanded.Add(int64(stats.LabelsExpanded))
				done.Add(1)
			}
		}()
	}
	wg.Wait()
	if progressDone != nil {
		close(progressDone)
		// Wait for the progress goroutine to exit so it cannot write after return.
		<-progressStopped
	}
	if firstErr != nil {
		return PriceResponse{}, firstErr
	}
	if opts.Progress != nil {
		var ms runtime.MemStats
		runtime.ReadMemStats(&ms)
		fmt.Fprintf(opts.Progress, "pricing end: mode %s, %d/%d shifts, elapsed %s, labels %d, expanded %d, heap %.1f MiB, sys %.1f MiB\n",
			mode, done.Load(), numShifts, time.Since(start).Round(time.Millisecond),
			totalLabels.Load(), totalExpanded.Load(),
			float64(ms.HeapAlloc)/(1024*1024), float64(ms.Sys)/(1024*1024))
	}
	return out, nil
}

// WriteJSON writes v as indented JSON.
func WriteJSON(path string, v any) error {
	data, err := json.MarshalIndent(v, "", " ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, append(data, '\n'), 0o644)
}

// ReadJSON reads JSON into v.
func ReadJSON(path string, v any) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	return json.Unmarshal(data, v)
}
