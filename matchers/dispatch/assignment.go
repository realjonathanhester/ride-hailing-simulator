package dispatch

import (
	"fmt"
	"math"
)

// assignment.go is the batch assignment solver: a min-cost bipartite
// assignment (Hungarian algorithm) with one "leave unassigned" column per
// request, and the routing-call gating loop around it. It knows nothing
// about requests, cars or routers; batch.go builds the problem.

// batchEdge is one request-car pair of a batch problem. Row and Column index
// the problem's sorted requests and cars. Cost is the edge's current J: its
// lower bound until the edge is settled, then its exact J (or its tier-1
// estimate when the dollar rule skipped the routing call). An infeasible
// edge is never chosen.
type batchEdge struct {
	Row, Column int
	Cost        float64
	Settled     bool
	Infeasible  bool
	Exact       bool

	candidate *Candidate
}

// solveAssignment returns, for each row, the column it is assigned to, or
// -1 to leave it unassigned. It maximizes the number of assigned rows first
// and minimizes their total cost second: the per-row dummy column costs more
// than any full assignment of real edges. Rows and columns are taken in the
// given order (callers sort them by request ID and car ID), and the solver
// prefers lower indices on ties, so the result is deterministic.
func solveAssignment(rows, columns int, edges []*batchEdge) []int {
	assigned := make([]int, rows)
	for i := range assigned {
		assigned[i] = -1
	}
	if rows == 0 {
		return assigned
	}
	// dummy exceeds any assignment's total real cost; forbidden exceeds any
	// assignment that uses dummies.
	rowMax := make([]float64, rows)
	for _, e := range edges {
		if !e.Infeasible {
			rowMax[e.Row] = math.Max(rowMax[e.Row], math.Max(e.Cost, 0))
		}
	}
	dummy := 1.0
	for _, v := range rowMax {
		dummy += v
	}
	forbidden := dummy*float64(rows+1) + 1
	width := columns + rows // real columns, then one dummy per row
	cost := make([][]float64, rows)
	for i := range cost {
		cost[i] = make([]float64, width)
		for j := range cost[i] {
			cost[i][j] = forbidden
		}
		cost[i][columns+i] = dummy
	}
	for _, e := range edges {
		if !e.Infeasible && e.Cost < cost[e.Row][e.Column] {
			cost[e.Row][e.Column] = e.Cost
		}
	}
	for i, j := range hungarian(cost) {
		if j < columns && cost[i][j] < forbidden {
			assigned[i] = j
		}
	}
	return assigned
}

// hungarian solves the rectangular assignment problem (rows <= columns) by
// the shortest augmenting path method with potentials, O(rows² × columns).
// It returns the column of each row. Strict comparisons keep the lowest
// column index on ties.
func hungarian(cost [][]float64) []int {
	n, m := len(cost), len(cost[0])
	u, v := make([]float64, n+1), make([]float64, m+1)
	p, way := make([]int, m+1), make([]int, m+1)
	for i := 1; i <= n; i++ {
		p[0] = i
		j0 := 0
		minimum := make([]float64, m+1)
		used := make([]bool, m+1)
		for j := range minimum {
			minimum[j] = math.Inf(1)
		}
		for {
			used[j0] = true
			i0, delta, j1 := p[j0], math.Inf(1), 0
			for j := 1; j <= m; j++ {
				if used[j] {
					continue
				}
				if current := cost[i0-1][j-1] - u[i0] - v[j]; current < minimum[j] {
					minimum[j], way[j] = current, j0
				}
				if minimum[j] < delta {
					delta, j1 = minimum[j], j
				}
			}
			for j := 0; j <= m; j++ {
				if used[j] {
					u[p[j]] += delta
					v[j] -= delta
				} else {
					minimum[j] -= delta
				}
			}
			j0 = j1
			if p[j0] == 0 {
				break
			}
		}
		for j0 != 0 {
			j1 := way[j0]
			p[j0] = p[j1]
			j0 = j1
		}
	}
	out := make([]int, n)
	for j := 1; j <= m; j++ {
		if p[j] != 0 {
			out[p[j]-1] = j - 1
		}
	}
	return out
}

// gatedAssignment is the routing-call gating loop. It solves on the edges'
// current costs (lower bounds for unsettled edges), settles every chosen
// edge that is not settled yet, and solves again, until every chosen edge is
// settled. settle must settle the edge it is given (exact it, skip it under
// the dollar rule, or mark it infeasible), so each round settles at least one
// edge and the loop ends within len(edges)+1 solves. maxSolves caps the loop;
// reaching it is an error. It returns the assignment and the number of solves.
func gatedAssignment(rows, columns int, edges []*batchEdge, settle func(*batchEdge), maxSolves int) ([]int, int, error) {
	for solves := 1; ; solves++ {
		if solves > maxSolves {
			return nil, solves - 1, fmt.Errorf("dispatch: batch assignment still had unsettled chosen edges after %d solves (cap %d)", maxSolves, maxSolves)
		}
		assigned := solveAssignment(rows, columns, edges)
		var pending []*batchEdge
		for row, column := range assigned {
			if column < 0 {
				continue
			}
			for _, e := range edges {
				if e.Row == row && e.Column == column && !e.Infeasible && !e.Settled {
					pending = append(pending, e)
					break
				}
			}
		}
		if len(pending) == 0 {
			return assigned, solves, nil
		}
		for _, e := range pending {
			settle(e)
			if !e.Settled && !e.Infeasible {
				return nil, solves, fmt.Errorf("dispatch: batch assignment settle left edge (row %d, column %d) unsettled", e.Row, e.Column)
			}
		}
	}
}
