package log

import (
	"fmt"
	"math"
	"strings"
	"time"
)

type progressKind int

const (
	progressSteps progressKind = iota
	progressWait
)

type bucketEntry struct {
	child   *Progress
	weight  float64
	ended   bool
	fixed   float64
	failed  bool
	skipped bool
}

// Progress tracks one progress block (a bar) or wait row. Child progress blocks
// propagate their fraction to ancestor bars without ever inventing completion.
type Progress struct {
	log         *Logger
	parent      *Progress
	propParent  *Progress
	kind        progressKind
	description string
	total       int
	completed   int
	skipped     int
	failed      int
	skipReason  string
	start       time.Time
	depth       int
	ended       bool
	propFailed  bool
	bucket      []*bucketEntry
}

// Advance marks one step complete. Work owned by a child bar should not also be
// advanced manually.
func (p *Progress) Advance() {
	if p == nil {
		return
	}
	p.log.mu.Lock()
	defer p.log.mu.Unlock()
	if p.kind == progressWait || p.ended {
		return
	}
	if p.resolved() >= p.total {
		return
	}
	p.completed++
	p.bucket = nil
	p.afterChangeLocked()
	p.log.redrawLiveLocked()
}

// Skip marks the current step skipped (for example a cache hit) and advances
// the bar to the next step. An optional reason is shown on the row.
func (p *Progress) Skip(reason ...string) {
	if p == nil {
		return
	}
	p.log.mu.Lock()
	defer p.log.mu.Unlock()
	if p.kind == progressWait || p.ended {
		return
	}
	if p.resolved() >= p.total {
		return
	}
	p.skipped++
	if len(reason) > 0 && reason[0] != "" {
		p.skipReason = reason[0]
	}
	p.bucket = nil
	p.afterChangeLocked()
	p.log.redrawLiveLocked()
}

// SkipAll marks all remaining steps of this progress block skipped (used for
// cache hits where no child bars should be created).
func (p *Progress) SkipAll(reason ...string) {
	if p == nil {
		return
	}
	p.log.mu.Lock()
	defer p.log.mu.Unlock()
	if p.kind == progressWait || p.ended {
		return
	}
	if remaining := p.total - p.resolved(); remaining > 0 {
		p.skipped += remaining
	}
	if len(reason) > 0 && reason[0] != "" {
		p.skipReason = reason[0]
	}
	p.bucket = nil
	p.afterChangeLocked()
	p.log.redrawLiveLocked()
}

// Fail records a failure without advancing the bar. The failure propagates to
// ancestors so their summaries report the failed step.
func (p *Progress) Fail() {
	if p == nil {
		return
	}
	p.log.mu.Lock()
	defer p.log.mu.Unlock()
	p.propagateFailureLocked()
	p.log.redrawLiveLocked()
}

func (p *Progress) propagateFailureLocked() {
	if p.kind == progressWait || p.propFailed {
		return
	}
	if p.resolved() < p.total {
		p.failed++
	}
	p.propFailed = true
	if p.propParent != nil {
		p.propParent.propagateFailureLocked()
	}
}

// Update replaces the row description (used for waits and long-lived steps).
func (p *Progress) Update(description string) {
	if p == nil || description == "" {
		return
	}
	p.log.mu.Lock()
	defer p.log.mu.Unlock()
	p.description = description
	p.log.redrawLiveLocked()
}

// Fraction returns the current bar fraction in [0, 1].
func (p *Progress) Fraction() float64 {
	if p == nil {
		return 0
	}
	p.log.mu.Lock()
	defer p.log.mu.Unlock()
	return p.fractionLocked()
}

// NotRun returns the number of steps that were not executed.
func (p *Progress) NotRun() int {
	if p == nil {
		return 0
	}
	p.log.mu.Lock()
	defer p.log.mu.Unlock()
	notRun := p.total - p.completed - p.skipped - p.failed
	if notRun < 0 {
		return 0
	}
	return notRun
}

func (p *Progress) resolved() int { return p.completed + p.skipped + p.failed }

func (p *Progress) fractionLocked() float64 {
	if p.kind == progressWait || p.total <= 0 {
		return 0
	}
	units := float64(p.completed + p.skipped)
	if len(p.bucket) > 0 {
		units += p.bucketFractionLocked()
	}
	if units < 0 {
		units = 0
	}
	if units > float64(p.total) {
		units = float64(p.total)
	}
	return units / float64(p.total)
}

func (p *Progress) bucketFractionLocked() float64 {
	if len(p.bucket) == 0 {
		return 0
	}
	sum := 0.0
	for _, entry := range p.bucket {
		if entry.ended {
			sum += entry.fixed
			continue
		}
		sum += entry.weight * entry.child.fractionLocked()
	}
	if sum < 0 {
		sum = 0
	}
	if sum > 1 {
		sum = 1
	}
	return sum
}

func (p *Progress) fixedConsumedLocked() float64 {
	sum := 0.0
	for _, entry := range p.bucket {
		if entry.ended {
			sum += entry.fixed
		}
	}
	if sum > 1 {
		sum = 1
	}
	return sum
}

func (p *Progress) attachChildLocked(child *Progress) {
	if p.kind != progressSteps {
		return
	}
	if len(p.bucket) > 0 && p.bucketFractionLocked() >= 1-1e-9 {
		p.closeBucketLocked()
	}
	active := 0
	for _, entry := range p.bucket {
		if !entry.ended {
			active++
		}
	}
	available := 1 - p.fixedConsumedLocked()
	if available < 0 {
		available = 0
	}
	weight := available / float64(active+1)
	for _, entry := range p.bucket {
		if !entry.ended {
			entry.weight = weight
		}
	}
	p.bucket = append(p.bucket, &bucketEntry{child: child, weight: weight})
}

func (p *Progress) endChildLocked(child *Progress) {
	for _, entry := range p.bucket {
		if entry.child != child || entry.ended {
			continue
		}
		entry.ended = true
		entry.fixed = entry.weight * child.fractionLocked()
		entry.failed = child.failed > 0
		entry.skipped = child.skipped > 0 && child.completed == 0 && child.failed == 0
		p.afterChangeLocked()
		return
	}
}

func (p *Progress) afterChangeLocked() {
	p.maybeCloseBucketLocked()
	if p.propParent != nil {
		p.propParent.childChangedLocked()
	}
}

func (p *Progress) childChangedLocked() {
	if p.kind != progressSteps {
		return
	}
	p.maybeCloseBucketLocked()
	if p.propParent != nil {
		p.propParent.childChangedLocked()
	}
}

func (p *Progress) maybeCloseBucketLocked() {
	if len(p.bucket) == 0 || p.bucketFractionLocked() < 1-1e-9 {
		return
	}
	p.closeBucketLocked()
}

func (p *Progress) closeBucketLocked() {
	entries := p.bucket
	if len(entries) == 0 {
		return
	}
	allSkipped := true
	for _, entry := range entries {
		if !entry.ended {
			entry.ended = true
			entry.fixed = entry.weight * entry.child.fractionLocked()
			entry.failed = entry.child.failed > 0
			entry.skipped = entry.child.skipped > 0 && entry.child.completed == 0 && entry.child.failed == 0
		}
		if entry.failed || !entry.skipped {
			allSkipped = false
		}
	}
	p.bucket = nil
	if allSkipped {
		p.skipped++
	} else {
		p.completed++
	}
}

// ProgressSteps runs fn while drawing a progress block. In non-TTY/CI modes it
// emits plain info lines and never writes bars or ANSI control sequences.
func (l *Logger) ProgressSteps(total int, description string, fn func(*Progress)) {
	if total < 1 {
		total = 1
	}
	l.mu.Lock()
	tty := l.ttyProgress() && !l.quiet && !l.viewActive
	l.mu.Unlock()
	if !tty {
		l.Info(description)
	}
	l.mu.Lock()
	p := l.newProgressLocked(progressSteps, total, description)
	l.mu.Unlock()

	fn(p)

	l.mu.Lock()
	elapsed := l.now().Sub(p.start)
	l.finishProgressLocked(p)
	level := LevelSuccess
	if p.failed > 0 {
		level = LevelError
	} else if p.notRunUnlocked() > 0 {
		level = LevelWarn
	}
	summary := progressSummary(p, elapsed)
	l.mu.Unlock()
	l.emit(level, "progress-summary", summary)
}

// ProgressWait runs fn while displaying a wait row. Waits never advance
// ancestor progress bars.
func (l *Logger) ProgressWait(msg string, fn func()) {
	l.mu.Lock()
	tty := l.ttyProgress() && !l.quiet && !l.viewActive
	l.mu.Unlock()
	if !tty {
		l.Info(msg)
	}
	l.mu.Lock()
	p := l.newProgressLocked(progressWait, 0, msg)
	l.mu.Unlock()

	fn()

	l.mu.Lock()
	l.finishProgressLocked(p)
	l.mu.Unlock()
}

func (l *Logger) newProgressLocked(kind progressKind, total int, description string) *Progress {
	p := &Progress{
		log:         l,
		kind:        kind,
		description: description,
		total:       total,
		start:       l.now(),
	}
	if parent := l.currentProgressLocked(); parent != nil {
		p.parent = parent
		p.depth = parent.depth + 1
		if parent.kind == progressWait {
			p.propParent = parent.propParent
		} else {
			p.propParent = parent
		}
	}
	if p.propParent != nil && kind == progressSteps {
		p.propParent.attachChildLocked(p)
	}
	l.progressStack = append(l.progressStack, p)
	if l.ttyProgress() && !l.quiet && !l.viewActive {
		l.progressRows = append(l.progressRows, p)
		l.redrawLiveLocked()
	}
	return p
}

func (l *Logger) finishProgressLocked(p *Progress) {
	if p.ended {
		return
	}
	p.ended = true
	if p.propParent != nil {
		p.propParent.endChildLocked(p)
	}
	if len(l.progressStack) > 0 && l.progressStack[len(l.progressStack)-1] == p {
		l.progressStack = l.progressStack[:len(l.progressStack)-1]
	}
	if l.ttyProgress() && !l.quiet && !l.viewActive {
		l.redrawLiveLocked()
		if len(l.progressStack) == 0 && l.liveProvider == nil {
			// Leave the final rows visible; clear the live region.
			l.progressRows = nil
			l.liveDrawn = 0
		}
	}
}

func (l *Logger) currentProgressLocked() *Progress {
	if len(l.progressStack) == 0 {
		return nil
	}
	return l.progressStack[len(l.progressStack)-1]
}

func (p *Progress) notRunUnlocked() int {
	notRun := p.total - p.completed - p.skipped - p.failed
	if notRun < 0 {
		return 0
	}
	return notRun
}

func progressSummary(p *Progress, elapsed time.Duration) string {
	summary := fmt.Sprintf("%s: %d completed, %d skipped, %d failed", p.description, p.completed, p.skipped, p.failed)
	if notRun := p.notRunUnlocked(); notRun > 0 {
		summary += fmt.Sprintf(", %d not run", notRun)
	}
	return fmt.Sprintf("%s (elapsed: %s)", summary, formatLogDuration(elapsed))
}

func (l *Logger) renderProgressRow(p *Progress) string {
	indent := strings.Repeat("  ", p.depth)
	if p.kind == progressWait {
		return l.renderWaitProgressRow(p, indent)
	}
	return l.renderBarProgressRow(p, indent)
}

func (l *Logger) renderWaitProgressRow(p *Progress, indent string) string {
	spin := "~"
	if l.opts.Unicode {
		spin = "◐"
	}
	if p.ended {
		spin = "-"
		if l.opts.Unicode {
			spin = "ℹ"
		}
	}
	return fmt.Sprintf("%s%s %s", indent, spin, p.description)
}

func (l *Logger) renderBarProgressRow(p *Progress, indent string) string {
	fraction := p.fractionLocked()
	if fraction < 0 {
		fraction = 0
	}
	if fraction > 1 {
		fraction = 1
	}
	const width = 20
	filled := int(math.Round(fraction * width))
	fillChar, emptyChar := "#", "-"
	if l.opts.Unicode {
		fillChar, emptyChar = "█", "░"
	}
	bar := strings.Repeat(fillChar, filled) + strings.Repeat(emptyChar, width-filled)
	desc := progressRowDescription(p)
	return fmt.Sprintf("%s[%s] %3d%% %s", indent, bar, int(math.Round(fraction*100)), desc)
}

func progressRowDescription(p *Progress) string {
	desc := p.description
	switch {
	case p.skipReason != "":
		desc += " [" + p.skipReason + "]"
	case p.skipped > 0 && p.completed == 0 && p.failed == 0 && !p.ended:
		desc += " [skipped]"
	}
	if p.failed > 0 {
		desc += " [failed]"
	}
	return desc
}

func (l *Logger) liveLinesLocked() []string {
	if l.liveProvider != nil {
		return l.liveProvider()
	}
	if l.quiet || l.viewActive {
		return nil
	}
	lines := make([]string, 0, len(l.progressRows))
	for _, row := range l.progressRows {
		lines = append(lines, l.renderProgressRow(row))
	}
	return lines
}

func (l *Logger) redrawLiveLocked() {
	if !l.ttyProgress() {
		return
	}
	lines := l.liveLinesLocked()
	if len(lines) == 0 && l.liveDrawn == 0 {
		return
	}
	out := l.opts.Out
	old := l.liveDrawn
	if old > 0 {
		fmt.Fprintf(out, "\x1b[%dA", old)
	}
	for _, line := range lines {
		fmt.Fprintf(out, "\x1b[2K\r%s\n", line)
	}
	for i := len(lines); i < old; i++ {
		fmt.Fprint(out, "\x1b[2K\r\n")
	}
	if old > len(lines) {
		fmt.Fprintf(out, "\x1b[%dA", old-len(lines))
	}
	l.liveDrawn = len(lines)
}

func (l *Logger) suspendLiveLocked() {
	if l.liveDrawn <= 0 {
		return
	}
	out := l.opts.Out
	fmt.Fprintf(out, "\x1b[%dA", l.liveDrawn)
	for i := 0; i < l.liveDrawn; i++ {
		fmt.Fprint(out, "\x1b[2K\r")
		if i < l.liveDrawn-1 {
			fmt.Fprint(out, "\n")
		}
	}
	if l.liveDrawn > 1 {
		fmt.Fprintf(out, "\x1b[%dA", l.liveDrawn-1)
	}
	l.liveDrawn = 0
}

func (l *Logger) writeConsole(format string, args ...any) {
	text := Redact(fmt.Sprintf(format, args...))
	if l.ttyProgress() && l.liveDrawn > 0 {
		l.suspendLiveLocked()
		fmt.Fprint(l.opts.Out, text)
		l.redrawLiveLocked()
		return
	}
	fmt.Fprint(l.opts.Out, text)
}

func formatLogDuration(d time.Duration) string {
	if d < 0 {
		d = 0
	}
	return d.Round(time.Millisecond).String()
}
