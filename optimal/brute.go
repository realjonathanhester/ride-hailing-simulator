package optimal

// BruteForce solves A and B by enumerating every way to assign requests to
// shifts and every order on each shift. It is only for small instances: the
// work grows faster than (shifts+1)^requests.
type BruteResult struct {
	A          int
	B          int
	SolutionA  Solution
	SolutionB  Solution
	FeasibleBs map[int]bool // C -> some solution completes exactly C trips with p90 <= limit
}

// BruteForce enumerates all solutions.
func BruteForce(in *Instance, t *Travel) (BruteResult, error) {
	n := len(in.Requests)
	m := len(in.Shifts)
	result := BruteResult{FeasibleBs: map[int]bool{}}
	assign := make([]int, n) // assign[j] = shift, or -1
	chains := make([][]int, m)
	evaluate := func() {
		// For each shift, try every order of its requests.
		var orders [][][]int
		for s := 0; s < m; s++ {
			var perms [][]int
			permute(chains[s], func(p []int) {
				cp := append([]int(nil), p...)
				perms = append(perms, cp)
			})
			orders = append(orders, perms)
		}
		var choose func(s int, sol Solution)
		choose = func(s int, sol Solution) {
			if s == m {
				metrics, _, err := Evaluate(in, t, sol)
				if err != nil {
					return
				}
				c := metrics.Completed
				if c > result.A {
					result.A = c
					result.SolutionA = cloneSolution(sol)
				}
				if metrics.P90Wait <= in.Rules.P90Limit && c > result.B {
					result.B = c
					result.SolutionB = cloneSolution(sol)
				}
				if metrics.P90Wait <= in.Rules.P90Limit {
					result.FeasibleBs[c] = true
				}
				return
			}
			for _, p := range orders[s] {
				next := Solution{Chains: append(append([]Chain(nil), sol.Chains...), Chain{Shift: s, Trips: p})}
				choose(s+1, next)
			}
		}
		choose(0, Solution{})
	}
	var enumerate func(j int)
	enumerate = func(j int) {
		if j == n {
			for s := range chains {
				chains[s] = chains[s][:0]
			}
			for r, s := range assign {
				if s >= 0 {
					chains[s] = append(chains[s], r)
				}
			}
			evaluate()
			return
		}
		assign[j] = -1
		enumerate(j + 1)
		for s := 0; s < m; s++ {
			assign[j] = s
			enumerate(j + 1)
		}
	}
	enumerate(0)
	return result, nil
}

func permute(values []int, visit func([]int)) {
	a := append([]int(nil), values...)
	var rec func(k int)
	rec = func(k int) {
		if k == len(a) {
			visit(a)
			return
		}
		for i := k; i < len(a); i++ {
			a[k], a[i] = a[i], a[k]
			rec(k + 1)
			a[k], a[i] = a[i], a[k]
		}
	}
	rec(0)
}

func cloneSolution(s Solution) Solution {
	out := Solution{}
	for _, c := range s.Chains {
		out.Chains = append(out.Chains, Chain{Shift: c.Shift, Trips: append([]int(nil), c.Trips...)})
	}
	return out
}
