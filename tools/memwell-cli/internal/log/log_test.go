package log

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func newTestLogger(t *testing.T, format Format) (*Logger, *bytes.Buffer) {
	t.Helper()
	t.Setenv("GITHUB_ACTIONS", "")
	t.Setenv("LOG_FORMAT", "")
	buf := &bytes.Buffer{}
	return New(Options{
		Root:    t.TempDir(),
		Format:  format,
		Out:     buf,
		Data:    &bytes.Buffer{},
		Unicode: false,
	}), buf
}

func TestLocalBackend(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	logger.Step("step")
	logger.Info("info")
	logger.Success("success")
	logger.Warn("warn")
	logger.Error("error")
	logger.Debug("debug")
	out := buf.String()
	for _, want := range []string{"==> step", "info", "OK: success", "WARN: warn", "ERROR: error", "DEBUG: debug"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestLocalGroupIndentation(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	logger.Group("group")
	logger.Info("inside")
	logger.EndGroup()
	if got := buf.String(); got != "--- group ---\n  inside\n---\n" {
		t.Fatalf("unexpected output %q", got)
	}
}

func TestGitHubBackend(t *testing.T) {
	logger, buf := newTestLogger(t, FormatGitHub)
	logger.Step("step")
	logger.Success("ok")
	logger.Warn("careful")
	logger.Error("boom")
	logger.Debug("dbg")
	logger.EndGroup()
	out := buf.String()
	for _, want := range []string{
		"##[group]step", "::notice::ok", "::warning::careful", "::error::boom", "::debug::dbg", "::endgroup::",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestVerboseDebug(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := New(Options{Out: buf, Format: FormatLocal, Verbose: true})
	logger.Debug("visible")
	if !strings.Contains(buf.String(), "visible") {
		t.Fatalf("verbose debug not shown: %q", buf.String())
	}
}

func TestRunLogSink(t *testing.T) {
	root := t.TempDir()
	buf := &bytes.Buffer{}
	logger := New(Options{Root: root, Out: buf, Format: FormatLocal})
	logger.InitCommandLog("unit")
	path := logger.RunLogPath()
	if path == "" {
		t.Fatal("run log path not set")
	}
	logger.Info("hello")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	text := string(data)
	if !strings.Contains(text, "MemoryWell run log: unit") || !strings.Contains(text, "hello") {
		t.Fatalf("run log content:\n%s", text)
	}

	before := path
	logger.InitCommandLog("second")
	if logger.RunLogPath() != before {
		t.Fatal("second InitCommandLog should reuse the run log")
	}
	data, _ = os.ReadFile(path)
	if !strings.Contains(string(data), "=== second ===") {
		t.Fatalf("section marker missing:\n%s", data)
	}
}

func TestSummarySink(t *testing.T) {
	summaryPath := filepath.Join(t.TempDir(), "summary.md")
	buf := &bytes.Buffer{}
	logger := New(Options{Out: buf, Format: FormatLocal, SummaryPath: summaryPath})
	logger.Summary("### heading")
	data, err := os.ReadFile(summaryPath)
	if err != nil {
		t.Fatal(err)
	}
	if string(data) != "### heading\n" {
		t.Fatalf("summary = %q", data)
	}
	if !strings.Contains(buf.String(), "### heading") {
		t.Fatalf("console output = %q", buf.String())
	}
}

func TestMockRegistryOrder(t *testing.T) {
	registry := NewMockRegistry()
	if registry.Len() != 0 {
		t.Fatal("new registry should be empty")
	}
	registry.Register(func(argv []string) bool { return argv[0] == "az" }, func([]string) string { return "first" })
	registry.Register(func(argv []string) bool { return true }, func([]string) string { return "second" })
	if got := registry.Respond([]string{"az", "group"}); got != "first" {
		t.Fatalf("Respond = %q, want first", got)
	}
	if got := registry.Respond([]string{"other"}); got != "second" {
		t.Fatalf("Respond = %q, want second", got)
	}
	if registry.Len() != 2 {
		t.Fatalf("Len = %d", registry.Len())
	}
}

func TestFormatCommand(t *testing.T) {
	tests := []struct {
		argv []string
		want string
	}{
		{[]string{"az", "group", "show"}, "az group show"},
		{[]string{"az", "--name", "my rg"}, "az --name 'my rg'"},
		{[]string{"it's"}, `'it'\''s'`},
		{[]string{""}, "''"},
	}
	for _, tt := range tests {
		if got := FormatCommand(tt.argv); got != tt.want {
			t.Errorf("FormatCommand(%v) = %q, want %q", tt.argv, got, tt.want)
		}
	}
}

func TestDryRunAccessors(t *testing.T) {
	logger, _ := newTestLogger(t, FormatLocal)
	if logger.DryRun() {
		t.Fatal("dry run should default to false")
	}
	logger.SetDryRun(true)
	if !logger.DryRun() {
		t.Fatal("dry run should be true")
	}
}

func TestTraceCommandSetsLastCmd(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	logger.TraceCommand("az", []string{"group", "show"})
	if got := logger.LastCmd(); got != "az group show" {
		t.Fatalf("LastCmd = %q", got)
	}
	if strings.Contains(buf.String(), "+ az group show") {
		t.Fatalf("command echoed without verbose: %q", buf.String())
	}
}

func TestNewFromEnv(t *testing.T) {
	t.Setenv("LOG_FORMAT", "github")
	t.Setenv("GITHUB_ACTIONS", "true")
	t.Setenv("DRY_RUN_DELAY", "0.5")
	t.Setenv("VERBOSE", "1")
	t.Setenv("TRACE_COMMANDS", "0")
	t.Setenv("GITHUB_STEP_SUMMARY", filepath.Join(t.TempDir(), "summary.md"))
	buf := &bytes.Buffer{}
	logger := NewFromEnv("/repo", buf, &bytes.Buffer{})
	if logger.Format() != FormatGitHub || !logger.CI() || !logger.Verbose() || logger.TraceCommands() {
		t.Fatalf("unexpected config: format=%s ci=%t verbose=%t trace=%t",
			logger.Format(), logger.CI(), logger.Verbose(), logger.TraceCommands())
	}
	if logger.DryRunDelay() != 500*time.Millisecond {
		t.Fatalf("delay = %s", logger.DryRunDelay())
	}
	logger.Step("deploy")
	if !strings.Contains(buf.String(), "##[group]deploy") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestExplicitTTYOverrideIgnoresGitHubActionsEnv(t *testing.T) {
	t.Setenv("GITHUB_ACTIONS", "true")
	tty := true
	buf := &bytes.Buffer{}
	logger := New(Options{
		Root: t.TempDir(), Format: FormatLocal, Out: buf, Data: &bytes.Buffer{},
		TTY: &tty,
	})
	if logger.CI() {
		t.Fatal("explicit TTY override should keep local mode active")
	}
	if !logger.ttyProgress() {
		t.Fatal("explicit TTY override should enable TTY progress")
	}
}

func TestAccessors(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	if logger.Out() == nil || logger.Data() == nil || logger.Mocks() == nil {
		t.Fatal("accessors returned nil")
	}
	if logger.TTY() {
		t.Fatal("buffer should not be a TTY")
	}
	if logger.ActionDepth() != 0 || logger.GroupDepth() != 0 {
		t.Fatal("depths should start at zero")
	}
	logger.SetRunLogPath("/tmp/run.log")
	if logger.RunLogPath() != "/tmp/run.log" {
		t.Fatalf("RunLogPath = %q", logger.RunLogPath())
	}
	_ = buf
}

func TestAction(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	if err := logger.Action("works", func() error { return nil }); err != nil {
		t.Fatalf("Action: %v", err)
	}
	if logger.ActionDepth() != 0 {
		t.Fatal("action depth should be restored")
	}
	wantErr := errors.New("boom")
	if err := logger.Action("fails", func() error { return wantErr }); err != wantErr {
		t.Fatalf("Action error = %v", err)
	}
	if !strings.Contains(buf.String(), "fails") || !strings.Contains(buf.String(), "▼") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProgress(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	logger.ProgressSteps(2, "working", func(progress *Progress) {
		progress.Advance()
		progress.Advance()
	})
	logger.ProgressWait("waiting", func() {})
	out := buf.String()
	if !strings.Contains(out, "working") || !strings.Contains(out, "waiting") {
		t.Fatalf("output = %q", out)
	}
}

func TestFailureExcerptAndNextStep(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	logger.FailureExcerpt("one\ntwo\nthree", 2)
	logger.FailureExcerpt("", 2)
	logger.NextStep("fix it")
	out := buf.String()
	for _, want := range []string{"Relevant stderr (last 2 lines):", "two", "three", "Next step: fix it"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "one") {
		t.Errorf("excerpt not truncated:\n%s", out)
	}
}

func TestLogVars(t *testing.T) {
	logger, buf := newTestLogger(t, FormatLocal)
	logger.LogVars("A=1", "Longer=2")
	out := buf.String()
	if !strings.Contains(out, "A:") || !strings.Contains(out, "Longer:") {
		t.Fatalf("output = %q", out)
	}
}

func TestGitHubInfoAndDebug(t *testing.T) {
	logger, buf := newTestLogger(t, FormatGitHub)
	logger.Info("plain info")
	logger.Debug("verbose debug")
	out := buf.String()
	if !strings.Contains(out, "plain info") || !strings.Contains(out, "::debug::verbose debug") {
		t.Fatalf("output = %q", out)
	}
}

func TestVerboseTraceCommand(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := New(Options{Out: buf, Format: FormatLocal, Verbose: true, TraceCommands: true})
	logger.TraceCommand("az", []string{"group", "show"})
	if !strings.Contains(buf.String(), "+ az group show") {
		t.Fatalf("output = %q", buf.String())
	}
	if logger.LastCmd() != "az group show" {
		t.Fatalf("LastCmd = %q", logger.LastCmd())
	}
}

func TestInitCommandLogUnwritableRoot(t *testing.T) {
	logger := New(Options{Root: "/proc/memorywell-unwritable", Out: &bytes.Buffer{}, Format: FormatLocal})
	logger.InitCommandLog("unit")
	if logger.RunLogPath() != "" {
		t.Fatalf("run log path = %q", logger.RunLogPath())
	}
}

func TestFormatCommandRedactsSecrets(t *testing.T) {
	got := FormatCommand([]string{
		"az", "deployment", "sub", "create",
		"postgresAdministratorPassword=hunter2",
		"--deployment-token", "swa-token",
		"--client-secret=abc",
		"postgresConnKey=postgres",
	})
	for _, secret := range []string{"hunter2", "swa-token", "abc"} {
		if strings.Contains(got, secret) {
			t.Errorf("secret %q leaked in %q", secret, got)
		}
	}
	if !strings.Contains(got, "postgresConnKey=postgres") {
		t.Errorf("non-secret value was redacted: %q", got)
	}
	if strings.Count(got, "***") != 3 {
		t.Errorf("expected 3 redactions: %q", got)
	}
}

func TestGitHubEscapesWorkflowCommands(t *testing.T) {
	logger, buf := newTestLogger(t, FormatGitHub)
	logger.Error("line one\n::warning::injected%0A")
	out := buf.String()
	if strings.Contains(out, "\n::warning::") {
		t.Fatalf("newline not escaped: %q", out)
	}
	if !strings.Contains(out, "line one%0A::warning::injected%250A") {
		t.Fatalf("output = %q", out)
	}
}
