"""Tests for the offline optimal solver's starting columns and master script.

The tests build the rhs-optimal binary, make small synthetic instances with
straight-line travel times, and compare the column generation and branch and
price results with brute force.
"""
import csv
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MASTER = os.path.join(HERE, "optimal_solver_64_master.py")
SETTINGS = """[simulation]
pickup_dwell_seconds = 30
dropoff_dwell_seconds = 15
"""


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
        output = os.path.join(folder, "results_" + "_".join(extra).replace("-", "") or "results")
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
                result, output = self.solve(folder, common, "--lp-method", method)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                with open(os.path.join(output, "solve_summary.json")) as f:
                    summary = json.load(f)
                self.assertEqual(summary["solve_a_completed"], brute_a, f"seed {seed} {method}: solve A")
                self.assertEqual(summary["solve_b_completed"], brute_b, f"seed {seed} {method}: solve B")
                self.assertIn("master linear program 1 start:", result.stdout)
                self.assertIn("master linear program 1 end:", result.stdout)
                self.assertIn(f"method {method}", result.stdout)
                self.assertIn("nonzeros", result.stdout)
                self.assertIn("elapsed", result.stdout)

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
