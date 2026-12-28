#!/usr/bin/env python3
"""Column generation and branch and price for the offline optimal solver.

The Go program rhs-optimal prices shifts: for one shift it returns the
elementary chain with the largest total weight. This script solves the
master linear programs with HiGHS through scipy, adds priced chains, and
branches when the relaxation is fractional.

Solve A maximizes completed trips. Solve B finds the largest C such that C
trips can be completed with at most L(C) = C - ceil(0.9 C) trips whose wait
exceeds the p90 limit.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time

import numpy as np
import scipy.sparse as sp
from scipy.optimize import linprog

TOL = 1e-6


def log(message):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


class Pricer:
    def __init__(self, binary, common, workers=0, progress_interval="5s"):
        self.binary = binary
        self.common = common
        self.workers = workers
        self.progress_interval = progress_interval
        self.calls = 0

    def price(self, short, long, forbidden, workdir, tag, positive_only=False):
        request = os.path.join(workdir, f"price_request_{tag}.json")
        response = os.path.join(workdir, f"price_response_{tag}.json")
        with open(request, "w") as f:
            json.dump({
                "short": list(map(float, short)),
                "long": list(map(float, long)),
                "forbidden": sorted(forbidden),
                "positive_only": bool(positive_only),
            }, f)
        cmd = [self.binary, "price", *self.common, "-input", request, "-output", response]
        if self.workers > 0:
            cmd.extend(["-workers", str(self.workers)])
        if self.progress_interval is not None:
            cmd.extend(["-progress-interval", str(self.progress_interval)])
        if positive_only:
            cmd.append("-positive-only")
        sys.stdout.flush()
        sys.stderr.flush()
        subprocess.run(cmd, check=True)
        with open(response) as f:
            data = json.load(f)
        os.remove(request)
        os.remove(response)
        self.calls += 1
        return data["chains"]


class Column:
    __slots__ = ("shift", "trips", "long")

    def __init__(self, shift, trips, long):
        self.shift = shift
        self.trips = list(trips)
        self.long = list(long)

    def key(self):
        return (self.shift, tuple(self.trips))


class Node:
    """A branch-and-price node: requests forced to be served or not served."""

    def __init__(self, forced_in=(), forced_out=()):
        self.forced_in = frozenset(forced_in)
        self.forced_out = frozenset(forced_out)


class SolverOptions:
    """How every master linear program is solved and logged."""

    def __init__(self, method="highs", time_limit=600.0, display=True,
                 select_duals=True, dual_time_limit=10.0):
        self.method = method
        self.time_limit = time_limit
        self.display = display
        self.select_duals = select_duals
        self.dual_time_limit = dual_time_limit
        self.solves = 0


SOLVER = SolverOptions()


def pricing_short_weights(u, v, n, forced):
    short = np.ones(n) - u[:n]
    for r, j in enumerate(forced):
        short[j] -= v[r]
    return short


def verify_optimal_duals(A_ub, b_ub, A_eq, b_eq, cost, value, u_cand, v_cand, tol=1e-6):
    """Check that (u_cand, v_cand) is dual feasible and optimal for the master LP."""
    u_arr = np.asarray(u_cand, dtype=float)
    v_arr = np.asarray(v_cand, dtype=float)
    if not (np.all(np.isfinite(u_arr)) and np.all(np.isfinite(v_arr))):
        return False, None, None
    if np.any(u_arr < -1e-7):
        return False, None, None
    u_clean = np.maximum(u_arr, 0.0)
    if len(cost) > 0:
        lhs = np.asarray(A_ub.T @ u_clean).ravel()
        if A_eq is not None and A_eq.shape[0] > 0:
            lhs = lhs + np.asarray(A_eq.T @ v_arr).ravel()
        if float(np.min(lhs + cost)) < -tol:
            return False, None, None
    dual_obj = float(np.dot(b_ub, u_clean))
    if b_eq is not None and len(b_eq) > 0:
        dual_obj += float(np.dot(b_eq, v_arr))
    if abs(dual_obj - value) > max(1e-5, 1e-6 * abs(value)):
        return False, None, None
    return True, u_clean, v_arr


def select_optimal_duals(A_ub, b_ub, A_eq, b_eq, cost, value, u_orig, v_orig, n, forced, time_limit=10.0):
    """Pick an equally optimal dual vector with fewer positive pricing weights.

    Minimizes sum_j max(0, 1 - u_j - v_j) subject to dual feasibility on all
    current columns and dual objective <= value. Verifies feasibility and
    optimality before accepting; otherwise falls back to (u_orig, v_orig).
    """
    n_ub = A_ub.shape[0]
    n_eq = A_eq.shape[0] if A_eq is not None else 0
    n_cols = A_ub.shape[1]
    orig_short = pricing_short_weights(u_orig, v_orig, n, forced)
    orig_pos = int(np.sum(orig_short > TOL))
    orig_pos_sum = float(np.sum(np.maximum(orig_short, 0.0)))
    if orig_pos == 0 or n_cols == 0 or time_limit <= 0:
        return u_orig, v_orig, "kept-original"

    # Variables: [u (n_ub), v (n_eq), p (n)] where p_j >= 1 - u_j - v_j, p_j >= 0.
    total_vars = n_ub + n_eq + n
    c_sel = np.zeros(total_vars)
    c_sel[:n] = 1e-6
    c_sel[n:n_ub] = 1e-5
    c_sel[n_ub + n_eq:] = 1.0

    # Block 1: -A_ub^T u - A_eq^T v <= cost  (dual feasibility for every column)
    zero_col_p = sp.csc_matrix((n_cols, n))
    if n_eq > 0:
        block_feas = sp.hstack([-A_ub.T, -A_eq.T, zero_col_p], format="csc")
    else:
        block_feas = sp.hstack([-A_ub.T, zero_col_p], format="csc")

    # Block 2: b_ub^T u + b_eq^T v <= value + 1e-7  (dual optimality)
    opt_row = np.zeros((1, total_vars))
    opt_row[0, :n_ub] = b_ub
    if n_eq > 0:
        opt_row[0, n_ub:n_ub + n_eq] = b_eq
    block_opt = sp.csc_matrix(opt_row)

    # Block 3: -u_j - v_j - p_j <= -1.0  for j = 0..n-1
    ri = list(range(n)) + list(range(n))
    ci = list(range(n)) + list(range(n_ub + n_eq, n_ub + n_eq + n))
    vi = [-1.0] * (2 * n)
    for r, j in enumerate(forced):
        ri.append(j)
        ci.append(n_ub + r)
        vi.append(-1.0)
    block_pos = sp.csc_matrix((vi, (ri, ci)), shape=(n, total_vars))

    A_sel = sp.vstack([block_feas, block_opt, block_pos], format="csc")
    b_sel = np.concatenate([cost, [value + 1e-7], -np.ones(n)])
    bounds = [(0, None)] * n_ub + [(None, None)] * n_eq + [(0, None)] * n

    started = time.monotonic()
    res = linprog(c_sel, A_ub=A_sel, b_ub=b_sel, bounds=bounds, method="highs",
                  options={"disp": False, "time_limit": time_limit})
    elapsed = time.monotonic() - started
    if res.status != 0 or res.x is None:
        return u_orig, v_orig, f"fallback-status-{res.status} ({elapsed:.3f} s)"

    u_cand = res.x[:n_ub]
    v_cand = res.x[n_ub:n_ub + n_eq] if n_eq > 0 else np.zeros(0)
    ok, u_clean, v_clean = verify_optimal_duals(A_ub, b_ub, A_eq, b_eq, cost, value, u_cand, v_cand)
    if not ok:
        return u_orig, v_orig, f"fallback-verify ({elapsed:.3f} s)"

    cand_short = pricing_short_weights(u_clean, v_clean, n, forced)
    cand_pos = int(np.sum(cand_short > TOL))
    cand_pos_sum = float(np.sum(np.maximum(cand_short, 0.0)))
    if cand_pos < orig_pos or (cand_pos == orig_pos and cand_pos_sum < orig_pos_sum - TOL):
        return u_clean, v_clean, f"selected ({orig_pos}->{cand_pos} positive, {elapsed:.3f} s)"
    return u_orig, v_orig, f"kept-original ({elapsed:.3f} s)"


class Master:
    def __init__(self, requests, shifts, columns):
        self.n = requests
        self.m = shifts
        self.columns = columns
        self.keys = {c.key() for c in columns}

    def add(self, column):
        if column.key() not in self.keys and column.trips:
            self.keys.add(column.key())
            self.columns.append(column)
            return True
        return False

    def solve(self, node, long_limit):
        """Solve the master LP of a node. Returns (value, cols, x, duals) or None if infeasible."""
        cols = [c for c in self.columns if not (set(c.trips) & node.forced_out)]
        forced = sorted(node.forced_in)
        shift_base = self.n
        long_row = self.n + self.m
        n_ub = self.n + self.m + (1 if long_limit is not None else 0)
        ri, ci, vi = [], [], []
        for k, c in enumerate(cols):
            for j in c.trips:
                ri.append(j); ci.append(k); vi.append(1.0)
            ri.append(shift_base + c.shift); ci.append(k); vi.append(1.0)
            if long_limit is not None:
                count = sum(1 for x in c.long if x)
                if count:
                    ri.append(long_row); ci.append(k); vi.append(float(count))
        A_ub = sp.csc_matrix((vi, (ri, ci)), shape=(n_ub, len(cols)))
        b_ub = np.ones(n_ub)
        if long_limit is not None:
            b_ub[long_row] = long_limit
        # forced served: coverage == 1
        ri, ci, vi = [], [], []
        for r, j in enumerate(forced):
            for k, c in enumerate(cols):
                if j in c.trips:
                    ri.append(r); ci.append(k); vi.append(1.0)
        A_eq = sp.csc_matrix((vi, (ri, ci)), shape=(len(forced), len(cols)))
        b_eq = np.ones(len(forced))
        cost = np.array([-float(len(c.trips)) for c in cols])
        rows = n_ub + len(forced)
        nonzeros = int(A_ub.nnz + A_eq.nnz)
        SOLVER.solves += 1
        solve_number = SOLVER.solves
        shape = f"{rows} rows, {len(cols)} columns, {nonzeros} nonzeros, method {SOLVER.method}"
        log(f"master linear program {solve_number} start: {shape}, time limit {SOLVER.time_limit:g} s")
        started = time.monotonic()
        result = linprog(cost, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq if forced else None, b_eq=b_eq if forced else None,
                         bounds=(0, None), method=SOLVER.method,
                         options={"disp": SOLVER.display, "time_limit": SOLVER.time_limit})
        elapsed = time.monotonic() - started
        objective = f", objective {-result.fun:.6f}" if result.status == 0 else ""
        log(f"master linear program {solve_number} end: {shape}, status {result.status} ({result.message.strip()})"
            f"{objective}, elapsed {elapsed:.3f} s")
        if result.status == 2:
            return None
        if result.status == 1:
            raise RuntimeError(f"master linear program {solve_number} stopped at its time limit of "
                               f"{SOLVER.time_limit:g} s without an optimal solution: {shape}; {result.message.strip()}")
        if result.status != 0:
            raise RuntimeError(f"master linear program {solve_number} failed: {shape}; {result.message}")
        value = -float(result.fun)
        u = np.maximum(-np.asarray(result.ineqlin.marginals, dtype=float), 0.0)
        v = -np.asarray(result.eqlin.marginals, dtype=float) if forced else np.zeros(0)
        dual_note = "original"
        if SOLVER.select_duals:
            u, v, dual_note = select_optimal_duals(
                A_ub, b_ub, A_eq if forced else None, b_eq if forced else None,
                cost, value, u, v, self.n, forced,
                time_limit=min(SOLVER.dual_time_limit, SOLVER.time_limit),
            )
        duals = {
            "request": u[:self.n],
            "shift": u[shift_base:shift_base + self.m],
            "long": float(u[long_row]) if long_limit is not None else 0.0,
            "forced": {j: float(v[r]) for r, j in enumerate(forced)},
            "note": dual_note,
        }
        return value, cols, result.x, duals


def add_priced_chains(master, chains, shift_duals):
    added = 0
    positive_rc = 0
    best_reduced = 0.0
    for s, priced in enumerate(chains):
        trips = priced["chain"]["trips"] or []
        if not trips:
            continue
        reduced = priced["weight"] - shift_duals[s]
        if reduced > TOL:
            positive_rc += 1
            if reduced > best_reduced:
                best_reduced = reduced
            column = Column(s, trips, priced["long"])
            if master.add(column):
                added += 1
    return added, positive_rc, best_reduced


def column_generation(master, pricer, node, long_limit, workdir, label):
    rounds = 0
    while True:
        solved = master.solve(node, long_limit)
        if solved is None:
            return None
        value, cols, x, duals = solved
        short = np.ones(master.n) - duals["request"]
        for j, dv in duals["forced"].items():
            short[j] -= dv
        long = short - duals["long"]
        for j in node.forced_out:
            short[j] = -1e12
            long[j] = -1e12
        allowed_mask = np.ones(master.n, dtype=bool)
        for j in node.forced_out:
            allowed_mask[j] = False
        pos_cnt = int(np.sum(((short > 1e-12) | (long > 1e-12)) & allowed_mask))
        zero_cnt = int(np.sum((np.abs(short) <= 1e-12) & (np.abs(long) <= 1e-12) & allowed_mask))
        neg_cnt = int(np.sum((short < -1e-12) & (long < -1e-12) & allowed_mask))
        allowed_cnt = int(np.sum(allowed_mask))
        round_num = rounds + 1

        # Pass 1: price on positive-weight requests when that restricts the graph;
        # always verify with a full exact pass before declaring convergence.
        use_positive_pass = pos_cnt < allowed_cnt
        mode = "positive-only" if use_positive_pass else "exact"
        log(f"{label}: pricing round {round_num} start ({mode}): value {value:.6f}, "
            f"weights +{pos_cnt}/0:{zero_cnt}/-{neg_cnt}, duals {duals['note']}")
        started = time.monotonic()
        chains = pricer.price(short, long, node.forced_out, workdir, "round", positive_only=use_positive_pass)
        elapsed = time.monotonic() - started
        added, positive_rc, best_reduced = add_priced_chains(master, chains, duals["shift"])
        log(f"{label}: pricing round {round_num} end ({mode}): added {added} (positive reduced cost {positive_rc}, "
            f"max reduced cost {best_reduced:.6f}), elapsed {elapsed:.3f} s")

        if added == 0 and use_positive_pass:
            log(f"{label}: pricing round {round_num} exact verification start: value {value:.6f}")
            started = time.monotonic()
            chains = pricer.price(short, long, node.forced_out, workdir, "round", positive_only=False)
            elapsed = time.monotonic() - started
            added, positive_rc, best_reduced = add_priced_chains(master, chains, duals["shift"])
            log(f"{label}: pricing round {round_num} exact verification end: added {added} "
                f"(positive reduced cost {positive_rc}, max reduced cost {best_reduced:.6f}), elapsed {elapsed:.3f} s")

        rounds += 1
        if added == 0:
            return value, cols, x, duals, rounds


def self_integer_solve(master, node, long_limit):
    from scipy.optimize import milp, LinearConstraint, Bounds
    cols = [c for c in master.columns if not (set(c.trips) & node.forced_out)]
    if not cols:
        if node.forced_in:
            return None
        return 0.0, []
    n_rows = master.n + master.m + (1 if long_limit is not None else 0)
    ri, ci, vi = [], [], []
    for k, c in enumerate(cols):
        for j in c.trips:
            ri.append(j); ci.append(k); vi.append(1.0)
        ri.append(master.n + c.shift); ci.append(k); vi.append(1.0)
        if long_limit is not None:
            count = sum(1 for x in c.long if x)
            if count:
                ri.append(master.n + master.m); ci.append(k); vi.append(float(count))
    A = sp.csc_matrix((vi, (ri, ci)), shape=(n_rows, len(cols)))
    lower = np.full(n_rows, -np.inf)
    upper = np.ones(n_rows)
    if long_limit is not None:
        upper[master.n + master.m] = long_limit
    for j in node.forced_in:
        lower[j] = 1.0
    constraints = LinearConstraint(A, lower, upper)
    result = milp(c=-np.array([float(len(c.trips)) for c in cols]), constraints=constraints,
                  integrality=np.ones(len(cols)), bounds=Bounds(0, 1))
    if result.status != 0:
        return None
    chosen = [cols[k] for k in range(len(cols)) if result.x[k] > 0.5]
    return -result.fun, chosen


def integral_solution(cols, x):
    chosen = [cols[k] for k in range(len(cols)) if x[k] > 1 - 1e-6]
    if all(x[k] > 1 - 1e-6 or x[k] < 1e-6 for k in range(len(cols))):
        return chosen
    return None


def coverage(master, cols, x):
    cover = np.zeros(master.n)
    for k, c in enumerate(cols):
        if x[k] > 1e-9:
            for j in c.trips:
                cover[j] += x[k]
    return cover


def branch_and_price(master, pricer, long_limit, workdir, label, incumbent=None):
    """Exact branch and price. Returns (best value, best columns)."""
    best_value = -1.0
    best_columns = []
    if incumbent is not None:
        best_value = incumbent
    stack = [Node()]
    nodes = 0
    while stack:
        node = stack.pop()
        nodes += 1
        result = column_generation(master, pricer, node, long_limit, workdir, label)
        if result is None:
            continue
        value, cols, x, duals, rounds = result
        if value <= best_value + 1e-6:
            continue
        chosen = integral_solution(cols, x)
        cover = coverage(master, cols, x)
        if chosen is None:
            # The relaxation is fractional. Solve the master as an integer
            # program over the columns generated so far. Those columns are a
            # subset of all columns, so its optimum is a lower bound on the
            # node's integer optimum, while the LP value is an upper bound.
            # When the two agree, the integer solution is optimal for the node.
            integer = self_integer_solve(master, node, long_limit)
            if integer is not None and integer[0] >= value - 1e-6:
                chosen = integer[1]
                if not chosen:
                    chosen = []
        if chosen is not None:
            served = int(round(sum(len(c.trips) for c in chosen)))
            if served > best_value:
                best_value = served
                best_columns = chosen
            continue
        # Branch on a request whose coverage is fractional; otherwise on a
        # column structure where coverage is integral but columns are not.
        fractional = [j for j in range(master.n) if 1e-6 < cover[j] < 1 - 1e-6 and j not in node.forced_in and j not in node.forced_out]
        if fractional:
            j = min(fractional, key=lambda j: abs(cover[j] - 0.5))
            stack.append(Node(node.forced_in, node.forced_out | {j}))
            stack.append(Node(node.forced_in | {j}, node.forced_out))
            continue
        # Coverage integral but solution fractional: two columns share a
        # shift or the fractions cancel. Branch on a fractional column by
        # forcing one of its requests... fall back to branching on a request
        # served by a fractional column that is not forced.
        candidates = set()
        for k, c in enumerate(cols):
            if 1e-6 < x[k] < 1 - 1e-6:
                candidates.update(c.trips)
        candidates -= node.forced_in
        candidates -= node.forced_out
        if not candidates:
            raise RuntimeError("fractional solution with no branching candidate")
        j = sorted(candidates)[0]
        stack.append(Node(node.forced_in, node.forced_out | {j}))
        stack.append(Node(node.forced_in | {j}, node.forced_out))
    log(f"{label}: branch and price finished, {nodes} nodes, pricing calls {pricer.calls}, value {best_value}")
    return best_value, best_columns


def long_limit(c):
    return c - math.ceil(0.9 * c - 1e-9)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--requests", required=True)
    parser.add_argument("--supply", required=True)
    parser.add_argument("--settings", required=True)
    parser.add_argument("--travel", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--wait-cap", default="750")
    parser.add_argument("--p90-limit", default="600")
    parser.add_argument("--skip-b", action="store_true")
    parser.add_argument("--lp-method", default="highs", choices=["highs", "highs-ds", "highs-ipm"],
                        help="HiGHS algorithm for every master linear program (default highs, which lets HiGHS choose)")
    parser.add_argument("--lp-time-limit", type=float, default=600.0,
                        help="seconds allowed for one master linear program before it fails loudly (default 600)")
    parser.add_argument("--pricing-workers", type=int, default=0,
                        help="parallel workers for rhs-optimal price (0 uses all available cores)")
    parser.add_argument("--pricing-progress-interval", default="5s",
                        help="progress log interval passed to rhs-optimal price (0s disables)")
    parser.add_argument("--dual-selection-time-limit", type=float, default=10.0,
                        help="seconds allowed for secondary optimal dual selection (default 10)")
    parser.add_argument("--no-dual-selection", dest="select_duals", action="store_false", default=True,
                        help="use HiGHS duals directly without secondary optimal dual selection")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--solver-disp", dest="solver_disp", action="store_true", default=True,
                         help="show the HiGHS log of every master linear program (default)")
    display.add_argument("--quiet-solver", dest="solver_disp", action="store_false",
                         help="hide the HiGHS log; the per-solve start and end lines are still written")
    args = parser.parse_args()
    if not args.lp_time_limit > 0:
        parser.error("--lp-time-limit must be positive")
    if args.pricing_workers < 0:
        parser.error("--pricing-workers must be non-negative")
    if args.dual_selection_time_limit < 0:
        parser.error("--dual-selection-time-limit must be non-negative")
    SOLVER.method = args.lp_method
    SOLVER.time_limit = args.lp_time_limit
    SOLVER.display = args.solver_disp
    SOLVER.select_duals = args.select_duals
    SOLVER.dual_time_limit = args.dual_selection_time_limit
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    common = ["-requests", args.requests, "-supply", args.supply, "-settings", args.settings, "-travel", args.travel,
              "-wait-cap", args.wait_cap, "-p90-limit", args.p90_limit]
    initial = os.path.join(args.work, "initial_columns.json")
    subprocess.run([args.binary, "initial", *common, "-output", initial], check=True)
    with open(initial) as f:
        data = json.load(f)
    columns = [Column(c["shift"], c["trips"], c["long"]) for c in data["columns"]]
    import csv
    with open(args.requests) as f:
        n = sum(1 for _ in csv.DictReader(f))
    with open(args.supply) as f:
        m = sum(1 for _ in csv.DictReader(f))
    master = Master(n, m, columns)
    pricer = Pricer(args.binary, common, workers=args.pricing_workers,
                    progress_interval=args.pricing_progress_interval)
    log(f"master linear programs: method {SOLVER.method}; time limit {SOLVER.time_limit:g} s; "
        f"HiGHS log {'on' if SOLVER.display else 'off'}; dual selection {'on' if SOLVER.select_duals else 'off'}")
    log(f"initial columns: {len(columns)}; requests {n}; shifts {m}")
    value_a, columns_a = branch_and_price(master, pricer, None, args.work, "solve A")
    write_solution(os.path.join(args.output, "solution_a.json"), columns_a)
    log(f"solve A: {int(round(value_a))} trips")
    summary = {"solve_a_completed": int(round(value_a))}
    if not args.skip_b:
        # Downward search from the solve A optimum.
        best_b = 0
        columns_b = []
        c = int(round(value_a))
        while c > best_b:
            limit = long_limit(c)
            value, chosen = branch_and_price(master, pricer, limit, args.work, f"solve B candidate {c} (long limit {limit})")
            value = int(round(value))
            if value >= c:
                best_b = value
                columns_b = chosen
                break
            # The maximum with this long limit is below c. Any larger
            # candidate with a long limit at least this large cannot exceed
            # value either, so continue downward at c - 1, but skip to value
            # + 1 if that is smaller: candidates above value are infeasible
            # when their long limit is >= limit, and long limits are
            # nondecreasing in C.
            c = min(c - 1, value)
        if best_b == 0 and c <= 0:
            pass
        write_solution(os.path.join(args.output, "solution_b.json"), columns_b)
        summary["solve_b_completed"] = best_b
        log(f"solve B: {best_b} trips")
    with open(os.path.join(args.output, "solve_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)


def write_solution(path, columns):
    chains = [{"shift_index": c.shift, "trips": c.trips} for c in columns if c.trips]
    with open(path, "w") as f:
        json.dump({"chains": chains}, f, indent=1)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        # A pricing or initial-column step that was killed by a signal, for
        # example by the out-of-memory killer, ends this script with status
        # 128 + signal, so the queue script can record that it was killed.
        if error.returncode < 0:
            print(f"a solver step was killed by signal {-error.returncode}: {error.cmd}", file=sys.stderr, flush=True)
            sys.exit(128 - error.returncode)
        sys.exit(error.returncode)
