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


if __name__ == "__main__":
    unittest.main()
