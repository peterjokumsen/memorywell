// Package log provides the MemoryWell console logging layer: a local
// human-readable backend, a GitHub Actions backend, run-log and step-summary
// sinks, and the dry-run mock registry. All state lives on a Logger value; the
// package has no mutable globals.
package log

import (
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

// Format selects the output backend.
type Format string

const (
	// FormatLocal is the human-readable stderr backend.
	FormatLocal Format = "local"
	// FormatGitHub emits GitHub Actions workflow commands.
	FormatGitHub Format = "github"
)

// Level classifies an emitted line.
type Level int

const (
	// LevelStep starts a logical step.
	LevelStep Level = iota
	// LevelInfo is neutral detail.
	LevelInfo
	// LevelSuccess is a positive result.
	LevelSuccess
	// LevelWarn is a recoverable problem.
	LevelWarn
	// LevelError is a failure.
	LevelError
	// LevelDebug is verbose-only detail.
	LevelDebug
	// LevelGroup opens a collapsible group.
	LevelGroup
	// LevelEndGroup closes a group.
	LevelEndGroup
	// LevelSummary is markdown destined for the run summary.
	LevelSummary
)

// Backend formats and writes one line of console output.
type Backend interface {
	Emit(l *Logger, level Level, msg string)
}

// Sink receives named sections of output for persistence.
type Sink interface {
	Write(section, data string)
}

// Options configures a Logger.
type Options struct {
	Root          string
	Format        Format
	Out           io.Writer
	Data          io.Writer
	Color         bool
	Unicode       bool
	Verbose       bool
	TraceCommands bool
	SummaryPath   string
	RunLogPath    string
	DryRunDelay   time.Duration
}

// Logger is the single owner of logging state.
type Logger struct {
	opts    Options
	backend Backend

	mu          sync.Mutex
	runLog      *RunLogSink
	summary     *SummarySink
	groupDepth  int
	actionDepth int
	dryRun      bool
	lastCmd     string
	mocks       *MockRegistry

	reset, bold, dim, red, green, yellow, blue, cyan string
}

// New builds a Logger from explicit options.
func New(opts Options) *Logger {
	if opts.Out == nil {
		opts.Out = os.Stderr
	}
	if opts.Data == nil {
		opts.Data = os.Stdout
	}
	if opts.Format == "" {
		opts.Format = FormatLocal
	}
	l := &Logger{opts: opts, mocks: NewMockRegistry()}
	if opts.Color {
		l.reset, l.bold, l.dim = "\033[0m", "\033[1m", "\033[2m"
		l.red, l.green, l.yellow = "\033[31m", "\033[32m", "\033[33m"
		l.blue, l.cyan = "\033[34m", "\033[36m"
	}
	if opts.Format == FormatGitHub {
		l.backend = githubBackend{}
	} else {
		l.backend = localBackend{}
	}
	l.runLog = &RunLogSink{Path: opts.RunLogPath}
	if opts.SummaryPath != "" {
		l.summary = &SummarySink{Path: opts.SummaryPath}
	}
	return l
}

// NewFromEnv builds a Logger using the same environment contract as the
// Python scripts: LOG_FORMAT, GITHUB_ACTIONS, NO_COLOR, VERBOSE,
// TRACE_COMMANDS, GITHUB_STEP_SUMMARY and DRY_RUN_DELAY.
func NewFromEnv(root string, out, data io.Writer) *Logger {
	format := Format(os.Getenv("LOG_FORMAT"))
	if format == "" {
		if os.Getenv("GITHUB_ACTIONS") == "true" {
			format = FormatGitHub
		} else {
			format = FormatLocal
		}
	}
	ci := format == FormatGitHub || os.Getenv("GITHUB_ACTIONS") == "true"
	noColor := os.Getenv("NO_COLOR") != ""
	tty := isTerminal(out)
	delay := 2 * time.Second
	if raw := os.Getenv("DRY_RUN_DELAY"); raw != "" {
		if seconds, err := strconv.ParseFloat(raw, 64); err == nil {
			delay = time.Duration(seconds * float64(time.Second))
		}
	}
	summaryPath := os.Getenv("GITHUB_STEP_SUMMARY")
	return New(Options{
		Root:          root,
		Format:        format,
		Out:           out,
		Data:          data,
		Color:         !noColor && !ci && tty,
		Unicode:       tty,
		Verbose:       os.Getenv("VERBOSE") == "1",
		TraceCommands: os.Getenv("TRACE_COMMANDS") != "0",
		SummaryPath:   summaryPath,
		RunLogPath:    os.Getenv("RUN_LOG"),
		DryRunDelay:   delay,
	})
}

// Out is the human-facing stream (stderr).
func (l *Logger) Out() io.Writer { return l.opts.Out }

// Data is the machine-readable stream (stdout).
func (l *Logger) Data() io.Writer { return l.opts.Data }

// Format reports the active backend.
func (l *Logger) Format() Format { return l.opts.Format }

// CI reports whether GitHub-flavoured output is active.
func (l *Logger) CI() bool {
	return l.opts.Format == FormatGitHub || os.Getenv("GITHUB_ACTIONS") == "true"
}

// TTY reports whether the output stream is a terminal.
func (l *Logger) TTY() bool { return isTerminal(l.opts.Out) }

// Verbose reports verbose mode.
func (l *Logger) Verbose() bool { return l.opts.Verbose }

// SetVerbose toggles verbose mode (used by the --verbose global flag).
func (l *Logger) SetVerbose(value bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.opts.Verbose = value
}

// TraceCommands reports whether commands are echoed in verbose mode.
func (l *Logger) TraceCommands() bool { return l.opts.TraceCommands }

// DryRun reports whether mutating commands are mocked.
func (l *Logger) DryRun() bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.dryRun
}

// SetDryRun toggles dry-run mode.
func (l *Logger) SetDryRun(value bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.dryRun = value
}

// DryRunDelay is how long a mocked command appears to take.
func (l *Logger) DryRunDelay() time.Duration { return l.opts.DryRunDelay }

// Mocks is the ordered dry-run responder registry.
func (l *Logger) Mocks() *MockRegistry { return l.mocks }

// RunLogPath is the active combined run log ("" when disabled).
func (l *Logger) RunLogPath() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.runLog.Path
}

// SetRunLogPath redirects the run log and mirrors the legacy env variables.
func (l *Logger) SetRunLogPath(path string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.runLog.Path = path
	os.Setenv("RUN_LOG", path)
	os.Setenv("COMMAND_LOG", path)
	os.Setenv("STDOUT_LOG", path)
	os.Setenv("STDERR_LOG", path)
}

// LastCmd is the most recent traced command.
func (l *Logger) LastCmd() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.lastCmd
}

// ActionDepth is the current nested-action depth.
func (l *Logger) ActionDepth() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.actionDepth
}

// GroupDepth is the current group nesting.
func (l *Logger) GroupDepth() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.groupDepth
}

// Step starts a logical step.
func (l *Logger) Step(msg string) { l.emit(LevelStep, "step", msg) }

// Info writes neutral detail.
func (l *Logger) Info(msg string) { l.emit(LevelInfo, "info", msg) }

// Success writes a positive result.
func (l *Logger) Success(msg string) { l.emit(LevelSuccess, "success", msg) }

// Warn writes a recoverable problem.
func (l *Logger) Warn(msg string) { l.emit(LevelWarn, "warn", msg) }

// Error writes a failure.
func (l *Logger) Error(msg string) { l.emit(LevelError, "error", msg) }

// Debug writes verbose-only detail.
func (l *Logger) Debug(msg string) { l.emit(LevelDebug, "debug", msg) }

// Group opens a collapsible group.
func (l *Logger) Group(msg string) {
	l.mu.Lock()
	l.backend.Emit(l, LevelGroup, msg)
	l.appendRunLogLocked("group", msg)
	l.groupDepth++
	l.mu.Unlock()
}

// EndGroup closes the innermost group.
func (l *Logger) EndGroup() {
	l.mu.Lock()
	if l.groupDepth > 0 {
		l.groupDepth--
	}
	l.backend.Emit(l, LevelEndGroup, "")
	l.appendRunLogLocked("endgroup", "")
	l.mu.Unlock()
}

// Summary writes markdown to the GitHub step summary (when configured) and to
// the console.
func (l *Logger) Summary(msg string) {
	l.mu.Lock()
	if l.summary != nil {
		l.summary.Write("summary", msg)
	}
	l.backend.Emit(l, LevelSummary, msg)
	l.appendRunLogLocked("summary", msg)
	l.mu.Unlock()
}

// LogVars prints aligned key/value pairs.
func (l *Logger) LogVars(pairs ...string) {
	width := 0
	for _, pair := range pairs {
		key, _, _ := strings.Cut(pair, "=")
		if len(key)+1 > width {
			width = len(key) + 1
		}
	}
	indent := strings.Repeat("  ", l.ActionDepth()+1)
	for _, pair := range pairs {
		key, value, _ := strings.Cut(pair, "=")
		l.Info(fmt.Sprintf("%s%-*s %s", indent, width, key+":", value))
	}
}

// Action prints a loading header, runs fn and reports failure.
func (l *Logger) Action(msg string, fn func() error) error {
	l.mu.Lock()
	l.actionDepth++
	indent := strings.Repeat("  ", l.actionDepth-1)
	l.backend.Emit(l, LevelInfo, fmt.Sprintf("%s%s▼%s %s", indent, l.dim, l.reset, msg))
	l.mu.Unlock()

	err := fn()

	l.mu.Lock()
	l.actionDepth--
	l.mu.Unlock()
	if err != nil {
		l.emit(LevelError, "error", msg)
	}
	return err
}

// ProgressSteps is the plain-text progress seam: it announces the task, hands
// out an Advance handle, and never draws a TTY-only bar.
func (l *Logger) ProgressSteps(total int, description string, fn func(*Progress)) {
	l.Info(description)
	fn(&Progress{total: total})
}

// ProgressWait announces a wait and runs fn.
func (l *Logger) ProgressWait(msg string, fn func()) {
	l.Info(msg)
	fn()
}

// Progress counts completed steps for a ProgressSteps block.
type Progress struct {
	total int
	done  int
}

// Advance marks one step complete.
func (p *Progress) Advance() { p.done++ }

// InitCommandLog creates logs/<date>/<time>-<name>.log once per invocation and
// appends a section marker on later calls.
func (l *Logger) InitCommandLog(name string) {
	if l.RunLogPath() != "" {
		l.appendLog("section", "=== "+name+" ===")
		return
	}
	now := time.Now().UTC()
	dir := filepath.Join(l.opts.Root, "logs", now.Format("20060102"))
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return
	}
	path := filepath.Join(dir, now.Format("150405")+"-"+name+".log")
	l.SetRunLogPath(path)
	header := fmt.Sprintf(
		"=== MemoryWell run log: %s ===\nstarted: %s\nLOG_FORMAT: %s\nCI: %t\nVERBOSE: %t\n",
		name, now.Format(time.RFC3339), l.opts.Format, l.CI(), l.opts.Verbose,
	)
	l.appendLog("", header)
	if l.opts.Verbose {
		l.Info("Logs: " + path)
	}
}

// AppendRunLog records a named section in the combined run log.
func (l *Logger) AppendRunLog(section, data string) { l.appendLog(section, data) }

// TraceCommand records a command and echoes it in verbose mode.
func (l *Logger) TraceCommand(name string, args []string) {
	cmd := FormatCommand(append([]string{name}, args...))
	l.mu.Lock()
	l.lastCmd = cmd
	verbose := l.opts.Verbose && l.opts.TraceCommands
	l.mu.Unlock()
	if verbose {
		l.writeLine("+ " + cmd)
	}
	l.appendLog("command", "+ "+cmd)
}

// FailureExcerpt prints the tail of captured stderr after a failed command.
func (l *Logger) FailureExcerpt(text string, lines int) {
	text = strings.TrimSpace(text)
	if text == "" {
		return
	}
	all := strings.Split(text, "\n")
	if len(all) > lines {
		all = all[len(all)-lines:]
	}
	l.Error(fmt.Sprintf("Relevant stderr (last %d lines):", lines))
	for _, line := range all {
		l.writeLine("  " + line)
	}
	l.appendLog("stderr-excerpt", strings.Join(all, "\n"))
}

// NextStep points at the diagnostic next step.
func (l *Logger) NextStep(msg string) { l.Warn("Next step: " + msg) }

// FormatCommand renders argv the way shlex.quote would for display, with
// secret values redacted so they never reach logs.
func FormatCommand(argv []string) string {
	redacted := redactSecrets(argv)
	quoted := make([]string, len(redacted))
	for i, arg := range redacted {
		quoted[i] = shellQuote(arg)
	}
	return strings.Join(quoted, " ")
}

func redactSecrets(argv []string) []string {
	out := make([]string, len(argv))
	redactNext := false
	for i, arg := range argv {
		if redactNext {
			out[i] = "***"
			redactNext = false
			continue
		}
		switch strings.ToLower(arg) {
		case "--deployment-token", "--token", "--password", "--client-secret", "--secret":
			out[i] = arg
			redactNext = true
			continue
		}
		if idx := strings.Index(arg, "="); idx >= 0 {
			key := strings.ToLower(arg[:idx])
			if strings.Contains(key, "password") || strings.Contains(key, "secret") || strings.HasSuffix(key, "token") {
				out[i] = arg[:idx+1] + "***"
				continue
			}
		}
		out[i] = arg
	}
	return out
}

func shellQuote(arg string) string {
	if arg == "" {
		return "''"
	}
	safe := true
	for _, r := range arg {
		if !strings.ContainsRune("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_@%+=:,./-", r) {
			safe = false
			break
		}
	}
	if safe {
		return arg
	}
	return "'" + strings.ReplaceAll(arg, "'", `'\''`) + "'"
}

func (l *Logger) emit(level Level, section, msg string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.backend.Emit(l, level, msg)
	l.appendRunLogLocked(section, msg)
}

func (l *Logger) writeLine(msg string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	fmt.Fprintln(l.opts.Out, msg)
}

func (l *Logger) appendLog(section, data string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.appendRunLogLocked(section, data)
}

func (l *Logger) appendRunLogLocked(section, data string) {
	if l.runLog != nil {
		l.runLog.Write(section, data)
	}
}

func isTerminal(w io.Writer) bool {
	file, ok := w.(*os.File)
	if !ok {
		return false
	}
	info, err := file.Stat()
	return err == nil && info.Mode()&os.ModeCharDevice != 0
}

// localBackend is the human-readable stderr renderer.
type localBackend struct{}

func (localBackend) Emit(l *Logger, level Level, msg string) {
	if level == LevelEndGroup {
		fmt.Fprintln(l.opts.Out, "---")
		return
	}
	if level == LevelGroup {
		fmt.Fprintf(l.opts.Out, "--- %s ---\n", msg)
		return
	}
	indent := strings.Repeat("  ", l.groupDepth)
	if l.CI() {
		indent = ""
	}
	switch level {
	case LevelStep:
		fmt.Fprintf(l.opts.Out, "%s%s%s%s %s%s\n", indent, l.cyan, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelSuccess:
		fmt.Fprintf(l.opts.Out, "%s%s%s%s %s%s\n", indent, l.green, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelWarn:
		fmt.Fprintf(l.opts.Out, "%s%s%s%s %s%s\n", indent, l.yellow, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelError:
		fmt.Fprintf(l.opts.Out, "%s%s%s%s %s%s\n", indent, l.red, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelDebug:
		fmt.Fprintf(l.opts.Out, "%s%s%s %s%s\n", indent, l.dim, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelInfo:
		if l.opts.Unicode {
			fmt.Fprintf(l.opts.Out, "%s%s%s%s %s\n", indent, l.blue, marker(true, level), l.reset, msg)
			return
		}
		fmt.Fprintln(l.opts.Out, indent+msg)
	case LevelSummary:
		fmt.Fprintln(l.opts.Out, msg)
	default:
		fmt.Fprintf(l.opts.Out, "%s%s%s\n", indent, msg, l.reset)
	}
}

// githubBackend emits GitHub Actions workflow commands.
type githubBackend struct{}

func escapeWorkflowCommand(msg string) string {
	return strings.NewReplacer("%", "%25", "\r", "%0D", "\n", "%0A").Replace(msg)
}

func (githubBackend) Emit(l *Logger, level Level, msg string) {
	switch level {
	case LevelStep, LevelGroup:
		fmt.Fprintf(l.opts.Out, "##[group]%s\n", escapeWorkflowCommand(msg))
	case LevelEndGroup:
		fmt.Fprintln(l.opts.Out, "::endgroup::")
	case LevelSuccess:
		fmt.Fprintf(l.opts.Out, "::notice::%s\n", escapeWorkflowCommand(msg))
	case LevelWarn:
		fmt.Fprintf(l.opts.Out, "::warning::%s\n", escapeWorkflowCommand(msg))
	case LevelError:
		fmt.Fprintf(l.opts.Out, "::error::%s\n", escapeWorkflowCommand(msg))
	case LevelDebug:
		fmt.Fprintf(l.opts.Out, "::debug::%s\n", escapeWorkflowCommand(msg))
	default:
		fmt.Fprintln(l.opts.Out, msg)
	}
}

func marker(unicode bool, level Level) string {
	if unicode {
		switch level {
		case LevelStep:
			return "▶"
		case LevelSuccess:
			return "✓"
		case LevelWarn:
			return "⚠"
		case LevelError:
			return "✗"
		case LevelInfo:
			return "ℹ"
		case LevelDebug:
			return "·"
		}
		return "•"
	}
	switch level {
	case LevelStep:
		return "==>"
	case LevelSuccess:
		return "OK:"
	case LevelWarn:
		return "WARN:"
	case LevelError:
		return "ERROR:"
	case LevelInfo:
		return "INFO:"
	case LevelDebug:
		return "DEBUG:"
	}
	return "-"
}

// RunLogSink appends timestamped sections to the combined run log.
type RunLogSink struct {
	Path string
	mu   sync.Mutex
}

// Write implements Sink.
func (s *RunLogSink) Write(section, data string) {
	if s == nil || s.Path == "" || data == "" {
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if err := os.MkdirAll(filepath.Dir(s.Path), 0o755); err != nil {
		return
	}
	file, err := os.OpenFile(s.Path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return
	}
	defer file.Close()
	if section != "" {
		fmt.Fprintf(file, "\n[%s] --- %s ---\n", time.Now().UTC().Format("2006-01-02T15:04:05Z"), section)
	}
	if !strings.HasSuffix(data, "\n") {
		data += "\n"
	}
	_, _ = file.WriteString(data)
}

// SummarySink appends markdown to $GITHUB_STEP_SUMMARY.
type SummarySink struct {
	Path string
	mu   sync.Mutex
}

// Write implements Sink.
func (s *SummarySink) Write(_section, data string) {
	if s == nil || s.Path == "" || data == "" {
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if err := os.MkdirAll(filepath.Dir(s.Path), 0o755); err != nil {
		return
	}
	file, err := os.OpenFile(s.Path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer file.Close()
	_, _ = file.WriteString(data + "\n")
}
