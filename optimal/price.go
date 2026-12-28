package optimal

import (
	"container/heap"
	"fmt"
	"math"
	"sort"
)

// Weights are the pricing weights of one trip: Short for a pickup with
// wait <= LongWait, Long otherwise.
type Weights struct {
	Short []float64
	Long  []float64
}

// Pricer finds, for one shift, the elementary chain with the largest total
// weight. A chain is elementary: no request appears twice.
type Pricer struct {
	in         *Instance
	t          *Travel
	offsets    int
	reqTime    []int64
	successors [][]successor
	first      [][]successor
	trip       []int64
}

type successor struct {
	j        int32
	duration int32
}

// ShiftPriceStats summarizes the work performed while pricing one shift.
type ShiftPriceStats struct {
	LabelsCreated  int
	LabelsExpanded int
}

const negInf = -math.MaxFloat64

// NewPricer precomputes candidate successors sorted by request time.
func NewPricer(in *Instance, t *Travel) (*Pricer, error) {
	if in.Rules.PickupDwell+in.Rules.DropoffDwell <= 0 {
		return nil, fmt.Errorf("pricing needs a positive pickup or dropoff dwell")
	}
	p := &Pricer{in: in, t: t, offsets: int(in.Rules.WaitCap - in.Rules.PickupDwell + 1)}
	if p.offsets <= 0 {
		return nil, fmt.Errorf("wait cap %d is below the pickup dwell %d", in.Rules.WaitCap, in.Rules.PickupDwell)
	}
	n := len(in.Requests)
	p.reqTime = make([]int64, n)
	p.trip = make([]int64, n)
	for i := 0; i < n; i++ {
		p.reqTime[i] = in.Requests[i].Requested
		trip, err := t.Trip(i)
		if err != nil {
			return nil, err
		}
		p.trip[i] = trip.Duration
	}
	p.successors = make([][]successor, n)
	latest := in.Rules.WaitCap - in.Rules.PickupDwell
	for i := 0; i < n; i++ {
		earliestFree := p.reqTime[i] + in.Rules.PickupDwell + p.trip[i] + in.Rules.DropoffDwell
		for j := 0; j < n; j++ {
			if j == i {
				continue
			}
			c, err := t.FromPrevious(i, j)
			if err != nil {
				return nil, err
			}
			if earliestFree+c.Duration <= p.reqTime[j]+latest {
				p.successors[i] = append(p.successors[i], successor{int32(j), int32(c.Duration)})
			}
		}
		sort.Slice(p.successors[i], func(a, b int) bool {
			ja, jb := p.successors[i][a].j, p.successors[i][b].j
			if p.reqTime[ja] != p.reqTime[jb] {
				return p.reqTime[ja] < p.reqTime[jb]
			}
			return ja < jb
		})
	}
	p.first = make([][]successor, len(in.Shifts))
	for s, shift := range in.Shifts {
		for j := 0; j < n; j++ {
			if !shiftAllows(shift, in.Requests[j]) {
				continue
			}
			c, err := t.FromShift(s, j)
			if err != nil {
				return nil, err
			}
			if shift.Online+c.Duration <= p.reqTime[j]+latest {
				p.first[s] = append(p.first[s], successor{int32(j), int32(c.Duration)})
			}
		}
	}
	return p, nil
}

func shiftAllows(shift Shift, r Request) bool {
	return !shift.HasEnd || r.Requested < shift.Offline
}

// label is one partial chain ending at a request and pickup offset.
// recent lists served requests on the chain that could still be served again
// once the car is free, sorted ascending by request index.
type label struct {
	req    int32
	off    int32
	pickup int64
	free   int64
	profit float64
	recent []int32
	parent int32
	dead   bool
}

type labelHeap struct {
	ids     []int32
	pickups *[]int64
}

func (h labelHeap) Len() int           { return len(h.ids) }
func (h labelHeap) Less(a, b int) bool { return (*h.pickups)[h.ids[a]] < (*h.pickups)[h.ids[b]] }
func (h labelHeap) Swap(a, b int)      { h.ids[a], h.ids[b] = h.ids[b], h.ids[a] }
func (h *labelHeap) Push(x any)        { h.ids = append(h.ids, x.(int32)) }
func (h *labelHeap) Pop() any {
	old := h.ids
	x := old[len(old)-1]
	h.ids = old[:len(old)-1]
	return x
}

func contains(set []int32, v int32) bool {
	for _, x := range set {
		if x == v {
			return true
		}
	}
	return false
}

func subset(a, b []int32) bool {
	for _, x := range a {
		if !contains(b, x) {
			return false
		}
	}
	return true
}

// subsetAtFree reports whether every request in a that can still be served
// from freeB is also in b.
func subsetAtFree(a, b []int32, reqTime []int64, latest, freeB int64) bool {
	for _, x := range a {
		if reqTime[x]+latest >= freeB && !contains(b, x) {
			return false
		}
	}
	return true
}

// buildRecent keeps the served requests from prev (which is sorted ascending)
// that can still be reached from free, and inserts served in sorted order if
// served itself can still be reached from free.
func buildRecent(prev []int32, served int32, reqTime []int64, latest, free int64) []int32 {
	count := 0
	for _, r := range prev {
		if reqTime[r]+latest >= free && r != served {
			count++
		}
	}
	keepServed := reqTime[served]+latest >= free
	if keepServed {
		count++
	}
	if count == 0 {
		return nil
	}
	out := make([]int32, 0, count)
	inserted := !keepServed
	for _, r := range prev {
		if reqTime[r]+latest < free || r == served {
			continue
		}
		if !inserted && served < r {
			out = append(out, served)
			inserted = true
		}
		out = append(out, r)
	}
	if !inserted {
		out = append(out, served)
	}
	return out
}

// weightsMonotone reports whether every allowed request has Long <= Short.
// When true, arriving earlier at any future request cannot lower its weight,
// so cross-offset dominance at the same request is exact.
func weightsMonotone(w Weights, forbidden []bool) bool {
	for j := range w.Short {
		if forbidden != nil && forbidden[j] {
			continue
		}
		if w.Long[j] > w.Short[j] {
			return false
		}
	}
	return true
}

// PricedChain is the best chain of one shift and its weight.
type PricedChain struct {
	Chain  Chain   `json:"chain"`
	Weight float64 `json:"weight"`
	Long   []bool  `json:"long"`
}

// PriceShift finds the maximum-weight elementary chain of shift s. The empty
// chain has weight 0, so the result is never negative. It is safe to call
// concurrently for different shifts on the same Pricer.
func (p *Pricer) PriceShift(s int, w Weights) (PricedChain, error) {
	chain, _, err := p.priceShift(s, w, nil, p.successors, p.first[s], weightsMonotone(w, nil))
	return chain, err
}

func (p *Pricer) priceShift(s int, w Weights, forbidden []bool, successors [][]successor, first []successor, monotone bool) (PricedChain, ShiftPriceStats, error) {
	in := p.in
	reqTime := p.reqTime
	tripDur := p.trip
	latest := int64(p.offsets - 1)
	shift := in.Shifts[s]
	n := len(in.Requests)

	var labels []label
	byReq := make([][]int32, n)
	var pickups []int64
	h := &labelHeap{pickups: &pickups}

	weightOf := func(j int, off int64) float64 {
		if in.Rules.PickupDwell+off > in.Rules.LongWait {
			return w.Long[j]
		}
		return w.Short[j]
	}

	add := func(j int32, off int32, pickup, free int64, profit float64, prevRecent []int32, parent int32) {
		list := byReq[j]
		// Allocation-free fast path: check live labels with empty recent first.
		for _, oid := range list {
			o := &labels[oid]
			if len(o.recent) != 0 {
				continue
			}
			if monotone {
				if o.off <= off && o.profit >= profit-1e-12 {
					return
				}
			} else {
				if o.off == off && o.profit >= profit-1e-12 {
					return
				}
			}
		}

		rec := buildRecent(prevRecent, j, reqTime, latest, free)

		for _, oid := range list {
			o := &labels[oid]
			if monotone {
				if o.off <= off && o.profit >= profit-1e-12 && subsetAtFree(o.recent, rec, reqTime, latest, free) {
					return
				}
			} else {
				if o.off == off && o.profit >= profit-1e-12 && subset(o.recent, rec) {
					return
				}
			}
		}

		// Kill dominated labels and compact byReq[j] so dead labels are never retained.
		wIdx := 0
		for _, oid := range list {
			o := &labels[oid]
			var dominated bool
			if monotone {
				dominated = off <= o.off && profit >= o.profit-1e-12 && subsetAtFree(rec, o.recent, reqTime, latest, o.free)
			} else {
				dominated = off == o.off && profit >= o.profit-1e-12 && subset(rec, o.recent)
			}
			if dominated {
				o.dead = true
				o.recent = nil
				continue
			}
			list[wIdx] = oid
			wIdx++
		}
		list = list[:wIdx]

		id := int32(len(labels))
		labels = append(labels, label{
			req:    j,
			off:    off,
			pickup: pickup,
			free:   free,
			profit: profit,
			recent: rec,
			parent: parent,
		})
		byReq[j] = append(list, id)
		pickups = append(pickups, pickup)
		heap.Push(h, id)
	}

	for _, c := range first {
		j := int(c.j)
		if forbidden != nil && forbidden[j] {
			continue
		}
		arrival := shift.Online + int64(c.duration)
		off := int64(0)
		if arrival > reqTime[j] {
			off = arrival - reqTime[j]
		}
		if off > latest {
			continue
		}
		pickup := reqTime[j] + in.Rules.PickupDwell + off
		free := pickup + tripDur[j] + in.Rules.DropoffDwell
		add(int32(j), int32(off), pickup, free, weightOf(j, off), nil, -1)
	}

	expanded := 0
	for h.Len() > 0 {
		id := heap.Pop(h).(int32)
		current := labels[id]
		if current.dead {
			continue
		}
		expanded++
		i := int(current.req)
		free := current.free
		profit := current.profit
		recent := current.recent
		for _, c := range successors[i] {
			j := int(c.j)
			if shift.HasEnd && reqTime[j] >= shift.Offline {
				break
			}
			if (forbidden != nil && forbidden[j]) || contains(recent, int32(j)) {
				continue
			}
			arrival := free + int64(c.duration)
			nextOff := int64(0)
			if arrival > reqTime[j] {
				nextOff = arrival - reqTime[j]
			}
			if nextOff > latest {
				continue
			}
			pickup := reqTime[j] + in.Rules.PickupDwell + nextOff
			nextFree := pickup + tripDur[j] + in.Rules.DropoffDwell
			add(int32(j), int32(nextOff), pickup, nextFree, profit+weightOf(j, nextOff), recent, id)
		}
	}

	stats := ShiftPriceStats{
		LabelsCreated:  len(labels),
		LabelsExpanded: expanded,
	}

	bestValue := 0.0
	bestLabel := int32(-1)
	for id := range labels {
		if labels[id].profit > bestValue+1e-12 {
			bestValue = labels[id].profit
			bestLabel = int32(id)
		}
	}
	result := PricedChain{Chain: Chain{Shift: s}}
	if bestLabel < 0 {
		return result, stats, nil
	}
	var trips []int
	for id := bestLabel; id >= 0; id = labels[id].parent {
		trips = append(trips, int(labels[id].req))
	}
	for a, b := 0, len(trips)-1; a < b; a, b = a+1, b-1 {
		trips[a], trips[b] = trips[b], trips[a]
	}
	result.Chain.Trips = trips
	result.Weight = bestValue
	stops, err := Replay(in, p.t, result.Chain)
	if err != nil {
		return PricedChain{}, stats, fmt.Errorf("priced chain of shift %s does not replay: %w", shift.ID, err)
	}
	for _, st := range stops {
		result.Long = append(result.Long, st.Wait > in.Rules.LongWait)
	}
	return result, stats, nil
}
