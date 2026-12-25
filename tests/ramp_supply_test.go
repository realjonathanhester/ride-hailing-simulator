package tests

import (
	"errors"
	"fmt"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

// The Python benchmark tools (benchmarks/ramp_supply.py and
// benchmarks/steady_state_metrics.py) have their own unit tests. See
// docs/test_specs.md, Ramped supply.
//
// The Python version and dependencies are managed with uv (pyproject.toml,
// uv.lock and .python-version). When uv is installed, the tests run with
// "uv run", which creates .venv from uv.lock on first use. Otherwise they fall
// back to python3, which must be Python 3.11 or newer because
// benchmarks/density_fleet_search.py imports tomllib.
func TestBenchmarkPythonToolTests(t *testing.T) {
	root := repositoryRoot()
	plan, err := planBenchmarkPythonTests(exec.LookPath, pythonVersion, root)
	if err != nil {
		t.Fatal(err)
	}
	if plan.skip != "" {
		t.Skip(plan.skip)
	}
	command := exec.Command(plan.name, plan.args...)
	command.Dir = root
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("python tests failed: %v\n%s", err, output)
	}
}

// repositoryRoot returns the repository root from this source file's location,
// so it does not depend on the directory the tests run from.
func repositoryRoot() string {
	_, file, _, _ := runtime.Caller(0)
	return filepath.Dir(filepath.Dir(file))
}

// benchmarkPythonPlan is the command that runs the Python benchmark tests, or
// a reason to skip them.
type benchmarkPythonPlan struct {
	name string
	args []string
	skip string
}

type lookPathFunc func(file string) (string, error)

// pythonVersionFunc returns the version of a Python interpreter as "X.Y.Z" and
// whether it is Python 3.11 or newer.
type pythonVersionFunc func(python string) (version string, supported bool, err error)

func planBenchmarkPythonTests(lookPath lookPathFunc, version pythonVersionFunc, root string) (benchmarkPythonPlan, error) {
	benchmarks := filepath.Join(root, "benchmarks")
	if uv, err := lookPath("uv"); err == nil {
		return benchmarkPythonPlan{
			name: uv,
			args: []string{"run", "--project", root, "--", "python", "-m", "unittest", "discover", "-s", benchmarks, "-p", "test_*.py"},
		}, nil
	}
	python, err := lookPath("python3")
	if err != nil {
		return benchmarkPythonPlan{skip: "neither uv nor python3 is installed"}, nil
	}
	found, supported, err := version(python)
	if err != nil {
		return benchmarkPythonPlan{}, fmt.Errorf("could not read the version of %s: %w", python, err)
	}
	if !supported {
		return benchmarkPythonPlan{}, errors.New(pythonTooOldMessage(found))
	}
	return benchmarkPythonPlan{
		name: python,
		args: []string{"-m", "unittest", "discover", "-s", benchmarks, "-p", "test_*.py"},
	}, nil
}

func pythonTooOldMessage(found string) string {
	return fmt.Sprintf("Python 3.11+ required (found Python %s); install uv (https://docs.astral.sh/uv/) or put Python 3.11+ first on PATH", found)
}

// pythonVersion asks the interpreter for its version and whether it is at
// least Python 3.11.
func pythonVersion(python string) (string, bool, error) {
	output, err := exec.Command(python, "-c",
		"import sys; print('%d.%d.%d' % sys.version_info[:3]); sys.exit(0 if sys.version_info >= (3, 11) else 1)",
	).Output()
	version := strings.TrimSpace(string(output))
	if err == nil {
		return version, true, nil
	}
	var exitError *exec.ExitError
	if errors.As(err, &exitError) && exitError.ExitCode() == 1 && version != "" {
		return version, false, nil
	}
	return version, false, err
}
