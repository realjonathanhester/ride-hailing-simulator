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
import csv
import hashlib
import json
import math
import os
import subprocess
import sys
import time

import highspy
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
        self.shift = int(shift)
        self.trips = [int(t) for t in trips]
        self.long = [bool(x) for x in long]

    def key(self):
        return (self.shift, tuple(self.trips))

    def to_list(self):
        return [self.shift, self.trips, self.long]

    @classmethod
    def from_list(cls, item):
        return cls(item[0], item[1], item[2])


class Node:
    """A branch-and-price node: requests forced to be served or not served."""

    def __init__(self, forced_in=(), forced_out=()):
        self.forced_in = frozenset(forced_in)
        self.forced_out = frozenset(forced_out)


class SolverOptions:
    """How every master linear program and column generation loop runs."""

    def __init__(self, method="highs", time_limit=600.0, display=True,
                 select_duals=True, dual_time_limit=10.0,
                 stabilization_alpha=0.5, purge_threshold=15000,
                 purge_age=2, purge_rc_threshold=0.05,
                 integer_bound_every=5, integer_bound_time_limit=15.0,
                 checkpoint=True, checkpoint_file=None, inputs=None,
                 max_rounds=0, stop_gap=0, pricing_workers=0,
                 bounded_solve=False, bounded_wall_time_limit=0.0,
                 bounded_gain_window=0, bounded_gain_threshold=0.0,
                 bounded_stop_immediately=False, bounded_integer_time_limit=300.0,
                 bounded_integer_max_columns=0, bounded_solve_b_pricing_rounds=0,
                 bounded_target_completed=7527):
        self.method = method
        self.time_limit = time_limit
        self.display = display
        self.select_duals = select_duals
        self.dual_time_limit = dual_time_limit
        self.stabilization_alpha = stabilization_alpha
        self.purge_threshold = purge_threshold
        self.purge_age = purge_age
        self.purge_rc_threshold = purge_rc_threshold
        self.integer_bound_every = integer_bound_every
        self.integer_bound_time_limit = integer_bound_time_limit
        self.checkpoint = checkpoint
        self.checkpoint_file = checkpoint_file
        self.inputs = inputs
        self.max_rounds = max_rounds
        self.stop_gap = stop_gap
        self.pricing_workers = pricing_workers
        self.bounded_solve = bounded_solve
        self.bounded_wall_time_limit = bounded_wall_time_limit
        self.bounded_gain_window = bounded_gain_window
        self.bounded_gain_threshold = bounded_gain_threshold
        self.bounded_stop_immediately = bounded_stop_immediately
        self.bounded_integer_time_limit = bounded_integer_time_limit
        self.bounded_integer_max_columns = bounded_integer_max_columns
        self.bounded_solve_b_pricing_rounds = bounded_solve_b_pricing_rounds
        self.bounded_target_completed = bounded_target_completed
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


def select_optimal_duals(A_ub, b_ub, A_eq, b_eq, cost, value, u_orig, v_orig, n, forced,
                         time_limit=10.0, x=None):
    """Pick an equally optimal dual vector with fewer positive pricing weights.

    Minimizes sum_j max(0, 1 - u_j - v_j) subject to dual feasibility and
    optimality on all current columns. When the primal solution x is provided,
    dual optimality is enforced via sparse complementary slackness (u_i = 0 on
    slack inequality rows and equality on active columns), avoiding a dense
    optimality row. Always verifies feasibility and optimality before accepting;
    otherwise falls back to (u_orig, v_orig).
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

    # Block pos: -u_j - v_j - p_j <= -1.0 for j = 0..n-1
    ri = list(range(n)) + list(range(n))
    ci = list(range(n)) + list(range(n_ub + n_eq, n_ub + n_eq + n))
    vi = [-1.0] * (2 * n)
    for r, j in enumerate(forced):
        ri.append(j)
        ci.append(n_ub + r)
        vi.append(-1.0)
    block_pos = sp.csc_matrix((vi, (ri, ci)), shape=(n, total_vars))

    started = time.monotonic()
    if x is not None:
        # Sparse complementary slackness formulation (exact by strong duality):
        # 1) u_i == 0 whenever b_ub[i] - (A_ub @ x)[i] > 1e-6
        # 2) (A_ub^T u + A_eq^T v)_k == -cost_k for active columns (x[k] > 1e-7)
        # 3) -(A_ub^T u + A_eq^T v)_k <= cost_k for inactive columns (x[k] <= 1e-7)
        x_arr = np.asarray(x, dtype=float)
        usage = np.asarray(A_ub @ x_arr).ravel()
        slack = b_ub - usage
        active_cols = np.where(x_arr > 1e-7)[0]
        inactive_cols = np.where(x_arr <= 1e-7)[0]

        bounds = [(0.0, 0.0) if slack[i] > 1e-6 else (0.0, None) for i in range(n_ub)]
        bounds += [(None, None)] * n_eq + [(0.0, None)] * n

        A_eq_sel = None
        b_eq_sel = None
        if len(active_cols) > 0:
            zero_act_p = sp.csc_matrix((len(active_cols), n))
            if n_eq > 0:
                A_eq_sel = sp.hstack([A_ub[:, active_cols].T, A_eq[:, active_cols].T, zero_act_p], format="csc")
            else:
                A_eq_sel = sp.hstack([A_ub[:, active_cols].T, zero_act_p], format="csc")
            b_eq_sel = -cost[active_cols]

        if len(inactive_cols) > 0:
            zero_inact_p = sp.csc_matrix((len(inactive_cols), n))
            if n_eq > 0:
                block_inact = sp.hstack([-A_ub[:, inactive_cols].T, -A_eq[:, inactive_cols].T, zero_inact_p], format="csc")
            else:
                block_inact = sp.hstack([-A_ub[:, inactive_cols].T, zero_inact_p], format="csc")
            A_sel = sp.vstack([block_inact, block_pos], format="csc")
            b_sel = np.concatenate([cost[inactive_cols], -np.ones(n)])
        else:
            A_sel = block_pos
            b_sel = -np.ones(n)

        res = linprog(c_sel, A_ub=A_sel, b_ub=b_sel, A_eq=A_eq_sel, b_eq=b_eq_sel,
                      bounds=bounds, method="highs",
                      options={"disp": False, "time_limit": time_limit})
    else:
        zero_col_p = sp.csc_matrix((n_cols, n))
        if n_eq > 0:
            block_feas = sp.hstack([-A_ub.T, -A_eq.T, zero_col_p], format="csc")
        else:
            block_feas = sp.hstack([-A_ub.T, zero_col_p], format="csc")
        opt_row = np.zeros((1, total_vars))
        opt_row[0, :n_ub] = b_ub
        if n_eq > 0:
            opt_row[0, n_ub:n_ub + n_eq] = b_eq
        block_opt = sp.csc_matrix(opt_row)
        A_sel = sp.vstack([block_feas, block_opt, block_pos], format="csc")
        b_sel = np.concatenate([cost, [value + 1e-7], -np.ones(n)])
        bounds = [(0, None)] * n_ub + [(None, None)] * n_eq + [(0, None)] * n
        res = linprog(c_sel, A_ub=A_sel, b_ub=b_sel, bounds=bounds, method="highs",
                      options={"disp": False, "time_limit": time_limit})

    elapsed = time.monotonic() - started
    retried = ""
    if res.status == 1 and time_limit > 0:
        # The selection hit its time limit. Retry once with three times the
        # limit before falling back to the raw duals, which are often degenerate.
        retry_limit = 3.0 * time_limit
        retry_started = time.monotonic()
        if x is not None:
            res = linprog(c_sel, A_ub=A_sel, b_ub=b_sel, A_eq=A_eq_sel, b_eq=b_eq_sel,
                          bounds=bounds, method="highs",
                          options={"disp": False, "time_limit": retry_limit})
        else:
            res = linprog(c_sel, A_ub=A_sel, b_ub=b_sel, bounds=bounds, method="highs",
                          options={"disp": False, "time_limit": retry_limit})
        elapsed += time.monotonic() - retry_started
        retried = f", retried with limit {retry_limit:g} s"
    if res.status != 0 or res.x is None:
        return u_orig, v_orig, f"fallback-status-{res.status} ({elapsed:.3f} s{retried})"

    u_cand = res.x[:n_ub]
    v_cand = res.x[n_ub:n_ub + n_eq] if n_eq > 0 else np.zeros(0)
    ok, u_clean, v_clean = verify_optimal_duals(A_ub, b_ub, A_eq, b_eq, cost, value, u_cand, v_cand)
    if not ok:
        return u_orig, v_orig, f"fallback-verify ({elapsed:.3f} s)"

    cand_short = pricing_short_weights(u_clean, v_clean, n, forced)
    cand_pos = int(np.sum(cand_short > TOL))
    cand_pos_sum = float(np.sum(np.maximum(cand_short, 0.0)))
    if cand_pos < orig_pos or (cand_pos == orig_pos and cand_pos_sum < orig_pos_sum - TOL):
        return u_clean, v_clean, f"selected ({orig_pos}->{cand_pos} positive, {elapsed:.3f} s{retried})"
    return u_orig, v_orig, f"kept-original ({elapsed:.3f} s{retried})"


def duals_are_selected(duals):
    """True when the duals are verified optimal duals that are not raw fallback duals."""
    note = str(duals.get("note", ""))
    return not note.startswith("fallback")


def copy_duals(duals, note=None):
    return {
        "request": np.asarray(duals["request"], dtype=float).copy(),
        "shift": np.asarray(duals["shift"], dtype=float).copy(),
        "long": float(duals["long"]),
        "forced": dict(duals["forced"]),
        "note": note if note is not None else duals.get("note", "rmp"),
    }


def center_looks_contaminated(u_hat, n):
    """Heuristic for a stability center that absorbed raw fallback duals.

    Selected duals on the 64 requests per minute instance leave about 1,800 to
    2,000 requests with positive pricing weight, while raw fallback duals leave
    about 5,400 to 6,100. A center with more than half of the requests positive
    is treated as contaminated. The center only guides pricing, so a wrong
    decision here changes speed but not exactness.
    """
    if u_hat is None:
        return False
    short = np.ones(n) - np.asarray(u_hat["request"], dtype=float)[:n]
    for j, dv in u_hat.get("forced", {}).items():
        short[j] -= dv
    return int(np.sum(short > 1e-12)) > n // 2


def compute_lagrangian_bound(chains, u_req, u_shift, u_long, u_forced, long_limit):
    """Lagrangian upper bound for any non-negative dual vector when pricing is exact.

    L(u, v) = sum_j u_j + u_long * L + sum_{j in forced} v_j + sum_s max(u_shift[s], weight_s*).
    When (u, v) is master-optimal, this equals Z_RMP + sum_s max(0, max_rc_s).
    """
    bound = float(np.sum(u_req))
    if long_limit is not None:
        bound += float(u_long) * float(long_limit)
    if u_forced:
        bound += float(sum(u_forced.values()))
    for s, priced in enumerate(chains):
        w = float(priced.get("weight", 0.0))
        us = float(u_shift[s])
        bound += w if w > us else us
    return bound


class Master:
    def __init__(self, requests, shifts, columns):
        self.n = requests
        self.m = shifts
        self.columns = list(columns)
        self.initial_count = len(self.columns)
        self.keys = {c.key() for c in self.columns}
        self.last_active = {c.key(): 0 for c in self.columns}
        self._highs = None
        self._highs_sig = None
        self._highs_cols = []
        self._highs_col_keys = set()
        self._highs_artificial = []

    def _reset_model(self):
        self._highs = None
        self._highs_sig = None
        self._highs_cols = []
        self._highs_col_keys = set()
        self._highs_artificial = []

    def _add_columns_to_highs(self, h, cols_to_add, forced_index, long_limit):
        if not cols_to_add:
            return
        shift_base = self.n
        long_row = self.n + self.m
        eq_base = self.n + self.m + (1 if long_limit is not None else 0)
        starts = [0]
        indices = []
        values = []
        costs = np.empty(len(cols_to_add), dtype=np.float64)
        for k, c in enumerate(cols_to_add):
            costs[k] = -float(len(c.trips))
            for j in c.trips:
                indices.append(j)
                values.append(1.0)
                if j in forced_index:
                    indices.append(eq_base + forced_index[j])
                    values.append(1.0)
            indices.append(shift_base + c.shift)
            values.append(1.0)
            if long_limit is not None:
                count = sum(1 for flag in c.long if flag)
                if count:
                    indices.append(long_row)
                    values.append(float(count))
            starts.append(len(indices))
        h.addCols(
            len(cols_to_add),
            costs,
            np.zeros(len(cols_to_add), dtype=np.float64),
            np.full(len(cols_to_add), highspy.kHighsInf, dtype=np.float64),
            len(indices),
            np.array(starts[:-1], dtype=np.int32),
            np.array(indices, dtype=np.int32),
            np.array(values, dtype=np.float64),
        )

    def _build_highs_model(self, cols, forced, long_limit, artificial, big_m):
        h = highspy.Highs()
        n_ub = self.n + self.m + (1 if long_limit is not None else 0)
        n_eq = len(forced)
        n_rows = n_ub + n_eq
        lower = np.full(n_rows, -highspy.kHighsInf, dtype=np.float64)
        upper = np.ones(n_rows, dtype=np.float64)
        if long_limit is not None:
            upper[self.n + self.m] = float(long_limit)
        if n_eq > 0:
            lower[n_ub:] = 1.0
        h.addRows(
            n_rows, lower, upper, 0,
            np.array([], dtype=np.int32),
            np.array([], dtype=np.int32),
            np.array([], dtype=np.float64),
        )
        forced_index = {j: r for r, j in enumerate(forced)}
        self._add_columns_to_highs(h, cols, forced_index, long_limit)
        if artificial:
            starts = [0]
            indices = []
            values = []
            costs = np.full(len(artificial), float(big_m), dtype=np.float64)
            for j in artificial:
                indices.append(j)
                values.append(1.0)
                indices.append(n_ub + forced_index[j])
                values.append(1.0)
                starts.append(len(indices))
            h.addCols(
                len(artificial),
                costs,
                np.zeros(len(artificial), dtype=np.float64),
                np.full(len(artificial), highspy.kHighsInf, dtype=np.float64),
                len(indices),
                np.array(starts[:-1], dtype=np.int32),
                np.array(indices, dtype=np.int32),
                np.array(values, dtype=np.float64),
            )
        return h

    def _run_highs_lp(self, h, solve_number, shape, warm_start, n_vars):
        h.setOptionValue("output_flag", bool(SOLVER.display))
        h.setOptionValue("threads", max(1, SOLVER.pricing_workers) if SOLVER.pricing_workers > 0 else 0)
        if SOLVER.method == "highs-ipm":
            h.setOptionValue("solver", "ipm")
        elif SOLVER.method == "highs-ds":
            h.setOptionValue("solver", "simplex")
            h.setOptionValue("simplex_strategy", 1)
        else:
            if warm_start:
                # Adding columns to an optimal basis preserves primal feasibility,
                # so warm primal simplex avoids dual simplex degeneracy stalls.
                h.setOptionValue("solver", "simplex")
                h.setOptionValue("simplex_strategy", 4)
            elif n_vars >= 5000:
                h.setOptionValue("solver", "ipm")
            else:
                h.setOptionValue("solver", "choose")
        # Enforce the time limit on the monotonic clock so a host/VM pause that
        # advances HiGHS wall-clock time without using CPU does not kill the run.
        monotonic_elapsed = 0.0
        max_pause_retries = 5
        pause_retries = 0
        switched_to_ipm = False
        while True:
            remaining = max(1e-9, float(SOLVER.time_limit) - monotonic_elapsed)
            h.setOptionValue("time_limit", remaining)
            step_started = time.monotonic()
            h.run()
            monotonic_elapsed += time.monotonic() - step_started
            status = h.getModelStatus()
            if status != highspy.HighsModelStatus.kTimeLimit:
                return status, monotonic_elapsed
            if SOLVER.time_limit < 1.0 or monotonic_elapsed >= 0.95 * SOLVER.time_limit:
                return status, monotonic_elapsed
            if (not switched_to_ipm and SOLVER.method == "highs"
                    and warm_start and n_vars >= 5000):
                switched_to_ipm = True
                rem = max(1.0, float(SOLVER.time_limit) - monotonic_elapsed)
                log(f"master linear program {solve_number} warm primal simplex hit limit after "
                    f"{monotonic_elapsed:.3f} s monotonic; switching to ipm ({rem:.1f} s remaining)")
                h.setOptionValue("solver", "ipm")
                continue
            if pause_retries >= max_pause_retries:
                return status, monotonic_elapsed
            pause_retries += 1
            rem = max(1.0, float(SOLVER.time_limit) - monotonic_elapsed)
            log(f"master linear program {solve_number} hit wall-clock time limit after "
                f"{monotonic_elapsed:.3f} s monotonic (budget {rem:.1f} s remaining; possible host pause); "
                f"resuming from current basis (retry {pause_retries}/{max_pause_retries})")

    def add(self, column, round_num=0):
        k = column.key()
        if k not in self.keys and column.trips:
            self.keys.add(k)
            self.columns.append(column)
            self.last_active[k] = round_num
            return True
        return False

    def mark_active(self, cols, x, reduced_costs, round_num, rc_threshold=0.05):
        for k, col in enumerate(cols):
            if x[k] > 1e-7 or reduced_costs[k] > -rc_threshold:
                self.last_active[col.key()] = round_num

    def purge(self, round_num, threshold, max_age=2, protected_keys=(), forced_out=()):
        """Remove non-basic columns with persistently negative reduced cost.

        Initial columns, currently active columns, incumbent columns, and
        recently active or near-active columns are always retained. For every
        request, at least one column that covers it and survives the node's
        forced-out filter is retained. Any other purged column that is needed
        later is regenerated by exact pricing, and artificial columns keep a
        node feasible until pricing has regenerated a cover (see solve).
        """
        if threshold <= 0 or len(self.columns) <= threshold:
            return 0
        protected = set(protected_keys)
        forced_out = set(forced_out)
        keep = []
        for idx, col in enumerate(self.columns):
            k = col.key()
            keep.append(idx < self.initial_count or k in protected
                        or (round_num - self.last_active.get(k, 0)) <= max_age)
        covered = set()
        for idx, col in enumerate(self.columns):
            if keep[idx] and not (set(col.trips) & forced_out):
                covered.update(col.trips)
        for idx, col in enumerate(self.columns):
            if keep[idx] or (set(col.trips) & forced_out):
                continue
            if any(j not in covered for j in col.trips):
                keep[idx] = True
                covered.update(col.trips)
        kept = [col for idx, col in enumerate(self.columns) if keep[idx]]
        removed = len(self.columns) - len(kept)
        if removed > 0:
            self.columns = kept
            self.keys = {c.key() for c in kept}
            self.last_active = {c.key(): self.last_active.get(c.key(), 0) for c in kept}
        return removed

    def solve(self, node, long_limit):
        """Solve the master LP of a node.

        Returns (value, cols, x, duals, rc, artificial_used). Each forced-in
        request that no current column covers gets an artificial column with a
        big-M penalty, so the master stays feasible while the pool lacks a
        cover. artificial_used is the total artificial value in the solution;
        when it is positive the node is not yet known to be feasible, and the
        caller keeps pricing until either a real cover is generated or exact
        pricing proves that no improving column exists, in which case the node
        is infeasible. Returns None only if the solver reports infeasibility
        even with the artificial columns.
        """
        cols = [c for c in self.columns if not (set(c.trips) & node.forced_out)]
        forced = sorted(node.forced_in)
        covered = set()
        for c in cols:
            covered.update(c.trips)
        artificial = [j for j in forced if j not in covered]
        big_m = float(self.n + self.m + 1)
        shift_base = self.n
        long_row = self.n + self.m
        n_ub = self.n + self.m + (1 if long_limit is not None else 0)
        sig = (node.forced_in, node.forced_out, long_limit)

        # Reuse the persistent HiGHS model and its basis when the node and
        # artificial structure have not changed; otherwise rebuild cold.
        warm_start = False
        if (self._highs is not None and self._highs_sig == sig
                and not self._highs_artificial and not artificial):
            h = self._highs
            desired_keys = {c.key() for c in cols}
            del_indices = [i for i, c in enumerate(self._highs_cols) if c.key() not in desired_keys]
            if del_indices:
                h.deleteVars(len(del_indices), np.array(del_indices, dtype=np.int32))
                del_set = set(del_indices)
                self._highs_cols = [c for i, c in enumerate(self._highs_cols) if i not in del_set]
                self._highs_col_keys = {c.key() for c in self._highs_cols}
            new_cols = [c for c in cols if c.key() not in self._highs_col_keys]
            if new_cols:
                forced_index = {j: r for r, j in enumerate(forced)}
                self._add_columns_to_highs(h, new_cols, forced_index, long_limit)
                self._highs_cols.extend(new_cols)
                self._highs_col_keys.update(c.key() for c in new_cols)
            cols = list(self._highs_cols)
            warm_start = True
        else:
            h = self._build_highs_model(cols, forced, long_limit, artificial, big_m)
            self._highs = h
            self._highs_sig = sig
            self._highs_cols = list(cols)
            self._highs_col_keys = {c.key() for c in cols}
            self._highs_artificial = list(artificial)

        ri, ci, vi = [], [], []
        for k, c in enumerate(cols):
            for j in c.trips:
                ri.append(j); ci.append(k); vi.append(1.0)
            ri.append(shift_base + c.shift); ci.append(k); vi.append(1.0)
            if long_limit is not None:
                count = sum(1 for x in c.long if x)
                if count:
                    ri.append(long_row); ci.append(k); vi.append(float(count))
        for a, j in enumerate(artificial):
            ri.append(j); ci.append(len(cols) + a); vi.append(1.0)
        n_vars = len(cols) + len(artificial)
        A_ub = sp.csc_matrix((vi, (ri, ci)), shape=(n_ub, n_vars))
        b_ub = np.ones(n_ub)
        if long_limit is not None:
            b_ub[long_row] = long_limit
        ri, ci, vi = [], [], []
        for r, j in enumerate(forced):
            for k, c in enumerate(cols):
                if j in c.trips:
                    ri.append(r); ci.append(k); vi.append(1.0)
            if j in artificial:
                ri.append(r); ci.append(len(cols) + artificial.index(j)); vi.append(1.0)
        A_eq = sp.csc_matrix((vi, (ri, ci)), shape=(len(forced), n_vars))
        b_eq = np.ones(len(forced))
        cost = np.array([-float(len(c.trips)) for c in cols] + [big_m] * len(artificial))
        rows = n_ub + len(forced)
        nonzeros = int(A_ub.nnz + A_eq.nnz)
        shape_extra = f", artificial columns {len(artificial)}" if artificial else ""
        mode_tag = "warm" if warm_start else "cold"
        SOLVER.solves += 1
        solve_number = SOLVER.solves
        shape = f"{rows} rows, {n_vars} columns, {nonzeros} nonzeros, method {SOLVER.method} ({mode_tag}){shape_extra}"
        log(f"master linear program {solve_number} start: {shape}, time limit {SOLVER.time_limit:g} s")
        status, elapsed = self._run_highs_lp(h, solve_number, shape, warm_start, n_vars)
        info = h.getInfo()
        is_opt = status == highspy.HighsModelStatus.kOptimal
        is_infeas = status == highspy.HighsModelStatus.kInfeasible
        is_tlim = status == highspy.HighsModelStatus.kTimeLimit
        objective = f", objective {-float(info.objective_function_value):.6f}" if is_opt else ""
        log(f"master linear program {solve_number} end: {shape}, status {status}{objective}, elapsed {elapsed:.3f} s")
        if is_infeas:
            return None
        if is_tlim:
            raise RuntimeError(f"master linear program {solve_number} stopped at its time limit of "
                               f"{SOLVER.time_limit:g} s without an optimal solution: {shape}; {status}")
        if not is_opt:
            raise RuntimeError(f"master linear program {solve_number} failed: {shape}; {status}")
        sol = h.getSolution()
        x_full = np.asarray(sol.col_value, dtype=float)
        row_dual = np.asarray(sol.row_dual, dtype=float)
        value = -float(info.objective_function_value)
        u = np.maximum(-row_dual[:n_ub], 0.0)
        v = -row_dual[n_ub:n_ub + len(forced)] if forced else np.zeros(0)
        dual_note = "original"
        if SOLVER.select_duals:
            u, v, dual_note = select_optimal_duals(
                A_ub, b_ub, A_eq if forced else None, b_eq if forced else None,
                cost, value, u, v, self.n, forced,
                time_limit=min(SOLVER.dual_time_limit, SOLVER.time_limit),
                x=x_full,
            )
        rc = -cost - np.asarray(A_ub.T @ u).ravel()
        if forced:
            rc = rc - np.asarray(A_eq.T @ v).ravel()
        artificial_used = float(np.sum(x_full[len(cols):])) if artificial else 0.0
        x_real = np.asarray(x_full[:len(cols)], dtype=float)
        if artificial_used > 1e-7:
            # Report the trips served by real columns only.
            value = float(sum(len(c.trips) * x_real[k] for k, c in enumerate(cols)))
            log(f"master linear program {solve_number} uses artificial columns: artificial value "
                f"{artificial_used:.6f}, real trips {value:.6f}; the node stays open until pricing decides feasibility")
        duals = {
            "request": u[:self.n],
            "shift": u[shift_base:shift_base + self.m],
            "long": float(u[long_row]) if long_limit is not None else 0.0,
            "forced": {j: float(v[r]) for r, j in enumerate(forced)},
            "note": dual_note,
        }
        return value, cols, x_real, duals, rc[:len(cols)], artificial_used


def chain_reduced_cost(shift, trips, long_flags, duals):
    """Exact reduced cost of a column with respect to a master dual dict."""
    req = duals["request"]
    forced = duals["forced"]
    long_dual = duals["long"]
    rc = float(len(trips)) - float(duals["shift"][shift])
    for idx, j in enumerate(trips):
        rc -= float(req[j])
        if j in forced:
            rc -= float(forced[j])
        if long_dual != 0.0 and long_flags[idx]:
            rc -= long_dual
    return rc


def add_priced_chains(master, chains, rmp_duals, round_num=0, pricing_shift_duals=None):
    """Add priced chains whose true RMP reduced cost is strictly positive."""
    added = 0
    positive_rc = 0
    best_rmp_rc = 0.0
    best_pricing_rc = 0.0
    for s, priced in enumerate(chains):
        trips = priced["chain"]["trips"] or []
        if not trips:
            continue
        long_flags = priced["long"]
        if pricing_shift_duals is not None:
            p_rc = float(priced["weight"]) - float(pricing_shift_duals[s])
            if p_rc > best_pricing_rc:
                best_pricing_rc = p_rc
        rc_rmp = chain_reduced_cost(s, trips, long_flags, rmp_duals)
        if rc_rmp > TOL:
            positive_rc += 1
            if rc_rmp > best_rmp_rc:
                best_rmp_rc = rc_rmp
            column = Column(s, trips, long_flags)
            if master.add(column, round_num=round_num):
                added += 1
    if pricing_shift_duals is None:
        best_pricing_rc = best_rmp_rc
    return added, positive_rc, best_rmp_rc, best_pricing_rc


def build_pricing_weights(master_n, duals, forced_out):
    short = np.ones(master_n) - duals["request"]
    for j, dv in duals["forced"].items():
        short[j] -= dv
    long = short - duals["long"]
    for j in forced_out:
        short[j] = -1e12
        long[j] = -1e12
    return short, long


def blend_duals(u_hat, u_rmp, alpha):
    if u_hat is None or alpha <= 0.0:
        return {
            "request": u_rmp["request"].copy(),
            "shift": u_rmp["shift"].copy(),
            "long": float(u_rmp["long"]),
            "forced": dict(u_rmp["forced"]),
            "note": u_rmp.get("note", "original"),
        }
    beta = 1.0 - alpha
    forced = {}
    for j, dv in u_rmp["forced"].items():
        forced[j] = alpha * float(u_hat["forced"].get(j, dv)) + beta * float(dv)
    return {
        "request": alpha * u_hat["request"] + beta * u_rmp["request"],
        "shift": alpha * u_hat["shift"] + beta * u_rmp["shift"],
        "long": alpha * float(u_hat["long"]) + beta * float(u_rmp["long"]),
        "forced": forced,
        "note": f"smoothed(alpha={alpha:g},{u_rmp.get('note', '')})",
    }


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def travel_sha256(path, cache_dir):
    """Hash the travel-time file, reusing a cached hash while size and mtime match."""
    stat = os.stat(path)
    cache = os.path.join(cache_dir, "travel_hash_cache.json") if cache_dir else None
    key = {"path": os.path.abspath(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    if cache and os.path.exists(cache):
        try:
            with open(cache) as f:
                saved = json.load(f)
            if all(saved.get(k) == v for k, v in key.items()) and saved.get("sha256"):
                return saved["sha256"]
        except (OSError, ValueError):
            pass
    digest = file_sha256(path)
    if cache:
        try:
            tmp = cache + ".tmp"
            with open(tmp, "w") as f:
                json.dump({**key, "sha256": digest}, f)
            os.replace(tmp, cache)
        except OSError:
            pass
    return digest


def input_fingerprint(requests, supply, settings, travel, wait_cap, p90_limit, cache_dir):
    out = {}
    for name, path in (("requests", requests), ("supply", supply), ("settings", settings)):
        out[name] = {"path": os.path.abspath(path), "sha256": file_sha256(path)}
    out["travel"] = {"path": os.path.abspath(travel), "sha256": travel_sha256(travel, cache_dir)}
    out["wait_cap"] = str(wait_cap)
    out["p90_limit"] = str(p90_limit)
    return out


def inputs_match(saved, current):
    if not isinstance(saved, dict):
        return False
    for name in ("requests", "supply", "settings", "travel"):
        if not isinstance(saved.get(name), dict) or saved[name].get("sha256") != current[name]["sha256"]:
            return False
    return saved.get("wait_cap") == current["wait_cap"] and saved.get("p90_limit") == current["p90_limit"]


def sync_directory(path):
    fd = os.open(path or ".", os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_checkpoint(path, phase, long_limit, master, round_num, lp_value,
                    proven_ub, best_lb, best_lb_columns, u_hat, lp_history=None):
    payload = {
        "version": 2,
        "inputs": SOLVER.inputs,
        "phase": phase,
        "long_limit": long_limit,
        "n": master.n,
        "m": master.m,
        "initial_count": master.initial_count,
        "round": round_num,
        "lp_value": lp_value,
        "lp_history": list(lp_history[-64:]) if lp_history else [float(lp_value)],
        "proven_ub": proven_ub,
        "best_lb": best_lb,
        "columns": [c.to_list() for c in master.columns],
        "last_active": [master.last_active.get(c.key(), 0) for c in master.columns],
        "best_lb_columns": [c.to_list() for c in best_lb_columns],
        "u_hat": None if u_hat is None else {
            "request": u_hat["request"].tolist(),
            "shift": u_hat["shift"].tolist(),
            "long": float(u_hat["long"]),
            "forced": {str(k): float(v) for k, v in u_hat["forced"].items()},
            "note": u_hat.get("note", "checkpoint"),
        },
    }
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(payload, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    sync_directory(os.path.dirname(os.path.abspath(path)))
    log(f"checkpoint saved: path {path}, phase {phase}, round {round_num}, columns {len(master.columns)}, "
        f"lp_value {lp_value:.6f}, proven_lb {best_lb}, proven_ub {proven_ub:.6f}")


def load_checkpoint(path, phase, long_limit, master):
    if not path or not os.path.exists(path):
        return None
    with open(path) as f:
        data = json.load(f)
    if (data.get("phase") != phase or data.get("long_limit") != long_limit
            or data.get("n") != master.n or data.get("m") != master.m):
        return None
    if SOLVER.inputs is not None and not inputs_match(data.get("inputs"), SOLVER.inputs):
        raise RuntimeError(f"checkpoint refused: path {path} was written for different inputs or does not record "
                           f"its inputs; use a new work directory or stamp a verified checkpoint")
    cols = [Column.from_list(item) for item in data["columns"]]
    master.columns = cols
    master._reset_model()
    master.initial_count = int(data.get("initial_count", master.initial_count))
    master.keys = {c.key() for c in cols}
    last_active_list = data.get("last_active", [0] * len(cols))
    master.last_active = {cols[i].key(): int(last_active_list[i]) for i in range(len(cols))}
    best_lb_cols = [Column.from_list(item) for item in data.get("best_lb_columns", [])]
    u_hat_raw = data.get("u_hat")
    u_hat = None
    if u_hat_raw is not None:
        u_hat = {
            "request": np.asarray(u_hat_raw["request"], dtype=float),
            "shift": np.asarray(u_hat_raw["shift"], dtype=float),
            "long": float(u_hat_raw["long"]),
            "forced": {int(k): float(v) for k, v in u_hat_raw.get("forced", {}).items()},
            "note": u_hat_raw.get("note", "checkpoint"),
        }
        if center_looks_contaminated(u_hat, master.n):
            log(f"checkpoint center reset: path {path}, the stability center has more than "
                f"{master.n // 2} requests with positive pricing weight, which indicates raw fallback duals")
            u_hat = None
    raw_history = data.get("lp_history")
    if isinstance(raw_history, list) and raw_history:
        lp_history = [float(v) for v in raw_history]
    elif data.get("lp_value") is not None:
        lp_history = [float(data["lp_value"])]
    else:
        lp_history = []
    state = {
        "round": int(data.get("round", 0)),
        "proven_ub": float(data.get("proven_ub", float(master.n))),
        "best_lb": int(data.get("best_lb", -1)),
        "best_lb_columns": best_lb_cols,
        "u_hat": u_hat,
        "lp_history": lp_history,
    }
    log(f"checkpoint loaded: path {path}, phase {phase}, round {state['round']}, columns {len(master.columns)}, "
        f"proven_lb {state['best_lb']}, proven_ub {state['proven_ub']:.6f}")
    return state


def column_generation(master, pricer, node, long_limit, workdir, label,
                      checkpoint_path=None, max_rounds_override=None,
                      stop_immediately=False, wall_time_limit=0.0,
                      gain_window=0, gain_threshold=0.0):
    is_root = not node.forced_in and not node.forced_out
    use_ckpt = bool(SOLVER.checkpoint and is_root and checkpoint_path)
    eff_max_rounds = SOLVER.max_rounds if max_rounds_override is None else max_rounds_override
    rounds = 0
    proven_ub = float(master.n - len(node.forced_out))
    best_lb = -1
    best_lb_columns = []
    u_hat = None
    lp_history = []
    resumed = False
    cg_start = time.monotonic()

    if use_ckpt:
        loaded = load_checkpoint(checkpoint_path, label, long_limit, master)
        if loaded is not None:
            resumed = True
            rounds = loaded["round"]
            proven_ub = min(proven_ub, loaded["proven_ub"])
            best_lb = loaded["best_lb"]
            best_lb_columns = loaded["best_lb_columns"]
            u_hat = loaded["u_hat"]
            lp_history = list(loaded.get("lp_history", []))

    # Immediate stop on resume (or when max-rounds is already met on a resumed checkpoint).
    immediate_reason = None
    if is_root and stop_immediately:
        immediate_reason = "stop_immediately"
    elif is_root and resumed and eff_max_rounds > 0 and rounds >= eff_max_rounds:
        immediate_reason = "max_rounds"
    if immediate_reason is not None:
        solved = master.solve(node, long_limit)
        if solved is None:
            return None
        value, cols, x, duals, rc, artificial_used = solved
        if artificial_used <= 1e-7:
            ub_int = math.floor(proven_ub + 1e-6)
            final_gap = max(0, ub_int - best_lb) if best_lb >= 0 else None
            log(f"bound: {label} stopped immediately ({immediate_reason}) at round {rounds} "
                f"lp_value {value:.6f} proven_lb {best_lb} proven_ub {proven_ub:.6f} proven_gap {final_gap}")
            return {
                "status": "stopped_with_proven_gap",
                "stop_reason": immediate_reason,
                "lp_converged": False,
                "value": value,
                "cols": cols,
                "x": x,
                "duals": duals,
                "rounds": rounds,
                "proven_ub": proven_ub,
                "best_lb": best_lb,
                "best_lb_columns": best_lb_columns,
            }

    allowed_mask = np.ones(master.n, dtype=bool)
    for j in node.forced_out:
        allowed_mask[j] = False
    allowed_cnt = int(np.sum(allowed_mask))

    while True:
        solved = master.solve(node, long_limit)
        if solved is None:
            return None
        value, cols, x, duals, rc, artificial_used = solved
        node_artificial = artificial_used > 1e-7
        round_num = rounds + 1
        master.mark_active(cols, x, rc, round_num, rc_threshold=SOLVER.purge_rc_threshold)

        # Periodically solve the restricted master MILP for a proven integer lower bound.
        if (SOLVER.integer_bound_every > 0 and not node_artificial
                and (round_num % SOLVER.integer_bound_every == 0 or round_num == 1)):
            t_milp = time.monotonic()
            integer = self_integer_solve(master, node, long_limit, time_limit=SOLVER.integer_bound_time_limit, x_lp=x, lp_cols=cols, incumbent_cols=best_lb_columns)
            milp_elapsed = time.monotonic() - t_milp
            if integer is not None:
                lb_val = int(round(integer[0]))
                if lb_val > best_lb:
                    best_lb = lb_val
                    best_lb_columns = integer[1]
                log(f"{label}: integer lower bound round {round_num}: value {lb_val} (best {best_lb}), elapsed {milp_elapsed:.3f} s")

        # Exact early stop if proven integer LB meets floor(proven UB).
        if not node_artificial and best_lb >= 0 and best_lb >= math.floor(proven_ub + 1e-6):
            log(f"bound: {label} round {round_num} lp_value {value:.6f} proven_lb {best_lb} "
                f"proven_ub {proven_ub:.6f} proven_gap 0 (exact early stop)")
            return {
                "status": "optimal",
                "value": float(best_lb),
                "cols": best_lb_columns,
                "x": np.ones(len(best_lb_columns)),
                "duals": duals,
                "rounds": rounds,
                "proven_ub": proven_ub,
                "best_lb": best_lb,
                "best_lb_columns": best_lb_columns,
            }

        # Exact column purging of persistently negative reduced-cost non-basic columns.
        protected_keys = {cols[k].key() for k in range(len(cols)) if x[k] > 1e-7}
        protected_keys.update(c.key() for c in best_lb_columns)
        purged = master.purge(round_num, SOLVER.purge_threshold,
                              max_age=SOLVER.purge_age, protected_keys=protected_keys,
                              forced_out=node.forced_out)
        if purged > 0:
            log(f"{label}: purged {purged} inactive columns at round {round_num}, retained {len(master.columns)}")

        # Raw fallback duals are often degenerate. They never enter the
        # stability center, and when a previous center exists they are not used
        # for the first pricing pass either.
        selected = duals_are_selected(duals)
        if not selected and u_hat is not None:
            pricing_duals = copy_duals(u_hat, f"center, selection {duals.get('note', '')}")
            used_smoothed = True
            log(f"{label}: pricing round {round_num} dual selection fell back ({duals.get('note', '')}); "
                f"pricing with the previous stability center")
        else:
            alpha = SOLVER.stabilization_alpha if (u_hat is not None and selected) else 0.0
            pricing_duals = blend_duals(u_hat, duals, alpha) if alpha > 0.0 else duals
            used_smoothed = alpha > 0.0

        def run_pricing_pass(p_duals, pass_tag, force_exact=False):
            short, long_w = build_pricing_weights(master.n, p_duals, node.forced_out)
            pos_cnt = int(np.sum(((short > 1e-12) | (long_w > 1e-12)) & allowed_mask))
            zero_cnt = int(np.sum((np.abs(short) <= 1e-12) & (np.abs(long_w) <= 1e-12) & allowed_mask))
            neg_cnt = int(np.sum((short < -1e-12) & (long_w < -1e-12) & allowed_mask))
            use_pos = (not force_exact) and (pos_cnt < allowed_cnt)
            mode = "positive-only" if use_pos else "exact"
            log(f"{label}: pricing round {round_num} start ({mode}, {pass_tag}): value {value:.6f}, "
                f"weights +{pos_cnt}/0:{zero_cnt}/-{neg_cnt}, duals {p_duals['note']}")
            started = time.monotonic()
            chains = pricer.price(short, long_w, node.forced_out, workdir, "round", positive_only=use_pos)
            elapsed = time.monotonic() - started
            lag = compute_lagrangian_bound(chains, p_duals["request"], p_duals["shift"],
                                           p_duals["long"], p_duals["forced"], long_limit)
            added, positive_rc, best_rmp_rc, best_p_rc = add_priced_chains(
                master, chains, duals, round_num=round_num,
                pricing_shift_duals=p_duals["shift"],
            )
            log(f"{label}: pricing round {round_num} end ({mode}, {pass_tag}): added {added} "
                f"(positive reduced cost {positive_rc}, max reduced cost {best_rmp_rc:.6f}, "
                f"pricing max reduced cost {best_p_rc:.6f}), elapsed {elapsed:.3f} s")
            return added, positive_rc, best_rmp_rc, lag, (not use_pos)

        added, positive_rc, best_reduced, lag_val, was_exact = run_pricing_pass(
            pricing_duals, "smoothed" if used_smoothed else "rmp", force_exact=False
        )
        if was_exact:
            proven_ub = min(proven_ub, lag_val)

        # Mispricing fallback: if smoothed duals found no positive-RC column for the true RMP,
        # re-price directly with the true RMP duals before checking convergence.
        if added == 0 and used_smoothed:
            log(f"{label}: pricing round {round_num} mispricing fallback to true master duals")
            added, positive_rc, best_reduced, lag_val, was_exact = run_pricing_pass(
                duals, "rmp-fallback", force_exact=False
            )
            if was_exact:
                proven_ub = min(proven_ub, lag_val)
            if selected:
                u_hat = copy_duals(duals, "rmp")
            # Otherwise keep the previous center, which did not come from fallback duals.
        elif not selected:
            pass  # keep the previous center (possibly none)
        elif used_smoothed:
            u_hat = copy_duals(pricing_duals, "smoothed")
        else:
            u_hat = copy_duals(duals, "rmp")

        # Always verify with a full exact pass on the true RMP duals before declaring convergence.
        if added == 0 and not was_exact:
            log(f"{label}: pricing round {round_num} exact verification start: value {value:.6f}")
            added, positive_rc, best_reduced, lag_val, was_exact = run_pricing_pass(
                duals, "exact-verify", force_exact=True
            )
            proven_ub = min(proven_ub, lag_val)
            log(f"{label}: pricing round {round_num} exact verification end: added {added} "
                f"(positive reduced cost {positive_rc}, max reduced cost {best_reduced:.6f})")

        rounds += 1
        lp_history.append(float(value))
        ub_int = math.floor(proven_ub + 1e-6)
        proven_gap = (ub_int - best_lb) if best_lb >= 0 else None
        gap_str = str(max(0, proven_gap)) if proven_gap is not None else "unknown"
        log(f"bound: {label} round {rounds} lp_value {value:.6f} proven_lb {best_lb} "
            f"proven_ub {proven_ub:.6f} proven_gap {gap_str} lagrangian_estimate {lag_val:.6f}")
        log(f"round end: {label} round {rounds} columns {len(master.columns)} added {added} "
            f"lp_value {value:.6f} max_reduced_cost {best_reduced:.6f}")

        if use_ckpt:
            save_checkpoint(checkpoint_path, label, long_limit, master, rounds,
                            value, proven_ub, best_lb, best_lb_columns, u_hat, lp_history=lp_history)

        if added == 0 and node_artificial:
            # Exact pricing on optimal duals of the master with artificial
            # columns found no column with positive reduced cost, so no set of
            # real columns can replace the artificial columns: the node is
            # infeasible.
            log(f"{label}: node infeasible at round {rounds}: artificial value {artificial_used:.6f} "
                f"remains after exact pricing")
            return None

        if added == 0:
            proven_ub = min(proven_ub, value)
            return {
                "status": "optimal",
                "stop_reason": "lp_converged",
                "lp_converged": True,
                "value": value,
                "cols": cols,
                "x": x,
                "duals": duals,
                "rounds": rounds,
                "proven_ub": proven_ub,
                "best_lb": best_lb,
                "best_lb_columns": best_lb_columns,
            }

        # An early stop is not allowed while artificial columns are in use,
        # because the node's feasibility is not decided yet.
        hit_max_rounds = eff_max_rounds > 0 and rounds >= eff_max_rounds and not node_artificial
        hit_stop_gap = (SOLVER.stop_gap > 0 and proven_gap is not None and proven_gap <= SOLVER.stop_gap
                        and not node_artificial)
        hit_wall_time = (wall_time_limit > 0 and (time.monotonic() - cg_start) >= wall_time_limit
                         and not node_artificial)
        hit_gain = (gain_window > 0 and len(lp_history) > gain_window
                    and (lp_history[-1] - lp_history[-1 - gain_window]) < gain_threshold
                    and not node_artificial)
        if hit_max_rounds or hit_stop_gap or hit_wall_time or hit_gain:
            reasons = []
            if hit_max_rounds:
                reasons.append("max_rounds")
            if hit_stop_gap:
                reasons.append("stop_gap")
            if hit_wall_time:
                reasons.append("wall_time_limit")
            if hit_gain:
                reasons.append(f"lp_gain_below_threshold({lp_history[-1] - lp_history[-1 - gain_window]:.4f}<{gain_threshold:g})")
            stop_reason = ",".join(reasons)
            if best_lb < 0:
                integer = self_integer_solve(master, node, long_limit, time_limit=SOLVER.integer_bound_time_limit, x_lp=x, lp_cols=cols, incumbent_cols=best_lb_columns)
                if integer is not None:
                    best_lb = int(round(integer[0]))
                    best_lb_columns = integer[1]
            ub_int = math.floor(proven_ub + 1e-6)
            final_gap = max(0, ub_int - best_lb) if best_lb >= 0 else None
            if use_ckpt:
                save_checkpoint(checkpoint_path, label, long_limit, master, rounds,
                                value, proven_ub, best_lb, best_lb_columns, u_hat, lp_history=lp_history)
            log(f"bound: {label} stopped ({stop_reason}) at round {rounds} lp_value {value:.6f} proven_lb {best_lb} "
                f"proven_ub {proven_ub:.6f} proven_gap {final_gap}")
            return {
                "status": "stopped_with_proven_gap",
                "stop_reason": stop_reason,
                "lp_converged": False,
                "value": value,
                "cols": cols,
                "x": x,
                "duals": duals,
                "rounds": rounds,
                "proven_ub": proven_ub,
                "best_lb": best_lb,
                "best_lb_columns": best_lb_columns,
            }


def greedy_round_lp(cols, x_lp, node, long_limit):
    """Fast LP-guided greedy rounding returning a verified feasible integer solution."""
    if not cols or x_lp is None or len(x_lp) != len(cols):
        return None
    best_val = -1
    best_chosen = None
    for key_fn in (
        lambda k: (1 if x_lp[k] > 1.0 - 1e-6 else 0, float(x_lp[k]), len(cols[k].trips)),
        lambda k: (float(x_lp[k]) * len(cols[k].trips), float(x_lp[k])),
    ):
        order = sorted(range(len(cols)), key=key_fn, reverse=True)
        used_req = set()
        used_shift = set()
        long_used = 0
        chosen = []
        for k in order:
            c = cols[k]
            if c.shift in used_shift:
                continue
            if any(j in used_req for j in c.trips):
                continue
            lc = sum(1 for flag in c.long if flag) if long_limit is not None else 0
            if long_limit is not None and long_used + lc > long_limit + 1e-9:
                continue
            used_shift.add(c.shift)
            used_req.update(c.trips)
            long_used += lc
            chosen.append(c)
        if integer_solution_feasible(chosen, node, long_limit) and len(used_req) > best_val:
            best_val = len(used_req)
            best_chosen = chosen
    if best_chosen is None:
        return None
    return float(best_val), best_chosen


def p90_solution_feasible(chosen, node):
    """Check integer feasibility plus exact p90 long-trip ratio: 10 * long <= total."""
    if not integer_solution_feasible(chosen, node, None):
        return False
    total = sum(len(c.trips) for c in chosen)
    long_count = sum(sum(1 for flag in c.long if flag) for c in chosen)
    return 10 * long_count <= total


def trim_columns_to_p90(chosen, node):
    """Drop columns with the worst long-trip excess until 10 * long <= total."""
    kept = list(chosen)
    total = sum(len(c.trips) for c in kept)
    long_count = sum(sum(1 for flag in c.long if flag) for c in kept)
    if 10 * long_count <= total and p90_solution_feasible(kept, node):
        return float(total), kept
    # Sort removable columns by highest excess (10 * long - trips), then fewest trips.
    while kept and 10 * long_count > total:
        worst_idx = None
        worst_score = None
        for idx, c in enumerate(kept):
            if set(c.trips) & node.forced_in:
                continue
            lc = sum(1 for flag in c.long if flag)
            if lc == 0:
                continue
            score = (10 * lc - len(c.trips), -len(c.trips))
            if worst_score is None or score > worst_score:
                worst_score = score
                worst_idx = idx
        if worst_idx is None:
            return None
        removed = kept.pop(worst_idx)
        total -= len(removed.trips)
        long_count -= sum(1 for flag in removed.long if flag)
    if p90_solution_feasible(kept, node):
        return float(total), kept
    return None


def seed_p90_solution(cols, x_lp, lp_cols, incumbent_cols, node):
    """Build a verified p90-feasible integer warm start for solve B."""
    best_val = -1.0
    best_chosen = None
    candidates = []
    if incumbent_cols:
        trimmed = trim_columns_to_p90(incumbent_cols, node)
        if trimmed is not None:
            candidates.append(trimmed)
    if x_lp is not None:
        ref_cols = lp_cols if lp_cols is not None else cols
        rounded = greedy_round_lp(ref_cols, x_lp, node, None)
        if rounded is not None:
            trimmed = trim_columns_to_p90(rounded[1], node)
            if trimmed is not None:
                candidates.append(trimmed)
    # Short-trip-first greedy packing over the available columns.
    order = sorted(
        range(len(cols)),
        key=lambda k: (
            0 if sum(1 for f in cols[k].long if f) == 0 else 1,
            len(cols[k].trips) - 10 * sum(1 for f in cols[k].long if f),
            len(cols[k].trips),
        ),
        reverse=True,
    )
    used_req = set()
    used_shift = set()
    total = 0
    long_used = 0
    chosen = []
    for k in order:
        c = cols[k]
        if c.shift in used_shift or any(j in used_req for j in c.trips):
            continue
        lc = sum(1 for f in c.long if f)
        if 10 * (long_used + lc) <= total + len(c.trips):
            used_shift.add(c.shift)
            used_req.update(c.trips)
            total += len(c.trips)
            long_used += lc
            chosen.append(c)
    if p90_solution_feasible(chosen, node):
        candidates.append((float(total), chosen))
    for val, ch in candidates:
        if val > best_val:
            best_val = val
            best_chosen = ch
    if best_chosen is None:
        return None
    return best_val, best_chosen


def select_integer_columns(cols, x_lp=None, lp_cols=None, duals=None,
                           incumbent_cols=None, max_columns=0, p90_ratio=False):
    """Merge valid incumbent columns and optionally cap pool size for faster MILP lower bounds."""
    by_key = {c.key(): c for c in cols}
    merged = list(cols)
    if incumbent_cols:
        for c in incumbent_cols:
            k = c.key()
            if k not in by_key:
                by_key[k] = c
                merged.append(c)
    if max_columns <= 0 or len(merged) <= max_columns:
        return merged

    selected = []
    seen = set()

    def add_col(c):
        k = c.key()
        if k not in seen:
            seen.add(k)
            selected.append(c)

    # 1. Always keep incumbent columns so the warm start is preserved.
    if incumbent_cols:
        for c in incumbent_cols:
            if c.key() in by_key:
                add_col(by_key[c.key()])

    # 2. Keep all positive-LP support columns.
    if x_lp is not None:
        ref_cols = lp_cols if lp_cols is not None else cols
        if len(x_lp) == len(ref_cols):
            pos_idx = sorted(
                (i for i in range(len(ref_cols)) if x_lp[i] > 1e-6),
                key=lambda i: float(x_lp[i]),
                reverse=True,
            )
            for i in pos_idx:
                if len(selected) >= max_columns:
                    break
                if ref_cols[i].key() in by_key:
                    add_col(by_key[ref_cols[i].key()])

    # 3. Fill remaining budget with best reduced cost (and low long-trip ratio for solve B).
    if len(selected) < max_columns:
        remaining = [c for c in merged if c.key() not in seen]
        if duals is not None:
            def score(c):
                rc = chain_reduced_cost(c.shift, c.trips, c.long, duals)
                if p90_ratio:
                    lc = sum(1 for f in c.long if f)
                    return (rc - 0.1 * max(0, 10 * lc - len(c.trips)), len(c.trips))
                return (rc, len(c.trips))
        else:
            def score(c):
                if p90_ratio:
                    lc = sum(1 for f in c.long if f)
                    return (len(c.trips) - 10 * lc, len(c.trips))
                return (len(c.trips), 0)
        remaining.sort(key=score, reverse=True)
        for c in remaining[: max_columns - len(selected)]:
            add_col(c)
    return selected


def self_integer_solve(master, node, long_limit, time_limit=None,
                       x_lp=None, lp_cols=None, incumbent_cols=None,
                       duals=None, max_columns=0, p90_ratio=False):
    base_cols = [c for c in master.columns if not (set(c.trips) & node.forced_out)]
    valid_incumbent = None
    if incumbent_cols:
        filtered_inc = [c for c in incumbent_cols if not (set(c.trips) & node.forced_out)]
        if len(filtered_inc) == len(incumbent_cols):
            valid_incumbent = filtered_inc
    cols = select_integer_columns(
        base_cols, x_lp=x_lp, lp_cols=lp_cols, duals=duals,
        incumbent_cols=valid_incumbent, max_columns=max_columns, p90_ratio=p90_ratio,
    )
    if not cols:
        if node.forced_in:
            return None
        return 0.0, []

    def is_feasible(chosen):
        if p90_ratio:
            return p90_solution_feasible(chosen, node)
        return integer_solution_feasible(chosen, node, long_limit)

    # Build a verified feasible warm start from the incumbent and LP-guided rounding.
    seed_chosen = None
    seed_val = -1.0
    col_keys = {c.key() for c in cols}
    if p90_ratio:
        seeded = seed_p90_solution(cols, x_lp, lp_cols, valid_incumbent, node)
        if seeded is not None and all(c.key() in col_keys for c in seeded[1]):
            seed_val, seed_chosen = seeded
    else:
        if valid_incumbent and integer_solution_feasible(valid_incumbent, node, long_limit):
            if all(c.key() in col_keys for c in valid_incumbent):
                seed_chosen = list(valid_incumbent)
                seed_val = float(sum(len(c.trips) for c in seed_chosen))
        if x_lp is not None:
            ref_cols = lp_cols if lp_cols is not None else cols
            rounded = greedy_round_lp(ref_cols, x_lp, node, long_limit)
            if rounded is not None and rounded[0] > seed_val:
                if all(c.key() in col_keys for c in rounded[1]):
                    seed_val, seed_chosen = rounded

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("threads", max(1, SOLVER.pricing_workers) if SOLVER.pricing_workers > 0 else 0)
    if time_limit is not None and time_limit > 0:
        h.setOptionValue("time_limit", float(time_limit))
    has_long_row = (long_limit is not None) or p90_ratio
    n_rows = master.n + master.m + (1 if has_long_row else 0)
    lower = np.full(n_rows, -highspy.kHighsInf, dtype=np.float64)
    upper = np.ones(n_rows, dtype=np.float64)
    if p90_ratio:
        upper[master.n + master.m] = 0.0
    elif long_limit is not None:
        upper[master.n + master.m] = float(long_limit)
    for j in node.forced_in:
        lower[j] = 1.0
    h.addRows(n_rows, lower, upper, 0,
              np.array([], dtype=np.int32), np.array([], dtype=np.int32), np.array([], dtype=np.float64))
    starts = [0]
    indices = []
    values = []
    costs = np.empty(len(cols), dtype=np.float64)
    for k, c in enumerate(cols):
        trips_len = len(c.trips)
        costs[k] = -float(trips_len)
        for j in c.trips:
            indices.append(j); values.append(1.0)
        indices.append(master.n + c.shift); values.append(1.0)
        if p90_ratio:
            count = sum(1 for flag in c.long if flag)
            coeff = float(10 * count - trips_len)
            if coeff != 0.0:
                indices.append(master.n + master.m); values.append(coeff)
        elif long_limit is not None:
            count = sum(1 for flag in c.long if flag)
            if count:
                indices.append(master.n + master.m); values.append(float(count))
        starts.append(len(indices))
    h.addCols(len(cols), costs, np.zeros(len(cols), dtype=np.float64), np.ones(len(cols), dtype=np.float64),
              len(indices), np.array(starts[:-1], dtype=np.int32),
              np.array(indices, dtype=np.int32), np.array(values, dtype=np.float64))
    h.changeColsIntegrality(len(cols), np.arange(len(cols), dtype=np.int32),
                            np.full(len(cols), highspy.HighsVarType.kInteger))
    if seed_chosen is not None:
        seed_keys = {c.key() for c in seed_chosen}
        x_start = np.array([1.0 if c.key() in seed_keys else 0.0 for c in cols], dtype=np.float64)
        sol_start = highspy.HighsSolution()
        sol_start.col_value = x_start
        h.setSolution(sol_start)

    h.run()
    status = h.getModelStatus()
    if status not in (highspy.HighsModelStatus.kOptimal, highspy.HighsModelStatus.kTimeLimit):
        if seed_chosen is not None:
            return seed_val, seed_chosen
        return None
    sol = h.getSolution()
    if not sol.value_valid or len(sol.col_value) != len(cols):
        if seed_chosen is not None:
            return seed_val, seed_chosen
        return None
    chosen = [cols[k] for k in range(len(cols)) if sol.col_value[k] > 0.5]
    if not is_feasible(chosen):
        if seed_chosen is not None:
            return seed_val, seed_chosen
        return None
    val = float(sum(len(c.trips) for c in chosen))
    if seed_chosen is not None and seed_val > val:
        return seed_val, seed_chosen
    return val, chosen


def integer_solution_feasible(chosen, node, long_limit):
    """Check that chosen columns form a feasible integer solution of the node."""
    requests_seen = set()
    shifts_seen = set()
    long_count = 0
    for c in chosen:
        if c.shift in shifts_seen:
            return False
        shifts_seen.add(c.shift)
        if set(c.trips) & node.forced_out:
            return False
        for j in c.trips:
            if j in requests_seen:
                return False
            requests_seen.add(j)
        long_count += sum(1 for flag in c.long if flag)
    if not set(node.forced_in) <= requests_seen:
        return False
    if long_limit is not None and long_count > long_limit + 1e-9:
        return False
    return True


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


def branch_and_price(master, pricer, long_limit, workdir, label, incumbent=None, checkpoint_path=None):
    """Exact branch and price. Returns dict with status, value, columns, and bounds."""
    best_value = -1.0
    best_columns = []
    if incumbent is not None:
        best_value = incumbent
    root_ub = float(master.n)
    root_lp = None
    stack = [Node()]
    nodes = 0
    while stack:
        node = stack.pop()
        nodes += 1
        result = column_generation(master, pricer, node, long_limit, workdir, label,
                                   checkpoint_path=checkpoint_path if nodes == 1 else None)
        if result is None:
            continue
        if result["best_lb"] > best_value:
            best_value = float(result["best_lb"])
            best_columns = result["best_lb_columns"]
        if nodes == 1:
            root_ub = min(root_ub, result["proven_ub"])
            root_lp = result["value"]
        if result["status"] == "stopped_with_proven_gap":
            ub_int = math.floor(root_ub + 1e-6)
            lb_int = int(round(best_value)) if best_value >= 0 else 0
            gap = max(0, ub_int - lb_int)
            log(f"{label}: stopped with proven gap, nodes {nodes}, pricing calls {pricer.calls}, "
                f"proven_lb {lb_int}, proven_ub {ub_int}, proven_gap {gap}")
            return {
                "status": "stopped_with_proven_gap",
                "value": lb_int,
                "columns": best_columns,
                "proven_lb": lb_int,
                "proven_ub": ub_int,
                "proven_gap": gap,
                "lp_value": root_lp,
            }
        value = result["value"]
        cols = result["cols"]
        x = result["x"]
        if value <= best_value + 1e-6:
            continue
        chosen = integral_solution(cols, x)
        cover = coverage(master, cols, x)
        if chosen is None:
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
        fractional = [j for j in range(master.n) if 1e-6 < cover[j] < 1 - 1e-6 and j not in node.forced_in and j not in node.forced_out]
        if fractional:
            j = min(fractional, key=lambda j: abs(cover[j] - 0.5))
            stack.append(Node(node.forced_in, node.forced_out | {j}))
            stack.append(Node(node.forced_in | {j}, node.forced_out))
            continue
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
    opt_val = int(round(best_value)) if best_value >= 0 else 0
    log(f"{label}: branch and price finished, {nodes} nodes, pricing calls {pricer.calls}, value {best_value}")
    return {
        "status": "optimal",
        "value": opt_val,
        "columns": best_columns,
        "proven_lb": opt_val,
        "proven_ub": opt_val,
        "proven_gap": 0,
        "lp_value": root_lp,
    }


def long_limit(c):
    return c - math.ceil(0.9 * c - 1e-9)



def replay_verify_solution(binary, common, solution_path, output_dir, name, require_p90=False):
    """Independently evaluate and replay-verify a solution against travel times and shift rules."""
    eval_cmd = [
        binary, "evaluate", *common,
        "-solution", solution_path,
        "-output", output_dir,
        "-name", name,
    ]
    eval_proc = subprocess.run(eval_cmd, check=True, capture_output=True, text=True)
    metrics_path = os.path.join(output_dir, f"{name}_metrics.json")
    assignments_path = os.path.join(output_dir, f"{name}_assignments.csv")
    with open(metrics_path) as f:
        metrics = json.load(f)
    check_cmd = [
        binary, "check", *common,
        "-solution", solution_path,
        "-assignments", assignments_path,
        "-metrics", metrics_path,
    ]
    if require_p90:
        check_cmd.append("-require-p90")
    check_proc = subprocess.run(check_cmd, capture_output=True, text=True)
    if check_proc.returncode != 0:
        detail = (check_proc.stderr or check_proc.stdout or "").strip()
        raise RuntimeError(f"replay verification failed for {name}: {detail}")
    return metrics


def compute_bar_verdict(solve_a_upper_bound, solve_b_completed, solve_b_p90_wait,
                        p90_limit, solve_b_replay_verified, target_completed=7527):
    """Return 'met', 'not met', or 'inconclusive' against the completion + p90 bar."""
    if (solve_b_replay_verified and solve_b_completed is not None
            and solve_b_p90_wait is not None
            and solve_b_completed >= target_completed
            and solve_b_p90_wait <= p90_limit):
        return "met"
    if solve_a_upper_bound is not None and solve_a_upper_bound < target_completed:
        return "not met"
    return "inconclusive"


def write_bounded_summary_text(path, summary):
    """Write a human-readable bounded solve summary labeling every number and the bar verdict."""
    n = summary["requests"]
    lines = [
        "Bounded Optimal Solver Summary",
        "==============================",
        f"Status: {summary['status']}",
        f"Bar verdict (target >= {summary['bar_target_completed']}/{n} [{summary['bar_target_rate']:.6f}, {summary['bar_target_percent']:.2f}%] with p90 <= {summary['bar_p90_limit_seconds']} s): {summary['bar_verdict']}",
        f"Proven optimal: {summary['proven_optimal']}",
        f"Total requests: {n}",
        "",
        "Solve A (maximum completed trips, no p90 wait constraint):",
        f"  Stop reason: {summary['solve_a_stop_reason']} (round {summary['solve_a_rounds']}, LP converged: {summary['solve_a_lp_converged']})",
        f"  LP relaxation value (non-integral): {summary['solve_a_lp_value']:.6f} / {n} (rate {summary['solve_a_lp_rate']:.6f})",
        f"  Incumbent / proven lower bound (replay-verified schedule): {summary['solve_a_lower_bound']} / {n} (rate {summary['solve_a_lower_bound_rate']:.6f}, {summary['solve_a_completion_percent']:.2f}%)",
        f"  Proven upper bound: {summary['solve_a_upper_bound']} / {n} (rate {summary['solve_a_upper_bound_rate']:.6f}, {summary['solve_a_upper_bound_percent']:.2f}%)",
        f"  Proven gap: {summary['solve_a_proven_gap']} / {n} (rate {summary['solve_a_proven_gap_rate']:.6f}, {summary['solve_a_proven_gap_percent']:.2f}%)",
        f"  Replay-verified p90 wait (incumbent): {summary['solve_a_p90_wait_seconds']} s",
    ]
    if "solve_b_completed" in summary:
        lines.extend([
            "",
            "Solve B (maximum completed trips with p90 wait <= limit):",
            f"  Incumbent / proven lower bound (replay-verified schedule): {summary['solve_b_lower_bound']} / {n} (rate {summary['solve_b_lower_bound_rate']:.6f}, {summary['solve_b_completion_percent']:.2f}%)",
            f"  Proven upper bound (from Solve A): {summary['solve_b_upper_bound']} / {n} (rate {summary['solve_b_upper_bound_rate']:.6f}, {summary['solve_b_upper_bound_percent']:.2f}%)",
            f"  Proven gap: {summary['solve_b_proven_gap']} / {n} (rate {summary['solve_b_proven_gap_rate']:.6f}, {summary['solve_b_proven_gap_percent']:.2f}%)",
            f"  Replay-verified p90 wait (incumbent): {summary['solve_b_p90_wait_seconds']} s (long trips: {summary['solve_b_long_trips']})",
            f"  Replay verified: {summary['solve_b_replay_verified']}",
        ])
    lines.extend([
        "",
        "What IS proven:",
        *[f"  - {item}" for item in summary["what_is_proven"]],
        "",
        "What is NOT proven:",
        *[f"  - {item}" for item in summary["what_is_not_proven"]],
        "",
    ])
    with open(path, "w") as f:
        f.write("\n".join(lines))


def run_bounded_solve(master, pricer, args, common, checkpoint_file_b):
    """Run bounded solve A (stopping on budget/gain/rounds) and bounded replay-verified solve B."""
    t_total = time.monotonic()
    root_node = Node()
    res_a = column_generation(
        master, pricer, root_node, None, args.work, "solve A",
        checkpoint_path=SOLVER.checkpoint_file,
        max_rounds_override=SOLVER.max_rounds,
        stop_immediately=SOLVER.bounded_stop_immediately,
        wall_time_limit=SOLVER.bounded_wall_time_limit,
        gain_window=SOLVER.bounded_gain_window,
        gain_threshold=SOLVER.bounded_gain_threshold,
    )
    if res_a is None:
        raise RuntimeError("bounded solve A: root node infeasible")

    stop_reason = res_a.get("stop_reason", "lp_converged" if res_a["status"] == "optimal" else "stopped")
    lp_converged = bool(res_a.get("lp_converged", res_a["status"] == "optimal"))
    lp_value_a = float(res_a["value"])
    rounds_a = int(res_a.get("rounds", 0))
    log(f"bounded solve A stopped: reason {stop_reason}, round {rounds_a}, "
        f"lp_value {lp_value_a:.6f}, lp_converged {lp_converged}, columns {len(master.columns)}")

    # Run a dedicated restricted-master integer solve for Solve A lower bound.
    best_lb_a = int(res_a["best_lb"]) if res_a["best_lb"] >= 0 else 0
    best_cols_a = list(res_a["best_lb_columns"]) if res_a["best_lb_columns"] else []
    t_milp_a = time.monotonic()
    integer_a = self_integer_solve(
        master, root_node, None,
        time_limit=SOLVER.bounded_integer_time_limit,
        x_lp=res_a["x"], lp_cols=res_a["cols"],
        incumbent_cols=best_cols_a,
        duals=res_a["duals"],
        max_columns=SOLVER.bounded_integer_max_columns,
        p90_ratio=False,
    )
    milp_a_elapsed = time.monotonic() - t_milp_a
    if integer_a is not None and int(round(integer_a[0])) >= best_lb_a:
        best_lb_a = int(round(integer_a[0]))
        best_cols_a = integer_a[1]

    proven_ub_a = min(master.n, math.floor(float(res_a["proven_ub"]) + 1e-6))
    proven_gap_a = max(0, proven_ub_a - best_lb_a)
    sol_a_path = os.path.join(args.output, "solution_a.json")
    write_solution(sol_a_path, best_cols_a)
    metrics_a = replay_verify_solution(
        args.binary, common, sol_a_path, args.output, "solution_a", require_p90=False
    )
    pct_a = 100.0 * best_lb_a / master.n if master.n > 0 else 0.0
    ub_pct_a = 100.0 * proven_ub_a / master.n if master.n > 0 else 0.0
    log(f"bounded solve A lower bound: {best_lb_a}/{master.n} ({pct_a:.2f}%), "
        f"proven_ub {proven_ub_a}, proven_gap {proven_gap_a}, "
        f"p90_wait {metrics_a['p90_wait_seconds']} s, integer_elapsed {milp_a_elapsed:.3f} s")

    proven_optimal = (proven_gap_a == 0 and lp_converged)
    what_is_proven = [
        f"Solve A feasible schedule serving {best_lb_a}/{master.n} requests ({pct_a:.2f}%) is a proven lower bound (independently replay-verified).",
        f"Solve A proven upper bound is {proven_ub_a}/{master.n} ({ub_pct_a:.2f}%, {'from converged LP' if lp_converged else 'trivial/Lagrangian bound; LP did not converge'}).",
        f"Solve A proven optimality gap is at most {proven_gap_a} trips.",
    ]
    what_is_not_proven = []
    if not proven_optimal:
        what_is_not_proven.append("Solve A is NOT proven integer-optimal (branch-and-price was not completed).")

    rate_a = best_lb_a / master.n if master.n > 0 else 0.0
    ub_rate_a = proven_ub_a / master.n if master.n > 0 else 0.0
    gap_rate_a = proven_gap_a / master.n if master.n > 0 else 0.0
    lp_rate_a = lp_value_a / master.n if master.n > 0 else 0.0
    target_completed = SOLVER.bounded_target_completed
    target_rate = target_completed / master.n if master.n > 0 else 0.0
    p90_limit_int = int(round(float(args.p90_limit)))
    summary = {
        "status": "bounded",
        "bounded_solve": True,
        "proven_optimal": proven_optimal,
        "requests": master.n,
        "bar_target_completed": target_completed,
        "bar_target_rate": round(target_rate, 6),
        "bar_target_percent": round(100.0 * target_rate, 4),
        "bar_p90_limit_seconds": p90_limit_int,
        "bar_verdict": compute_bar_verdict(proven_ub_a, None, None, p90_limit_int, False, target_completed),
        "solve_a_status": "bounded",
        "solve_a_stop_reason": stop_reason,
        "solve_a_rounds": rounds_a,
        "solve_a_lp_value": lp_value_a,
        "solve_a_lp_rate": round(lp_rate_a, 6),
        "solve_a_lp_converged": lp_converged,
        "solve_a_completed": best_lb_a,
        "solve_a_completion_percent": round(pct_a, 4),
        "solve_a_lower_bound": best_lb_a,
        "solve_a_lower_bound_rate": round(rate_a, 6),
        "solve_a_upper_bound": proven_ub_a,
        "solve_a_upper_bound_rate": round(ub_rate_a, 6),
        "solve_a_upper_bound_percent": round(ub_pct_a, 4),
        "solve_a_proven_gap": proven_gap_a,
        "solve_a_proven_gap_rate": round(gap_rate_a, 6),
        "solve_a_proven_gap_percent": round(100.0 * gap_rate_a, 4),
        "solve_a_p90_wait_seconds": int(metrics_a["p90_wait_seconds"]),
        "solve_a_replay_verified": True,
        "solve_a_integer_elapsed_seconds": round(milp_a_elapsed, 3),
    }

    if not args.skip_b:
        x_lp_b = res_a["x"]
        cols_lp_b = res_a["cols"]
        duals_b = res_a["duals"]
        if SOLVER.bounded_solve_b_pricing_rounds > 0 and best_lb_a > 0:
            target_limit = long_limit(best_lb_a)
            log(f"bounded solve B: running up to {SOLVER.bounded_solve_b_pricing_rounds} "
                f"long-trip-aware pricing rounds (long limit {target_limit})")
            res_b_cg = column_generation(
                master, pricer, root_node, target_limit, args.work,
                f"bounded solve B pricing (long limit {target_limit})",
                checkpoint_path=checkpoint_file_b,
                max_rounds_override=SOLVER.bounded_solve_b_pricing_rounds,
            )
            if res_b_cg is not None:
                x_lp_b = res_b_cg["x"]
                cols_lp_b = res_b_cg["cols"]
                duals_b = res_b_cg["duals"]

        t_milp_b = time.monotonic()
        integer_b = self_integer_solve(
            master, root_node, None,
            time_limit=SOLVER.bounded_integer_time_limit,
            x_lp=x_lp_b, lp_cols=cols_lp_b,
            incumbent_cols=best_cols_a,
            duals=duals_b,
            max_columns=SOLVER.bounded_integer_max_columns,
            p90_ratio=True,
        )
        milp_b_elapsed = time.monotonic() - t_milp_b
        cols_b = integer_b[1] if integer_b is not None else []
        best_b = int(round(integer_b[0])) if integer_b is not None else 0

        sol_b_path = os.path.join(args.output, "solution_b.json")
        write_solution(sol_b_path, cols_b)
        metrics_b = replay_verify_solution(
            args.binary, common, sol_b_path, args.output, "solution_b", require_p90=True
        )
        pct_b = 100.0 * best_b / master.n if master.n > 0 else 0.0
        gap_b = max(0, proven_ub_a - best_b)
        if gap_b > 0 or not lp_converged:
            summary["proven_optimal"] = False
        log(f"bounded solve B: completed {best_b}/{master.n} ({pct_b:.2f}%), "
            f"p90_wait {metrics_b['p90_wait_seconds']} s, "
            f"long_trips {metrics_b['trips_with_wait_above_long_limit']}, "
            f"replay_verified true, elapsed {milp_b_elapsed:.3f} s")

        rate_b = best_b / master.n if master.n > 0 else 0.0
        gap_rate_b = gap_b / master.n if master.n > 0 else 0.0
        p90_b = int(metrics_b["p90_wait_seconds"])
        verdict = compute_bar_verdict(proven_ub_a, best_b, p90_b, p90_limit_int, True, target_completed)
        summary.update({
            "bar_verdict": verdict,
            "solve_b_status": "bounded",
            "solve_b_completed": best_b,
            "solve_b_completion_percent": round(pct_b, 4),
            "solve_b_lower_bound": best_b,
            "solve_b_lower_bound_rate": round(rate_b, 6),
            "solve_b_upper_bound": proven_ub_a,
            "solve_b_upper_bound_rate": round(ub_rate_a, 6),
            "solve_b_upper_bound_percent": round(ub_pct_a, 4),
            "solve_b_proven_gap": gap_b,
            "solve_b_proven_gap_rate": round(gap_rate_b, 6),
            "solve_b_proven_gap_percent": round(100.0 * gap_rate_b, 4),
            "solve_b_p90_wait_seconds": p90_b,
            "solve_b_long_trips": int(metrics_b["trips_with_wait_above_long_limit"]),
            "solve_b_replay_verified": True,
            "solve_b_integer_elapsed_seconds": round(milp_b_elapsed, 3),
        })
        what_is_proven.append(
            f"Solve B feasible schedule serving {best_b}/{master.n} requests ({pct_b:.2f}%) "
            f"with replay-verified p90 wait {metrics_b['p90_wait_seconds']} s (<= {args.p90_limit} s) is a proven lower bound."
        )
        what_is_proven.append(
            f"Solve B proven upper bound is at most {proven_ub_a} (gap <= {gap_b} trips)."
        )
        if not summary["proven_optimal"]:
            what_is_not_proven.append(
                "Solve B is NOT proven integer-optimal (solved over the restricted column pool without exact branch-and-price)."
            )

    summary["total_elapsed_seconds"] = round(time.monotonic() - t_total, 3)
    summary["what_is_proven"] = what_is_proven
    summary["what_is_not_proven"] = what_is_not_proven

    with open(os.path.join(args.output, "solve_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    write_bounded_summary_text(os.path.join(args.output, "bounded_summary.txt"), summary)
    if "solve_b_completed" in summary:
        log(f"solver completed: status bounded, bar_verdict {summary['bar_verdict']}, "
            f"solve_a {best_lb_a}/{master.n} ({pct_a:.2f}%), "
            f"solve_a_ub {proven_ub_a}, proven_gap {proven_gap_a}, "
            f"solve_b {summary['solve_b_completed']}/{master.n} ({summary['solve_b_completion_percent']:.2f}%), "
            f"solve_b_p90 {summary['solve_b_p90_wait_seconds']} s")
    else:
        log(f"solver completed: status bounded, solve_a {best_lb_a}/{master.n} ({pct_a:.2f}%), "
            f"solve_a_ub {proven_ub_a}, proven_gap {proven_gap_a}")
    return summary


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
    parser.add_argument("--stabilization-alpha", type=float, default=0.5,
                        help="Wentges dual smoothing factor in [0, 1); 0 disables smoothing (default 0.5)")
    parser.add_argument("--purge-threshold", type=int, default=15000,
                        help="column pool size above which persistently negative reduced-cost non-basic columns are purged; 0 disables (default 15000)")
    parser.add_argument("--purge-age", type=int, default=2,
                        help="rounds an inactive column is retained before purging (default 2)")
    parser.add_argument("--integer-bound-every", type=int, default=5,
                        help="solve restricted master integer program every N rounds for a proven lower bound; 0 disables (default 5)")
    parser.add_argument("--integer-bound-time-limit", type=float, default=15.0,
                        help="seconds allowed for each periodic restricted master integer solve (default 15)")
    parser.add_argument("--no-checkpoint", dest="checkpoint", action="store_false", default=True,
                        help="disable per-round checkpoint saving and automatic resume")
    parser.add_argument("--checkpoint-file", default=None,
                        help="explicit checkpoint JSON path (default <work>/checkpoint.json)")
    parser.add_argument("--max-rounds", type=int, default=0,
                        help="stop column generation after at most N rounds with a proven gap instead of claiming optimality (0 = unlimited)")
    parser.add_argument("--stop-gap", type=int, default=0,
                        help="stop column generation once proven integer gap <= G trips (0 = exact only)")
    parser.add_argument("--bounded-solve", action="store_true", default=False,
                        help="enable bounded solve mode: stop solve A on budget/gain/rounds, tighten solve A lower bound, solve B over the pool with independent replay verification")
    parser.add_argument("--bounded-wall-time-limit", type=float, default=0.0,
                        help="wall-clock seconds allowed for solve A column generation in bounded mode (0 = unlimited)")
    parser.add_argument("--bounded-gain-window", type=int, default=0,
                        help="number of recent rounds K over which to measure linear program gain in bounded mode (0 = disabled)")
    parser.add_argument("--bounded-gain-threshold", type=float, default=0.0,
                        help="stop solve A in bounded mode when linear program gain over the last K rounds is below this value")
    parser.add_argument("--bounded-stop-immediately", action="store_true", default=False,
                        help="when resuming from a checkpoint in bounded mode, stop solve A column generation immediately")
    parser.add_argument("--bounded-integer-time-limit", type=float, default=300.0,
                        help="seconds allowed for each restricted master integer solve in bounded mode (default 300)")
    parser.add_argument("--bounded-integer-max-columns", type=int, default=0,
                        help="optional column cap for bounded restricted master integer solves (0 = full pool)")
    parser.add_argument("--bounded-solve-b-pricing-rounds", type=int, default=0,
                        help="optional bounded long-trip-aware pricing rounds before solve B integer solve (0 = pool only)")
    parser.add_argument("--bounded-target-completed", type=int, default=7527,
                        help="completed-trip bar for the bounded verdict (default 7527, i.e. 98%% of 7680 requests)")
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
    if not (0.0 <= args.stabilization_alpha < 1.0):
        parser.error("--stabilization-alpha must be in [0, 1)")
    if args.purge_threshold < 0 or args.purge_age < 0:
        parser.error("--purge-threshold and --purge-age must be non-negative")
    if args.integer_bound_every < 0 or args.integer_bound_time_limit < 0:
        parser.error("--integer-bound-every and --integer-bound-time-limit must be non-negative")
    if args.max_rounds < 0 or args.stop_gap < 0:
        parser.error("--max-rounds and --stop-gap must be non-negative")
    if args.bounded_wall_time_limit < 0 or args.bounded_gain_window < 0 or args.bounded_gain_threshold < 0:
        parser.error("bounded wall-time, gain-window, and gain-threshold must be non-negative")
    if args.bounded_integer_time_limit < 0 or args.bounded_integer_max_columns < 0 or args.bounded_solve_b_pricing_rounds < 0 or args.bounded_target_completed < 0:
        parser.error("bounded integer limits and solve-b pricing rounds must be non-negative")

    SOLVER.method = args.lp_method
    SOLVER.time_limit = args.lp_time_limit
    SOLVER.display = args.solver_disp
    SOLVER.select_duals = args.select_duals
    SOLVER.dual_time_limit = args.dual_selection_time_limit
    SOLVER.stabilization_alpha = args.stabilization_alpha
    SOLVER.purge_threshold = args.purge_threshold
    SOLVER.purge_age = args.purge_age
    SOLVER.integer_bound_every = args.integer_bound_every
    SOLVER.integer_bound_time_limit = args.integer_bound_time_limit
    SOLVER.checkpoint = args.checkpoint
    SOLVER.checkpoint_file = args.checkpoint_file or os.path.join(args.work, "checkpoint.json")
    base, ext = os.path.splitext(SOLVER.checkpoint_file)
    # Solve B keeps its own checkpoint so that a restarted solve A never overwrites it.
    checkpoint_file_b = base + "_solve_b" + ext
    SOLVER.max_rounds = args.max_rounds
    SOLVER.stop_gap = args.stop_gap
    SOLVER.pricing_workers = args.pricing_workers
    SOLVER.bounded_solve = args.bounded_solve
    SOLVER.bounded_wall_time_limit = args.bounded_wall_time_limit
    SOLVER.bounded_gain_window = args.bounded_gain_window
    SOLVER.bounded_gain_threshold = args.bounded_gain_threshold
    SOLVER.bounded_stop_immediately = args.bounded_stop_immediately
    SOLVER.bounded_integer_time_limit = args.bounded_integer_time_limit
    SOLVER.bounded_integer_max_columns = args.bounded_integer_max_columns
    SOLVER.bounded_solve_b_pricing_rounds = args.bounded_solve_b_pricing_rounds
    SOLVER.bounded_target_completed = args.bounded_target_completed

    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    if SOLVER.checkpoint:
        SOLVER.inputs = input_fingerprint(args.requests, args.supply, args.settings, args.travel,
                                          args.wait_cap, args.p90_limit, args.work)
    common = ["-requests", args.requests, "-supply", args.supply, "-settings", args.settings, "-travel", args.travel,
              "-wait-cap", args.wait_cap, "-p90-limit", args.p90_limit]
    initial = os.path.join(args.work, "initial_columns.json")
    if not (SOLVER.checkpoint and os.path.exists(initial)
            and (os.path.exists(SOLVER.checkpoint_file) or os.path.exists(checkpoint_file_b))):
        subprocess.run([args.binary, "initial", *common, "-output", initial], check=True)
    with open(initial) as f:
        data = json.load(f)
    columns = [Column(c["shift"], c["trips"], c["long"]) for c in data["columns"]]
    with open(args.requests) as f:
        n = sum(1 for _ in csv.DictReader(f))
    with open(args.supply) as f:
        m = sum(1 for _ in csv.DictReader(f))
    master = Master(n, m, columns)
    pricer = Pricer(args.binary, common, workers=args.pricing_workers,
                    progress_interval=args.pricing_progress_interval)
    log(f"master linear programs: method {SOLVER.method}; time limit {SOLVER.time_limit:g} s; "
        f"HiGHS log {'on' if SOLVER.display else 'off'}; dual selection {'on' if SOLVER.select_duals else 'off'}; "
        f"stabilization alpha {SOLVER.stabilization_alpha:g}; purge threshold {SOLVER.purge_threshold}; "
        f"checkpoint {'on' if SOLVER.checkpoint else 'off'}")
    log(f"initial columns: {len(columns)}; requests {n}; shifts {m}")

    if SOLVER.bounded_solve:
        run_bounded_solve(master, pricer, args, common, checkpoint_file_b)
        return

    res_a = branch_and_price(master, pricer, None, args.work, "solve A",
                             checkpoint_path=SOLVER.checkpoint_file)
    write_solution(os.path.join(args.output, "solution_a.json"), res_a["columns"])
    log(f"solve A: {res_a['value']} trips (status {res_a['status']}, proven_lb {res_a['proven_lb']}, "
        f"proven_ub {res_a['proven_ub']}, proven_gap {res_a['proven_gap']})")
    summary = {
        "status": res_a["status"],
        "solve_a_completed": res_a["value"],
        "solve_a_status": res_a["status"],
        "solve_a_lower_bound": res_a["proven_lb"],
        "solve_a_upper_bound": res_a["proven_ub"],
        "solve_a_proven_gap": res_a["proven_gap"],
    }
    if not args.skip_b and res_a["status"] == "optimal":
        best_b = 0
        columns_b = []
        c = int(round(res_a["value"]))
        while c > best_b:
            limit = long_limit(c)
            res_b = branch_and_price(master, pricer, limit, args.work,
                                     f"solve B candidate {c} (long limit {limit})",
                                     checkpoint_path=checkpoint_file_b)
            if res_b["status"] != "optimal":
                summary["status"] = res_b["status"]
                summary["solve_b_status"] = res_b["status"]
                summary["solve_b_lower_bound"] = res_b["proven_lb"]
                summary["solve_b_upper_bound"] = res_b["proven_ub"]
                summary["solve_b_proven_gap"] = res_b["proven_gap"]
                best_b = res_b["value"]
                columns_b = res_b["columns"]
                break
            value = int(round(res_b["value"]))
            if value >= c:
                best_b = value
                columns_b = res_b["columns"]
                break
            c = min(c - 1, value)
        write_solution(os.path.join(args.output, "solution_b.json"), columns_b)
        summary["solve_b_completed"] = best_b
        log(f"solve B: {best_b} trips")
    with open(os.path.join(args.output, "solve_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    log(f"solver completed: status {summary['status']}, solve_a {summary['solve_a_completed']}, "
        f"proven_gap {summary['solve_a_proven_gap']}")


def write_solution(path, columns):
    chains = [{"shift_index": c.shift, "trips": c.trips} for c in columns if c.trips]
    with open(path, "w") as f:
        json.dump({"chains": chains}, f, indent=1)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        if error.returncode < 0:
            log(f"solver failed: a solver step was killed by signal {-error.returncode}: {error.cmd}")
            print(f"a solver step was killed by signal {-error.returncode}: {error.cmd}", file=sys.stderr, flush=True)
            sys.exit(128 - error.returncode)
        log(f"solver failed: subprocess exited with code {error.returncode}: {error.cmd}")
        sys.exit(error.returncode)
    except Exception as error:
        log(f"solver failed: {error}")
        raise
