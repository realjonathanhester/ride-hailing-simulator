package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"syscall"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/model"
)

func TestTransientOSRMError(t *testing.T) {
	timeout := &net.OpError{Op: "read", Err: &os.SyscallError{Syscall: "read", Err: syscall.ETIMEDOUT}}
	cases := []struct {
		err  error
		want bool
	}{
		{nil, false},
		{fmt.Errorf("osrm: %w", context.DeadlineExceeded), true},
		{fmt.Errorf("osrm: %w", timeout), true},
		{fmt.Errorf("osrm: %w", syscall.ECONNREFUSED), true},
		{fmt.Errorf("osrm: %w", syscall.ECONNRESET), true},
		{fmt.Errorf("osrm: %w", io.ErrUnexpectedEOF), true},
		{errors.New("osrm: HTTP 503: unavailable"), true},
		{errors.New("osrm: NoRoute: no route"), false},
		{errors.New("osrm: no route from a to b"), false},
		{errors.New("osrm: HTTP 400: bad request"), false},
	}
	for _, c := range cases {
		if got := transientOSRMError(c.err); got != c.want {
			t.Errorf("transientOSRMError(%v) = %v, want %v", c.err, got, c.want)
		}
	}
}

// failingRouter fails its first failures calls with err, then succeeds.
type failingRouter struct {
	failures int
	calls    int
	err      error
}

func (f *failingRouter) Prefetch([]model.Location, []model.Location, int64) error {
	f.calls++
	if f.calls <= f.failures {
		return f.err
	}
	return nil
}

func (f *failingRouter) Estimate(model.Location, []model.Location, int64) ([]model.Leg, error) {
	return nil, f.Prefetch(nil, nil, 0)
}

func TestRetryingRouter(t *testing.T) {
	saved := osrmRetryPause
	osrmRetryPause = 0
	defer func() { osrmRetryPause = saved }()

	once := &failingRouter{failures: 1, err: fmt.Errorf("osrm: %w", context.DeadlineExceeded)}
	if err := (retryingRouter{once}).Prefetch(nil, nil, 0); err != nil || once.calls != 2 {
		t.Errorf("one timeout then success: err %v, calls %d", err, once.calls)
	}
	always := &failingRouter{failures: 100, err: fmt.Errorf("osrm: %w", context.DeadlineExceeded)}
	if err := (retryingRouter{always}).Prefetch(nil, nil, 0); err == nil || always.calls != osrmRetries+1 {
		t.Errorf("timeouts past the limit: err %v, calls %d", err, always.calls)
	}
	permanent := &failingRouter{failures: 100, err: errors.New("osrm: NoRoute: no route")}
	if err := (retryingRouter{permanent}).Prefetch(nil, nil, 0); err == nil || permanent.calls != 1 {
		t.Errorf("permanent error: err %v, calls %d", err, permanent.calls)
	}
}
