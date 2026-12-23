package log

import (
	"fmt"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

var viewANSIRE = regexp.MustCompile(`\x1b\[[0-9;?]*[A-Za-z]`)

const unknownRootCauseTitle = "Root cause could not be determined"

// ViewState is the lifecycle state of a provisioning phase or operation.
type ViewState string

const (
	ViewPending  ViewState = "pending"
	ViewRunning  ViewState = "running"
	ViewDone     ViewState = "succeeded"
	ViewSkipped  ViewState = "skipped"
	ViewWarning  ViewState = "warning"
	ViewFailed   ViewState = "failed"
	ViewCanceled ViewState = "canceled"
	ViewNotRun   ViewState = "not-run"
)

// ViewField is one concise header field.
type ViewField struct {
	Label string
	Value string
}

// ViewPhaseSpec describes a phase in the actual execution plan.
type ViewPhaseSpec struct {
	ID    string
	Title string
}

// ViewOutputState distinguishes how deployment outputs were obtained.
type ViewOutputState string

const (
	ViewOutputsVerified    ViewOutputState = "verified"
	ViewOutputsExisting    ViewOutputState = "existing"
	ViewOutputsUnverified  ViewOutputState = "unverified"
	ViewOutputsUnavailable ViewOutputState = "unavailable"
)

// ViewFailureCause is one classified, human-readable root cause for the final
// failure summary.
type ViewFailureCause struct {
	Category     string
	Title        string
	Explanation  string
	Action       string
	Code         string
	Message      string
	Status       string
	Resource     string
	ResourceType string
	Path         string
	Line         int
	Column       int
}

// ViewFailure carries structured failure details for the final summary.
type ViewFailure struct {
	PhaseID      string
	PhaseTitle   string
	Operation    string
	Reason       string
	Title        string
	Resource     string
	ResourceType string
	Status       string
	Explanation  string
	Action       string
	RetryCommand string
	Code         string
	Message      string
	Details      []string
	Diagnostics  []string
	NextStep     string
	Hints        []string
	Context      []string
	Causes       []ViewFailureCause
	ExitCode     int
	Elapsed      time.Duration
}

type viewPhase struct {
	spec        ViewPhaseSpec
	state       ViewState
	detail      string
	skipReason  string
	stage       string
	stageStart  time.Time
	started     time.Time
	finished    time.Time
	notes       []string
	ops         []*viewOperation
	opIndex     map[string]*viewOperation
	verboseInfo []string
}

// View renders a structured provisioning progression: a concise header, a
// live phase/operation board in TTY mode, deterministic append-only lines in
// non-TTY/CI mode, and a final summary/failure block.
//
// Lock order: Logger.mu precedes View.mu. View methods release View.mu before
// writing or refreshing through the Logger.
type View struct {
	mu           sync.Mutex
	log          *Logger
	title        string
	fields       []ViewField
	logPath      string
	phases       []*viewPhase
	byID         map[string]*viewPhase
	started      time.Time
	finished     time.Time
	state        ViewState
	outputs      []string
	outputsState ViewOutputState
	failure      *ViewFailure
	planText     string

	frame        int
	refreshStop  chan struct{}
	refreshDone  chan struct{}
	startCalled  bool
	finishCalled bool
}

// NewView constructs a View. Phases should be ordered as the actual plan.
func NewView(logger *Logger, title string, fields []ViewField, logPath string, plan []ViewPhaseSpec) *View {
	v := &View{
		log:     logger,
		title:   title,
		fields:  append([]ViewField{}, fields...),
		logPath: logPath,
		byID:    map[string]*viewPhase{},
		state:   ViewPending,
	}
	titles := make([]string, 0, len(plan))
	for _, spec := range plan {
		if spec.ID == "" {
			spec.ID = spec.Title
		}
		phase := &viewPhase{spec: spec, state: ViewPending, opIndex: map[string]*viewOperation{}}
		v.phases = append(v.phases, phase)
		v.byID[spec.ID] = phase
		titles = append(titles, spec.Title)
	}
	separator := " -> "
	if logger.opts.Unicode {
		separator = " → "
	}
	v.planText = strings.Join(titles, separator)
	return v
}

// Start prints the header (including the resolved log path) and activates the
// live phase board on a TTY. In non-TTY/CI mode it prints a deterministic plan
// line and all later output is append-only.
func (v *View) Start() {
	v.mu.Lock()
	if v.startCalled {
		v.mu.Unlock()
		return
	}
	v.startCalled = true
	v.started = v.log.now()
	v.state = ViewRunning
	v.mu.Unlock()

	lines := v.headerLines()
	v.writeLines(lines)
	v.log.StartView(v.Snapshot)
	v.log.setViewWarningSink(v.handleWarning)
	v.log.setViewErrorSink(v.handleError)
	if v.log.ttyProgress() {
		v.startRefreshLoop()
	}
	if !v.log.ttyProgress() && v.planText != "" {
		v.writeLines([]string{"  Plan: " + v.planText})
	}
}

// startRefreshLoop animates the live View independently of provisioning
// events. The goroutine never calls Azure or blocks on subprocesses; it only
// repaints the existing renderer state.
func (v *View) startRefreshLoop() {
	interval := v.log.refreshInterval()
	if interval <= 0 {
		return
	}
	stop := make(chan struct{})
	done := make(chan struct{})
	v.mu.Lock()
	v.refreshStop = stop
	v.refreshDone = done
	v.mu.Unlock()
	go func() {
		ticker := time.NewTicker(interval)
		defer ticker.Stop()
		defer close(done)
		for {
			select {
			case <-stop:
				return
			case <-ticker.C:
				v.refreshTick()
			}
		}
	}()
}

func (v *View) stopRefreshLoop() {
	v.mu.Lock()
	stop := v.refreshStop
	done := v.refreshDone
	v.refreshStop = nil
	v.refreshDone = nil
	v.mu.Unlock()
	if stop != nil {
		close(stop)
		<-done
	}
}

func (v *View) refreshTick() {
	v.mu.Lock()
	if v.state != ViewRunning {
		v.mu.Unlock()
		return
	}
	active := false
	for _, phase := range v.phases {
		if phase.state == ViewRunning {
			active = true
			break
		}
	}
	if !active {
		v.mu.Unlock()
		return
	}
	v.frame++
	v.mu.Unlock()
	v.log.RefreshView()
}

func (v *View) headerLines() []string {
	v.mu.Lock()
	title := v.title
	fields := append([]ViewField{}, v.fields...)
	fullLog := v.logPath
	verbose := v.log.Verbose()
	v.mu.Unlock()
	lines := []string{title}
	for _, field := range fields {
		if field.Label == "" {
			lines = append(lines, "  "+field.Value)
			continue
		}
		lines = append(lines, fmt.Sprintf("  %-13s %s", field.Label+":", field.Value))
	}
	conciseLog := v.conciseLogPath(fullLog)
	if fullLog == "" {
		conciseLog = "unavailable (run logging disabled)"
	}
	lines = append(lines, fmt.Sprintf("  %-13s %s", "Log:", conciseLog))
	if verbose && fullLog != "" && conciseLog != fullLog {
		lines = append(lines, fmt.Sprintf("  %-13s %s", "Log (full):", fullLog))
	}
	return lines
}

func (v *View) conciseLogPath(full string) string {
	if full == "" {
		return ""
	}
	if !filepath.IsAbs(full) {
		return full
	}
	root := v.log.opts.Root
	if root == "" {
		return full
	}
	rel, err := filepath.Rel(root, full)
	if err != nil || rel == "." || strings.HasPrefix(rel, "..") {
		return full
	}
	return filepath.ToSlash(rel)
}

// BeginPhase marks a phase running and records its initial active operation.
func (v *View) BeginPhase(id, detail string) {
	v.mu.Lock()
	phase := v.byID[id]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	if phase.state == ViewRunning {
		if detail != "" {
			phase.detail = detail
			phase.stage = detail
			phase.stageStart = v.log.now()
		}
		v.mu.Unlock()
		v.log.RefreshView()
		return
	}
	now := v.log.now()
	phase.state = ViewRunning
	phase.started = now
	phase.stageStart = now
	phase.detail = detail
	phase.stage = detail
	phase.finished = time.Time{}
	phase.notes = nil
	title := phase.spec.Title
	v.mu.Unlock()
	if v.log.Verbose() {
		v.log.Record("view", fmt.Sprintf("[phase running] %s — %s", title, detail))
	}
	if !v.log.ttyProgress() {
		v.writeLines([]string{fmt.Sprintf("[running] %s", title)})
		if detail != "" {
			v.writeLines([]string{"  " + detail})
		}
	}
	v.log.RefreshView()
}

// UpdatePhase updates the active stage text within a running phase.
func (v *View) UpdatePhase(id, detail string) {
	if detail == "" {
		return
	}
	v.mu.Lock()
	phase := v.byID[id]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	if phase.state == ViewPending {
		phase.state = ViewRunning
		phase.started = v.log.now()
	}
	changed := phase.stage != detail || phase.detail != detail
	if changed {
		phase.stage = detail
		phase.detail = detail
		phase.stageStart = v.log.now()
	}
	phase.verboseInfo = nil
	v.mu.Unlock()
	if changed && !v.log.ttyProgress() {
		v.writeLines([]string{"  " + detail})
	}
	v.log.RefreshView()
}

// SetPhaseOperations updates nested resource-operation rows under a phase.
func (v *View) SetPhaseOperations(id string, operations []string) {
	v.mu.Lock()
	phase := v.byID[id]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	if equalStrings(phase.notes, operations) {
		v.mu.Unlock()
		return
	}
	phase.notes = append([]string{}, operations...)
	v.mu.Unlock()
	if !v.log.ttyProgress() && len(operations) > 0 {
		for _, op := range operations {
			v.writeLines([]string{"    " + op})
		}
	}
	v.log.RefreshView()
}

func equalStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// WaitPhase refreshes elapsed output for a running phase. In non-TTY mode a
// line is appended only when due is true.
func (v *View) WaitPhase(id, detail string, due bool) {
	v.mu.Lock()
	phase := v.byID[id]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	if detail != "" && phase.detail != detail {
		phase.detail = detail
		phase.stage = detail
		phase.stageStart = v.log.now()
	}
	title := phase.spec.Title
	elapsed := v.log.now().Sub(phase.started)
	phaseDetail := phase.detail
	v.mu.Unlock()
	if !v.log.ttyProgress() && due {
		label := phaseDetail
		if label == "" {
			label = title
		}
		line := fmt.Sprintf("  waiting: %s (%s)", label, formatViewDuration(elapsed))
		v.writeLines([]string{line})
	}
	v.log.RefreshView()
}

// FinishPhase marks a phase succeeded.
func (v *View) FinishPhase(id, detail string) {
	v.finishPhase(id, ViewDone, detail)
}

// SkipPhase marks a phase skipped (cache hit or otherwise).
func (v *View) SkipPhase(id, reason string) {
	v.finishPhase(id, ViewSkipped, reason)
}

// WarnPhase marks a phase completed with a warning.
func (v *View) WarnPhase(id, reason string) {
	v.finishPhase(id, ViewWarning, reason)
}

// FailPhase marks a phase failed without abandoning the whole view yet.
func (v *View) FailPhase(id, reason string) {
	v.finishPhase(id, ViewFailed, reason)
}

func (v *View) finishPhase(id string, state ViewState, detail string) {
	v.mu.Lock()
	phase := v.byID[id]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	now := v.log.now()
	if phase.started.IsZero() {
		phase.started = now
	}
	if phase.finished.IsZero() {
		phase.finished = now
	}
	phase.state = state
	if state == ViewSkipped {
		phase.skipReason = detail
		phase.detail = detail
	} else if state == ViewDone {
		phase.detail = detail
		phase.stage = ""
	} else if detail != "" {
		phase.detail = detail
	}
	if state == ViewFailed && v.failure == nil {
		v.failure = &ViewFailure{
			PhaseID:    id,
			PhaseTitle: phase.spec.Title,
			Reason:     detail,
		}
	}
	title := phase.spec.Title
	elapsed := now.Sub(phase.started)
	scopeState := detail
	if state == ViewSkipped {
		scopeState = formatSkipReason(detail)
	}
	v.mu.Unlock()
	if !v.log.ttyProgress() {
		line := fmt.Sprintf("[%s] %s", state, title)
		if scopeState != "" {
			line += " — " + scopeState
		}
		line += " (" + formatViewDuration(elapsed) + ")"
		v.writeLines([]string{line})
	}
	v.log.RefreshView()
}

func formatSkipReason(reason string) string {
	if reason == "" {
		return ""
	}
	if reason == "cache-hit" {
		return "[cache-hit]"
	}
	return reason
}

// PhaseState reports the current state of a phase.
func (v *View) PhaseState(id string) ViewState {
	v.mu.Lock()
	defer v.mu.Unlock()
	if phase := v.byID[id]; phase != nil {
		return phase.state
	}
	return ""
}

// AddVerboseContext attaches additional context lines shown in verbose mode.
func (v *View) AddVerboseContext(id, line string) {
	if line == "" {
		return
	}
	v.log.Detail(line)
	v.mu.Lock()
	if phase := v.byID[id]; phase != nil {
		phase.verboseInfo = append(phase.verboseInfo, line)
	}
	v.mu.Unlock()
}

// SetOutputs sets concise, verified deployment output lines for the summary.
func (v *View) SetOutputs(lines []string) {
	v.mu.Lock()
	v.outputs = append([]string{}, lines...)
	v.outputsState = ViewOutputsVerified
	v.mu.Unlock()
}

// SetUnverifiedOutputs records partial/existing outputs without presenting them
// as proof that provisioning succeeded. They are retained in the run log and
// shown only in verbose output.
func (v *View) SetUnverifiedOutputs(state ViewOutputState, lines []string) {
	if state == "" || state == ViewOutputsVerified {
		state = ViewOutputsUnverified
	}
	v.mu.Lock()
	v.outputs = append([]string{}, lines...)
	v.outputsState = state
	v.mu.Unlock()
	for _, line := range lines {
		if strings.TrimSpace(line) != "" {
			v.log.Record("outputs", line)
		}
	}
}

// SetFailure records structured failure details for the final summary.
func (v *View) SetFailure(failure ViewFailure) {
	v.mu.Lock()
	clone := failure
	v.failure = &clone
	v.mu.Unlock()
}

// HasFailure reports whether a failure has already been recorded.
func (v *View) HasFailure() bool {
	v.mu.Lock()
	defer v.mu.Unlock()
	return v.failure != nil
}

// AddFailureDetail appends one context/detail line to the recorded failure.
func (v *View) AddFailureDetail(line string) {
	line = strings.TrimSpace(line)
	if line == "" {
		return
	}
	v.mu.Lock()
	if v.failure == nil {
		v.failure = &ViewFailure{}
	}
	v.failure.Details = append(v.failure.Details, line)
	v.mu.Unlock()
}

// AddFailureContext appends verbose/log-only context to the recorded failure.
func (v *View) AddFailureContext(line string) {
	line = strings.TrimSpace(line)
	if line == "" {
		return
	}
	v.mu.Lock()
	if v.failure == nil {
		v.failure = &ViewFailure{}
	}
	v.failure.Context = append(v.failure.Context, line)
	v.mu.Unlock()
}

// Finish commits the view and prints the final summary and optional failure
// block. Pending phases become not-run on failure.
func (v *View) Finish(exitCode int) {
	v.mu.Lock()
	if v.finishCalled {
		v.mu.Unlock()
		return
	}
	v.finishCalled = true
	now := v.log.now()
	v.finished = now
	if exitCode == 0 {
		v.state = ViewDone
	} else {
		v.state = ViewFailed
	}
	var newlyNotRun []string
	for _, phase := range v.phases {
		if phase.state == ViewPending {
			phase.state = ViewNotRun
			newlyNotRun = append(newlyNotRun, phase.spec.Title)
		}
	}
	elapsed := now.Sub(v.started)
	state := v.state
	fallbackFailure := phaseFailureFromPhases(v.phases)
	if v.failure == nil && state == ViewFailed {
		v.failure = fallbackFailure
	}
	var failureToLog *ViewFailure
	if state == ViewFailed && v.failure != nil {
		clone := *v.failure
		failureToLog = &clone
	}
	v.mu.Unlock()

	tty := v.log.ttyProgress()
	v.stopRefreshLoop()
	v.log.setViewWarningSink(nil)
	v.log.FinishView()
	if failureToLog != nil {
		v.recordFailureDiagnostics(failureToLog)
	}
	if !tty && len(newlyNotRun) > 0 {
		var lines []string
		for _, title := range newlyNotRun {
			lines = append(lines, "[not-run] "+title)
		}
		v.writeLines(lines)
	}
	v.writeLines(v.summaryLines(state, elapsed, exitCode))
}

func phaseFailureFromPhases(phases []*viewPhase) *ViewFailure {
	for _, phase := range phases {
		if phase.state == ViewFailed {
			return &ViewFailure{PhaseID: phase.spec.ID, PhaseTitle: phase.spec.Title, Reason: phase.detail}
		}
	}
	return nil
}

func (v *View) recordFailureDiagnostics(failure *ViewFailure) {
	if failure == nil {
		return
	}
	for _, detail := range failure.Details {
		if strings.TrimSpace(detail) != "" {
			v.log.Record("failure-detail", detail)
		}
	}
	for _, context := range failure.Context {
		if strings.TrimSpace(context) != "" {
			v.log.Record("failure-context", context)
		}
	}
	for _, diagnostic := range failure.Diagnostics {
		if strings.TrimSpace(diagnostic) != "" {
			v.log.Record("failure-diagnostics", diagnostic)
		}
	}
	for _, hint := range failure.Hints {
		if strings.TrimSpace(hint) != "" {
			v.log.Record("failure-hint", hint)
		}
	}
}

func (v *View) summaryLines(state ViewState, elapsed time.Duration, exitCode int) []string {
	v.mu.Lock()
	defer v.mu.Unlock()
	counts := map[ViewState]int{}
	for _, phase := range v.phases {
		counts[phase.state]++
	}
	if state == ViewDone {
		return v.successSummaryLinesLocked(counts, elapsed)
	}
	return v.failureSummaryLinesLocked(counts, elapsed, exitCode)
}

func (v *View) successSummaryLinesLocked(counts map[ViewState]int, elapsed time.Duration) []string {
	lines := []string{
		"Provisioning complete",
		successCountLine(counts),
		"  Elapsed: " + formatViewDuration(elapsed),
	}
	lines = append(lines, v.successPhaseListLinesLocked()...)
	lines = append(lines, v.successOutputLinesLocked()...)
	lines = append(lines, v.successLogLinesLocked()...)
	return lines
}

func successCountLine(counts map[ViewState]int) string {
	countLine := fmt.Sprintf("  Completed: %d  Skipped: %d  Failed: %d", counts[ViewDone], counts[ViewSkipped], counts[ViewFailed])
	if counts[ViewWarning] > 0 {
		countLine += fmt.Sprintf("  Warning: %d", counts[ViewWarning])
	}
	if counts[ViewNotRun] > 0 {
		countLine += fmt.Sprintf("  Not run: %d", counts[ViewNotRun])
	}
	return countLine
}

func (v *View) successPhaseListLinesLocked() []string {
	var notRun []string
	var skipped []string
	for _, phase := range v.phases {
		if phase.state == ViewNotRun {
			notRun = append(notRun, phase.spec.Title)
		}
		if phase.state == ViewSkipped {
			entry := phase.spec.Title
			if phase.skipReason != "" {
				entry += " (" + formatSkipReason(phase.skipReason) + ")"
			}
			skipped = append(skipped, entry)
		}
	}
	return successPhaseListOutput(skipped, notRun)
}

func successPhaseListOutput(skipped, notRun []string) []string {
	var lines []string
	if len(skipped) > 0 {
		lines = append(lines, "  Skipped phases: "+strings.Join(skipped, ", "))
	}
	if len(notRun) > 0 {
		lines = append(lines, "  Not run: "+strings.Join(notRun, ", "))
	}
	return lines
}

func (v *View) successOutputLinesLocked() []string {
	if len(v.outputs) == 0 {
		return nil
	}
	lines := []string{"  Outputs:"}
	for _, output := range v.outputs {
		lines = append(lines, "    "+output)
	}
	return lines
}

func (v *View) successLogLinesLocked() []string {
	if v.logPath == "" {
		return []string{"  Log: unavailable (run logging disabled or not initialized)"}
	}
	display := v.conciseLogPath(v.logPath)
	lines := []string{"  Log: " + display}
	if v.log.Verbose() && display != v.logPath {
		lines = append(lines, "  Full log: "+v.logPath)
	}
	return lines
}

func (v *View) failureSummaryLinesLocked(counts map[ViewState]int, elapsed time.Duration, exitCode int) []string {
	now := v.log.now()
	lines := []string{
		fmt.Sprintf("Provisioning failed (%s)", formatViewDuration(elapsed)),
		"",
	}
	causes := v.failureCausesOrFallbackLocked()
	shownActions := map[string]bool{}
	for i, cause := range causes {
		if i > 0 {
			lines = append(lines, "")
		}
		lines = append(lines, v.failureCauseLinesLocked(i, cause, now, shownActions)...)
	}
	lines = append(lines, v.failureExtraLinesLocked(len(causes))...)
	lines = append(lines, v.failureOutputLinesLocked()...)
	lines = append(lines, "", "Summary:")
	lines = append(lines, v.failureCountLinesLocked(counts, now)...)
	lines = append(lines, v.failureLogLinesLocked(exitCode)...)
	return lines
}

func (v *View) failureCausesOrFallbackLocked() []ViewFailureCause {
	causes := v.effectiveFailureCausesLocked()
	if len(causes) == 0 {
		return []ViewFailureCause{{Title: unknownRootCauseTitle}}
	}
	return causes
}

func (v *View) failureCauseLinesLocked(index int, cause ViewFailureCause, now time.Time, shownActions map[string]bool) []string {
	lines := []string{
		fmt.Sprintf("%s %s", v.markerLocked(ViewFailed, now), failureCauseTitle(cause)),
		"",
	}
	fields := v.failureCauseFieldsLocked(index, cause)
	lines = append(lines, fields...)
	hasContext := len(fields) > 0
	if path := failureCauseTemplatePath(cause); path != "" {
		lines = append(lines, "  Template path: "+path)
		hasContext = true
	}
	if explanation := strings.TrimSpace(cause.Explanation); explanation != "" {
		if hasContext {
			lines = append(lines, "")
		}
		lines = append(lines, "  "+explanation)
	}
	if action := v.failureCauseActionLocked(index, cause); action != "" && !shownActions[action] {
		shownActions[action] = true
		lines = append(lines, "", "Recommended action:", "  "+action)
	}
	return lines
}

func failureCauseTitle(cause ViewFailureCause) string {
	title := strings.TrimSpace(cause.Title)
	if title == "" {
		title = strings.TrimSpace(cause.Code)
	}
	if title == "" {
		return "Provisioning failed"
	}
	return title
}

func (v *View) failureCauseFieldsLocked(index int, cause ViewFailureCause) []string {
	var fields []string
	if index == 0 && v.failure != nil {
		if phase := strings.TrimSpace(v.failure.PhaseTitle); phase != "" {
			fields = append(fields, failureField("Phase:", phase))
		}
	}
	if resource := failureCauseResource(cause); resource != "" {
		fields = append(fields, failureField("Resource:", resource))
	}
	if code := strings.TrimSpace(cause.Code); code != "" {
		fields = append(fields, failureField("Code:", code))
	}
	if status := strings.TrimSpace(cause.Status); status != "" {
		fields = append(fields, failureField("Status:", status))
	}
	return fields
}

func failureCauseResource(cause ViewFailureCause) string {
	if resource := strings.TrimSpace(cause.Resource); resource != "" {
		return resource
	}
	return strings.TrimSpace(cause.ResourceType)
}

func failureCauseTemplatePath(cause ViewFailureCause) string {
	path := strings.TrimSpace(cause.Path)
	if path == "" && cause.Line == 0 && cause.Column == 0 {
		return ""
	}
	if path == "" {
		path = "<template>"
	}
	if cause.Line > 0 || cause.Column > 0 {
		path += fmt.Sprintf(" (line %d, column %d)", cause.Line, cause.Column)
	}
	return path
}

func (v *View) failureCauseActionLocked(index int, cause ViewFailureCause) string {
	action := strings.TrimSpace(cause.Action)
	if action != "" || index != 0 || v.failure == nil {
		return action
	}
	action = strings.TrimSpace(v.failure.Action)
	if action == "" {
		action = strings.TrimSpace(v.failure.NextStep)
	}
	return action
}

func (v *View) failureExtraLinesLocked(causeCount int) []string {
	if v.failure == nil {
		return nil
	}
	var lines []string
	lines = append(lines, failureRetryLines(v.failure.RetryCommand, causeCount)...)
	if len(v.failure.Details) > 0 {
		lines = append(lines, "", "Details:")
		for _, detail := range v.failure.Details {
			if detail = strings.TrimSpace(detail); detail != "" {
				lines = append(lines, "  "+detail)
			}
		}
	}
	if !v.log.Verbose() {
		return lines
	}
	lines = append(lines, failureVerboseSection("Context:", v.failure.Context)...)
	lines = append(lines, failureVerboseSection("Diagnostics:", v.failure.Diagnostics)...)
	lines = append(lines, failureVerboseSection("Investigate:", v.failure.Hints)...)
	return lines
}

func failureRetryLines(command string, causeCount int) []string {
	command = strings.TrimSpace(command)
	if command == "" {
		return nil
	}
	if causeCount == 1 {
		return []string{"", "  " + command}
	}
	if causeCount > 1 {
		return []string{"", "Retry after resolving the cause(s):", "  " + command}
	}
	return nil
}

func failureVerboseSection(title string, values []string) []string {
	if len(values) == 0 {
		return nil
	}
	lines := []string{"", title}
	for _, value := range values {
		if strings.TrimSpace(value) != "" {
			lines = append(lines, "  "+value)
		}
	}
	return lines
}

func (v *View) failureOutputLinesLocked() []string {
	if !v.log.Verbose() || len(v.outputs) == 0 {
		return nil
	}
	label := "Unverified outputs (not proof of success):"
	switch v.outputsState {
	case ViewOutputsExisting:
		label = "Existing resource references (not re-verified):"
	case ViewOutputsUnavailable:
		label = "Outputs unavailable:"
	}
	lines := []string{"", label}
	for _, output := range v.outputs {
		lines = append(lines, "  "+output)
	}
	return lines
}

func (v *View) failureCountLinesLocked(counts map[ViewState]int, now time.Time) []string {
	lines := []string{
		fmt.Sprintf("  %s %d completed", v.markerLocked(ViewDone, now), counts[ViewDone]),
	}
	if counts[ViewFailed] > 0 || counts[ViewDone] == 0 {
		lines = append(lines, fmt.Sprintf("  %s %d failed", v.markerLocked(ViewFailed, now), counts[ViewFailed]))
	}
	if counts[ViewSkipped] > 0 {
		lines = append(lines, fmt.Sprintf("  %s %d skipped", v.markerLocked(ViewSkipped, now), counts[ViewSkipped]))
	}
	if counts[ViewWarning] > 0 {
		lines = append(lines, fmt.Sprintf("  %s %d warning(s)", v.markerLocked(ViewWarning, now), counts[ViewWarning]))
	}
	if counts[ViewNotRun] > 0 {
		lines = append(lines, fmt.Sprintf("  %s %d not run", v.markerLocked(ViewNotRun, now), counts[ViewNotRun]))
	}
	return lines
}

func (v *View) failureLogLinesLocked(exitCode int) []string {
	path := v.conciseLogPath(v.logPath)
	if v.logPath == "" {
		path = "unavailable (run logging disabled or not initialized)"
	}
	exit := exitCode
	if exit == 0 {
		exit = 1
	}
	return []string{"", "Log: " + path, "Exit code: " + strconv.Itoa(exit)}
}

func failureField(label, value string) string {
	return fmt.Sprintf("  %-10s %s", label, value)
}

func (v *View) effectiveFailureCausesLocked() []ViewFailureCause {
	if v.failure == nil {
		return []ViewFailureCause{{
			Title:       unknownRootCauseTitle,
			Explanation: "No structured failure details were recorded.",
		}}
	}
	if len(v.failure.Causes) > 0 {
		return append([]ViewFailureCause{}, v.failure.Causes...)
	}
	cause := ViewFailureCause{
		Title:        firstNonEmptyString(v.failure.Title, v.failure.Reason),
		Code:         v.failure.Code,
		Message:      v.failure.Message,
		Status:       v.failure.Status,
		Resource:     v.failure.Resource,
		ResourceType: v.failure.ResourceType,
		Explanation:  v.failure.Explanation,
		Action:       firstNonEmptyString(v.failure.Action, v.failure.NextStep),
	}
	if cause.Explanation == "" && cause.Message != "" {
		cause.Explanation = cause.Message
	}
	if cause.Title == "" || cause.Title == "Provisioning failed" {
		cause.Title = unknownRootCauseTitle
		if cause.Explanation == "" {
			cause.Explanation = "No structured failure details were recorded."
		}
	}
	return []ViewFailureCause{cause}
}

func firstNonEmptyString(values ...string) string {
	for _, value := range values {
		if trimmed := strings.TrimSpace(value); trimmed != "" {
			return trimmed
		}
	}
	return ""
}

func (v *View) liveLines() []string {
	v.mu.Lock()
	defer v.mu.Unlock()
	now := v.log.now()
	var lines []string
	for _, phase := range v.phases {
		lines = append(lines, v.renderPhaseLinesLocked(phase, now)...)
	}
	maxRows := v.log.Height() - 1
	if maxRows >= 4 && len(lines) > maxRows {
		remaining := len(lines) - (maxRows - 1)
		lines = append(lines[:maxRows-1], fmt.Sprintf("  … %d more row(s)", remaining))
	}
	return lines
}

// Snapshot returns the current rendered live board lines (useful for fixtures
// and tests).
func (v *View) Snapshot() []string { return v.liveLines() }

func (v *View) renderPhaseLinesLocked(phase *viewPhase, now time.Time) []string {
	return v.renderPhaseLinesWithOperationsLocked(phase, now)
}

func (v *View) markerLocked(state ViewState, _ time.Time) string {
	if state == ViewRunning {
		if v.log.opts.Unicode {
			frames := []rune("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")
			index := v.frame % len(frames)
			if index < 0 {
				index = -index
			}
			return string(frames[index])
		}
		frames := []string{"|", "/", "-", "\\"}
		index := v.frame % len(frames)
		if index < 0 {
			index = -index
		}
		return frames[index]
	}
	if !v.log.opts.Unicode {
		switch state {
		case ViewPending:
			return "o"
		case ViewDone:
			return "+"
		case ViewSkipped:
			return "-"
		case ViewWarning:
			return "!"
		case ViewFailed:
			return "x"
		case ViewCanceled:
			return "~"
		case ViewNotRun:
			return "."
		}
	}
	switch state {
	case ViewPending:
		return "○"
	case ViewDone:
		return "✓"
	case ViewSkipped:
		return "–"
	case ViewWarning:
		return "⚠"
	case ViewFailed:
		return "✗"
	case ViewCanceled:
		return "⊘"
	case ViewNotRun:
		return "·"
	}
	return "•"
}

func (l *Logger) colorizeView(state ViewState, text string) string {
	if !l.opts.Color {
		return text
	}
	code := ""
	switch state {
	case ViewPending, ViewNotRun:
		code = l.dim
	case ViewRunning:
		code = l.cyan
	case ViewDone:
		code = l.green
	case ViewSkipped:
		code = l.dim
	case ViewWarning:
		code = l.yellow
	case ViewFailed:
		code = l.red
	case ViewCanceled:
		code = l.magenta
	}
	if code == "" {
		return text
	}
	return code + text + l.reset
}

func formatViewDuration(d time.Duration) string {
	if d < 0 {
		d = 0
	}
	// View durations are displayed at whole-second granularity; the live
	// refresh loop repaints spinner frames between second boundaries. The
	// default clock is time.Now, whose monotonic reading is preserved by Sub.
	return d.Truncate(time.Second).String()
}

func truncateViewLine(line string, width int) string {
	if width <= 0 {
		return line
	}
	runes := []rune(line)
	if len(runes) <= width {
		return line
	}
	if width <= 3 {
		return string(runes[:width])
	}
	return string(runes[:width-3]) + "..."
}

func wrapViewLine(line string, width int) []string {
	if width <= 0 || fitsViewWidth(line, width) {
		return []string{line}
	}
	firstPrefix, contPrefix := viewWrapPrefixes(line, width)
	words := strings.Fields(strings.TrimLeft(line, " "))
	if len(words) == 0 {
		return []string{truncateViewLine(line, width)}
	}
	result := wrapWordsIntoLines(words, firstPrefix, contPrefix, width)
	if len(result) == 0 {
		result = append(result, truncateViewLine(line, width))
	}
	for i := range result {
		if !fitsViewWidth(result[i], width) {
			result[i] = truncateViewLine(result[i], width)
		}
	}
	return result
}

func fitsViewWidth(value string, width int) bool {
	return len([]rune(value)) <= width
}

func viewWrapPrefixes(line string, width int) (string, string) {
	leading := 0
	for leading < len(line) && line[leading] == ' ' {
		leading++
	}
	firstPrefix := line[:leading]
	contPrefix := firstPrefix + "  "
	if len([]rune(contPrefix)) >= width {
		contPrefix = firstPrefix
	}
	if len([]rune(firstPrefix)) >= width {
		firstPrefix = ""
		contPrefix = ""
	}
	return firstPrefix, contPrefix
}

func wrapWordsIntoLines(words []string, firstPrefix, contPrefix string, width int) []string {
	prefix := firstPrefix
	current := firstPrefix
	hasWord := false
	var result []string
	for _, word := range words {
		if hasWord && fitsViewWidth(current+" "+word, width) {
			current += " " + word
			continue
		}
		if hasWord {
			result = append(result, current)
			prefix = contPrefix
			current = prefix
			hasWord = false
		}
		result, current, hasWord = appendWrappedWord(result, current, contPrefix, word, width)
	}
	if hasWord || (current != "" && current != prefix) {
		result = append(result, current)
	}
	return result
}

func appendWrappedWord(result []string, current, contPrefix, word string, width int) ([]string, string, bool) {
	remaining := []rune(word)
	for len(remaining) > 0 {
		var capacity int
		result, current, capacity = ensureViewWrapCapacity(result, current, contPrefix, width)
		if len(remaining) <= capacity {
			return result, current + string(remaining), true
		}
		result = append(result, current+string(remaining[:capacity]))
		remaining = remaining[capacity:]
		current = contPrefix
	}
	return result, current, false
}

func ensureViewWrapCapacity(result []string, current, contPrefix string, width int) ([]string, string, int) {
	capacity := width - len([]rune(current))
	if capacity >= 1 {
		return result, current, capacity
	}
	if current != "" {
		result = append(result, current)
	}
	current = contPrefix
	capacity = width - len([]rune(current))
	if capacity < 1 {
		capacity = 1
	}
	return result, current, capacity
}

func isLogPathLine(line string) bool {
	trimmed := strings.TrimSpace(line)
	return strings.HasPrefix(trimmed, "Log:") || strings.HasPrefix(trimmed, "Full log:")
}

// writeLines prints permanent lines (header/summary) with word wrapping and
// records them in the run log.
func (v *View) writeLines(lines []string) {
	width := v.log.Width()
	v.log.mu.Lock()
	defer v.log.mu.Unlock()
	for _, raw := range lines {
		clean := Redact(raw)
		printed := []string{clean}
		if !isLogPathLine(clean) {
			printed = wrapViewLine(clean, width)
		}
		for _, line := range printed {
			v.log.writeConsole("%s\n", v.stylePermanentLine(line))
			v.log.appendRunLogLocked("view", stripViewANSI(line))
		}
	}
}

func (v *View) stylePermanentLine(line string) string {
	if !v.log.opts.Color || line == "" {
		return line
	}
	trimmed := strings.TrimSpace(line)
	failedMarker := v.markerLocked(ViewFailed, time.Time{})
	switch {
	case strings.HasPrefix(line, "Provisioning failed ("),
		strings.HasPrefix(line, failedMarker+" "):
		return v.log.colorizeView(ViewFailed, line)
	case strings.HasPrefix(trimmed, "Recommended action:"),
		strings.HasPrefix(trimmed, "Retry after resolving"):
		return v.log.yellow + line + v.log.reset
	case trimmed == "Summary:", trimmed == "Diagnostics:", trimmed == "Context:", trimmed == "Investigate:",
		trimmed == "Details:", strings.HasPrefix(trimmed, "Unverified outputs"),
		strings.HasPrefix(trimmed, "Existing resource references"):
		return v.log.bold + line + v.log.reset
	case strings.HasPrefix(trimmed, "[warning]"):
		return v.log.yellow + line + v.log.reset
	case strings.HasPrefix(trimmed, "Log:"), strings.HasPrefix(trimmed, "Full log:"):
		return v.log.dim + line + v.log.reset
	default:
		return line
	}
}

func stripViewANSI(line string) string {
	return viewANSIRE.ReplaceAllString(line, "")
}
