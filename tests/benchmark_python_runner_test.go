package tests

import (
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func fakeLookPath(available map[string]string) lookPathFunc {
	return func(file string) (string, error) {
		if path, ok := available[file]; ok {
			return path, nil
		}
		return "", exec.ErrNotFound
	}
}

func TestPlanBenchmarkPythonTestsUsesUvWhenInstalled(t *testing.T) {
	root := "/repo"
	plan, err := planBenchmarkPythonTests(
		fakeLookPath(map[string]string{"uv": "/usr/local/bin/uv", "python3": "/usr/bin/python3"}),
		func(string) (string, bool, error) {
			t.Fatal("the Python version should not be checked when uv is installed")
			return "", false, nil
		},
		root,
	)
	if err != nil {
		t.Fatal(err)
	}
	want := []string{"run", "--project", root, "--", "python", "-m", "unittest", "discover", "-s", "/repo/benchmarks", "-p", "test_*.py"}
	if plan.name != "/usr/local/bin/uv" || !reflect.DeepEqual(plan.args, want) || plan.skip != "" {
		t.Fatalf("unexpected plan: %+v", plan)
	}
}

func TestPlanBenchmarkPythonTestsFallsBackToSupportedPython(t *testing.T) {
	plan, err := planBenchmarkPythonTests(
		fakeLookPath(map[string]string{"python3": "/usr/bin/python3"}),
		func(python string) (string, bool, error) {
			if python != "/usr/bin/python3" {
				t.Fatalf("checked %s, want /usr/bin/python3", python)
			}
			return "3.13.5", true, nil
		},
		"/repo",
	)
	if err != nil {
		t.Fatal(err)
	}
	want := []string{"-m", "unittest", "discover", "-s", "/repo/benchmarks", "-p", "test_*.py"}
	if plan.name != "/usr/bin/python3" || !reflect.DeepEqual(plan.args, want) || plan.skip != "" {
		t.Fatalf("unexpected plan: %+v", plan)
	}
}

func TestPlanBenchmarkPythonTestsRejectsOldPython(t *testing.T) {
	_, err := planBenchmarkPythonTests(
		fakeLookPath(map[string]string{"python3": "/usr/bin/python3"}),
		func(string) (string, bool, error) { return "3.9.6", false, nil },
		"/repo",
	)
	want := "Python 3.11+ required (found Python 3.9.6); install uv (https://docs.astral.sh/uv/) or put Python 3.11+ first on PATH"
	if err == nil || err.Error() != want {
		t.Fatalf("error = %v, want %q", err, want)
	}
}

func TestPlanBenchmarkPythonTestsSkipsWithoutUvOrPython(t *testing.T) {
	plan, err := planBenchmarkPythonTests(fakeLookPath(nil), pythonVersion, "/repo")
	if err != nil {
		t.Fatal(err)
	}
	if plan.skip == "" {
		t.Fatalf("expected a skip, got %+v", plan)
	}
}

// writeStubPython writes an executable python3 stand-in that prints version
// and exits with the given code when asked for its version.
func writeStubPython(t *testing.T, version string, exitCode string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "python3")
	script := "#!/bin/sh\necho " + version + "\nexit " + exitCode + "\n"
	if err := os.WriteFile(path, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestPythonVersionReadsSupportedAndOldInterpreters(t *testing.T) {
	version, supported, err := pythonVersion(writeStubPython(t, "3.11.0", "0"))
	if err != nil || version != "3.11.0" || !supported {
		t.Fatalf("supported stub: version %q, supported %v, error %v", version, supported, err)
	}
	version, supported, err = pythonVersion(writeStubPython(t, "3.9.6", "1"))
	if err != nil || version != "3.9.6" || supported {
		t.Fatalf("old stub: version %q, supported %v, error %v", version, supported, err)
	}
	if _, _, err = pythonVersion(writeStubPython(t, "", "2")); err == nil {
		t.Fatal("a broken interpreter should return an error")
	}
}

func TestPythonVersionOfRealPython(t *testing.T) {
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Skip("python3 is not installed")
	}
	version, _, err := pythonVersion(python)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Count(version, ".") != 2 {
		t.Fatalf("version %q is not X.Y.Z", version)
	}
}
