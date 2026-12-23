package log

import (
	"bytes"
	"fmt"
	"os"
	"strings"
	"sync"
	"testing"
	"time"
	"unicode/utf8"
)

func TestViewNonTTYAppendOnlyDeterministic(t *testing.T) {
	sharedRoot := t.TempDir()
	sharedLog := t.TempDir() + "/run.log"
	run := func() string {
		buf := &bytes.Buffer{}
		logger := New(Options{
			Root: sharedRoot, Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
			Now: fixedClock, Width: 120,
		})
		logger.SetRunLogPath(sharedLog)
		v := NewView(logger, "MemoryWell provisioning - environment", []ViewField{
			{Label: "Environment", Value: "dev"},
			{Label: "Subscription", Value: "Learning Stuff"},
			{Label: "Region", Value: "westeurope"},
			{Label: "Registry", Value: "acr (acrmw.azurecr.io)"},
			{Label: "Action", Value: "create (requested)"},
			{Label: "Cache", Value: "enabled (unchanged phases reused)"},
		}, logger.RunLogPath(), []ViewPhaseSpec{
			{ID: "foundation", Title: "Provisioning foundation"},
			{ID: "functions", Title: "Provisioning functions"},
			{ID: "databases", Title: "Provisioning databases"},
		})
		v.Start()
		v.BeginPhase("foundation", "Checking cache and resource group")
		v.UpdatePhase("foundation", "Deploying foundation.bicep")
		v.SetPhaseOperations("foundation", []string{"existing state: Succeeded; requested action: create"})
		v.WaitPhase("foundation", "Deploying foundation.bicep", true)
		v.FinishPhase("foundation", "")
		v.BeginPhase("functions", "Checking cache and deployment prerequisites")
		v.SkipPhase("functions", "cache-hit")
		v.BeginPhase("databases", "Deploying databases.bicep")
		v.FinishPhase("databases", "")
		v.SetOutputs([]string{"API: https://ca-mw-dev.example.com", "Web: https://web.example.com"})
		v.Finish(0)
		return buf.String()
	}
	first := run()
	second := run()
	if first != second {
		t.Fatalf("non-TTY output is not deterministic:\n--- first ---\n%s\n--- second ---\n%s", first, second)
	}
	wantLog := "Log: <log>"
	normalized := strings.ReplaceAll(first, sharedLog, "<log>")
	_ = wantLog
	for _, want := range []string{
		"MemoryWell provisioning - environment",
		"Environment:  dev", "Subscription: Learning Stuff", "Region:       westeurope",
		"Action:       create (requested)", "Cache:        enabled",
		"Plan: Provisioning foundation -> Provisioning functions -> Provisioning databases",
		"[running] Provisioning foundation",
		"  Checking cache and resource group",
		"  Deploying foundation.bicep",
		"  waiting: Deploying foundation.bicep (0s)",
		"[succeeded] Provisioning foundation",
		"[skipped] Provisioning functions — [cache-hit]",
		"[succeeded] Provisioning databases",
		"Provisioning complete",
		"Completed: 2  Skipped: 1  Failed: 0",
		"Skipped phases: Provisioning functions ([cache-hit])",
		"Elapsed: 0s",
		"API: https://ca-mw-dev.example.com",
		"Log: <log>",
	} {
		if !strings.Contains(normalized, want) {
			t.Errorf("output missing %q:\n%s", want, normalized)
		}
	}
	if strings.Contains(first, "\x1b") || strings.Contains(first, "\r") {
		t.Fatalf("non-TTY output contains terminal control sequences: %q", first)
	}
}

func TestViewTTYLiveIndicatorsNarrowWidthAndIndeterminate(t *testing.T) {
	buf := &bytes.Buffer{}
	tty := true
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		TTY: &tty, Unicode: true, Color: false, Width: 70, Now: fixedClock,
	})
	v := NewView(logger, "MemoryWell provisioning - all", []ViewField{
		{Label: "Environment", Value: "dev"},
		{Label: "Subscription", Value: "Learning Stuff with a very long subscription name"},
	}, "logs/run.log", []ViewPhaseSpec{
		{ID: "shared", Title: "Provision shared infrastructure"},
		{ID: "foundation", Title: "Provisioning foundation"},
		{ID: "databases", Title: "Provisioning databases"},
	})
	v.Start()
	v.BeginPhase("shared", "Deploying shared.bicep")
	v.FinishPhase("shared", "")
	v.BeginPhase("foundation", "Provisioning resources (Azure state: Running)")
	v.SetPhaseOperations("foundation", []string{
		"resources: 1 succeeded, 1 running, 0 failed",
		"plan-mw-dev (Microsoft.App/plans) — state: Running; status: Accepted",
	})
	lines := v.liveLines()
	joined := strings.Join(lines, "\n")
	for _, want := range []string{
		"✓ Provision shared infrastructure", "Provisioning foundation",
		"Provisioning resources (Azure state: Running)",
		"○ Provisioning databases", "resources: 1 succeeded, 1 running",
		"Microsoft.App/plans",
	} {
		if !strings.Contains(joined, want) {
			t.Errorf("live view missing %q:\n%s", want, joined)
		}
	}
	if strings.Count(joined, "Provisioning resources (Azure state: Running)") != 1 {
		t.Fatalf("operation description duplicated between phase and stage:\n%s", joined)
	}
	for _, line := range lines {
		if utf8.RuneCountInString(line) > 70 {
			t.Errorf("live row exceeds width 70 (%d): %q", utf8.RuneCountInString(line), line)
		}
	}
	if strings.Contains(joined, "0%") || strings.Contains(joined, "[#") {
		t.Fatalf("running deployment should not show static 0%% bar:\n%s", joined)
	}
	v.Finish(0)
	// TTY updates in place using ANSI cursor control.
	if !strings.Contains(buf.String(), "\x1b[") {
		t.Fatalf("TTY view did not use cursor redraws: %q", buf.String())
	}
}

func TestViewStatesAndNarrowSummaryWrap(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Unicode: false, Color: false, Width: 120, Now: fixedClock,
	})
	logger.SetRunLogPath(t.TempDir() + "/run.log")
	v := NewView(logger, "MemoryWell provisioning - all", []ViewField{
		{Label: "Environment", Value: "dev"},
		{Label: "Subscription", Value: "a-very-long-subscription-name"},
	}, logger.RunLogPath(), []ViewPhaseSpec{
		{ID: "shared", Title: "Provision shared infrastructure"},
		{ID: "foundation", Title: "Provisioning foundation"},
		{ID: "databases", Title: "Provisioning databases"},
		{ID: "functions", Title: "Provisioning functions"},
	})
	v.Start()
	v.BeginPhase("shared", "Checking cache")
	v.FinishPhase("shared", "")
	v.BeginPhase("foundation", "Deploying foundation.bicep")
	v.FailPhase("foundation", "template validation failed")
	v.SetFailure(ViewFailure{
		PhaseID: "foundation", PhaseTitle: "Provisioning foundation",
		Operation: "Deploy foundation.bicep", Reason: "template validation failed",
		Code: "InvalidTemplate", Message: "The name property cannot be null or empty.",
		Details:  []string{"Resource type: Microsoft.Resources/resourceGroups", "Template path: properties.template.resources[0] (line 1, column 1332)"},
		NextStep: "inspect the required resource-group name and template parameter mapping, then retry.",
		Hints:    []string{"az deployment sub show --name 'mw-dep' --query properties.provisioningState"},
		Context:  []string{"deployment: mw-dep (sub deployment)"},
	})
	v.Finish(1)
	out := buf.String()
	for _, want := range []string{
		"Provisioning failed (0s)",
		"template validation failed",
		"Phase:     Provisioning foundation",
		"Code:      InvalidTemplate",
		"The name property cannot be null or empty.",
		"Recommended action:",
		"Resource type: Microsoft.Resources/resourceGroups",
		"Template path: properties.template.resources[0] (line 1, column 1332)",
		"Summary:",
		"+ 1 completed", "x 1 failed", ". 2 not run",
		"[not-run] Provisioning databases", "[not-run] Provisioning functions",
		"Log: " + logger.RunLogPath(),
		"Exit code: 1",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("failure output missing %q:\n%s", want, out)
		}
	}
	for _, forbidden := range []string{"Failure:", "Next step:", "Investigate:", "Failed step:", "Full log:"} {
		if strings.Contains(out, forbidden) {
			t.Errorf("default failure output leaked %q:\n%s", forbidden, out)
		}
	}
	if strings.Contains(out, "\x1b") {
		t.Fatalf("non-TTY failure output contains ANSI: %q", out)
	}
	for _, line := range strings.Split(out, "\n") {
		if strings.Contains(line, "Full log:") || strings.Contains(line, "Log:") {
			continue
		}
		if utf8.RuneCountInString(line) > 120 {
			t.Errorf("line exceeds width 120 (%d): %q", utf8.RuneCountInString(line), line)
		}
	}
	if strings.Contains(out, "Context:") || strings.Contains(out, "Investigate:") {
		t.Fatalf("verbose-only failure diagnostics shown by default:\n%s", out)
	}
	// Narrow width wraps long content while keeping all lines within bounds.
	narrowBuf := &bytes.Buffer{}
	narrowLogger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: narrowBuf, Data: &bytes.Buffer{},
		Unicode: false, Color: false, Width: 34, Now: fixedClock,
	})
	narrow := NewView(narrowLogger, "MemoryWell provisioning - all", []ViewField{
		{Label: "Subscription", Value: "a-very-long-subscription-name"},
	}, "", []ViewPhaseSpec{{ID: "foundation", Title: "Provisioning foundation"}})
	narrow.Start()
	narrow.BeginPhase("foundation", "Deploying foundation.bicep")
	narrow.FailPhase("foundation", "template validation failed")
	narrow.SetFailure(ViewFailure{
		PhaseID: "foundation", PhaseTitle: "Provisioning foundation",
		Reason: "template validation failed", Code: "InvalidTemplate",
		Message:  "The name property cannot be null or empty.",
		NextStep: "inspect the required resource-group name and template parameter mapping.",
	})
	narrow.Finish(1)
	narrowOut := narrowBuf.String()
	for _, line := range strings.Split(narrowOut, "\n") {
		if strings.Contains(line, "Full log:") || strings.Contains(line, "Log:") {
			continue
		}
		if utf8.RuneCountInString(line) > 34 {
			t.Errorf("narrow line exceeds width 34 (%d): %q", utf8.RuneCountInString(line), line)
		}
	}
	normalized := strings.Join(strings.Fields(narrowOut), " ")
	if !strings.Contains(normalized, "Code: InvalidTemplate") ||
		!strings.Contains(normalized, "The name property cannot be null or empty.") {
		t.Fatalf("narrow output lost actionable message:\n%s", narrowOut)
	}
}

func TestViewVerboseContextAndRedaction(t *testing.T) {
	buf := &bytes.Buffer{}
	logPath := t.TempDir() + "/run.log"
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Verbose: true, Now: fixedClock, Width: 100,
	})
	logger.SetRunLogPath(logPath)
	v := NewView(logger, "MemoryWell provisioning - environment", []ViewField{
		{Label: "Environment", Value: "dev"},
		{Label: "Subscription", Value: "sub password=hunter2"},
	}, logPath, []ViewPhaseSpec{{ID: "foundation", Title: "Provisioning foundation"}})
	v.Start()
	v.BeginPhase("foundation", "Deploying with token=swa-token")
	v.AddVerboseContext("foundation", "deployment mw-dep; connectionString=AccountKey=secret==")
	v.SetFailure(ViewFailure{
		PhaseID: "foundation", PhaseTitle: "Provisioning foundation",
		Reason:  "failed token=swa-token",
		Details: []string{"password=hunter2", "AccountKey: secret=="},
		Context: []string{"deployment: mw-dep"},
	})
	v.Finish(1)
	out := buf.String()
	for _, secret := range []string{"hunter2", "swa-token", "secret=="} {
		if strings.Contains(out, secret) {
			t.Fatalf("secret %q leaked to console:\n%s", secret, out)
		}
	}
	logData, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{"hunter2", "swa-token", "secret=="} {
		if strings.Contains(string(logData), secret) {
			t.Fatalf("secret %q leaked to run log:\n%s", secret, logData)
		}
	}
	if !strings.Contains(out, "Context:") || !strings.Contains(out, "deployment: mw-dep") {
		t.Fatalf("verbose context missing:\n%s", out)
	}
}

func TestViewWarningAndNotRunState(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := New(Options{Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{}, Now: fixedClock})
	v := NewView(logger, "MemoryWell provisioning - shared", nil, "", []ViewPhaseSpec{
		{ID: "a", Title: "Phase A"}, {ID: "b", Title: "Phase B"},
	})
	v.Start()
	v.BeginPhase("a", "working")
	v.WarnPhase("a", "completed with warnings")
	v.Finish(0)
	out := buf.String()
	if !strings.Contains(out, "[warning] Phase A — completed with warnings") || !strings.Contains(out, "Warning: 1") {
		t.Fatalf("warning state missing:\n%s", out)
	}
	if !strings.Contains(out, "[not-run] Phase B") {
		t.Fatalf("not-run state missing:\n%s", out)
	}
}

type mutableViewClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *mutableViewClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *mutableViewClock) Advance(d time.Duration) {
	c.mu.Lock()
	c.now = c.now.Add(d)
	c.mu.Unlock()
}

func waitForView(t *testing.T, timeout time.Duration, condition func() bool) {
	t.Helper()
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if condition() {
			return
		}
		time.Sleep(time.Millisecond)
	}
	t.Fatalf("condition not met within %s", timeout)
}

func viewLineContaining(lines []string, needle string) string {
	for _, line := range lines {
		if strings.Contains(line, needle) {
			return line
		}
	}
	return ""
}

func TestViewRefreshAnimatesSpinnerAndElapsedWithoutEvents(t *testing.T) {
	clock := &mutableViewClock{now: fixedClock()}
	buf := &bytes.Buffer{}
	tty := true
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		TTY: &tty, Unicode: true, Color: false, Width: 100,
		Now: clock.Now, RefreshInterval: 5 * time.Millisecond,
	})
	v := NewView(logger, "MemoryWell provisioning - all", []ViewField{
		{Label: "Environment", Value: "dev"},
	}, "", []ViewPhaseSpec{
		{ID: "a", Title: "Phase A"},
		{ID: "b", Title: "Phase B"},
	})
	v.Start()
	v.BeginPhase("a", "Waiting for Azure to accept deployment")

	initial := viewLineContaining(v.Snapshot(), "Phase A")
	if initial == "" {
		t.Fatal("initial phase row missing")
	}
	markerOf := func(line string) string {
		for _, r := range line {
			if r != ' ' {
				return string(r)
			}
		}
		return ""
	}
	initialMarker := markerOf(initial)
	waitForView(t, time.Second, func() bool {
		return markerOf(viewLineContaining(v.Snapshot(), "Phase A")) != initialMarker
	})

	clock.Advance(3 * time.Second)
	waitForView(t, time.Second, func() bool {
		return strings.Contains(viewLineContaining(v.Snapshot(), "Phase A"), "(3s)")
	})
	v.FinishPhase("a", "")
	v.BeginPhase("b", "Silent provisioning operation")
	clock.Advance(2 * time.Second)
	waitForView(t, time.Second, func() bool {
		lines := v.Snapshot()
		return strings.Contains(viewLineContaining(lines, "Phase A"), "(3s)") &&
			strings.Contains(viewLineContaining(lines, "Phase B"), "(2s)")
	})
	clock.Advance(5 * time.Second)
	waitForView(t, time.Second, func() bool {
		lines := v.Snapshot()
		return strings.Contains(viewLineContaining(lines, "Phase A"), "(3s)") &&
			strings.Contains(viewLineContaining(lines, "Phase B"), "(7s)")
	})
	v.Finish(0)
	if !strings.Contains(buf.String(), "\x1b[") {
		t.Fatalf("live refresh did not redraw TTY output")
	}
}

func TestViewRefreshCleanupOnSuccessFailureAndCancellation(t *testing.T) {
	for _, exitCode := range []int{0, 1, 130} {
		t.Run(fmt.Sprintf("exit-%d", exitCode), func(t *testing.T) {
			buf := &bytes.Buffer{}
			tty := true
			logger := New(Options{
				Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
				TTY: &tty, Unicode: true, Color: false, Width: 80,
				Now: fixedClock, RefreshInterval: 5 * time.Millisecond,
			})
			v := NewView(logger, "MemoryWell provisioning - all", nil, "", []ViewPhaseSpec{{ID: "a", Title: "Phase A"}})
			v.Start()
			v.Start()
			v.BeginPhase("a", "Blocked on Azure")
			v.mu.Lock()
			done := v.refreshDone
			v.mu.Unlock()
			if done == nil {
				t.Fatal("refresh loop was not started")
			}
			v.Finish(exitCode)
			v.Finish(exitCode)
			select {
			case <-done:
			case <-time.After(time.Second):
				t.Fatal("refresh loop did not stop on Finish")
			}
			v.mu.Lock()
			if v.refreshStop != nil || v.refreshDone != nil {
				v.mu.Unlock()
				t.Fatal("refresh loop state not cleared")
			}
			v.mu.Unlock()
			before := buf.Len()
			time.Sleep(20 * time.Millisecond)
			if buf.Len() != before {
				t.Fatalf("renderer wrote after Finish: grew from %d to %d", before, buf.Len())
			}
			out := buf.String()
			if exitCode == 0 {
				if !strings.Contains(out, "Provisioning complete") {
					t.Fatalf("success summary missing:\n%s", out)
				}
			} else if !strings.Contains(out, "Provisioning failed (") || !strings.Contains(out, fmt.Sprintf("Exit code: %d", exitCode)) {
				t.Fatalf("failure summary missing exit code %d:\n%s", exitCode, out)
			}
			summaryCount := strings.Count(out, "Provisioning complete") + strings.Count(out, "Provisioning failed (")
			if summaryCount != 1 {
				t.Fatalf("Finish should be idempotent, found %d summaries:\n%s", summaryCount, out)
			}
		})
	}
}

func TestViewNonTTYRefreshDoesNotAnimateOrWrite(t *testing.T) {
	buf := &bytes.Buffer{}
	clock := &mutableViewClock{now: fixedClock()}
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Unicode: false, Color: false, Width: 80,
		Now: clock.Now, RefreshInterval: 2 * time.Millisecond,
	})
	v := NewView(logger, "MemoryWell provisioning - environment", nil, "", []ViewPhaseSpec{{ID: "a", Title: "Phase A"}})
	v.Start()
	v.BeginPhase("a", "Waiting for Azure")
	before := buf.String()
	clock.Advance(2 * time.Second)
	time.Sleep(20 * time.Millisecond)
	if buf.String() != before {
		t.Fatalf("non-TTY refresh wrote animation output:\n%s", buf.String())
	}
	if strings.Contains(buf.String(), "\x1b") || strings.Contains(buf.String(), "\r") {
		t.Fatalf("non-TTY output contains control sequences")
	}
	v.Finish(0)
}

func TestStreamDuringLiveViewPreservesRows(t *testing.T) {
	buf := &bytes.Buffer{}
	tty := true
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		TTY: &tty, Unicode: true, Color: false, Width: 80,
		Now: fixedClock,
	})
	v := NewView(logger, "MemoryWell provisioning - all", nil, "", []ViewPhaseSpec{{ID: "a", Title: "Phase A"}})
	v.Start()
	v.BeginPhase("a", "Waiting for Azure")
	logger.StreamOut("subprocess verbose output line\n")
	v.Finish(0)
	out := buf.String()
	if !strings.Contains(out, "subprocess verbose output line") {
		t.Fatalf("streamed output missing: %q", out)
	}
	if !strings.Contains(out, "Phase A") {
		t.Fatalf("live rows lost after stream write: %q", out)
	}
}

func TestViewConciseAndFullLogPath(t *testing.T) {
	root := t.TempDir()
	logPath := root + "/logs/20261222/run.log"
	buf := &bytes.Buffer{}
	logger := New(Options{
		Root: root, Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Unicode: false, Color: false, Width: 100, Now: fixedClock,
	})
	logger.SetRunLogPath(logPath)
	v := NewView(logger, "MemoryWell provisioning - shared", nil, logPath, []ViewPhaseSpec{{ID: "a", Title: "Phase A"}})
	v.Start()
	v.BeginPhase("a", "Working")
	v.FinishPhase("a", "")
	v.Finish(0)
	out := buf.String()
	if !strings.Contains(out, "Log:          logs/20261222/run.log") {
		t.Fatalf("concise relative log path missing:\n%s", out)
	}
	if strings.Contains(out, logPath) {
		t.Fatalf("non-verbose success output should use concise path:\n%s", out)
	}

	verboseBuf := &bytes.Buffer{}
	verboseLogger := New(Options{
		Root: root, Format: FormatLocal, Out: verboseBuf, Data: &bytes.Buffer{},
		Unicode: false, Color: false, Width: 100, Now: fixedClock, Verbose: true,
	})
	verbose := NewView(verboseLogger, "MemoryWell provisioning - shared", nil, logPath, []ViewPhaseSpec{{ID: "a", Title: "Phase A"}})
	verbose.Start()
	verbose.BeginPhase("a", "Working")
	verbose.FailPhase("a", "failed")
	verbose.Finish(1)
	verboseOut := verboseBuf.String()
	if !strings.Contains(verboseOut, "Log (full):   "+logPath) {
		t.Fatalf("verbose output missing full log path:\n%s", verboseOut)
	}
	if !strings.Contains(verboseOut, "Log: logs/20261222/run.log") {
		t.Fatalf("failure output missing concise resolved log path:\n%s", verboseOut)
	}
}

func TestViewWarningsRenderUnderActiveOperation(t *testing.T) {
	logPath := t.TempDir() + "/run.log"
	buf := &bytes.Buffer{}
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Unicode: false, Width: 120, Now: fixedClock,
	})
	logger.SetRunLogPath(logPath)
	v := NewView(logger, "MemoryWell provisioning - all", nil, logPath, []ViewPhaseSpec{
		{ID: "databases", Title: "Provisioning databases"},
	})
	v.Start()
	v.BeginPhase("databases", "")
	v.StartOperation("databases", "", "save-outputs", "Save database outputs")
	logger.Warn("Attempt 1/2: outputs not yet available, retrying in 10s...")
	v.SucceedOperation("databases", "", "save-outputs", "")
	v.FinishPhase("databases", "")
	v.Finish(0)
	out := buf.String()
	running := strings.Index(out, "[running] Save database outputs")
	warning := strings.Index(out, "[warning] Attempt 1/2: outputs not yet available, retrying in 10s...")
	succeeded := strings.Index(out, "[succeeded] Save database outputs")
	if running < 0 || warning < 0 || succeeded < 0 || !(running < warning && warning < succeeded) {
		t.Fatalf("warning not rendered between operation start/end:\n%s", out)
	}
	if warning < running || strings.Contains(out[:running], "Attempt 1/2") {
		t.Fatalf("warning was rendered above the operation:\n%s", out)
	}
	if !strings.Contains(out, "    [warning] Attempt 1/2: outputs not yet available, retrying in 10s...") {
		t.Fatalf("warning missing operation indentation:\n%s", out)
	}
	logData, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(logData), "databases/save-outputs warning: Attempt 1/2") {
		t.Fatalf("run log missing operation-scoped warning:\n%s", logData)
	}

	tty := true
	ttyBuf := &bytes.Buffer{}
	ttyLogger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: ttyBuf, Data: &bytes.Buffer{},
		TTY: &tty, Unicode: true, Color: false, Width: 120, Now: fixedClock,
		RefreshInterval: time.Hour,
	})
	tv := NewView(ttyLogger, "MemoryWell provisioning - all", nil, "logs/run.log", []ViewPhaseSpec{
		{ID: "databases", Title: "Provisioning databases"},
	})
	tv.Start()
	tv.BeginPhase("databases", "")
	tv.StartOperation("databases", "", "save-outputs", "Save database outputs")
	ttyLogger.Warn("Attempt 1/2: outputs not yet available, retrying in 10s...")
	snapshot := strings.Join(tv.Snapshot(), "\n")
	opIndex := strings.Index(snapshot, "Save database outputs")
	warnIndex := strings.Index(snapshot, "⚠ Attempt 1/2: outputs not yet available, retrying in 10s...")
	if opIndex < 0 || warnIndex <= opIndex {
		t.Fatalf("TTY warning not rendered under active operation:\n%s", snapshot)
	}
	tv.SucceedOperation("databases", "", "save-outputs", "")
	tv.FinishPhase("databases", "")
	tv.Finish(0)

	fallbackBuf := &bytes.Buffer{}
	fallbackLogger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: fallbackBuf, Data: &bytes.Buffer{},
		Unicode: false, Width: 120, Now: fixedClock,
	})
	fv := NewView(fallbackLogger, "MemoryWell provisioning - all", nil, "", []ViewPhaseSpec{
		{ID: "databases", Title: "Provisioning databases"},
	})
	fv.Start()
	fv.BeginPhase("databases", "")
	fallbackLogger.Warn("warning without an active operation")
	if !strings.Contains(fallbackBuf.String(), "WARN: warning without an active operation") {
		t.Fatalf("fallback warning missing when no operation running:\n%s", fallbackBuf.String())
	}
	fv.Finish(0)
}

func TestViewFailureDiagnosticsAreVerboseOnlyButAlwaysLogged(t *testing.T) {
	logPath := t.TempDir() + "/run.log"
	run := func(verbose bool) (string, string) {
		buf := &bytes.Buffer{}
		logger := New(Options{
			Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
			Verbose: verbose, Color: false, Width: 140, Now: fixedClock,
		})
		logger.SetRunLogPath(logPath)
		v := NewView(logger, "MemoryWell provisioning - all", nil, logPath, []ViewPhaseSpec{
			{ID: "foundation", Title: "Provisioning foundation"},
			{ID: "databases", Title: "Provisioning databases"},
		})
		v.Start()
		v.BeginPhase("foundation", "")
		v.FinishPhase("foundation", "")
		v.BeginPhase("databases", "")
		v.FailPhase("databases", "PostgreSQL server is busy")
		v.SetFailure(ViewFailure{
			PhaseID: "databases", PhaseTitle: "Provisioning databases",
			Reason: "PostgreSQL server is busy",
			Causes: []ViewFailureCause{{
				Category: "transient-resource-conflict", Title: "PostgreSQL server is busy",
				Explanation: "Another operation is currently being processed by the PostgreSQL server.",
				Action:      "Wait for the existing operation to complete, then retry provisioning.",
				Code:        "ServerIsBusy", Status: "Conflict", Resource: "pg-mw-dev",
			}},
			RetryCommand: "./tools/shims/provision all",
			Context:      []string{"deployment: mw-dep"},
			Diagnostics:  []string{"DeploymentFailed: wrapper", "ServerIsBusy: full message", "Target: /subscriptions/sub/resourceGroups/rg"},
			Hints:        []string{"az deployment sub show --name mw-dep --query properties.provisioningState"},
		})
		v.Finish(1)
		data, err := os.ReadFile(logPath)
		if err != nil {
			t.Fatal(err)
		}
		return buf.String(), string(data)
	}
	defaultOut, defaultLog := run(false)
	for _, want := range []string{
		"Provisioning failed (0s)", "PostgreSQL server is busy", "Phase:     Provisioning databases",
		"Resource:  pg-mw-dev", "Code:      ServerIsBusy", "Status:    Conflict",
		"Recommended action:", "./tools/shims/provision all", "Summary:", "Exit code: 1",
	} {
		if !strings.Contains(defaultOut, want) {
			t.Errorf("default failure summary missing %q:\n%s", want, defaultOut)
		}
	}
	for _, forbidden := range []string{"DeploymentFailed:", "ServerIsBusy: full message", "/subscriptions/", "Diagnostics:", "Context:", "Investigate:", "az deployment"} {
		if strings.Contains(defaultOut, forbidden) {
			t.Errorf("default failure summary leaked %q:\n%s", forbidden, defaultOut)
		}
	}
	for _, want := range []string{"DeploymentFailed: wrapper", "ServerIsBusy: full message", "/subscriptions/sub/resourceGroups/rg", "az deployment sub show"} {
		if !strings.Contains(defaultLog, want) {
			t.Errorf("run log missing complete failure diagnostics %q:\n%s", want, defaultLog)
		}
	}

	verboseOut, _ := run(true)
	for _, want := range []string{"Diagnostics:", "Context:", "Investigate:", "DeploymentFailed: wrapper", "/subscriptions/sub/resourceGroups/rg", "az deployment sub show"} {
		if !strings.Contains(verboseOut, want) {
			t.Errorf("verbose output missing diagnostic detail %q:\n%s", want, verboseOut)
		}
	}
	if strings.Index(verboseOut, "PostgreSQL server is busy") > strings.Index(verboseOut, "DeploymentFailed: wrapper") {
		t.Fatalf("root cause should precede wrapped diagnostics in verbose output:\n%s", verboseOut)
	}
}

func TestViewFailureSummaryUsesColorWithoutLeakingANSItoLog(t *testing.T) {
	buf := &bytes.Buffer{}
	logPath := t.TempDir() + "/run.log"
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Color: true, Width: 100, Now: fixedClock,
	})
	logger.SetRunLogPath(logPath)
	v := NewView(logger, "MemoryWell provisioning - all", nil, logPath, []ViewPhaseSpec{
		{ID: "databases", Title: "Provisioning databases"},
	})
	v.Start()
	v.BeginPhase("databases", "")
	v.FailPhase("databases", "PostgreSQL server is busy")
	v.SetFailure(ViewFailure{
		PhaseID: "databases", PhaseTitle: "Provisioning databases",
		Causes: []ViewFailureCause{{
			Title: "PostgreSQL server is busy", Code: "ServerIsBusy", Status: "Conflict",
		}},
	})
	v.Finish(1)
	out := buf.String()
	if !strings.Contains(out, "\x1b[31m") || !strings.Contains(out, "PostgreSQL server is busy") {
		t.Fatalf("colored failure summary missing red indicator:\n%q", out)
	}
	data, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(data), "\x1b[") {
		t.Fatalf("run log contains ANSI escape sequences:\n%q", string(data))
	}
}

func TestPromptSuspendsAndRestoresLiveView(t *testing.T) {
	buf := &bytes.Buffer{}
	tty := true
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		TTY: &tty, Unicode: true, Color: false, Width: 80, Now: fixedClock,
		RefreshInterval: time.Hour,
	})
	v := NewView(logger, "MemoryWell provisioning - all", nil, "logs/run.log", []ViewPhaseSpec{{ID: "a", Title: "Phase A"}})
	v.Start()
	v.BeginPhase("a", "Waiting for Azure")
	answer, err := logger.Prompt(strings.NewReader("y\n"), "Proceed? [y/N] ")
	if err != nil || answer != "y\n" {
		t.Fatalf("Prompt = %q, %v", answer, err)
	}
	v.Finish(0)
	out := buf.String()
	if !strings.Contains(out, "Proceed? [y/N] ") || !strings.Contains(out, "Phase A") {
		t.Fatalf("prompt/live output missing:\n%s", out)
	}
}
