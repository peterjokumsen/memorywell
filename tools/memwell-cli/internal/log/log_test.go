package log

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func newTestLogger(t *testing.T, format Format) (*Logger, *bytes.Buffer) {
	t.Helper()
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
	logger.Debug("hidden")
	out := buf.String()
	for _, want := range []string{"==> step", "info", "OK: success", "WARN: warn", "ERROR: error"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "hidden") {
		t.Errorf("debug line shown without verbose:\n%s", out)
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
