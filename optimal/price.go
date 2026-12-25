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
	successors [][]successor
	first      [][]successor
	trip       []int64
}

type successor struct {
	j        int32
	duration int32
}

const negInf = -math.MaxFloat64

// NewPricer precomputes candidate successors.
func NewPricer(in *Instance, t *Travel) (*Pricer, error) {
	if in.Rules.PickupDwell+in.Rules.DropoffDwell <= 0 {
		return nil, fmt.Errorf("pricing needs a positive pickup or dropoff dwell")
	}
	p := &Pricer{in: in, t: t, offsets: int(in.Rules.WaitCap - in.Rules.PickupDwell + 1)}
	if p.offsets <= 0 {
		return nil, fmt.Errorf("wait cap %d is below the pickup dwell %d", in.Rules.WaitCap, in.Rules.PickupDwell)
	}
	n := len(in.Requests)
	p.successors = make([][]successor, n)
	p.trip = make([]int64, n)
	latest := in.Rules.WaitCap - in.Rules.PickupDwell
	for i := 0; i < n; i++ {
		trip, err := t.Trip(i)
		if err != nil {
			return nil, err
		}
		p.trip[i] = trip.Duration
		earliestFree := in.Requests[i].Requested + in.Rules.PickupDwell + trip.Duration + in.Rules.DropoffDwell
		for j := 0; j < n; j++ {
			if j == i {
				continue
			}
			c, err := t.FromPrevious(i, j)
			if err != nil {
				return nil, err
			}
			if earliestFree+c.Duration <= in.Requests[j].Requested+latest {
				p.successors[i] = append(p.successors[i], successor{int32(j), int32(c.Duration)})
			}
		}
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
			if shift.Online+c.Duration <= in.Requests[j].Requested+latest {
				p.first[s] = append(p.first[s], successor{int32(j), int32(c.Duration)})
			}
		}
	}
	return p, nil
}

func shiftAllows(shift Shift, r Request) bool {
	return !shift.HasEnd || r.Requested < shift.Offline
}

// label is one partial chain ending at a state (trip, pickup offset).
// recent lists requests served on the chain that could still be served
// again, because their latest arrival is not before the time the car is free.
type label struct {
	state  int32
	pickup int64
	profit float64
	recent []int32
	parent int32
	dead   bool
}

type labelHeap []int32

func (h labelHeap) Len() int { return len(h) }
func (h labelHeap) Less(a, b int) bool {
	return labelPickup[h[a]] < labelPickup[h[b]]
}
func (h labelHeap) Swap(a, b int) { h[a], h[b] = h[b], h[a] }
func (h *labelHeap) Push(x any)   { *h = append(*h, x.(int32)) }
func (h *labelHeap) Pop() any {
	old := *h
	x := old[len(old)-1]
	*h = old[:len(old)-1]
	return x
}

// labelPickup is shared with the heap; pricing is not run concurrently.
var labelPickup []int64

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

// PricedChain is the best chain of one shift and its weight.
type PricedChain struct {
	Chain  Chain   `json:"chain"`
	Weight float64 `json:"weight"`
	Long   []bool  `json:"long"`
}

// PriceShift finds the maximum-weight elementary chain of shift s. The empty
// chain has weight 0, so the result is never negative.
func (p *Pricer) PriceShift(s int, w Weights) (PricedChain, error) {
	in := p.in
	offs := p.offsets
	latest := int64(offs - 1)
	shift := in.Shifts[s]
	var labels []label
	byState := map[int32][]int32{}
	h := &labelHeap{}
	labelPickup = labelPickup[:0]

	weightOf := func(j, off int) float64 {
		if in.Rules.PickupDwell+int64(off) > in.Rules.LongWait {
			return w.Long[j]
		}
		return w.Short[j]
	}
	// recentAfter keeps the served requests that can still be repeated once
	// the car is free at free, and adds the request just served.
	recentAfter := func(recent []int32, served int32, free int64) []int32 {
		out := make([]int32, 0, len(recent)+1)
		for _, r := range recent {
			if in.Requests[r].Requested+latest >= free && r != served {
				out = append(out, r)
			}
		}
		out = append(out, served)
		sort.Slice(out, func(a, b int) bool { return out[a] < out[b] })
		return out
	}
	add := func(state int32, pickup int64, profit float64, recent []int32, parent int32) {
		for _, other := range byState[state] {
			o := labels[other]
			if o.dead {
				continue
			}
			if o.profit >= profit-1e-12 && subset(o.recent, recent) {
				return
			}
		}
		for _, other := range byState[state] {
			o := &labels[other]
			if !o.dead && profit >= o.profit-1e-12 && subset(recent, o.recent) {
				o.dead = true
			}
		}
		id := int32(len(labels))
		labels = append(labels, label{state: state, pickup: pickup, profit: profit, recent: recent, parent: parent})
		byState[state] = append(byState[state], id)
		labelPickup = append(labelPickup, pickup)
		heap.Push(h, id)
	}

	for _, c := range p.first[s] {
		j := int(c.j)
		arrival := shift.Online + int64(c.duration)
		off := int64(0)
		if arrival > in.Requests[j].Requested {
			off = arrival - in.Requests[j].Requested
		}
		if off > latest {
			continue
		}
		pickup := in.Requests[j].Requested + in.Rules.PickupDwell + off
		free := pickup + p.trip[j] + in.Rules.DropoffDwell
		add(int32(j*offs+int(off)), pickup, weightOf(j, int(off)), recentAfter(nil, int32(j), free), -1)
	}

	for h.Len() > 0 {
		id := heap.Pop(h).(int32)
		current := labels[id]
		if current.dead {
			continue
		}
		i := int(current.state) / offs
		free := current.pickup + p.trip[i] + in.Rules.DropoffDwell
		profit := current.profit
		recent := current.recent
		for _, c := range p.successors[i] {
			j := int(c.j)
			if !shiftAllows(shift, in.Requests[j]) || contains(recent, int32(j)) {
				continue
			}
			arrival := free + int64(c.duration)
			nextOff := int64(0)
			if arrival > in.Requests[j].Requested {
				nextOff = arrival - in.Requests[j].Requested
			}
			if nextOff > latest {
				continue
			}
			pickup := in.Requests[j].Requested + in.Rules.PickupDwell + nextOff
			nextFree := pickup + p.trip[j] + in.Rules.DropoffDwell
			add(int32(j*offs+int(nextOff)), pickup, profit+weightOf(j, int(nextOff)), recentAfter(recent, int32(j), nextFree), id)
		}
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
		return result, nil
	}
	var trips []int
	for id := bestLabel; id >= 0; id = labels[id].parent {
		trips = append(trips, int(labels[id].state)/offs)
	}
	for a, b := 0, len(trips)-1; a < b; a, b = a+1, b-1 {
		trips[a], trips[b] = trips[b], trips[a]
	}
	result.Chain.Trips = trips
	result.Weight = bestValue
	stops, err := Replay(in, p.t, result.Chain)
	if err != nil {
		return PricedChain{}, fmt.Errorf("priced chain of shift %s does not replay: %w", shift.ID, err)
	}
	for _, st := range stops {
		result.Long = append(result.Long, st.Wait > in.Rules.LongWait)
	}
	return result, nil
}
