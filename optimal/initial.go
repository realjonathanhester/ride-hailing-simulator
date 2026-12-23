package optimal

import "sort"

// InitialColumns builds a feasible starting set of columns: every feasible
// single trip on every shift, plus chains grown greedily.
func InitialColumns(in *Instance, t *Travel) (ColumnsFile, error) {
	var out ColumnsFile
	seen := map[string]bool{}
	add := func(c Chain) error {
		if len(c.Trips) == 0 {
			return nil
		}
		col, err := ColumnOf(in, t, c)
		if err != nil {
			return nil // infeasible chains are skipped
		}
		key := keyOf(c)
		if !seen[key] {
			seen[key] = true
			out.Columns = append(out.Columns, col)
		}
		return nil
	}
	n := len(in.Requests)
	for s := range in.Shifts {
		for j := 0; j < n; j++ {
			add(Chain{Shift: s, Trips: []int{j}})
		}
	}
	// Greedy: repeatedly give the earliest unserved request to the shift that
	// can serve it with the smallest wait, extending that shift's chain.
	order := make([]int, n)
	for j := range order {
		order[j] = j
	}
	sort.Slice(order, func(a, b int) bool { return in.Requests[order[a]].Requested < in.Requests[order[b]].Requested })
	chains := make([]Chain, len(in.Shifts))
	for s := range chains {
		chains[s] = Chain{Shift: s}
	}
	for _, j := range order {
		bestShift, bestWait := -1, int64(1<<62)
		for s := range chains {
			trial := Chain{Shift: s, Trips: append(append([]int(nil), chains[s].Trips...), j)}
			stops, err := Replay(in, t, trial)
			if err != nil {
				continue
			}
			if w := stops[len(stops)-1].Wait; w < bestWait {
				bestShift, bestWait = s, w
			}
		}
		if bestShift >= 0 {
			chains[bestShift].Trips = append(chains[bestShift].Trips, j)
		}
	}
	for _, c := range chains {
		for k := 1; k <= len(c.Trips); k++ {
			add(Chain{Shift: c.Shift, Trips: c.Trips[:k]})
		}
	}
	return out, nil
}

func keyOf(c Chain) string {
	b := make([]byte, 0, 8*len(c.Trips)+8)
	appendInt := func(v int) {
		b = append(b, byte(v), byte(v>>8), byte(v>>16), byte(v>>24))
	}
	appendInt(c.Shift)
	for _, j := range c.Trips {
		appendInt(j)
	}
	return string(b)
}
