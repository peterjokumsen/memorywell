package log

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func newOperationView(t *testing.T, tty, unicode, color, verbose bool, out *bytes.Buffer) (*View, *Logger) {
	t.Helper()
	opts := Options{
		Root: t.TempDir(), Format: FormatLocal, Out: out, Data: &bytes.Buffer{},
		Unicode: unicode, Color: color, Verbose: verbose, Width: 120, Now: fixedClock,
		RefreshInterval: time.Hour,
	}
	if tty {
		opts.TTY = &tty
	}
	logger := New(opts)
	v := NewView(logger, "MemoryWell provisioning - environment", nil, "logs/run.log", []ViewPhaseSpec{
		{ID: "foundation", Title: "Provisioning foundation"},
		{ID: "databases", Title: "Provisioning databases"},
	})
	return v, logger
}

func TestViewOperationsPersistAcrossSubsequentOperations(t *testing.T) {
	buf := &bytes.Buffer{}
	v, _ := newOperationView(t, true, true, false, false, buf)
	v.Start()
	v.BeginPhase("foundation", "")
	v.StartOperation("foundation", "", "check", "Check foundation resource group")
	if got := v.OperationState("foundation", "check"); got != ViewRunning {
		t.Fatalf("check state = %q", got)
	}
	first := strings.Join(v.Snapshot(), "\n")
	if !strings.Contains(first, "Check foundation resource group") || strings.Contains(first, "✓ Check foundation resource group") {
		t.Fatalf("running operation not rendered:\n%s", first)
	}
	v.SucceedOperation("foundation", "", "check", "existing state: Succeeded")
	if got := v.OperationState("foundation", "check"); got != ViewDone {
		t.Fatalf("check state after success = %q", got)
	}
	afterSuccess := strings.Join(v.Snapshot(), "\n")
	if !strings.Contains(afterSuccess, "✓ Check foundation resource group — existing state: Succeeded") {
		t.Fatalf("successful operation did not switch to checkmark:\n%s", afterSuccess)
	}

	v.StartOperation("foundation", "", "deploy", "Deploy foundation.bicep")
	afterNext := strings.Join(v.Snapshot(), "\n")
	if !strings.Contains(afterNext, "✓ Check foundation resource group") {
		t.Fatalf("completed operation disappeared when next started:\n%s", afterNext)
	}
	if !strings.Contains(afterNext, "Deploy foundation.bicep") || strings.Contains(afterNext, "✓ Deploy foundation.bicep") {
		t.Fatalf("subsequent operation should be running, not inferred successful:\n%s", afterNext)
	}
	if got := v.OperationState("foundation", "deploy"); got != ViewRunning {
		t.Fatalf("deploy state = %q", got)
	}
	v.Finish(0)
}

func TestViewOperationDurationFreezesAndConcurrentOperationsUpdate(t *testing.T) {
	clock := &mutableViewClock{now: fixedClock()}
	out := &bytes.Buffer{}
	tty := true
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: out, Data: &bytes.Buffer{},
		TTY: &tty, Unicode: true, Color: false, Width: 120,
		Now: clock.Now, RefreshInterval: time.Hour,
	})
	v := NewView(logger, "MemoryWell provisioning - environment", nil, "", []ViewPhaseSpec{
		{ID: "foundation", Title: "Provisioning foundation"},
	})
	v.Start()
	v.BeginPhase("foundation", "")
	v.StartOperation("foundation", "", "first", "First operation")
	v.StartOperation("foundation", "", "second", "Second operation")
	clock.Advance(2 * time.Second)
	line := func(needle string) string {
		for _, l := range v.Snapshot() {
			if strings.Contains(l, needle) {
				return l
			}
		}
		return ""
	}
	if got := line("First operation"); !strings.Contains(got, "(2s)") {
		t.Fatalf("first running line = %q", got)
	}
	if got := line("Second operation"); !strings.Contains(got, "(2s)") {
		t.Fatalf("second running line = %q", got)
	}
	v.SucceedOperation("foundation", "", "first", "")
	clock.Advance(3 * time.Second)
	if got := line("Second operation"); !strings.Contains(got, "(5s)") {
		t.Fatalf("second running line did not advance: %q", got)
	}
	if got := line("First operation"); !strings.Contains(got, "(2s)") || strings.Contains(got, "(5s)") {
		t.Fatalf("completed duration changed: %q", got)
	}
	v.SucceedOperation("foundation", "", "second", "")
	clock.Advance(10 * time.Second)
	if got := line("First operation"); !strings.Contains(got, "(2s)") {
		t.Fatalf("completed duration not frozen after eventless time: %q", got)
	}
	if got := line("Second operation"); !strings.Contains(got, "(5s)") {
		t.Fatalf("second completed duration = %q", got)
	}
	v.Finish(0)
}

func TestViewOperationsSkippedFailedCanceledAndWarning(t *testing.T) {
	buf := &bytes.Buffer{}
	v, _ := newOperationView(t, true, true, false, false, buf)
	v.Start()
	v.BeginPhase("foundation", "")
	v.AddOperation("foundation", "", "pending", "Pending resource")
	v.StartOperation("foundation", "", "skipped", "Skipped operation")
	v.SkipOperation("foundation", "", "skipped", "cache-hit")
	v.StartOperation("foundation", "", "failed", "Failed operation")
	v.FailOperation("foundation", "", "failed", "template validation failed")
	v.StartOperation("foundation", "", "canceled", "Canceled operation")
	v.CancelOperation("foundation", "", "canceled", "user interrupted")
	v.StartOperation("foundation", "", "warning", "Warning operation")
	v.WarnOperation("foundation", "", "warning", "client IP unavailable")
	out := strings.Join(v.Snapshot(), "\n")
	for _, want := range []string{
		"○ Pending resource",
		"– Skipped operation — cache-hit",
		"✗ Failed operation — template validation failed",
		"⊘ Canceled operation — user interrupted",
		"⚠ Warning operation — client IP unavailable",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("snapshot missing %q:\n%s", want, out)
		}
	}
	if v.OperationState("foundation", "skipped") == ViewDone {
		t.Fatal("skipped operation must not be marked succeeded")
	}
	if v.OperationState("foundation", "pending") != ViewPending {
		t.Fatalf("pending state = %q", v.OperationState("foundation", "pending"))
	}
	if v.OperationState("foundation", "canceled") != ViewCanceled {
		t.Fatalf("canceled state = %q", v.OperationState("foundation", "canceled"))
	}
	v.Finish(1)
}

func TestViewOperationNestingAndPhaseCollapse(t *testing.T) {
	buf := &bytes.Buffer{}
	v, _ := newOperationView(t, true, true, false, false, buf)
	v.Start()
	v.BeginPhase("foundation", "")
	v.StartOperation("foundation", "", "deploy", "Deploy foundation.bicep")
	v.StartOperation("foundation", "deploy", "child", "network (deployment)")
	v.SucceedOperation("foundation", "deploy", "child", "")
	v.SucceedOperation("foundation", "", "deploy", "")
	v.FinishPhase("foundation", "")
	out := strings.Join(v.Snapshot(), "\n")
	if !strings.Contains(out, "✓ Provisioning foundation (0s) — 2 operation(s): 2 succeeded") {
		t.Fatalf("completed phase summary missing:\n%s", out)
	}
	if strings.Contains(out, "Deploy foundation.bicep") || strings.Contains(out, "network (deployment)") {
		t.Fatalf("completed phase should collapse in default mode:\n%s", out)
	}

	// Verbose mode keeps the complete operation history visible.
	verboseBuf := &bytes.Buffer{}
	verbose, _ := newOperationView(t, true, true, false, true, verboseBuf)
	verbose.Start()
	verbose.BeginPhase("foundation", "")
	verbose.StartOperation("foundation", "", "deploy", "Deploy foundation.bicep")
	verbose.StartOperation("foundation", "deploy", "child", "network (deployment)")
	verbose.SucceedOperation("foundation", "deploy", "child", "")
	verbose.SucceedOperation("foundation", "", "deploy", "")
	verbose.FinishPhase("foundation", "")
	verboseOut := strings.Join(verbose.Snapshot(), "\n")
	for _, want := range []string{"Provisioning foundation (0s)", "Deploy foundation.bicep", "network (deployment)"} {
		if !strings.Contains(verboseOut, want) {
			t.Errorf("verbose completed phase missing history %q:\n%s", want, verboseOut)
		}
	}
	if strings.Count(verboseOut, "network (deployment)") != 1 {
		t.Fatalf("nested operation duplicated:\n%s", verboseOut)
	}
	verbose.Finish(0)
	v.Finish(0)
}

func TestViewOperationsNonTTYHistoryAndVerboseDetails(t *testing.T) {
	buf := &bytes.Buffer{}
	logPath := filepath.Join(t.TempDir(), "run.log")
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Unicode: false, Color: false, Width: 120, Now: fixedClock,
	})
	logger.SetRunLogPath(logPath)
	v := NewView(logger, "MemoryWell provisioning - foundation", nil, logPath, []ViewPhaseSpec{
		{ID: "foundation", Title: "Provisioning foundation"},
	})
	v.Start()
	v.BeginPhase("foundation", "")
	v.StartOperation("foundation", "", "deploy", "Deploy foundation.bicep")
	v.SetOperationDetails("foundation", "", "deploy", []string{
		"resource id: /subscriptions/sub/resourceGroups/rg/providers/Microsoft.Resources/deployments/dep",
		"resource type: Microsoft.Resources/deployments",
	})
	v.StartOperation("foundation", "deploy", "child", "deployment: network")
	v.SucceedOperation("foundation", "deploy", "child", "")
	v.SucceedOperation("foundation", "", "deploy", "")
	v.FinishPhase("foundation", "")
	v.Finish(0)
	out := buf.String()
	for _, want := range []string{
		"[running] Provisioning foundation",
		"  [running] Deploy foundation.bicep",
		"    [running] deployment: network",
		"    [succeeded] deployment: network (0s)",
		"  [succeeded] Deploy foundation.bicep (0s)",
		"[succeeded] Provisioning foundation (0s)",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("non-TTY history missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "\x1b") || strings.Contains(out, "\r") {
		t.Fatalf("non-TTY output contains cursor/ANSI sequences: %q", out)
	}
	logData, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{
		"Deploy foundation.bicep", "deployment: network",
		"resource id: /subscriptions/sub/resourceGroups/rg/providers/Microsoft.Resources/deployments/dep",
		"resource type: Microsoft.Resources/deployments",
	} {
		if !strings.Contains(string(logData), want) {
			t.Errorf("run log missing full operation history %q:\n%s", want, logData)
		}
	}
	if strings.Contains(out, "resource id: /subscriptions") {
		t.Fatalf("verbose-only full identifiers shown in default output:\n%s", out)
	}

	// Verbose mode includes the full identifiers on the console.
	verboseBuf := &bytes.Buffer{}
	verboseLogger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: verboseBuf, Data: &bytes.Buffer{},
		Unicode: false, Color: false, Width: 160, Now: fixedClock, Verbose: true,
	})
	verbose := NewView(verboseLogger, "MemoryWell provisioning - foundation", nil, "logs/run.log", []ViewPhaseSpec{
		{ID: "foundation", Title: "Provisioning foundation"},
	})
	verbose.Start()
	verbose.BeginPhase("foundation", "")
	verbose.StartOperation("foundation", "", "deploy", "Deploy foundation.bicep")
	verbose.SetOperationDetails("foundation", "", "deploy", []string{
		"resource id: /subscriptions/sub/resourceGroups/rg/providers/Microsoft.Resources/deployments/dep",
		"resource type: Microsoft.Resources/deployments",
	})
	verbose.FinishPhase("foundation", "")
	verbose.Finish(0)
	verboseOut := verboseBuf.String()
	if !strings.Contains(verboseOut, "resource id: /subscriptions/sub/resourceGroups/rg/providers/Microsoft.Resources/deployments/dep") ||
		!strings.Contains(verboseOut, "resource type: Microsoft.Resources/deployments") {
		t.Fatalf("verbose output missing operation details:\n%s", verboseOut)
	}
}
