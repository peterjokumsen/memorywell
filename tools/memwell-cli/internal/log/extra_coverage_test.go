package log

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestProgressEdgeBranchesAndBuckets(t *testing.T) {
	var nilProgress *Progress
	nilProgress.Advance()
	nilProgress.Skip("ignored")
	nilProgress.SkipAll("ignored")
	nilProgress.Fail()
	nilProgress.Update("ignored")
	if nilProgress.Fraction() != 0 || nilProgress.NotRun() != 0 {
		t.Fatal("nil progress returned non-zero values")
	}

	logger, buf := newFakeTTYLogger(t, fixedClock)
	logger.ProgressSteps(2, "steps", func(p *Progress) {
		if p.NotRun() != 2 {
			t.Fatalf("not run = %d", p.NotRun())
		}
		p.Update("")
		p.Update("updated")
		p.Skip()
		p.Skip("cached")
		p.Advance()
		p.Advance()
		if p.NotRun() != 0 {
			t.Fatalf("not run after completion = %d", p.NotRun())
		}
		p.Fail()
		p.Fail()
		p.SkipAll("ignored")
	})
	logger.ProgressWait("waiting", func() {
		logger.ProgressSteps(1, "nested under wait", func(child *Progress) {
			child.Fail()
			child.SkipAll("noop")
		})
	})

	plain := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: &bytes.Buffer{}, Data: &bytes.Buffer{}, Now: fixedClock,
	})
	plain.ProgressSteps(1, "plain fail", func(p *Progress) { p.Fail() })
	plain.ProgressSteps(1, "plain skip", func(p *Progress) { p.Skip("cache") })
	plain.ProgressSteps(1, "plain ok", func(p *Progress) { p.Advance() })
	plain.ProgressWait("plain wait", func() {})

	wait := &Progress{log: logger, kind: progressWait, total: 1}
	wait.SkipAll("ignored")
	wait.Skip("ignored")
	wait.Advance()
	wait.Fail()
	logger.mu.Lock()
	p := &Progress{log: logger, kind: progressSteps, total: 2, description: "manual", start: fixedClock()}
	p.bucket = []*bucketEntry{{
		child:  &Progress{log: logger, kind: progressSteps, total: 1, completed: 1, failed: 1, ended: true},
		weight: 1.2, ended: true, fixed: 1.1, failed: true,
	}}
	if p.bucketFractionLocked() != 1 || p.fixedConsumedLocked() != 1 {
		t.Fatal("bucket clamps failed")
	}
	p.bucket = append(p.bucket, &bucketEntry{
		child:  &Progress{log: logger, kind: progressSteps, total: 1, skipped: 1, ended: true},
		weight: 0.5, skipped: true,
	})
	_ = p.bucketFractionLocked()
	nonSteps := &Progress{log: logger, kind: progressWait}
	nonSteps.attachChildLocked(&Progress{log: logger})
	p2 := &Progress{log: logger, kind: progressSteps, total: 2}
	p2.bucket = []*bucketEntry{{
		child:  &Progress{log: logger, kind: progressSteps, total: 1, completed: 1, ended: true},
		weight: 1,
	}}
	p2.attachChildLocked(&Progress{log: logger, kind: progressSteps, total: 1})
	p2.endChildLocked(&Progress{log: logger})
	p2.childChangedLocked()
	p2.maybeCloseBucketLocked()
	empty := &Progress{log: logger, kind: progressSteps, total: 1}
	empty.closeBucketLocked()
	skipped := &Progress{
		log: logger, kind: progressSteps, total: 2,
		bucket: []*bucketEntry{{
			child:  &Progress{log: logger, kind: progressSteps, total: 1, skipped: 1, ended: true},
			weight: 1,
		}},
	}
	skipped.closeBucketLocked()
	failed := &Progress{
		log: logger, kind: progressSteps, total: 2,
		bucket: []*bucketEntry{{
			child:  &Progress{log: logger, kind: progressSteps, total: 1, failed: 1, ended: true},
			weight: 1, failed: true,
		}},
	}
	failed.closeBucketLocked()
	p.bucket = []*bucketEntry{{
		child:  &Progress{log: logger, kind: progressSteps, total: 1, completed: 1},
		weight: 1,
	}}
	p.afterChangeLocked()
	logger.mu.Unlock()
	if !strings.Contains(buf.String(), "steps") {
		t.Fatalf("missing progress output: %s", buf.String())
	}
}

func TestViewOperationDefensiveAndStateBranches(t *testing.T) {
	buf := &bytes.Buffer{}
	v, _ := newOperationView(t, false, false, false, true, buf)
	v.AddOperation("missing", "", "op", "desc")
	v.DeclareOperation("missing", "", "op", "desc")
	v.StartOperation("missing", "", "op", "desc")
	v.UpdateOperation("missing", "", "op", "detail")
	v.SucceedOperation("missing", "", "op", "detail")
	v.WaitOperation("missing", "op", true)
	v.SetOperationDetails("missing", "", "op", []string{"meta"})
	if got := v.OperationState("missing", "op"); got != "" {
		t.Fatalf("missing operation state = %q", got)
	}

	v.BeginPhase("foundation", "")
	v.DeclareOperation("foundation", "", "declared", "Declared op")
	v.DeclareOperation("foundation", "", "pending", "Pending op")
	v.StartOperation("foundation", "", "declared", "")
	v.StartOperation("foundation", "", "declared", "Started again")
	v.UpdateOperation("foundation", "", "declared", "")
	v.UpdateOperation("foundation", "", "declared", "detail one")
	v.UpdateOperation("foundation", "", "declared", "detail one")
	v.UpdateOperation("foundation", "", "missing", "detail")
	v.SetOperationDetails("foundation", "", "declared", []string{"meta"})
	v.SetOperationDetails("foundation", "", "missing", []string{"meta"})
	v.WaitOperation("foundation", "declared", false)
	v.WaitOperation("foundation", "declared", true)
	v.WaitOperation("foundation", "pending", true)
	v.WaitOperation("foundation", "missing", true)
	v.WarnOperation("foundation", "", "warn", "warning detail")
	v.WarnOperation("foundation", "", "warn", "terminal ignored")
	v.SkipOperation("foundation", "", "skip", "reason")
	v.FailOperation("foundation", "", "fail", "reason")
	v.CancelOperation("foundation", "", "cancel", "reason")
	v.SucceedOperation("foundation", "", "done", "")
	if got := v.OperationState("foundation", "done"); got != ViewDone {
		t.Fatalf("done state = %q", got)
	}

	v.UpdatePhase("missing", "stage")
	v.UpdatePhase("foundation", "")
	v.UpdatePhase("foundation", "stage")
	v.UpdatePhase("foundation", "stage")
	v.SetPhaseOperations("missing", []string{"x"})
	v.SetPhaseOperations("foundation", []string{"line1"})
	v.SetPhaseOperations("foundation", []string{"line1"})
	v.SetPhaseOperations("foundation", nil)
	v.WaitPhase("missing", "x", true)
	v.WaitPhase("foundation", "wait detail", true)
	v.WaitPhase("foundation", "wait detail", false)
	v.BeginPhase("foundation", "begin detail")
	v.BeginPhase("missing", "x")
	v.AddVerboseContext("foundation", "")
	v.AddVerboseContext("missing", "ctx")
	v.AddVerboseContext("foundation", "ctx")
	v.FinishPhase("missing", "")
	if !strings.Contains(buf.String(), "Declared op") {
		t.Fatalf("missing operation output: %s", buf.String())
	}
}

func TestViewPhaseAndSummaryRenderingBranches(t *testing.T) {
	for _, unicode := range []bool{false, true} {
		for _, verbose := range []bool{false, true} {
			buf := &bytes.Buffer{}
			tty := true
			logger := New(Options{
				Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
				TTY: &tty, Unicode: unicode, Color: false, Verbose: verbose, Width: 60, Now: fixedClock,
				RefreshInterval: time.Hour,
			})
			now := fixedClock()
			v := NewView(logger, "MemoryWell test", []ViewField{
				{Label: "", Value: "raw field"},
				{Label: "Environment", Value: "dev"},
			}, "logs/run.log", []ViewPhaseSpec{
				{ID: "pending", Title: "Pending phase"},
				{ID: "running", Title: "Running phase"},
				{ID: "done", Title: "Done phase"},
				{ID: "skipped", Title: "Skipped phase"},
				{ID: "warning", Title: "Warning phase"},
				{ID: "failed", Title: "Failed phase"},
				{ID: "canceled", Title: "Canceled phase"},
				{ID: "notrun", Title: "Not run phase"},
			})
			v.phases[0].state = ViewPending
			running := v.phases[1]
			running.state = ViewRunning
			running.started = now
			running.stage = "deploying"
			running.stageStart = now
			running.detail = "running detail"
			running.notes = []string{"n1", "n2", "n3", "n4", "n5"}
			done := v.phases[2]
			done.state = ViewDone
			done.started = now
			done.finished = now.Add(2 * time.Second)
			done.detail = "completed"
			done.ops = []*viewOperation{{
				id: "op1", description: "operation one", state: ViewDone,
				started: now, finished: now.Add(time.Second),
			}}
			skipped := v.phases[3]
			skipped.state = ViewSkipped
			skipped.started = now
			skipped.finished = now
			skipped.detail = "cache-hit"
			skipped.skipReason = "cache-hit"
			warning := v.phases[4]
			warning.state = ViewWarning
			warning.started = now
			warning.finished = now.Add(time.Second)
			warning.detail = "warning detail"
			failed := v.phases[5]
			failed.state = ViewFailed
			failed.started = now
			failed.detail = "failed detail"
			canceled := v.phases[6]
			canceled.state = ViewCanceled
			canceled.started = now
			canceled.detail = "canceled detail"
			v.phases[7].state = ViewNotRun
			_ = v.Snapshot()

			// Exercise helper branches that depend on empty details/durations.
			marker := v.markerLocked(ViewFailed, now)
			if got := v.runningPhaseLineLocked(running, now, marker, "T"); !strings.Contains(got, "T") {
				t.Fatalf("running line = %q", got)
			}
			done.detail = ""
			done.ops = nil
			if got := v.donePhaseLineLocked(done, marker, "T"); got == "" {
				t.Fatal("empty done line")
			}
			if got := appendPhaseDetails("line", "d", "s"); got != "line — d · s" {
				t.Fatalf("appendPhaseDetails = %q", got)
			}
			if got := appendPhaseDetails("line", "d", ""); got != "line — d" {
				t.Fatalf("appendPhaseDetails = %q", got)
			}
			if got := appendPhaseDetails("line", "", "s"); got != "line — s" {
				t.Fatalf("appendPhaseDetails = %q", got)
			}
			if got := appendPhaseDetails("line", "", ""); got != "line" {
				t.Fatalf("appendPhaseDetails = %q", got)
			}
			if got := v.skippedPhaseLineLocked(&viewPhase{state: ViewSkipped}, marker, "S"); !strings.Contains(got, "skipped") {
				t.Fatalf("skipped line = %q", got)
			}
			if got := v.warningPhaseLineLocked(&viewPhase{state: ViewWarning, detail: "d"}, now, marker, "W"); !strings.Contains(got, "warning") {
				t.Fatalf("warning line = %q", got)
			}
			if got := v.failedPhaseLineLocked(&viewPhase{state: ViewFailed}, now, marker, "F"); !strings.Contains(got, "failed") {
				t.Fatalf("failed line = %q", got)
			}
			if got := v.failedPhaseLineLocked(&viewPhase{state: ViewFailed, detail: "d", finished: now}, now, marker, "F"); !strings.Contains(got, "d") {
				t.Fatalf("failed line detail = %q", got)
			}
			if got := v.canceledPhaseLineLocked(&viewPhase{state: ViewCanceled}, marker, "C"); !strings.Contains(got, "canceled") {
				t.Fatalf("canceled line = %q", got)
			}
			if got := v.canceledPhaseLineLocked(&viewPhase{state: ViewCanceled, detail: "d"}, marker, "C"); !strings.Contains(got, "d") {
				t.Fatalf("canceled line detail = %q", got)
			}
			if shouldShowPhaseOperations(ViewPending, true) || shouldShowPhaseOperations(ViewDone, false) || !shouldShowPhaseOperations(ViewDone, true) {
				t.Fatal("shouldShowPhaseOperations mismatch")
			}
		}
	}
}

func TestViewSummaryAndFailureHelperBranches(t *testing.T) {
	root := t.TempDir()
	buf := &bytes.Buffer{}
	logger := New(Options{
		Root: root, Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Verbose: true, Width: 100, Now: fixedClock, Unicode: false,
	})
	absLog := filepath.Join(root, "logs", "run.log")
	v := NewView(logger, "MemoryWell test", nil, absLog, []ViewPhaseSpec{
		{ID: "done", Title: "Done"},
		{ID: "skipped", Title: "Skipped"},
		{ID: "warning", Title: "Warning"},
		{ID: "failed", Title: "Failed"},
		{ID: "notrun", Title: "Not run"},
	})
	v.phases[0].state = ViewDone
	v.phases[1].state = ViewSkipped
	v.phases[1].skipReason = "cache-hit"
	v.phases[2].state = ViewWarning
	v.phases[3].state = ViewFailed
	v.phases[3].detail = "failed"
	v.phases[4].state = ViewNotRun

	v.SetUnverifiedOutputs("", []string{"Output: x", " "})
	if v.outputsState != ViewOutputsUnverified || len(v.outputs) != 2 {
		t.Fatalf("unverified outputs = %v (%s)", v.outputs, v.outputsState)
	}
	v.SetUnverifiedOutputs(ViewOutputsExisting, []string{"Existing: y"})
	v.SetUnverifiedOutputs(ViewOutputsUnavailable, []string{"Unavailable"})
	v.SetOutputs([]string{"Verified: z"})
	if v.HasFailure() {
		t.Fatal("unexpected failure")
	}
	v.AddFailureDetail(" ")
	v.AddFailureContext(" ")
	v.AddFailureDetail("detail line")
	v.AddFailureContext("context line")
	if !v.HasFailure() {
		t.Fatal("failure detail did not record failure")
	}

	v.failure = &ViewFailure{
		PhaseTitle:   "Failed phase",
		NextStep:     "next step",
		RetryCommand: "retry-cmd",
		Details:      []string{"detail 1", " "},
		Context:      []string{"context 1", " "},
		Diagnostics:  []string{"diagnostic 1"},
		Hints:        []string{"hint 1"},
		Causes: []ViewFailureCause{
			{
				Title: "", Code: "CodeA", ResourceType: "ResType",
				Path: "path", Line: 1, Column: 2, Explanation: "explanation",
			},
			{Title: "", Code: "", Explanation: "second cause"},
		},
	}
	counts := map[ViewState]int{
		ViewDone: 1, ViewFailed: 1, ViewSkipped: 1, ViewWarning: 1, ViewNotRun: 1,
	}
	lines := strings.Join(v.failureSummaryLinesLocked(counts, time.Second, 0), "\n")
	for _, want := range []string{
		"CodeA", "ResType", "Template path: path (line 1, column 2)",
		"Recommended action:", "next step", "Retry after resolving the cause(s):",
		"Details:", "Context:", "Diagnostics:", "Investigate:",
		"Unverified outputs (not proof of success):", "Exit code: 1",
	} {
		if !strings.Contains(lines, want) {
			t.Errorf("failure summary missing %q:\n%s", want, lines)
		}
	}
	for _, state := range []ViewOutputState{ViewOutputsExisting, ViewOutputsUnavailable} {
		v.outputsState = state
		_ = v.failureSummaryLinesLocked(counts, time.Second, 2)
	}
	v.outputs = append(v.outputs, "second")
	v.failure.Causes = []ViewFailureCause{{Resource: "resource", Action: "do it"}}
	if got := strings.Join(v.failureSummaryLinesLocked(counts, time.Second, 2), "\n"); !strings.Contains(got, "resource") || !strings.Contains(got, "  retry-cmd") {
		t.Fatalf("single cause summary = %s", got)
	}
	v.failure = &ViewFailure{Action: "act"}
	if got := strings.Join(v.failureSummaryLinesLocked(counts, time.Second, 2), "\n"); !strings.Contains(got, unknownRootCauseTitle) {
		t.Fatalf("fallback failure summary = %s", got)
	}
	v.failure = &ViewFailure{Reason: "reason", Message: "message", Action: "act", Causes: []ViewFailureCause{}}
	if got := strings.Join(v.failureSummaryLinesLocked(counts, time.Second, 2), "\n"); !strings.Contains(got, "reason") {
		t.Fatalf("reason failure summary = %s", got)
	}
	v.failure = nil
	if len(v.effectiveFailureCausesLocked()) != 1 || v.effectiveFailureCausesLocked()[0].Title != unknownRootCauseTitle {
		t.Fatal("empty effective failure causes")
	}
	if got := firstNonEmptyString(" ", "", "value"); got != "value" {
		t.Fatalf("firstNonEmptyString = %q", got)
	}
	if got := failureCauseTitle(ViewFailureCause{}); got != "Provisioning failed" {
		t.Fatalf("failureCauseTitle = %q", got)
	}
	if got := failureCauseResource(ViewFailureCause{ResourceType: "type"}); got != "type" {
		t.Fatalf("failureCauseResource = %q", got)
	}
	if got := failureCauseTemplatePath(ViewFailureCause{}); got != "" {
		t.Fatalf("empty template path = %q", got)
	}
	if got := failureCauseTemplatePath(ViewFailureCause{Line: 1}); got != "<template> (line 1, column 0)" {
		t.Fatalf("template path = %q", got)
	}
	if got := failureRetryLines("", 1); got != nil {
		t.Fatalf("empty retry lines = %v", got)
	}
	if got := failureRetryLines("cmd", 0); got != nil {
		t.Fatalf("zero cause retry lines = %v", got)
	}
	if got := failureVerboseSection("H:", nil); got != nil {
		t.Fatalf("empty verbose section = %v", got)
	}
	if got := failureVerboseSection("H:", []string{" ", "x"}); len(got) != 3 {
		t.Fatalf("verbose section = %v", got)
	}
	v.logPath = ""
	if got := v.failureLogLinesLocked(0); len(got) != 3 || !strings.Contains(got[1], "unavailable") {
		t.Fatalf("missing log lines = %v", got)
	}
	v.failure = &ViewFailure{Causes: []ViewFailureCause{{}}}
	if got := v.failureCauseActionLocked(0, ViewFailureCause{}); got != "" {
		t.Fatalf("empty action = %q", got)
	}
	if v.PhaseState("done") != ViewDone {
		t.Fatal("PhaseState mismatch")
	}

	// Success summary branches.
	v.logPath = absLog
	v.outputs = []string{"Verified: z"}
	v.outputsState = ViewOutputsVerified
	success := strings.Join(v.successSummaryLinesLocked(counts, time.Second), "\n")
	for _, want := range []string{
		"Completed:", "Warning:", "Not run:", "Skipped phases:", "Not run:",
		"Outputs:", "Full log:", "Verified: z",
	} {
		if !strings.Contains(success, want) {
			t.Errorf("success summary missing %q:\n%s", want, success)
		}
	}
}

func TestLogHelperBranchesAndTerminalSize(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	logger.StreamData("")
	logger.StreamOut("")
	logger.StreamData("stdout-data")
	logger.StreamOut("stderr-data")
	logger.SetQuiet(true)
	logger.Info("quiet-info")
	logger.SetQuiet(false)
	logger.SetVerbose(true)
	logger.opts.TraceCommands = true
	logger.TraceCommand("az", []string{"group", "show"})
	logger.AppendRunLog("section", "payload")
	logger.SetVerbose(false)
	logger.AppendRunLog("section", "payload-2")
	root := logger.opts.Root
	logger.SetRunLogPath(filepath.Join(root, "logs", "run.log"))
	if got := logger.ConciseRunLogPath(); got != "logs/run.log" {
		t.Fatalf("concise run log path = %q", got)
	}
	logger.SetRunLogPath("relative.log")
	if got := logger.ConciseRunLogPath(); got != "relative.log" {
		t.Fatalf("relative run log path = %q", got)
	}
	logger.SetRunLogPath(filepath.Join(t.TempDir(), "outside.log"))
	if got := logger.ConciseRunLogPath(); !filepath.IsAbs(got) {
		t.Fatalf("outside run log path = %q", got)
	}
	if _, err := logger.Prompt(nil, "prompt: "); err == nil {
		t.Fatal("nil stdin prompt succeeded")
	}
	if line, err := logger.Prompt(strings.NewReader("yes\n"), "prompt: "); err != nil || line != "yes\n" {
		t.Fatalf("prompt = %q, %v", line, err)
	}
	t.Setenv("COLUMNS", "0")
	t.Setenv("LINES", "invalid")
	if logger.Width() != 80 || logger.Height() != 24 {
		t.Fatalf("fallback size = %dx%d", logger.Width(), logger.Height())
	}
	t.Setenv("COLUMNS", "123")
	t.Setenv("LINES", "45")
	if logger.Width() != 123 || logger.Height() != 45 {
		t.Fatalf("env size = %dx%d", logger.Width(), logger.Height())
	}
	if w, h := terminalSize(nil); w != 0 || h != 0 {
		t.Fatalf("nil terminal size = %dx%d", w, h)
	}
	file, err := os.CreateTemp(t.TempDir(), "not-tty")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	if w, h := terminalSize(file); w != 0 || h != 0 {
		t.Fatalf("non-tty terminal size = %dx%d", w, h)
	}
	if !strings.Contains(buf.String(), "stderr-data") {
		t.Fatalf("missing output: %s", buf.String())
	}
}

func TestViewFormattingHelpersEdgeBranches(t *testing.T) {
	if got := formatViewDuration(-time.Second); got != "0s" {
		t.Fatalf("negative duration = %q", got)
	}
	if got := truncateViewLine("abcdef", 0); got != "abcdef" {
		t.Fatalf("zero width truncate = %q", got)
	}
	if got := truncateViewLine("abcdef", 2); got != "ab" {
		t.Fatalf("short width truncate = %q", got)
	}
	if got := truncateViewLine("abcdef", 5); got != "ab..." {
		t.Fatalf("ellipsis truncate = %q", got)
	}
	if got := wrapViewLine("abcdef", 0); len(got) != 1 || got[0] != "abcdef" {
		t.Fatalf("zero width wrap = %v", got)
	}
	if got := wrapViewLine("abc", 10); len(got) != 1 || got[0] != "abc" {
		t.Fatalf("short wrap = %v", got)
	}
	if got := wrapViewLine("   ", 5); len(got) != 1 {
		t.Fatalf("spaces wrap = %v", got)
	}
	if got := wrapViewLine("      abcdefgh", 8); len(got) == 0 {
		t.Fatalf("prefix wrap = %v", got)
	}
	if got := wrapViewLine("longwordwithoutspaces", 6); len(got) == 0 {
		t.Fatalf("long word wrap = %v", got)
	}
	if got := wrapViewLine("  leading words that wrap across lines", 10); len(got) < 2 {
		t.Fatalf("word wrap = %v", got)
	}

	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: &bytes.Buffer{}, Data: &bytes.Buffer{},
		Color: true, Unicode: true, Width: 80, Now: fixedClock,
	})
	v := NewView(logger, "title", nil, "", nil)
	for _, state := range []ViewState{
		ViewPending, ViewRunning, ViewDone, ViewSkipped, ViewWarning,
		ViewFailed, ViewCanceled, ViewNotRun, "unknown",
	} {
		if got := v.markerLocked(state, fixedClock()); got == "" {
			t.Errorf("marker for %s empty", state)
		}
		_ = v.log.colorizeView(state, "text")
	}
	if got := stripViewANSI("\x1b[31mred\x1b[0m"); got != "red" {
		t.Fatalf("stripANSI = %q", got)
	}
	if got := formatSkipReason(""); got != "" {
		t.Fatalf("empty skip reason = %q", got)
	}
	if got := formatSkipReason("cache-hit"); !strings.Contains(got, "cache-hit") {
		t.Fatalf("skip reason = %q", got)
	}
	_ = v.stylePermanentLine("text")
}

func TestViewErrorsRenderUnderActiveOperation(t *testing.T) {
	logPath := filepath.Join(t.TempDir(), "run.log")
	buf := &bytes.Buffer{}
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		Unicode: false, Width: 120, Now: fixedClock,
	})
	logger.SetRunLogPath(logPath)
	v := NewView(logger, "MemoryWell provisioning - all", nil, logPath, []ViewPhaseSpec{
		{ID: "validate", Title: "Validate deployed resources"},
	})
	v.Start()
	v.BeginPhase("validate", "")
	v.StartOperation("validate", "", "probes", "Inspect deployed resources")
	logger.Error("BFF probe failed: connection refused")
	v.FailOperation("validate", "", "probes", "resource validation failed")
	v.FailPhase("validate", "resource validation failed")
	v.Finish(1)
	out := buf.String()
	running := strings.Index(out, "[running] Inspect deployed resources")
	errIndex := strings.Index(out, "[error] BFF probe failed: connection refused")
	failed := strings.Index(out, "[failed] Inspect deployed resources")
	if running < 0 || errIndex < 0 || failed < 0 || !(running < errIndex && errIndex < failed) {
		t.Fatalf("error not rendered between operation start/failure:\n%s", out)
	}
	if strings.Contains(out[:running], "BFF probe failed") {
		t.Fatalf("error was rendered above the operation:\n%s", out)
	}
	logData, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(logData), "validate/probes error: BFF probe failed") {
		t.Fatalf("run log missing operation-scoped error:\n%s", logData)
	}

	tty := true
	ttyBuf := &bytes.Buffer{}
	ttyLogger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: ttyBuf, Data: &bytes.Buffer{},
		TTY: &tty, Unicode: true, Color: false, Width: 120, Now: fixedClock,
		RefreshInterval: time.Hour,
	})
	tv := NewView(ttyLogger, "MemoryWell provisioning - all", nil, "logs/run.log", []ViewPhaseSpec{
		{ID: "validate", Title: "Validate deployed resources"},
	})
	tv.Start()
	tv.BeginPhase("validate", "")
	tv.StartOperation("validate", "", "probes", "Inspect deployed resources")
	ttyLogger.Error("telemetry settings unreadable")
	snapshot := strings.Join(tv.Snapshot(), "\n")
	opIndex := strings.Index(snapshot, "Inspect deployed resources")
	errIndex = strings.Index(snapshot, "✗ telemetry settings unreadable")
	if opIndex < 0 || errIndex <= opIndex {
		t.Fatalf("TTY error not rendered under active operation:\n%s", snapshot)
	}
	tv.FailOperation("validate", "", "probes", "resource validation failed")
	tv.FailPhase("validate", "resource validation failed")
	tv.Finish(1)

	fallbackBuf := &bytes.Buffer{}
	fallbackLogger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: fallbackBuf, Data: &bytes.Buffer{},
		Unicode: false, Width: 120, Now: fixedClock,
	})
	fv := NewView(fallbackLogger, "MemoryWell provisioning - all", nil, "", []ViewPhaseSpec{
		{ID: "validate", Title: "Validate deployed resources"},
	})
	fv.Start()
	fv.BeginPhase("validate", "")
	fallbackLogger.Error("error without an active operation")
	if !strings.Contains(fallbackBuf.String(), "ERROR: error without an active operation") {
		t.Fatalf("fallback error missing when no operation running:\n%s", fallbackBuf.String())
	}
	fv.Finish(0)
}

func TestViewFailureSummaryDeduplicatesRecommendedActions(t *testing.T) {
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: &bytes.Buffer{}, Data: &bytes.Buffer{},
		Width: 120, Now: fixedClock,
	})
	v := NewView(logger, "MemoryWell provisioning - all", nil, "", []ViewPhaseSpec{
		{ID: "eventgrid", Title: "Provisioning eventgrid"},
	})
	v.failure = &ViewFailure{Causes: []ViewFailureCause{
		{Title: "Azure authorization failed", Resource: "subscription-a", Action: "Grant the required Azure role."},
		{Title: "Azure authorization failed", Resource: "subscription-b", Action: "Grant the required Azure role."},
		{Title: "Azure authorization failed", Resource: "subscription-c", Action: "Different recovery action."},
	}}
	lines := strings.Join(v.failureSummaryLinesLocked(map[ViewState]int{ViewFailed: 1}, time.Second, 1), "\n")
	if got := strings.Count(lines, "Recommended action:"); got != 2 {
		t.Fatalf("Recommended action count = %d, want 2 unique actions:\n%s", got, lines)
	}
	if got := strings.Count(lines, "Grant the required Azure role."); got != 1 {
		t.Fatalf("duplicate recommendation count = %d, want 1:\n%s", got, lines)
	}
	if !strings.Contains(lines, "subscription-a") || !strings.Contains(lines, "subscription-b") ||
		!strings.Contains(lines, "Different recovery action.") {
		t.Fatalf("failure summary missing cause/action detail:\n%s", lines)
	}
}
