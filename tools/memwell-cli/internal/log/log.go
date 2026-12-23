// Package log provides the MemoryWell console logging layer: a local
// human-readable backend, a GitHub Actions backend, run-log and step-summary
// sinks, and the dry-run mock registry. All state lives on a Logger value; the
// package has no mutable globals.
package log

import (
	"bufio"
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
	// TTY overrides terminal detection when non-nil (used by tests).
	TTY *bool
	// Now supplies the current time; nil defaults to time.Now.
	Now func() time.Time
	// Width overrides terminal width detection when positive.
	Width int
	// RefreshInterval controls live View animation ticks (default 125ms).
	RefreshInterval time.Duration
}

// Logger is the single owner of logging state.
//
// Lock order: Logger.mu is always acquired before View.mu. View methods release
// View.mu before calling back into Logger.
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

	// Progress rendering state.
	progressStack []*Progress
	progressRows  []*Progress
	liveDrawn     int
	// liveProvider supplies rendered lines for a View; viewActive suppresses
	// legacy console emits while a View owns the terminal. quiet is the
	// scoped preflight/legacy silence flag and is independent of View ownership.
	liveProvider func() []string
	warningSink  func(string) bool
	errorSink    func(string) bool
	viewActive   bool
	quiet        bool

	reset, bold, dim, red, green, yellow, blue, cyan, magenta string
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
	if opts.Now == nil {
		opts.Now = time.Now
	}
	l := &Logger{opts: opts, mocks: NewMockRegistry()}
	if opts.Color {
		l.reset, l.bold, l.dim = "\033[0m", "\033[1m", "\033[2m"
		l.red, l.green, l.yellow = "\033[31m", "\033[32m", "\033[33m"
		l.blue, l.cyan, l.magenta = "\033[34m", "\033[36m", "\033[35m"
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

// CI reports whether GitHub-flavoured output is active. An explicit TTY
// override (used by deterministic tests) keeps local format authoritative even
// when the surrounding environment is GitHub Actions.
func (l *Logger) CI() bool {
	if l.opts.TTY != nil {
		return l.opts.Format == FormatGitHub
	}
	return l.opts.Format == FormatGitHub || os.Getenv("GITHUB_ACTIONS") == "true"
}

// TTY reports whether the output stream is a terminal.
func (l *Logger) TTY() bool {
	if l.opts.TTY != nil {
		return *l.opts.TTY
	}
	return isTerminal(l.opts.Out)
}

// ttyProgress reports whether live progress bars may be rendered.
func (l *Logger) ttyProgress() bool {
	return l.TTY() && !l.CI() && l.opts.Format == FormatLocal
}

func (l *Logger) now() time.Time { return l.opts.Now() }

func (l *Logger) refreshInterval() time.Duration {
	if l.opts.RefreshInterval > 0 {
		return l.opts.RefreshInterval
	}
	return 125 * time.Millisecond
}

// StreamData writes verbose subprocess stdout while keeping any active live
// View intact (suspending and redrawing around the write).
func (l *Logger) StreamData(text string) { l.stream(l.opts.Data, text) }

// StreamOut writes verbose subprocess stderr while keeping any active live
// View intact.
func (l *Logger) StreamOut(text string) { l.stream(l.opts.Out, text) }

func (l *Logger) stream(w io.Writer, text string) {
	if text == "" {
		return
	}
	clean := Redact(text)
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.ttyProgress() && l.liveDrawn > 0 {
		l.suspendLiveLocked()
		fmt.Fprint(w, clean)
		l.redrawLiveLocked()
		return
	}
	fmt.Fprint(w, clean)
}

// Width reports the rendering width in columns. Precedence: explicit test
// override, COLUMNS, terminal ioctl on Out, then 80.
func (l *Logger) Width() int {
	if l.opts.Width > 0 {
		return l.opts.Width
	}
	if raw := os.Getenv("COLUMNS"); raw != "" {
		if width, err := strconv.Atoi(raw); err == nil && width > 0 {
			return width
		}
	}
	if file, ok := l.opts.Out.(*os.File); ok {
		if width, _ := terminalSize(file); width > 0 {
			return width
		}
	}
	return 80
}

// Height reports the rendering height in rows for live-region capping.
func (l *Logger) Height() int {
	if raw := os.Getenv("LINES"); raw != "" {
		if height, err := strconv.Atoi(raw); err == nil && height > 0 {
			return height
		}
	}
	if file, ok := l.opts.Out.(*os.File); ok {
		if _, height := terminalSize(file); height > 0 {
			return height
		}
	}
	return 24
}

// Record writes a diagnostic line to the run log only, without console output.
func (l *Logger) Record(section, msg string) {
	if msg == "" {
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	l.appendRunLogLocked(section, msg)
}

// Detail records a diagnostic detail in the run log and displays it only in
// verbose mode.
func (l *Logger) Detail(msg string) {
	if msg == "" {
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	l.appendRunLogLocked("detail", msg)
	if l.opts.Verbose {
		l.writeConsole("%s\n", msg)
	}
}

// SetQuiet suppresses legacy informational console output while keeping run
// log records and errors/warnings. Views use StartView/FinishView instead.
func (l *Logger) SetQuiet(value bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.quiet = value
}

// setViewWarningSink installs the active View's warning handler. Warnings
// return true when attached to a running operation and false to fall back to
// normal console rendering.
func (l *Logger) setViewWarningSink(sink func(string) bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.warningSink = sink
}

// setViewErrorSink installs the active View's error handler. Errors return
// true when attached to a running operation and false to fall back to normal
// console rendering.
func (l *Logger) setViewErrorSink(sink func(string) bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.errorSink = sink
}

// StartView activates quiet console ownership for a structured View and
// registers its live line provider when TTY rendering is available.
func (l *Logger) StartView(provider func() []string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.viewActive = true
	l.liveProvider = provider
	if l.ttyProgress() {
		l.redrawLiveLocked()
	}
}

// RefreshView repaints a live View when TTY rendering is active.
func (l *Logger) RefreshView() {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.liveProvider != nil && l.ttyProgress() {
		l.redrawLiveLocked()
	}
}

// FinishView commits the final live View rows and releases quiet ownership.
func (l *Logger) FinishView() {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.liveProvider != nil && l.ttyProgress() {
		l.redrawLiveLocked()
	}
	l.liveProvider = nil
	l.warningSink = nil
	l.errorSink = nil
	l.liveDrawn = 0
	l.viewActive = false
}

// Prompt prints an interactive prompt while suspending the live View region
// (and blocking refresh redraws for the duration of the read), then restores
// the live rows afterwards.
func (l *Logger) Prompt(stdin io.Reader, prompt string) (string, error) {
	if stdin == nil {
		return "", io.EOF
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	suspended := false
	if l.ttyProgress() && l.liveDrawn > 0 {
		l.suspendLiveLocked()
		suspended = true
	}
	l.writeConsole("%s", prompt)
	line, err := bufio.NewReader(stdin).ReadString('\n')
	if suspended && l.liveProvider != nil {
		l.redrawLiveLocked()
	}
	return line, err
}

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

// ConciseRunLogPath returns the current run-log path relative to the
// workspace root when possible, otherwise the original path.
func (l *Logger) ConciseRunLogPath() string {
	l.mu.Lock()
	path := l.runLog.Path
	root := l.opts.Root
	l.mu.Unlock()
	if path == "" || root == "" || !filepath.IsAbs(path) {
		return path
	}
	rel, err := filepath.Rel(root, path)
	if err != nil || rel == "." || strings.HasPrefix(rel, "..") {
		return path
	}
	return filepath.ToSlash(rel)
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
	if !l.quiet && !l.viewActive {
		l.backend.Emit(l, LevelGroup, msg)
	}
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
	if !l.quiet && !l.viewActive {
		l.backend.Emit(l, LevelEndGroup, "")
	}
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
	if !l.quiet && !l.viewActive {
		l.backend.Emit(l, LevelSummary, msg)
	}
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

// Action prints a start header and one completion/failure line with elapsed
// time. The callback error is returned unchanged.
func (l *Logger) Action(msg string, fn func() error) error {
	l.mu.Lock()
	l.actionDepth++
	indent := strings.Repeat("  ", l.actionDepth-1)
	start := l.now()
	if l.quiet || l.viewActive {
		l.appendRunLogLocked("action", msg)
	} else if l.ttyProgress() {
		l.writeConsole("%s%s▼%s %s\n", indent, l.dim, l.reset, msg)
		l.appendRunLogLocked("action", msg)
	} else {
		l.backend.Emit(l, LevelInfo, fmt.Sprintf("%s▼ %s", indent, msg))
	}
	l.mu.Unlock()

	err := fn()

	elapsed := l.now().Sub(start)
	l.mu.Lock()
	l.actionDepth--
	l.mu.Unlock()
	if err != nil {
		detail := strings.TrimSpace(err.Error())
		if detail == "" {
			detail = "failed"
		}
		l.emit(LevelError, "error", fmt.Sprintf("%s%s — %s (elapsed: %s)", indent, msg, detail, formatLogDuration(elapsed)))
	} else {
		l.emit(LevelSuccess, "success", fmt.Sprintf("%s%s (elapsed: %s)", indent, msg, formatLogDuration(elapsed)))
	}
	return err
}

// InitCommandLog creates logs/<date>/<time>-<name>.log once per invocation and
// appends a section marker on later calls.
func (l *Logger) InitCommandLog(name string) {
	if l.DryRun() {
		return
	}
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
		quoted[i] = shellQuote(Redact(arg))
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
		case "--deployment-token", "--token", "--password", "--client-secret", "--secret",
			"--connection-string", "--api-key", "--access-key", "--function-key", "--key":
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
	l.appendRunLogLocked(section, msg)
	if (l.quiet || l.viewActive) && level != LevelError && level != LevelWarn {
		l.mu.Unlock()
		return
	}
	if sink := l.viewMessageSink(level); sink != nil {
		l.mu.Unlock()
		if sink(msg) {
			return
		}
		l.mu.Lock()
	}
	l.backend.Emit(l, level, msg)
	l.mu.Unlock()
}

func (l *Logger) viewMessageSink(level Level) func(string) bool {
	if !l.viewActive {
		return nil
	}
	switch level {
	case LevelWarn:
		return l.warningSink
	case LevelError:
		return l.errorSink
	default:
		return nil
	}
}

func (l *Logger) writeLine(msg string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.writeConsole("%s\n", msg)
}

func (l *Logger) appendLog(section, data string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.appendRunLogLocked(section, data)
}

func (l *Logger) appendRunLogLocked(section, data string) {
	if l.runLog != nil && data != "" {
		l.runLog.Write(section, Redact(data))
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

const localColoredFormat = "%s%s%s%s %s%s\n"

// localBackend is the human-readable stderr renderer.
type localBackend struct{}

func (localBackend) Emit(l *Logger, level Level, msg string) {
	if level == LevelEndGroup {
		l.writeConsole("---\n")
		return
	}
	if level == LevelGroup {
		l.writeConsole("--- %s ---\n", msg)
		return
	}
	indent := strings.Repeat("  ", l.groupDepth)
	if l.CI() {
		indent = ""
	}
	switch level {
	case LevelStep:
		l.writeConsole(localColoredFormat, indent, l.cyan, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelSuccess:
		l.writeConsole(localColoredFormat, indent, l.green, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelWarn:
		l.writeConsole(localColoredFormat, indent, l.yellow, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelError:
		l.writeConsole(localColoredFormat, indent, l.red, l.bold, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelDebug:
		l.writeConsole("%s%s%s %s%s\n", indent, l.dim, marker(l.opts.Unicode, level), msg, l.reset)
	case LevelInfo:
		if l.opts.Unicode {
			l.writeConsole("%s%s%s%s %s\n", indent, l.blue, marker(true, level), l.reset, msg)
			return
		}
		l.writeConsole("%s%s\n", indent, msg)
	case LevelSummary:
		l.writeConsole("%s\n", msg)
	default:
		l.writeConsole("%s%s%s\n", indent, msg, l.reset)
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
		l.writeConsole("##[group]%s\n", escapeWorkflowCommand(msg))
	case LevelEndGroup:
		l.writeConsole("::endgroup::\n")
	case LevelSuccess:
		l.writeConsole("::notice::%s\n", escapeWorkflowCommand(msg))
	case LevelWarn:
		l.writeConsole("::warning::%s\n", escapeWorkflowCommand(msg))
	case LevelError:
		l.writeConsole("::error::%s\n", escapeWorkflowCommand(msg))
	case LevelDebug:
		l.writeConsole("::debug::%s\n", escapeWorkflowCommand(msg))
	default:
		l.writeConsole("%s\n", msg)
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
	data = Redact(data)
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
func (s *SummarySink) Write(section, data string) {
	if s == nil || s.Path == "" || data == "" {
		return
	}
	data = Redact(data)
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
