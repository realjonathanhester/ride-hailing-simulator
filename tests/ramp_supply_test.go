package tests

import (
	"os/exec"
	"testing"
)

// The Python benchmark tools (benchmarks/ramp_supply.py and
// benchmarks/steady_state_metrics.py) have their own unit tests. See
// docs/test_specs.md, Ramped supply.
func TestBenchmarkPythonToolTests(t *testing.T) {
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Skip("python3 is not installed")
	}
	command := exec.Command(python, "-m", "unittest", "discover", "-s", "../benchmarks", "-p", "test_*.py")
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("python tests failed: %v\n%s", err, output)
	}
}
