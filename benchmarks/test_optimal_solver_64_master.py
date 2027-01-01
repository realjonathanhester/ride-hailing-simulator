"""Tests for the offline optimal solver's starting columns and master script.

The tests build the rhs-optimal binary, make small synthetic instances with
straight-line travel times, and compare the column generation and branch and
price results with brute force.
"""
import csv
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import scipy.sparse as sp

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MASTER = os.path.join(HERE, "optimal_solver_64_master.py")
SETTINGS = """[simulation]
pickup_dwell_seconds = 30
dropoff_dwell_seconds = 15
"""


def load_master_module():
    spec = importlib.util.spec_from_file_location("optimal_solver_64_master", MASTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_instance(folder, seed, requests, shifts):
    rng = random.Random(seed)
    start = 1767830400
    requests_path = os.path.join(folder, "requests.csv")
    supply_path = os.path.join(folder, "supply.csv")
    with open(requests_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["request_id", "requested_at", "origin_lat", "origin_lng", "destination_lat", "destination_lng"])
        for j in range(requests):
            w.writerow([f"r{j}", start + rng.randint(0, 1500), 30.25 + rng.random() * 0.08, -97.80 + rng.random() * 0.08,
                        30.25 + rng.random() * 0.08, -97.80 + rng.random() * 0.08])
    with open(supply_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["supply_id", "online_at", "online_lat", "online_lng", "offline_at"])
        for s in range(shifts):
            online = start - 900 + rng.randint(0, 600)
            w.writerow([f"s{s}", online, 30.25 + rng.random() * 0.08, -97.80 + rng.random() * 0.08,
                        online + 400 + rng.randint(0, 1200)])
    settings_path = os.path.join(folder, "settings.toml")
    with open(settings_path, "w") as f:
        f.write(SETTINGS)
    return requests_path, supply_path, settings_path


class DualSelectionTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_master_module()

    def test_select_optimal_duals_reduces_positive_weights_on_degenerate_prefix_lp(self):
        # One shift with greedy prefixes [0], [0,1], [0,1,2], [0,1,2,3], plus an unserved request 4.
        n, m = 5, 1
        cols = [
            self.mod.Column(0, [0], [False]),
            self.mod.Column(0, [0, 1], [False, False]),
            self.mod.Column(0, [0, 1, 2], [False, False, False]),
            self.mod.Column(0, [0, 1, 2, 3], [False, False, False, False]),
        ]
        n_ub = n + m
        ri, ci, vi = [], [], []
        for k, c in enumerate(cols):
            for j in c.trips:
                ri.append(j); ci.append(k); vi.append(1.0)
            ri.append(n + c.shift); ci.append(k); vi.append(1.0)
        A_ub = sp.csc_matrix((vi, (ri, ci)), shape=(n_ub, len(cols)))
        b_ub = np.ones(n_ub)
        cost = np.array([-float(len(c.trips)) for c in cols])
        # Degenerate optimal dual: u[0] = 4, u[1..4] = 0, u_shift = 0 (4 positive weights: 1,2,3,4).
        u_orig = np.array([4.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        v_orig = np.zeros(0)

        u_new, v_new, note = self.mod.select_optimal_duals(
            A_ub, b_ub, None, None, cost, 4.0, u_orig, v_orig, n, [], time_limit=5.0
        )
        self.assertIn("selected", note)
        ok, _, _ = self.mod.verify_optimal_duals(A_ub, b_ub, None, None, cost, 4.0, u_new, v_new)
        self.assertTrue(ok)
        short = self.mod.pricing_short_weights(u_new, v_new, n, [])
        self.assertEqual(int(np.sum(short > 1e-6)), 1)  # only unserved request 4 remains positive

    def test_select_optimal_duals_handles_long_limit_and_forced_rows(self):
        # 4 requests, 2 shifts, long_limit = 1, forced_in = [1].
        n, m = 4, 2
        cols = [
            self.mod.Column(0, [0], [False]),
            self.mod.Column(0, [0, 1], [False, True]),
            self.mod.Column(0, [0, 1, 2], [False, True, False]),
            self.mod.Column(1, [3], [True]),
        ]
        n_ub = n + m + 1
        ri, ci, vi = [], [], []
        for k, c in enumerate(cols):
            for j in c.trips:
                ri.append(j); ci.append(k); vi.append(1.0)
            ri.append(n + c.shift); ci.append(k); vi.append(1.0)
            lc = sum(1 for x in c.long if x)
            if lc:
                ri.append(n + m); ci.append(k); vi.append(float(lc))
        A_ub = sp.csc_matrix((vi, (ri, ci)), shape=(n_ub, len(cols)))
        b_ub = np.ones(n_ub)
        b_ub[n + m] = 1.0  # long limit = 1
        forced = [1]
        A_eq = sp.csc_matrix(([1.0, 1.0], ([0, 0], [1, 2])), shape=(1, len(cols)))
        b_eq = np.ones(1)
        cost = np.array([-float(len(c.trips)) for c in cols])
        # Optimal primal: col 2 (3 trips, 1 long, covers forced req 1), value = 3.0.
        # Degenerate optimal dual: u[0]=2, u[long]=1, others 0 -> dual obj = 3.0, feasible for all cols.
        u_orig = np.array([2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0])
        v_orig = np.array([0.0])

        u_new, v_new, note = self.mod.select_optimal_duals(
            A_ub, b_ub, A_eq, b_eq, cost, 3.0, u_orig, v_orig, n, forced, time_limit=5.0
        )
        ok, _, _ = self.mod.verify_optimal_duals(A_ub, b_ub, A_eq, b_eq, cost, 3.0, u_new, v_new)
        self.assertTrue(ok, note)
        orig_pos = int(np.sum(self.mod.pricing_short_weights(u_orig, v_orig, n, forced) > 1e-6))
        new_pos = int(np.sum(self.mod.pricing_short_weights(u_new, v_new, n, forced) > 1e-6))
        self.assertLess(new_pos, orig_pos)

    def test_select_optimal_duals_falls_back_on_timeout_or_failed_verification(self):
        n, m = 3, 1
        cols = [
            self.mod.Column(0, [0], [False]),
            self.mod.Column(0, [0, 1], [False, False]),
        ]
        A_ub = sp.csc_matrix(([1, 1, 1, 1, 1], ([0, 3, 0, 1, 3], [0, 0, 1, 1, 1])), shape=(n + m, 2))
        b_ub = np.ones(n + m)
        cost = np.array([-1.0, -2.0])
        u_orig = np.array([2.0, 0.0, 0.0, 0.0])
        v_orig = np.zeros(0)

        # Zero time limit -> immediate fallback to original duals.
        u_out, v_out, note = self.mod.select_optimal_duals(
            A_ub, b_ub, None, None, cost, 2.0, u_orig, v_orig, n, [], time_limit=0.0
        )
        np.testing.assert_array_equal(u_out, u_orig)
        self.assertEqual(note, "kept-original")

        # Verify rejects infeasible duals.
        ok, _, _ = self.mod.verify_optimal_duals(A_ub, b_ub, None, None, cost, 2.0, np.zeros(n + m), v_orig)
        self.assertFalse(ok)
        # Verify rejects suboptimal duals.
        ok, _, _ = self.mod.verify_optimal_duals(A_ub, b_ub, None, None, cost, 2.0, np.array([2.0, 1.0, 0.0, 0.0]), v_orig)
        self.assertFalse(ok)


    def test_select_optimal_duals_sparse_complementary_slackness(self):
        n, m = 5, 1
        cols = [
            self.mod.Column(0, [0], [False]),
            self.mod.Column(0, [0, 1], [False, False]),
            self.mod.Column(0, [0, 1, 2], [False, False, False]),
            self.mod.Column(0, [0, 1, 2, 3], [False, False, False, False]),
        ]
        n_ub = n + m
        ri, ci, vi = [], [], []
        for k, c in enumerate(cols):
            for j in c.trips:
                ri.append(j); ci.append(k); vi.append(1.0)
            ri.append(n + c.shift); ci.append(k); vi.append(1.0)
        A_ub = sp.csc_matrix((vi, (ri, ci)), shape=(n_ub, len(cols)))
        b_ub = np.ones(n_ub)
        cost = np.array([-float(len(c.trips)) for c in cols])
        x = np.array([0.0, 0.0, 0.0, 1.0])
        u_orig = np.array([4.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        v_orig = np.zeros(0)

        u_new, v_new, note = self.mod.select_optimal_duals(
            A_ub, b_ub, None, None, cost, 4.0, u_orig, v_orig, n, [], time_limit=5.0, x=x
        )
        self.assertIn("selected", note)
        ok, _, _ = self.mod.verify_optimal_duals(A_ub, b_ub, None, None, cost, 4.0, u_new, v_new)
        self.assertTrue(ok)
        short = self.mod.pricing_short_weights(u_new, v_new, n, [])
        self.assertEqual(int(np.sum(short > 1e-6)), 1)

    def test_compute_lagrangian_bound_matches_master_plus_positive_rc(self):
        u_req = np.array([1.0, 0.5, 0.0])
        u_shift = np.array([1.0, 0.5])
        chains = [
            {"weight": 2.5},  # rc = +1.5
            {"weight": 0.2},  # rc = -0.3 (clamped to 0)
        ]
        # Z_RMP = sum(u_req) + sum(u_shift) = 1.5 + 1.5 = 3.0; plus positive rc 1.5 => 4.5
        bound = self.mod.compute_lagrangian_bound(chains, u_req, u_shift, 0.0, {}, None)
        self.assertAlmostEqual(bound, 4.5, places=9)

    def test_master_purge_retains_initial_active_and_recent_columns(self):
        init = [self.mod.Column(0, [0], [False])]
        master = self.mod.Master(4, 2, init)
        c_old = self.mod.Column(0, [1], [False])
        c_active = self.mod.Column(0, [2], [False])
        c_recent = self.mod.Column(1, [3], [False])
        master.add(c_old, round_num=1)
        master.add(c_active, round_num=1)
        master.add(c_recent, round_num=4)
        # c_old is the only cover of request 1, so it is retained even though it is inactive.
        purged = master.purge(round_num=5, threshold=2, max_age=2, protected_keys={c_active.key()})
        self.assertEqual(purged, 0)
        self.assertIn(c_old.key(), {c.key() for c in master.columns})
        # Give request 1 another retained cover; now the inactive c_old can go.
        c_cover = self.mod.Column(1, [1, 2], [False, False])
        master.add(c_cover, round_num=5)
        purged = master.purge(round_num=5, threshold=2, max_age=2, protected_keys={c_active.key()})
        self.assertEqual(purged, 1)
        keys = {c.key() for c in master.columns}
        self.assertIn(init[0].key(), keys)
        self.assertIn(c_active.key(), keys)
        self.assertIn(c_recent.key(), keys)
        self.assertIn(c_cover.key(), keys)
        self.assertNotIn(c_old.key(), keys)

    def test_stabilization_mispricing_falls_back_to_true_rmp_duals(self):
        # Craft a 2-request, 1-shift problem where initial column serves [0],
        # and the missing column [0, 1] has positive RC on the true RMP dual,
        # while a mock pricer returns empty on smoothed duals and [0, 1] on true RMP duals.
        master = self.mod.Master(2, 1, [self.mod.Column(0, [0], [False])])
        calls = []

        class FakePricer:
            def __init__(self):
                self.calls = 0

            def price(self, short, long_w, forbidden, workdir, tag, positive_only=False):
                self.calls += 1
                calls.append((list(short), positive_only))
                # Only return the improving column [0, 1] when short[1] > 0.9 (true RMP dual has u[1]=0 -> short[1]=1)
                if short[1] > 0.9 and len(master.columns) == 1:
                    return [{"weight": float(short[0] + short[1]), "chain": {"trips": [0, 1]}, "long": [False, False]}]
                return [{"weight": 0.0, "chain": {"trips": []}, "long": []}]

        old_alpha = self.mod.SOLVER.stabilization_alpha
        old_ckpt = self.mod.SOLVER.checkpoint
        old_ib = self.mod.SOLVER.integer_bound_every
        old_disp = self.mod.SOLVER.display
        try:
            self.mod.SOLVER.stabilization_alpha = 0.5
            self.mod.SOLVER.checkpoint = False
            self.mod.SOLVER.integer_bound_every = 0
            self.mod.SOLVER.display = False
            pricer = FakePricer()
            res = self.mod.column_generation(master, pricer, self.mod.Node(), None, tempfile.gettempdir(), "test")
            self.assertEqual(res["status"], "optimal")
            self.assertAlmostEqual(res["value"], 2.0, places=6)
        finally:
            self.mod.SOLVER.stabilization_alpha = old_alpha
            self.mod.SOLVER.checkpoint = old_ckpt
            self.mod.SOLVER.integer_bound_every = old_ib
            self.mod.SOLVER.display = old_disp


    def test_purge_keeps_a_cover_that_survives_the_forced_out_filter(self):
        init = [self.mod.Column(0, [0], [False])]
        master = self.mod.Master(4, 3, init)
        only_cover = self.mod.Column(1, [3], [False])
        filtered_cover = self.mod.Column(1, [2, 1], [False, False])
        surviving_cover = self.mod.Column(2, [2], [False])
        duplicate = self.mod.Column(2, [0, 2], [False, False])
        for c in (only_cover, filtered_cover, surviving_cover, duplicate):
            master.add(c, round_num=1)
        # Request 2 is covered by filtered_cover, but that column contains forced-out request 1,
        # so surviving_cover must be kept for request 2. Request 3 is covered only by only_cover.
        purged = master.purge(round_num=6, threshold=1, max_age=0, forced_out={1})
        keys = {c.key() for c in master.columns}
        self.assertGreater(purged, 0)
        self.assertIn(only_cover.key(), keys)
        self.assertIn(surviving_cover.key(), keys)
        self.assertNotIn(duplicate.key(), keys)

    def test_artificial_columns_keep_a_node_feasible_until_pricing_finds_a_cover(self):
        # Request 1 has no column at all; the node forces request 1 in.
        master = self.mod.Master(2, 1, [self.mod.Column(0, [0], [False])])
        node = self.mod.Node(forced_in={1})
        solved = master.solve(node, None)
        self.assertIsNotNone(solved)
        value, cols, x, duals, rc, artificial_used = solved
        self.assertAlmostEqual(artificial_used, 1.0, places=6)

        class CoverPricer:
            def __init__(self):
                self.calls = 0

            def price(self, short, long_w, forbidden, workdir, tag, positive_only=False):
                self.calls += 1
                return [{"weight": float(short[1]), "chain": {"trips": [1]}, "long": [False]}]

        old = (self.mod.SOLVER.checkpoint, self.mod.SOLVER.display, self.mod.SOLVER.integer_bound_every)
        try:
            self.mod.SOLVER.checkpoint = False
            self.mod.SOLVER.display = False
            self.mod.SOLVER.integer_bound_every = 0
            res = self.mod.column_generation(master, CoverPricer(), node, None, tempfile.gettempdir(), "test")
            self.assertIsNotNone(res, "node with a coverable forced request was declared infeasible")
            self.assertEqual(res["status"], "optimal")
            self.assertAlmostEqual(res["value"], 1.0, places=6)
            self.assertIn((0, (1,)), master.keys)

            # Same node, but no chain can cover request 1: pricing proves infeasibility.
            master2 = self.mod.Master(2, 1, [self.mod.Column(0, [0], [False])])

            class EmptyPricer:
                def __init__(self):
                    self.calls = 0

                def price(self, short, long_w, forbidden, workdir, tag, positive_only=False):
                    self.calls += 1
                    return [{"weight": 0.0, "chain": {"trips": []}, "long": []}]

            res2 = self.mod.column_generation(master2, EmptyPricer(), node, None, tempfile.gettempdir(), "test")
            self.assertIsNone(res2)
        finally:
            (self.mod.SOLVER.checkpoint, self.mod.SOLVER.display, self.mod.SOLVER.integer_bound_every) = old

    def test_integer_solution_feasible_rejects_conflicts_and_missing_forced_requests(self):
        a = self.mod.Column(0, [0, 1], [False, False])
        b = self.mod.Column(0, [2], [True])
        c = self.mod.Column(1, [1], [False])
        node = self.mod.Node()
        self.assertTrue(self.mod.integer_solution_feasible([a], node, None))
        self.assertFalse(self.mod.integer_solution_feasible([a, b], node, None))  # same shift
        self.assertFalse(self.mod.integer_solution_feasible([a, c], node, None))  # request 1 twice
        self.assertFalse(self.mod.integer_solution_feasible([a], self.mod.Node(forced_in={2}), None))
        self.assertFalse(self.mod.integer_solution_feasible([a], self.mod.Node(forced_out={1}), None))
        self.assertFalse(self.mod.integer_solution_feasible([b], node, 0))  # long limit exceeded
        self.assertTrue(self.mod.integer_solution_feasible([b], node, 1))


    def test_dual_selection_retries_with_a_longer_limit_before_falling_back(self):
        n, m = 5, 1
        cols = [self.mod.Column(0, list(range(k + 1)), [False] * (k + 1)) for k in range(4)]
        ri, ci, vi = [], [], []
        for k, c in enumerate(cols):
            for j in c.trips:
                ri.append(j); ci.append(k); vi.append(1.0)
            ri.append(n + c.shift); ci.append(k); vi.append(1.0)
        A_ub = sp.csc_matrix((vi, (ri, ci)), shape=(n + m, len(cols)))
        b_ub = np.ones(n + m)
        cost = np.array([-float(len(c.trips)) for c in cols])
        u_orig = np.array([4.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        real_linprog = self.mod.linprog
        limits = []

        def fake_linprog(*args, **kwargs):
            limits.append(kwargs["options"]["time_limit"])
            if len(limits) == 1:
                return type("Result", (), {"status": 1, "x": None})()
            return real_linprog(*args, **kwargs)

        self.mod.linprog = fake_linprog
        try:
            u_new, _, note = self.mod.select_optimal_duals(
                A_ub, b_ub, None, None, cost, 4.0, u_orig, np.zeros(0), n, [], time_limit=5.0,
                x=np.array([0.0, 0.0, 0.0, 1.0]))
        finally:
            self.mod.linprog = real_linprog
        self.assertEqual(limits, [5.0, 15.0])
        self.assertIn("selected", note)
        self.assertIn("retried", note)
        ok, _, _ = self.mod.verify_optimal_duals(A_ub, b_ub, None, None, cost, 4.0, u_new, np.zeros(0))
        self.assertTrue(ok)

    def test_fallback_duals_do_not_move_the_stability_center(self):
        mod = self.mod
        master = mod.Master(3, 1, [mod.Column(0, [0], [False])])
        centers = []
        master_round1_center = None
        priced_notes = []
        original_blend = mod.blend_duals
        calls = {"n": 0}

        def fake_select(A_ub, b_ub, A_eq, b_eq, cost, value, u_orig, v_orig, n, forced, time_limit=10.0, x=None):
            calls["n"] += 1
            if calls["n"] == 2:
                return u_orig, v_orig, "fallback-status-1 (15.000 s)"
            return u_orig, v_orig, "selected (1->0 positive, 0.001 s)"

        def spy_blend(u_hat, u_rmp, alpha):
            centers.append(None if u_hat is None else np.asarray(u_hat["request"]).copy())
            return original_blend(u_hat, u_rmp, alpha)

        original_copy = mod.copy_duals

        def spy_copy(duals, note=None):
            nonlocal master_round1_center
            if master_round1_center is None and note == "rmp":
                master_round1_center = np.asarray(duals["request"]).copy()
            return original_copy(duals, note)

        class RecordingPricer:
            def __init__(self):
                self.calls = 0

            def price(self, short, long_w, forbidden, workdir, tag, positive_only=False):
                if len(master.columns) == 1:
                    return [{"weight": float(short[0] + short[1]), "chain": {"trips": [0, 1]}, "long": [False, False]}]
                if len(master.columns) == 2:
                    return [{"weight": float(short[0] + short[1] + short[2]), "chain": {"trips": [0, 1, 2]},
                             "long": [False, False, False]}]
                return [{"weight": 0.0, "chain": {"trips": []}, "long": []}]

        old = (mod.SOLVER.checkpoint, mod.SOLVER.display, mod.SOLVER.integer_bound_every, mod.select_optimal_duals, mod.blend_duals, mod.copy_duals)
        try:
            mod.SOLVER.checkpoint = False
            mod.SOLVER.display = False
            mod.SOLVER.integer_bound_every = 0
            mod.select_optimal_duals = fake_select
            mod.blend_duals = spy_blend
            mod.copy_duals = spy_copy
            res = mod.column_generation(master, RecordingPricer(), mod.Node(), None, tempfile.gettempdir(), "test")
        finally:
            (mod.SOLVER.checkpoint, mod.SOLVER.display, mod.SOLVER.integer_bound_every, mod.select_optimal_duals, mod.blend_duals, mod.copy_duals) = old
        self.assertEqual(res["status"], "optimal")
        self.assertAlmostEqual(res["value"], 3.0, places=6)
        # Round 2 fell back, so round 3 must blend with the round 1 center, not with fallback duals.
        self.assertGreaterEqual(calls["n"], 3)
        # Round 2 priced with the center instead of blending, and round 3 blended
        # with that same round 1 center, so the fallback duals never entered it.
        self.assertEqual(len(centers), 1)
        np.testing.assert_allclose(centers[0], np.asarray(master_round1_center))


    def test_persistent_highspy_warm_start_matches_cold_solve_after_add_purge_and_node_change(self):
        mod = self.mod
        c0 = mod.Column(0, [0], [False])
        c1 = mod.Column(1, [1], [False])
        c2 = mod.Column(0, [0, 1], [False, False])
        c3 = mod.Column(1, [1, 2], [False, False])
        c4 = mod.Column(0, [2], [False])
        master = mod.Master(3, 2, [c0, c1])
        old_disp = mod.SOLVER.display
        try:
            mod.SOLVER.display = False
            root = mod.Node()
            v1, cols1, x1, _, _, _ = master.solve(root, None)
            self.assertAlmostEqual(v1, 2.0, places=6)
            first_model = master._highs

            # Add columns and re-solve warm on the same persistent HiGHS instance.
            master.add(c2, round_num=1)
            master.add(c3, round_num=1)
            master.add(c4, round_num=1)
            v2, cols2, x2, _, _, _ = master.solve(root, None)
            self.assertIs(master._highs, first_model)
            self.assertAlmostEqual(v2, 3.0, places=6)

            # Purge an inactive column and re-solve warm; must match a cold solve.
            master.last_active[c4.key()] = 0
            master.last_active[c2.key()] = 5
            master.last_active[c3.key()] = 5
            purged = master.purge(round_num=5, threshold=2, max_age=2, protected_keys={c2.key(), c3.key()})
            self.assertGreaterEqual(purged, 1)
            v3, _, _, _, _, _ = master.solve(root, None)
            self.assertIs(master._highs, first_model)
            cold = mod.Master(3, 2, list(master.columns))
            v3_cold, _, _, _, _, _ = cold.solve(root, None)
            self.assertAlmostEqual(v3, v3_cold, places=6)

            # Changing the node rebuilds cleanly.
            branch_node = mod.Node(forced_out={2})
            v4, _, _, _, _, _ = master.solve(branch_node, None)
            self.assertIsNot(master._highs, first_model)
            self.assertAlmostEqual(v4, 2.0, places=6)
        finally:
            mod.SOLVER.display = old_disp


    def test_pause_retry_resumes_when_wall_clock_limit_fires_past_half_budget(self):
        mod = self.mod
        master = mod.Master(2, 1, [mod.Column(0, [0], [False])])
        # Simulate LP 35: 600 s budget, HiGHS reports kTimeLimit after 337.8 s monotonic
        # (which is > 0.5 * 600 and missed the old retry), then succeeds on resume.
        fake_clock = [0.0, 337.8, 337.8, 342.0]
        clock_idx = {"i": 0}
        real_monotonic = mod.time.monotonic
        runs = {"n": 0}

        class FakeHighs:
            def __init__(self):
                self.limits = []
                self.options = {}

            def setOptionValue(self, k, v):
                self.options[k] = v
                if k == "time_limit":
                    self.limits.append(v)

            def run(self):
                runs["n"] += 1

            def getModelStatus(self):
                if runs["n"] == 1:
                    return mod.highspy.HighsModelStatus.kTimeLimit
                return mod.highspy.HighsModelStatus.kOptimal

        def fake_monotonic():
            i = min(clock_idx["i"], len(fake_clock) - 1)
            clock_idx["i"] += 1
            return fake_clock[i]

        old_lim = mod.SOLVER.time_limit
        old_disp = mod.SOLVER.display
        mod.time.monotonic = fake_monotonic
        try:
            mod.SOLVER.time_limit = 600.0
            mod.SOLVER.display = False
            fh = FakeHighs()
            status, elapsed = master._run_highs_lp(fh, 35, "test", False, 10)
            self.assertEqual(status, mod.highspy.HighsModelStatus.kOptimal)
            self.assertEqual(runs["n"], 2)
            self.assertAlmostEqual(fh.limits[0], 600.0, places=3)
            self.assertAlmostEqual(fh.limits[1], 262.2, places=3)
            self.assertAlmostEqual(elapsed, 342.0, places=3)
        finally:
            mod.time.monotonic = real_monotonic
            mod.SOLVER.time_limit = old_lim
            mod.SOLVER.display = old_disp


    def test_greedy_round_lp_and_warm_started_integer_solve(self):
        mod = self.mod
        c0 = mod.Column(0, [0, 1], [False, False])
        c1 = mod.Column(1, [1, 2], [False, False])
        c2 = mod.Column(1, [2], [False])
        master = mod.Master(3, 2, [c0, c1, c2])
        node = mod.Node()
        rounded = mod.greedy_round_lp(master.columns, np.array([0.8, 0.5, 0.5]), node, None)
        self.assertIsNotNone(rounded)
        self.assertEqual(int(round(rounded[0])), 3)
        self.assertTrue(mod.integer_solution_feasible(rounded[1], node, None))

        res = mod.self_integer_solve(master, node, None, time_limit=5.0,
                                     x_lp=np.array([0.8, 0.5, 0.5]),
                                     lp_cols=master.columns,
                                     incumbent_cols=[c0, c2])
        self.assertIsNotNone(res)
        self.assertEqual(int(round(res[0])), 3)
        self.assertTrue(mod.integer_solution_feasible(res[1], node, None))


@unittest.skipIf(shutil.which("go") is None, "go is not installed")
class OptimalSolverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="optimal_solver_test_")
        cls.binary = os.path.join(cls.folder, "rhs-optimal")
        subprocess.run(["go", "build", "-o", cls.binary, "./cmd/rhs-optimal"], cwd=ROOT, check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def make(self, seed, requests, shifts):
        folder = tempfile.mkdtemp(dir=self.folder)
        requests_path, supply_path, settings_path = write_instance(folder, seed, requests, shifts)
        travel = os.path.join(folder, "travel.bin")
        subprocess.run([self.binary, "travel", "-requests", requests_path, "-supply", supply_path, "-settings", settings_path,
                        "-straight-line", "-output", travel], check=True, capture_output=True)
        common = ["-requests", requests_path, "-supply", supply_path, "-settings", settings_path, "-travel", travel]
        return folder, common

    def initial_columns(self, folder, common):
        output = os.path.join(folder, "initial_columns.json")
        subprocess.run([self.binary, "initial", *common, "-output", output], check=True)
        with open(output) as f:
            return json.load(f)["columns"]

    def brute(self, common):
        out = subprocess.run([self.binary, "brute", *common], check=True, capture_output=True, text=True).stdout
        parts = out.split()
        return int(parts[3].rstrip(",")), int(parts[5])

    def solve(self, folder, common, *extra):
        tag = "_".join(extra).replace("-", "").replace(" ", "_") or "default"
        output = os.path.join(folder, "results_" + tag)
        work = output + "_work"
        requests_path, supply_path, settings_path, travel = common[1], common[3], common[5], common[7]
        result = subprocess.run([sys.executable, MASTER, "--binary", self.binary, "--requests", requests_path, "--supply", supply_path,
                                 "--settings", settings_path, "--travel", travel, "--output", output, "--work", work, *extra],
                                capture_output=True, text=True)
        return result, output

    def test_initial_columns_keep_at_most_one_single_trip_per_request(self):
        for seed in range(1, 6):
            folder, common = self.make(seed, 8, 4)
            columns = self.initial_columns(folder, common)
            singles = {}
            for column in columns:
                if len(column["trips"]) == 1:
                    singles[column["trips"][0]] = singles.get(column["trips"][0], 0) + 1
            for request, count in singles.items():
                self.assertLessEqual(count, 1, f"seed {seed}: request {request} has {count} single-trip columns")
            self.assertLessEqual(len(columns), 8 + 4 * 8)

    def test_column_generation_matches_brute_force(self):
        for seed in range(1, 6):
            folder, common = self.make(100 + seed, 7, 3)
            brute_a, brute_b = self.brute(common)
            for method in ("highs", "highs-ipm"):
                result, output = self.solve(folder, common, "--lp-method", method, "--pricing-workers", "2")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                with open(os.path.join(output, "solve_summary.json")) as f:
                    summary = json.load(f)
                self.assertEqual(summary["solve_a_completed"], brute_a, f"seed {seed} {method}: solve A")
                self.assertEqual(summary["solve_b_completed"], brute_b, f"seed {seed} {method}: solve B")
                self.assertIn("master linear program 1 start:", result.stdout)
                self.assertIn("master linear program 1 end:", result.stdout)
                self.assertIn("pricing round 1 start", result.stdout)
                self.assertIn("pricing round 1 end", result.stdout)
                self.assertIn("pricing start:", result.stdout)
                self.assertIn("pricing end:", result.stdout)
                self.assertIn(f"method {method}", result.stdout)
                self.assertIn("nonzeros", result.stdout)
                self.assertIn("elapsed", result.stdout)

    def test_column_generation_matches_without_dual_selection(self):
        folder, common = self.make(103, 7, 3)
        brute_a, brute_b = self.brute(common)
        result, output = self.solve(folder, common, "--no-dual-selection", "--quiet-solver")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with open(os.path.join(output, "solve_summary.json")) as f:
            summary = json.load(f)
        self.assertEqual(summary["solve_a_completed"], brute_a)
        self.assertEqual(summary["solve_b_completed"], brute_b)
        self.assertIn("dual selection off", result.stdout)

    def test_quiet_solver_keeps_the_per_solve_lines(self):
        folder, common = self.make(7, 6, 2)
        result, _ = self.solve(folder, common, "--quiet-solver")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("HiGHS log off", result.stdout)
        self.assertIn("master linear program 1 end:", result.stdout)

    def test_time_limit_fails_loudly(self):
        folder, common = self.make(7, 6, 2)
        result, _ = self.solve(folder, common, "--lp-time-limit", "1e-9")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("time limit", result.stdout + result.stderr)


    def test_column_generation_with_purging_and_stabilization_matches_brute_force(self):
        for seed in (101, 102, 104):
            folder, common = self.make(seed, 8, 3)
            brute_a, brute_b = self.brute(common)
            result, output = self.solve(
                folder, common,
                "--purge-threshold", "4", "--purge-age", "0",
                "--stabilization-alpha", "0.6",
                "--integer-bound-every", "2",
                "--quiet-solver",
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            with open(os.path.join(output, "solve_summary.json")) as f:
                summary = json.load(f)
            self.assertEqual(summary["status"], "optimal")
            self.assertEqual(summary["solve_a_completed"], brute_a)
            self.assertEqual(summary["solve_b_completed"], brute_b)
            self.assertIn("round end:", result.stdout)
            self.assertIn("bound:", result.stdout)
            self.assertIn("solver completed:", result.stdout)

    def test_checkpoint_save_and_resume_reaches_exact_brute_force_optimum(self):
        folder, common = self.make(105, 8, 3)
        brute_a, brute_b = self.brute(common)
        requests_path, supply_path, settings_path, travel = common[1], common[3], common[5], common[7]
        output = os.path.join(folder, "results_resume")
        work = os.path.join(folder, "work_resume")
        ckpt = os.path.join(work, "checkpoint.json")

        # Run 1: stop after 1 round, saving checkpoint (must not claim optimality if not converged).
        r1 = subprocess.run([
            sys.executable, MASTER, "--binary", self.binary,
            "--requests", requests_path, "--supply", supply_path,
            "--settings", settings_path, "--travel", travel,
            "--output", output, "--work", work, "--skip-b",
            "--max-rounds", "1", "--quiet-solver",
        ], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertTrue(os.path.exists(ckpt), "checkpoint.json was not written")
        self.assertIn("checkpoint saved:", r1.stdout)
        with open(os.path.join(output, "solve_summary.json")) as f:
            s1 = json.load(f)
        self.assertIn(s1["status"], ("optimal", "stopped_with_proven_gap"))
        self.assertLessEqual(s1["solve_a_lower_bound"], brute_a)
        self.assertGreaterEqual(s1["solve_a_upper_bound"], brute_a)

        # Run 2: resume from checkpoint without max-rounds and match brute force exactly.
        r2 = subprocess.run([
            sys.executable, MASTER, "--binary", self.binary,
            "--requests", requests_path, "--supply", supply_path,
            "--settings", settings_path, "--travel", travel,
            "--output", output, "--work", work,
            "--quiet-solver",
        ], capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("checkpoint loaded:", r2.stdout)
        self.assertIn("solver completed:", r2.stdout)
        with open(os.path.join(output, "solve_summary.json")) as f:
            s2 = json.load(f)
        self.assertEqual(s2["status"], "optimal")
        self.assertEqual(s2["solve_a_completed"], brute_a)
        self.assertEqual(s2["solve_b_completed"], brute_b)


    def test_purge_then_branch_matches_brute_force(self):
        # Seed 34 with 8 requests and 4 shifts purges columns and branches at the root.
        folder, common = self.make(34, 8, 4)
        brute_a, brute_b = self.brute(common)
        result, output = self.solve(folder, common, "--purge-threshold", "1", "--purge-age", "0",
                                    "--stabilization-alpha", "0", "--quiet-solver")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("purged ", result.stdout, "the test instance did not trigger a purge")
        nodes = [line for line in result.stdout.splitlines() if "branch and price finished" in line]
        self.assertTrue(any(" 1 nodes," not in line for line in nodes), "the test instance did not branch")
        with open(os.path.join(output, "solve_summary.json")) as f:
            summary = json.load(f)
        self.assertEqual(summary["status"], "optimal")
        self.assertEqual(summary["solve_a_completed"], brute_a)
        self.assertEqual(summary["solve_b_completed"], brute_b)

    def test_checkpoint_records_inputs_and_refuses_different_inputs(self):
        folder, common = self.make(106, 8, 3)
        brute_a, _ = self.brute(common)
        requests_path, supply_path, settings_path, travel = common[1], common[3], common[5], common[7]
        output = os.path.join(folder, "results_inputs")
        work = os.path.join(folder, "work_inputs")
        base = [sys.executable, MASTER, "--binary", self.binary, "--requests", requests_path, "--supply", supply_path,
                "--settings", settings_path, "--travel", travel, "--output", output, "--work", work, "--quiet-solver"]
        r1 = subprocess.run(base + ["--skip-b", "--max-rounds", "1"], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        with open(os.path.join(work, "checkpoint.json")) as f:
            ckpt = json.load(f)
        for name in ("requests", "supply", "settings", "travel"):
            self.assertEqual(len(ckpt["inputs"][name]["sha256"]), 64)
        self.assertTrue(os.path.exists(os.path.join(work, "travel_hash_cache.json")))

        # Change the supply file contents: resume must be refused.
        with open(supply_path) as f:
            supply_text = f.read()
        with open(supply_path, "w") as f:
            f.write(supply_text.replace("s0", "s9", 1))
        r2 = subprocess.run(base, capture_output=True, text=True)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("checkpoint refused", r2.stdout + r2.stderr)
        with open(supply_path, "w") as f:
            f.write(supply_text)

        # An old checkpoint without recorded inputs is refused, and stamping it allows the resume.
        del ckpt["inputs"]
        with open(os.path.join(work, "checkpoint.json"), "w") as f:
            json.dump(ckpt, f)
        r3 = subprocess.run(base, capture_output=True, text=True)
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn("checkpoint refused", r3.stdout + r3.stderr)
        stamp = subprocess.run([sys.executable, os.path.join(HERE, "stamp_optimal_solver_checkpoint_inputs.py"),
                                "--checkpoint", os.path.join(work, "checkpoint.json"), "--requests", requests_path,
                                "--supply", supply_path, "--settings", settings_path, "--travel", travel,
                                "--wait-cap", "750", "--p90-limit", "600"], capture_output=True, text=True)
        self.assertEqual(stamp.returncode, 0, stamp.stdout + stamp.stderr)
        r4 = subprocess.run(base, capture_output=True, text=True)
        self.assertEqual(r4.returncode, 0, r4.stdout + r4.stderr)
        self.assertIn("checkpoint loaded:", r4.stdout)
        with open(os.path.join(output, "solve_summary.json")) as f:
            s4 = json.load(f)
        self.assertEqual(s4["solve_a_completed"], brute_a)

    def test_solve_b_checkpoint_is_not_overwritten_by_solve_a(self):
        folder, common = self.make(107, 8, 3)
        requests_path, supply_path, settings_path, travel = common[1], common[3], common[5], common[7]
        work = os.path.join(folder, "work_b")
        os.makedirs(work, exist_ok=True)
        marker = os.path.join(work, "checkpoint_solve_b.json")
        with open(marker, "w") as f:
            json.dump({"phase": "solve B candidate 1 (long limit 0)", "marker": True}, f)
        result = subprocess.run([sys.executable, MASTER, "--binary", self.binary, "--requests", requests_path,
                                 "--supply", supply_path, "--settings", settings_path, "--travel", travel,
                                 "--output", os.path.join(folder, "results_b"), "--work", work, "--skip-b",
                                 "--quiet-solver"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with open(marker) as f:
            self.assertTrue(json.load(f).get("marker"))


    def test_resume_resets_a_stability_center_contaminated_by_fallback_duals(self):
        folder, common = self.make(108, 8, 3)
        brute_a, brute_b = self.brute(common)
        requests_path, supply_path, settings_path, travel = common[1], common[3], common[5], common[7]
        output = os.path.join(folder, "results_center")
        work = os.path.join(folder, "work_center")
        base = [sys.executable, MASTER, "--binary", self.binary, "--requests", requests_path, "--supply", supply_path,
                "--settings", settings_path, "--travel", travel, "--output", output, "--work", work, "--quiet-solver"]
        r1 = subprocess.run(base + ["--skip-b", "--max-rounds", "1"], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        ckpt_path = os.path.join(work, "checkpoint.json")
        with open(ckpt_path) as f:
            ckpt = json.load(f)
        # A center like the raw fallback duals: most request duals zero, a few very large.
        ckpt["u_hat"] = {"request": [0.0] * 8, "shift": [0.0] * 3, "long": 0.0, "forced": {}}
        ckpt["u_hat"]["request"][0] = 8.0
        with open(ckpt_path, "w") as f:
            json.dump(ckpt, f)
        r2 = subprocess.run(base, capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("checkpoint loaded:", r2.stdout)
        self.assertIn("checkpoint center reset:", r2.stdout)
        with open(os.path.join(output, "solve_summary.json")) as f:
            summary = json.load(f)
        self.assertEqual(summary["status"], "optimal")
        self.assertEqual(summary["solve_a_completed"], brute_a)
        self.assertEqual(summary["solve_b_completed"], brute_b)


    def test_bounded_solve_never_exceeds_brute_force_and_supports_all_stop_modes(self):
        for seed in (111, 112, 113):
            folder, common = self.make(seed, 8, 3)
            brute_a, brute_b = self.brute(common)
            for label, extra in (
                ("max_rounds", ["--bounded-solve", "--max-rounds", "1", "--bounded-integer-time-limit", "10", "--quiet-solver"]),
                ("wall_time", ["--bounded-solve", "--bounded-wall-time-limit", "0.0001", "--bounded-integer-time-limit", "10", "--quiet-solver"]),
                ("gain_window", ["--bounded-solve", "--bounded-gain-window", "1", "--bounded-gain-threshold", "1000", "--bounded-integer-time-limit", "10", "--quiet-solver"]),
            ):
                res, output = self.solve(folder, common, *extra)
                self.assertEqual(res.returncode, 0, f"seed {seed} {label}: {res.stdout + res.stderr}")
                self.assertIn("bounded solve A stopped:", res.stdout)
                self.assertIn("bounded solve B:", res.stdout)
                self.assertIn("solver completed: status bounded", res.stdout)
                with open(os.path.join(output, "solve_summary.json")) as f:
                    summary = json.load(f)
                self.assertEqual(summary["status"], "bounded")
                self.assertTrue(summary["solve_a_replay_verified"])
                self.assertTrue(summary["solve_b_replay_verified"])
                self.assertLessEqual(summary["solve_a_completed"], brute_a)
                self.assertGreaterEqual(summary["solve_a_upper_bound"], brute_a)
                self.assertLessEqual(summary["solve_b_completed"], brute_b)
                self.assertLessEqual(summary["solve_b_p90_wait_seconds"], 600)
                self.assertTrue(os.path.exists(os.path.join(output, "bounded_summary.txt")))
                self.assertTrue(os.path.exists(os.path.join(output, "solution_a.json")))
                self.assertTrue(os.path.exists(os.path.join(output, "solution_b.json")))

        # Immediate stop on resume from an existing checkpoint.
        folder, common = self.make(114, 8, 3)
        brute_a, brute_b = self.brute(common)
        requests_path, supply_path, settings_path, travel = common[1], common[3], common[5], common[7]
        output = os.path.join(folder, "results_immediate")
        work = os.path.join(folder, "work_immediate")
        base = [sys.executable, MASTER, "--binary", self.binary, "--requests", requests_path, "--supply", supply_path,
                "--settings", settings_path, "--travel", travel, "--output", output, "--work", work, "--quiet-solver"]
        r1 = subprocess.run(base + ["--skip-b", "--max-rounds", "1"], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        r2 = subprocess.run(base + ["--bounded-solve", "--bounded-stop-immediately",
                                    "--bounded-integer-time-limit", "10", "--bounded-integer-max-columns", "20"],
                            capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("stopped immediately (stop_immediately)", r2.stdout)
        self.assertIn("bounded solve A stopped: reason stop_immediately", r2.stdout)
        with open(os.path.join(output, "solve_summary.json")) as f:
            s2 = json.load(f)
        self.assertLessEqual(s2["solve_a_completed"], brute_a)
        self.assertGreaterEqual(s2["solve_a_upper_bound"], brute_a)
        self.assertLessEqual(s2["solve_b_completed"], brute_b)
        self.assertFalse(s2["proven_optimal"])

    def test_bounded_solve_with_generous_budget_matches_brute_force(self):
        for seed in (121, 122, 123, 124):
            folder, common = self.make(seed, 8, 3)
            brute_a, brute_b = self.brute(common)
            res, output = self.solve(
                folder, common,
                "--bounded-solve",
                "--bounded-integer-time-limit", "30",
                "--bounded-solve-b-pricing-rounds", "5",
                "--quiet-solver",
            )
            self.assertEqual(res.returncode, 0, f"seed {seed}: {res.stdout + res.stderr}")
            with open(os.path.join(output, "solve_summary.json")) as f:
                summary = json.load(f)
            self.assertEqual(summary["status"], "bounded")
            self.assertEqual(summary["solve_a_completed"], brute_a, f"seed {seed}: solve A")
            self.assertEqual(summary["solve_b_completed"], brute_b, f"seed {seed}: solve B")
            self.assertTrue(summary["solve_b_replay_verified"])

    def test_replay_verifier_catches_schedule_violations(self):
        mod = load_master_module()
        folder, common = self.make(131, 8, 3)
        full_common = [*common, "-wait-cap", "750", "-p90-limit", "600"]
        out_dir = os.path.join(folder, "verify_out")
        os.makedirs(out_dir, exist_ok=True)
        # 1. Duplicate request across two shifts.
        dup_path = os.path.join(folder, "dup.json")
        with open(dup_path, "w") as f:
            json.dump({"chains": [{"shift_index": 0, "trips": [0]}, {"shift_index": 1, "trips": [0]}]}, f)
        with self.assertRaises((subprocess.CalledProcessError, RuntimeError)):
            mod.replay_verify_solution(self.binary, full_common, dup_path, out_dir, "dup", require_p90=False)

        # 2. Duplicate shift (two chains assigned to shift 0).
        dup_shift_path = os.path.join(folder, "dup_shift.json")
        with open(dup_shift_path, "w") as f:
            json.dump({"chains": [{"shift_index": 0, "trips": [0]}, {"shift_index": 0, "trips": [1]}]}, f)
        with self.assertRaises((subprocess.CalledProcessError, RuntimeError)):
            mod.replay_verify_solution(self.binary, full_common, dup_shift_path, out_dir, "dup_shift", require_p90=False)

        # 3. p90 violation caught when require_p90=True (set p90-limit=0 so any positive wait violates it).
        res, sol_out = self.solve(folder, common, "--bounded-solve", "--max-rounds", "1", "--quiet-solver")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        sol_a = os.path.join(sol_out, "solution_a.json")
        strict_common = [*common, "-wait-cap", "750", "-p90-limit", "0"]
        with self.assertRaises(RuntimeError) as ctx:
            mod.replay_verify_solution(self.binary, strict_common, sol_a, out_dir, "strict_p90", require_p90=True)
        self.assertIn("p90 wait", str(ctx.exception))


    def test_self_integer_solve_preserves_purged_incumbent_and_p90_ratio(self):
        mod = load_master_module()
        # 10 requests, 2 shifts. Column 0 has 10 short trips (incumbent, purged from master).
        # Column 1 has 5 short trips; Column 2 has 5 trips with 2 long trips (violates 10*L <= C alone).
        inc_col = mod.Column(0, list(range(10)), [False] * 10)
        c1 = mod.Column(0, [0, 1, 2, 3, 4], [False] * 5)
        c2 = mod.Column(1, [5, 6, 7, 8, 9], [True, True, False, False, False])
        m = mod.Master(10, 2, [c1, c2])
        # Incumbent column is NOT in m.columns (simulating earlier purge), yet must be preserved.
        res_a = mod.self_integer_solve(m, mod.Node(), None, time_limit=10.0, incumbent_cols=[inc_col], max_columns=2)
        self.assertIsNotNone(res_a)
        self.assertEqual(int(round(res_a[0])), 10)
        # p90_ratio=True with only [c1, c2]: taking both gives C=10, L=2 (10*2=20 > 10, infeasible);
        # taking c1 alone gives C=5, L=0 (feasible).
        res_b = mod.self_integer_solve(m, mod.Node(), None, time_limit=10.0, p90_ratio=True)
        self.assertIsNotNone(res_b)
        self.assertEqual(int(round(res_b[0])), 5)
        self.assertTrue(mod.p90_solution_feasible(res_b[1], mod.Node()))


    def test_compute_bar_verdict_covers_met_not_met_and_inconclusive(self):
        mod = load_master_module()
        # Met only when replay-verified solve B >= 7527 with p90 <= 600.
        self.assertEqual(mod.compute_bar_verdict(7680, 7527, 600, 600, True, 7527), "met")
        self.assertEqual(mod.compute_bar_verdict(7680, 7527, 601, 600, True, 7527), "inconclusive")
        self.assertEqual(mod.compute_bar_verdict(7680, 7527, 500, 600, False, 7527), "inconclusive")
        # Not met only when solve A proven upper bound < 7527.
        self.assertEqual(mod.compute_bar_verdict(7526, 7400, 500, 600, True, 7527), "not met")
        # Otherwise inconclusive.
        self.assertEqual(mod.compute_bar_verdict(7680, 7526, 500, 600, True, 7527), "inconclusive")
        self.assertEqual(mod.compute_bar_verdict(7527, 7500, 500, 600, True, 7527), "inconclusive")


if __name__ == "__main__":
    unittest.main()
