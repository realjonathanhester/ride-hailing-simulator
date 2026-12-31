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
        purged = master.purge(round_num=5, threshold=2, max_age=2, protected_keys={c_active.key()})
        self.assertEqual(purged, 1)
        keys = {c.key() for c in master.columns}
        self.assertIn(init[0].key(), keys)
        self.assertIn(c_active.key(), keys)
        self.assertIn(c_recent.key(), keys)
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


if __name__ == "__main__":
    unittest.main()
