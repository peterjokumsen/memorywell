package cost

import (
	"bytes"
	"context"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newOptions(t *testing.T, handler func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	return Options{
		Config: config.FromEnv(t.TempDir(), map[string]string{"BASE_NAME": "mw", "SUBSCRIPTION_ID": "sub"}),
		Log:    logger,
		Az:     &az.Fake{Handler: handler},
		Days:   7,
		Now:    func() time.Time { return time.Date(2026, 12, 19, 12, 0, 0, 0, time.UTC) },
	}, buf
}

func TestRunAggregatesCost(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		if cmd.Args[0] == "consumption" {
			return az.Result{Stdout: `[{"pretaxCost":"1.50"},{"pretaxCost":2.25},{"pretaxCost":null},{"other":1}]`}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "Month-to-date cost (last 7 days): $3.75") {
		t.Fatalf("output = %q", out)
	}
	fake := opts.Az.(*az.Fake)
	calls := fake.Captured()
	if len(calls) != 1 {
		t.Fatalf("captures = %d", len(calls))
	}
	args := strings.Join(calls[0].Args, " ")
	if !strings.Contains(args, "--start-date 2026-12-12") || !strings.Contains(args, "--end-date 2026-12-19") {
		t.Fatalf("args = %s", args)
	}
}

func TestRunCostQueryFailure(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		if cmd.Args[0] == "consumption" {
			return az.Result{ExitCode: 1, Stderr: "denied"}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Cost query failed") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunUnparseableCost(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		if cmd.Args[0] == "consumption" {
			return az.Result{Stdout: "{not json"}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Could not parse cost response.") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunEmptyCostResponse(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		if cmd.Args[0] == "consumption" {
			return az.Result{Stdout: ""}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "$0.00") {
		t.Fatalf("output = %q", buf.String())
	}
}
