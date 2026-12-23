package log

import (
	"fmt"
	"strings"
	"time"
)

// viewOperation is one persistent lifecycle-tracked operation under a phase
// (or under another operation for nested Azure resource operations).
type viewOperation struct {
	id          string
	parentID    string
	description string
	detail      string
	state       ViewState
	started     time.Time
	finished    time.Time
	depth       int
	details     []string
	warnings    []string
	errorLines  []string
	children    []*viewOperation
}

func isTerminalViewState(state ViewState) bool {
	switch state {
	case ViewDone, ViewSkipped, ViewWarning, ViewFailed, ViewCanceled:
		return true
	default:
		return false
	}
}

// AddOperation declares a pending operation or returns the existing stable
// operation when called again with the same identity.
func (v *View) AddOperation(phaseID, parentID, id, description string) {
	v.mu.Lock()
	phase := v.byID[phaseID]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	op, created := v.ensureOperationLocked(phase, parentID, id, description)
	line := ""
	if created && op != nil && !v.log.ttyProgress() {
		line = v.operationIndent(op) + "[pending] " + op.description
	}
	v.mu.Unlock()
	if line != "" {
		v.writeLines([]string{line})
		v.log.Record("operation", line)
	}
	v.log.RefreshView()
}

// DeclareOperation registers an operation identity and description without
// emitting a pending line. Callers use it before immediately transitioning to
// another lifecycle state.
func (v *View) DeclareOperation(phaseID, parentID, id, description string) {
	v.mu.Lock()
	if phase := v.byID[phaseID]; phase != nil {
		v.ensureOperationLocked(phase, parentID, id, description)
	}
	v.mu.Unlock()
}

// StartOperation transitions an operation to running and records its start.
func (v *View) StartOperation(phaseID, parentID, id, description string) {
	v.mu.Lock()
	phase := v.byID[phaseID]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	op, _ := v.ensureOperationLocked(phase, parentID, id, description)
	if op == nil || isTerminalViewState(op.state) || op.state == ViewRunning {
		v.mu.Unlock()
		return
	}
	now := v.log.now()
	if description != "" {
		op.description = description
	}
	op.state = ViewRunning
	op.started = now
	op.finished = time.Time{}
	line := v.operationLogLine(phase, op, "running", now)
	nonTTY := ""
	if !v.log.ttyProgress() {
		nonTTY = v.operationIndent(op) + "[running] " + op.description
	}
	v.mu.Unlock()
	if nonTTY != "" {
		v.writeLines([]string{nonTTY})
	}
	v.log.Record("operation", line)
	v.log.RefreshView()
}

// UpdateOperation updates the active detail for an operation without changing
// its lifecycle state or start time.
func (v *View) UpdateOperation(phaseID, parentID, id, detail string) {
	if detail == "" {
		return
	}
	v.mu.Lock()
	phase := v.byID[phaseID]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	op := v.findOperationLocked(phase, id)
	if op == nil {
		v.mu.Unlock()
		return
	}
	if isTerminalViewState(op.state) || op.detail == detail {
		v.mu.Unlock()
		return
	}
	op.detail = detail
	var nonTTY string
	if !v.log.ttyProgress() {
		nonTTY = v.operationIndent(op) + "  " + detail
	}
	v.mu.Unlock()
	if nonTTY != "" {
		v.writeLines([]string{nonTTY})
	}
	v.log.Record("operation", fmt.Sprintf("%s/%s running detail: %s", phaseID, op.id, detail))
	v.log.RefreshView()
}

// SucceedOperation marks an operation successfully completed.
func (v *View) SucceedOperation(phaseID, parentID, id, detail string) {
	v.finishOperation(phaseID, parentID, id, ViewDone, detail)
}

// SkipOperation marks an operation skipped with a reason.
func (v *View) SkipOperation(phaseID, parentID, id, reason string) {
	v.finishOperation(phaseID, parentID, id, ViewSkipped, reason)
}

// WarnOperation marks an operation completed with a warning/detail.
func (v *View) WarnOperation(phaseID, parentID, id, detail string) {
	v.finishOperation(phaseID, parentID, id, ViewWarning, detail)
}

// FailOperation marks an operation failed with a reason.
func (v *View) FailOperation(phaseID, parentID, id, reason string) {
	v.finishOperation(phaseID, parentID, id, ViewFailed, reason)
}

// CancelOperation marks an operation canceled with a reason.
func (v *View) CancelOperation(phaseID, parentID, id, reason string) {
	v.finishOperation(phaseID, parentID, id, ViewCanceled, reason)
}

// WaitOperation emits a concise periodic waiting update for a running
// operation in non-TTY mode and refreshes TTY elapsed/spinner output.
func (v *View) WaitOperation(phaseID, id string, due bool) {
	v.mu.Lock()
	phase := v.byID[phaseID]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	op := v.findOperationLocked(phase, id)
	if op == nil {
		v.mu.Unlock()
		return
	}
	var line string
	if !v.log.ttyProgress() && due {
		now := v.log.now()
		elapsed := time.Duration(0)
		if !op.started.IsZero() {
			elapsed = now.Sub(op.started)
		}
		line = v.operationIndent(op) + "waiting: " + op.description
		if op.detail != "" {
			line += " — " + op.detail
		}
		line += " (" + formatViewDuration(elapsed) + ")"
	}
	v.mu.Unlock()
	if line != "" {
		v.writeLines([]string{line})
	}
	v.log.RefreshView()
}

func (v *View) finishOperation(phaseID, parentID, id string, state ViewState, detail string) {
	v.mu.Lock()
	phase := v.byID[phaseID]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	op, _ := v.ensureOperationLocked(phase, parentID, id, "")
	if op == nil || isTerminalViewState(op.state) {
		v.mu.Unlock()
		return
	}
	now := v.log.now()
	if op.started.IsZero() {
		op.started = now
	}
	if op.finished.IsZero() {
		op.finished = now
	}
	op.state = state
	op.detail = detail
	line := v.operationLogLine(phase, op, stateLabel(state), now)
	nonTTY := ""
	if !v.log.ttyProgress() {
		text := fmt.Sprintf("%s[%s] %s", v.operationIndent(op), stateLabel(state), op.description)
		if op.detail != "" {
			text += " — " + op.detail
		}
		text += " (" + formatViewDuration(op.finished.Sub(op.started)) + ")"
		nonTTY = text
	}
	v.mu.Unlock()
	if nonTTY != "" {
		v.writeLines([]string{nonTTY})
	}
	v.log.Record("operation", line)
	v.log.RefreshView()
}

// SetOperationDetails stores optional diagnostic details (full Azure names,
// types, identifiers) for verbose output and run-log history.
func (v *View) SetOperationDetails(phaseID, parentID, id string, details []string) {
	v.mu.Lock()
	phase := v.byID[phaseID]
	if phase == nil {
		v.mu.Unlock()
		return
	}
	op, _ := v.ensureOperationLocked(phase, parentID, id, "")
	if op == nil {
		v.mu.Unlock()
		return
	}
	copied := append([]string{}, details...)
	if equalStrings(op.details, copied) {
		v.mu.Unlock()
		return
	}
	op.details = copied
	var lines []string
	if !v.log.ttyProgress() && v.log.Verbose() {
		for _, detail := range copied {
			lines = append(lines, v.operationIndent(op)+"  "+detail)
		}
	}
	var record []string
	for _, detail := range copied {
		record = append(record, fmt.Sprintf("%s/%s detail: %s", phaseID, op.id, detail))
	}
	v.mu.Unlock()
	if len(lines) > 0 {
		v.writeLines(lines)
	}
	for _, line := range record {
		v.log.Record("operation-detail", line)
	}
	v.log.RefreshView()
}

// OperationState reports the current state of an operation.
func (v *View) OperationState(phaseID, id string) ViewState {
	v.mu.Lock()
	defer v.mu.Unlock()
	phase := v.byID[phaseID]
	if phase == nil {
		return ""
	}
	if op := v.findOperationLocked(phase, id); op != nil {
		return op.state
	}
	return ""
}

func (v *View) ensureOperationLocked(phase *viewPhase, parentID, id, description string) (*viewOperation, bool) {
	if id == "" {
		id = description
	}
	if existing := phase.opIndex[id]; existing != nil {
		if description != "" && existing.description == "" {
			existing.description = description
		}
		return existing, false
	}
	parent := (*viewOperation)(nil)
	if parentID != "" {
		parent = phase.opIndex[parentID]
	}
	depth := 1
	if parent != nil {
		depth = parent.depth + 1
	}
	op := &viewOperation{
		id:          id,
		parentID:    parentID,
		description: description,
		state:       ViewPending,
		depth:       depth,
	}
	phase.opIndex[id] = op
	if parent != nil {
		parent.children = append(parent.children, op)
	} else {
		phase.ops = append(phase.ops, op)
	}
	if phase.opIndex == nil {
		phase.opIndex = map[string]*viewOperation{id: op}
	}
	return op, true
}

func (v *View) findOperationLocked(phase *viewPhase, id string) *viewOperation {
	if phase.opIndex == nil {
		return nil
	}
	return phase.opIndex[id]
}

func (v *View) operationIndent(op *viewOperation) string {
	depth := op.depth
	if depth < 1 {
		depth = 1
	}
	return strings.Repeat("  ", depth)
}

// activeOperationLocked returns the most recently started running operation.
// Equal timestamps prefer the later traversal entry so nested children and
// subsequently started operations win.
func (v *View) activeOperationLocked() (*viewPhase, *viewOperation) {
	var bestPhase *viewPhase
	var best *viewOperation
	var bestStarted time.Time
	for _, phase := range v.phases {
		var walk func([]*viewOperation)
		walk = func(ops []*viewOperation) {
			for _, op := range ops {
				if op.state == ViewRunning && (best == nil || !op.started.Before(bestStarted)) {
					bestPhase = phase
					best = op
					bestStarted = op.started
				}
				walk(op.children)
			}
		}
		walk(phase.ops)
	}
	return bestPhase, best
}

// handleWarning records an active warning under the operation being
// performed. It returns false when no running operation exists so the caller
// can fall back to normal console warning output.
func (v *View) handleWarning(msg string) bool {
	return v.handleOperationMessage(msg, ViewWarning, "warning", "operation-warning")
}

// handleError records an active error under the operation being performed. It
// returns false when no running operation exists so the caller can fall back
// to normal console error output.
func (v *View) handleError(msg string) bool {
	return v.handleOperationMessage(msg, ViewFailed, "error", "operation-error")
}

func (v *View) handleOperationMessage(msg string, state ViewState, label, logKind string) bool {
	clean := strings.TrimSpace(Redact(msg))
	if clean == "" {
		return true
	}
	v.mu.Lock()
	phase, op := v.activeOperationLocked()
	if phase == nil || op == nil {
		v.mu.Unlock()
		return false
	}
	if state == ViewFailed {
		op.errorLines = append(op.errorLines, clean)
	} else {
		op.warnings = append(op.warnings, clean)
	}
	var nonTTY string
	if !v.log.ttyProgress() {
		nonTTY = fmt.Sprintf("%s  [%s] %s", v.operationIndent(op), label, clean)
	}
	phaseID, opID := phase.spec.ID, op.id
	v.mu.Unlock()
	if nonTTY != "" {
		v.writeLines([]string{nonTTY})
	}
	v.log.Record(logKind, fmt.Sprintf("%s/%s %s: %s", phaseID, opID, label, clean))
	v.log.RefreshView()
	return true
}

func stateLabel(state ViewState) string {
	switch state {
	case ViewDone:
		return "succeeded"
	case ViewSkipped:
		return "skipped"
	case ViewWarning:
		return "warning"
	case ViewFailed:
		return "failed"
	case ViewCanceled:
		return "canceled"
	case ViewRunning:
		return "running"
	default:
		return string(state)
	}
}

func (v *View) operationLogLine(phase *viewPhase, op *viewOperation, state string, now time.Time) string {
	elapsed := time.Duration(0)
	if !op.started.IsZero() {
		end := now
		if !op.finished.IsZero() {
			end = op.finished
		}
		elapsed = end.Sub(op.started)
	}
	line := fmt.Sprintf(
		"%s / %s [%s] %s (%s)",
		phase.spec.Title, op.id, state, op.description, formatViewDuration(elapsed),
	)
	if op.detail != "" {
		line += " — " + op.detail
	}
	return line
}

func renderPhaseDoneSummary(phase *viewPhase) string {
	total := 0
	counts := map[ViewState]int{}
	var walk func([]*viewOperation)
	walk = func(ops []*viewOperation) {
		for _, op := range ops {
			total++
			counts[op.state]++
			walk(op.children)
		}
	}
	walk(phase.ops)
	if total == 0 {
		return ""
	}
	order := []ViewState{ViewDone, ViewSkipped, ViewWarning, ViewFailed, ViewCanceled, ViewRunning, ViewPending}
	var parts []string
	for _, state := range order {
		if counts[state] > 0 {
			parts = append(parts, fmt.Sprintf("%d %s", counts[state], stateLabel(state)))
		}
	}
	return fmt.Sprintf("%d operation(s): %s", total, strings.Join(parts, ", "))
}

func (v *View) renderOperationLinesLocked(op *viewOperation, now time.Time, width int, includeDetails bool) []string {
	// Phase rows use two-space indentation; operation levels nest beneath them.
	indent := strings.Repeat("  ", op.depth+1)
	marker := v.markerLocked(op.state, now)
	text := fmt.Sprintf("%s%s %s", indent, marker, op.description)
	if op.detail != "" {
		text += " — " + Redact(op.detail)
	}
	switch {
	case op.state == ViewRunning:
		if !op.started.IsZero() {
			text += " (" + formatViewDuration(now.Sub(op.started)) + ")"
		}
	case isTerminalViewState(op.state) && !op.started.IsZero():
		end := op.finished
		if end.IsZero() {
			end = now
		}
		text += " (" + formatViewDuration(end.Sub(op.started)) + ")"
	}
	lines := []string{v.log.colorizeView(op.state, truncateViewLine(Redact(text), width))}
	for _, warning := range op.warnings {
		warningLine := fmt.Sprintf("%s  %s %s", indent, v.markerLocked(ViewWarning, now), Redact(warning))
		lines = append(lines, v.log.colorizeView(ViewWarning, truncateViewLine(warningLine, width)))
	}
	for _, message := range op.errorLines {
		errorLine := fmt.Sprintf("%s  %s %s", indent, v.markerLocked(ViewFailed, now), Redact(message))
		lines = append(lines, v.log.colorizeView(ViewFailed, truncateViewLine(errorLine, width)))
	}
	if includeDetails {
		for _, detail := range op.details {
			line := fmt.Sprintf("%s  %s", indent, Redact(detail))
			lines = append(lines, v.log.colorizeView(op.state, truncateViewLine(line, width)))
		}
	}
	for _, child := range op.children {
		lines = append(lines, v.renderOperationLinesLocked(child, now, width, includeDetails)...)
	}
	return lines
}

func (v *View) renderPhaseLinesWithOperationsLocked(phase *viewPhase, now time.Time) []string {
	width := v.log.Width()
	plain := v.phaseStatusLineLocked(phase, now)
	lines := []string{v.log.colorizeView(phase.state, truncateViewLine(Redact(plain), width))}
	if shouldShowPhaseOperations(phase.state, v.log.Verbose()) && len(phase.ops) > 0 {
		for _, op := range phase.ops {
			lines = append(lines, v.renderOperationLinesLocked(op, now, width, v.log.Verbose())...)
		}
		return lines
	}
	return append(lines, v.renderLegacyPhaseStageLocked(phase, now, width)...)
}

func (v *View) phaseStatusLineLocked(phase *viewPhase, now time.Time) string {
	marker := v.markerLocked(phase.state, now)
	title := phase.spec.Title
	switch phase.state {
	case ViewPending:
		return fmt.Sprintf("  %s %s", marker, title)
	case ViewRunning:
		return v.runningPhaseLineLocked(phase, now, marker, title)
	case ViewDone:
		return v.donePhaseLineLocked(phase, marker, title)
	case ViewSkipped:
		return v.skippedPhaseLineLocked(phase, marker, title)
	case ViewWarning:
		return v.warningPhaseLineLocked(phase, now, marker, title)
	case ViewFailed:
		return v.failedPhaseLineLocked(phase, now, marker, title)
	case ViewCanceled:
		return v.canceledPhaseLineLocked(phase, marker, title)
	case ViewNotRun:
		return fmt.Sprintf("  %s %s — not run", marker, title)
	default:
		return ""
	}
}

func (v *View) runningPhaseLineLocked(phase *viewPhase, now time.Time, marker, title string) string {
	return fmt.Sprintf("  %s %s (%s)", marker, title, formatViewDuration(now.Sub(phase.started)))
}

func (v *View) donePhaseLineLocked(phase *viewPhase, marker, title string) string {
	line := fmt.Sprintf("  %s %s (%s)", marker, title, formatViewDuration(phase.finished.Sub(phase.started)))
	detail := phase.detail
	if detail == "completed" {
		detail = ""
	}
	summary := renderPhaseDoneSummary(phase)
	return appendPhaseDetails(line, detail, summary)
}

func appendPhaseDetails(line, detail, summary string) string {
	switch {
	case detail != "" && summary != "":
		return line + " — " + detail + " · " + summary
	case detail != "":
		return line + " — " + detail
	case summary != "":
		return line + " — " + summary
	default:
		return line
	}
}

func (v *View) skippedPhaseLineLocked(phase *viewPhase, marker, title string) string {
	line := fmt.Sprintf("  %s %s — skipped", marker, title)
	if phase.skipReason != "" {
		line += " " + formatSkipReason(phase.skipReason)
	}
	return line
}

func (v *View) warningPhaseLineLocked(phase *viewPhase, now time.Time, marker, title string) string {
	line := fmt.Sprintf("  %s %s — warning", marker, title)
	if phase.detail != "" {
		line += " — " + phase.detail
	}
	return line + " (" + formatViewDuration(phase.finished.Sub(phase.started)) + ")"
}

func (v *View) failedPhaseLineLocked(phase *viewPhase, now time.Time, marker, title string) string {
	line := fmt.Sprintf("  %s %s — failed", marker, title)
	if len(phase.ops) == 0 && phase.detail != "" {
		line += " — " + phase.detail
	}
	if !phase.finished.IsZero() {
		line += " (" + formatViewDuration(phase.finished.Sub(phase.started)) + ")"
	}
	return line
}

func (v *View) canceledPhaseLineLocked(phase *viewPhase, marker, title string) string {
	line := fmt.Sprintf("  %s %s — canceled", marker, title)
	if phase.detail != "" {
		line += " — " + phase.detail
	}
	return line
}

func shouldShowPhaseOperations(state ViewState, verbose bool) bool {
	switch state {
	case ViewRunning, ViewFailed, ViewWarning, ViewCanceled:
		return true
	case ViewDone:
		return verbose
	default:
		return false
	}
}

func (v *View) renderLegacyPhaseStageLocked(phase *viewPhase, now time.Time, width int) []string {
	if phase.state != ViewRunning {
		return nil
	}
	stageIndent := "      "
	stage := Redact(phase.stage)
	if stage == "" {
		stage = Redact(phase.detail)
	}
	var lines []string
	if stage != "" {
		stageElapsed := now.Sub(phase.stageStart)
		stageLine := fmt.Sprintf("%s%s %s (%s)", stageIndent, v.markerLocked(ViewRunning, now), stage, formatViewDuration(stageElapsed))
		lines = append(lines, v.log.colorizeView(ViewRunning, truncateViewLine(Redact(stageLine), width)))
	}
	notes := phase.notes
	if len(notes) > 4 {
		notes = notes[len(notes)-4:]
	}
	for _, note := range notes {
		lines = append(lines, v.renderPhaseNoteLine(phase, note, stageIndent, width))
	}
	return lines
}

func (v *View) renderPhaseNoteLine(phase *viewPhase, note, indent string, width int) string {
	prefix := "·"
	if !v.log.opts.Unicode {
		prefix = "-"
	}
	opLine := fmt.Sprintf("%s%s %s", indent, prefix, Redact(note))
	return v.log.colorizeView(ViewPending, truncateViewLine(opLine, width))
}
