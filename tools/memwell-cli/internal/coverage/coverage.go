// Package coverage summarizes coverage reports as a GitHub-flavored Markdown
// table. It reads Cobertura XML, Istanbul/Vitest JSON summary and LCOV files.
package coverage

import (
	"encoding/json"
	"encoding/xml"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

// Report is one parsed coverage file.
type Report struct {
	Name            string
	LinesCovered    int
	LinesTotal      int
	BranchesCovered *int
	BranchesTotal   *int
}

// LinePct returns the covered percentage, or nil when the total is zero.
func (r Report) LinePct() *float64 { return pct(r.LinesCovered, r.LinesTotal) }

// BranchPct returns the branch percentage, or nil without branch data.
func (r Report) BranchPct() *float64 {
	if r.BranchesCovered == nil || r.BranchesTotal == nil {
		return nil
	}
	return pct(*r.BranchesCovered, *r.BranchesTotal)
}

func pct(covered, total int) *float64 {
	if total <= 0 {
		return nil
	}
	value := float64(covered) / float64(total) * 100
	return &value
}

func fmtPct(value *float64) string {
	if value == nil {
		return "n/a"
	}
	return fmt.Sprintf("%.1f%%", *value)
}

func fmtFraction(covered, total *int) string {
	if covered == nil || total == nil || *total <= 0 {
		return "n/a"
	}
	return fmt.Sprintf("%d/%d", *covered, *total)
}

func intPtr(value int) *int { return &value }

// HasTraversal rejects paths that try to escape via ".." or NUL bytes.
func HasTraversal(path string) bool {
	if strings.ContainsRune(path, 0) {
		return true
	}
	for _, part := range strings.Split(strings.ReplaceAll(path, `\`, "/"), "/") {
		if part == ".." {
			return true
		}
	}
	return false
}

func baseDirFor(raw string) string {
	if info, err := os.Stat(raw); err == nil && info.IsDir() {
		if link, err := os.Lstat(raw); err == nil && link.Mode()&os.ModeSymlink != 0 {
			return filepath.Dir(raw)
		}
		return raw
	}
	base := filepath.Dir(raw)
	for base != "." && base != string(filepath.Separator) && strings.ContainsAny(base, "*?[") {
		parent := filepath.Dir(base)
		if parent == base {
			break
		}
		base = parent
	}
	if info, err := os.Stat(base); err == nil && info.IsDir() {
		return base
	}
	if parent := filepath.Dir(raw); parent != "" {
		return parent
	}
	wd, _ := os.Getwd()
	return wd
}

func safePath(path, baseDir string) bool {
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil {
		return false
	}
	base, err := filepath.EvalSymlinks(baseDir)
	if err != nil {
		return false
	}
	if resolved == base {
		return true
	}
	return strings.HasPrefix(resolved, base+string(filepath.Separator))
}

// Discover expands inputs (files, directories, glob patterns) into a de-duped
// list of files, refusing paths that escape their input's base directory.
func Discover(inputs []string) []string {
	var files []string
	for _, raw := range inputs {
		files = append(files, discoverOne(raw)...)
	}
	return dedupePaths(files)
}

func discoverOne(raw string) []string {
	if HasTraversal(raw) {
		return nil
	}
	baseDir := baseDirFor(raw)
	matches, _ := filepath.Glob(raw)
	if len(matches) == 0 {
		matches = []string{raw}
	}
	var files []string
	for _, path := range matches {
		files = append(files, discoverCandidate(path, baseDir)...)
	}
	return files
}

func discoverCandidate(path, baseDir string) []string {
	if HasTraversal(path) || !safePath(path, baseDir) {
		return nil
	}
	info, err := os.Lstat(path)
	if err != nil {
		return nil
	}
	if info.IsDir() && info.Mode()&os.ModeSymlink == 0 {
		return discoverChildren(path)
	}
	if info.Mode().IsRegular() {
		return []string{path}
	}
	return nil
}

func discoverChildren(path string) []string {
	children, err := os.ReadDir(path)
	if err != nil {
		return nil
	}
	childPaths := make([]string, 0, len(children))
	for _, child := range children {
		childPaths = append(childPaths, filepath.Join(path, child.Name()))
	}
	return Discover(childPaths)
}

func dedupePaths(files []string) []string {
	seen := map[string]bool{}
	var out []string
	for _, path := range files {
		normalized := filepath.Clean(path)
		if !seen[normalized] {
			seen[normalized] = true
			out = append(out, normalized)
		}
	}
	return out
}

// ParseCobertura reads a Cobertura XML report.
func ParseCobertura(path string) *Report {
	root, attrs, lines, err := readCobertura(path)
	if err != nil || root != "coverage" {
		return nil
	}
	if _, ok := attrs["lines-valid"]; !ok {
		return reportFromLines(path, lines)
	}
	if _, ok := attrs["lines-covered"]; !ok {
		return reportFromLines(path, lines)
	}
	return reportFromAttrs(path, attrs)
}

func reportFromAttrs(path string, attrs map[string]string) *Report {
	report := &Report{
		Name:         nameFor(path),
		LinesCovered: toInt(attrs["lines-covered"]),
		LinesTotal:   toInt(attrs["lines-valid"]),
	}
	if value, ok := attrs["branches-valid"]; ok {
		report.BranchesTotal = intPtr(toInt(value))
	}
	if value, ok := attrs["branches-covered"]; ok {
		report.BranchesCovered = intPtr(toInt(value))
	}
	return report
}

func reportFromLines(path string, lines []map[string]string) *Report {
	if len(lines) == 0 {
		return nil
	}
	hit, branchHit, branchTotal := 0, 0, 0
	for _, line := range lines {
		if lineHit(line) {
			hit++
		}
		if line["branch"] == "true" {
			branchTotal++
			if branchCovered(line["condition-coverage"]) {
				branchHit++
			}
		}
	}
	report := &Report{Name: nameFor(path), LinesCovered: hit, LinesTotal: len(lines)}
	if branchHit > 0 {
		report.BranchesCovered = intPtr(branchHit)
	}
	if branchTotal > 0 {
		report.BranchesTotal = intPtr(branchTotal)
	}
	return report
}

func lineHit(line map[string]string) bool {
	hits, err := strconv.Atoi(line["hits"])
	return err == nil && hits > 0
}

func readCobertura(path string) (string, map[string]string, []map[string]string, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", nil, nil, err
	}
	defer file.Close()
	decoder := xml.NewDecoder(file)
	root := ""
	attrs := map[string]string{}
	var lines []map[string]string
	for {
		token, err := decoder.Token()
		if err == io.EOF {
			return root, attrs, lines, nil
		}
		if err != nil {
			return "", nil, nil, err
		}
		start, ok := token.(xml.StartElement)
		if !ok {
			continue
		}
		if root == "" {
			root = start.Name.Local
		}
		collectXMLElement(start, attrs, &lines)
	}
}

func collectXMLElement(start xml.StartElement, attrs map[string]string, lines *[]map[string]string) {
	switch start.Name.Local {
	case "coverage":
		for _, attr := range start.Attr {
			attrs[attr.Name.Local] = attr.Value
		}
	case "line":
		line := map[string]string{}
		for _, attr := range start.Attr {
			line[attr.Name.Local] = attr.Value
		}
		*lines = append(*lines, line)
	}
}

func toInt(value string) int {
	number, err := strconv.ParseFloat(value, 64)
	if err != nil {
		return 0
	}
	return int(number)
}

func branchCovered(conditionCoverage string) bool {
	open := strings.Index(conditionCoverage, "(")
	slash := strings.Index(conditionCoverage, "/")
	if open < 0 || slash < 0 {
		return false
	}
	inside := strings.SplitN(conditionCoverage[open+1:], ")", 2)[0]
	parts := strings.SplitN(inside, "/", 2)
	covered, err1 := strconv.Atoi(parts[0])
	total, err2 := strconv.Atoi(parts[1])
	if err1 != nil || err2 != nil {
		return false
	}
	return covered > 0 && covered >= total
}

// ParseJSONSummary reads an Istanbul/Vitest coverage-summary.json.
func ParseJSONSummary(path string) *Report {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	var summary struct {
		Total struct {
			Lines *struct {
				Covered *int `json:"covered"`
				Total   *int `json:"total"`
			} `json:"lines"`
			Branches *struct {
				Covered *int `json:"covered"`
				Total   *int `json:"total"`
			} `json:"branches"`
		} `json:"total"`
	}
	if err := json.Unmarshal(data, &summary); err != nil {
		return nil
	}
	lines := summary.Total.Lines
	if lines == nil || lines.Covered == nil || lines.Total == nil {
		return nil
	}
	report := &Report{Name: nameFor(path), LinesCovered: *lines.Covered, LinesTotal: *lines.Total}
	if branches := summary.Total.Branches; branches != nil {
		if branches.Covered != nil {
			report.BranchesCovered = branches.Covered
		}
		if branches.Total != nil {
			report.BranchesTotal = branches.Total
		}
	}
	return report
}

// ParseLCOV reads an lcov.info report.
func ParseLCOV(path string) *Report {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	text := string(data)
	if !strings.Contains(text, "LF:") {
		return nil
	}
	lf, lh, brf, brh := 0, 0, 0, 0
	for _, line := range strings.Split(text, "\n") {
		switch {
		case strings.HasPrefix(line, "LF:"):
			lf += atoi(line[3:])
		case strings.HasPrefix(line, "LH:"):
			lh += atoi(line[3:])
		case strings.HasPrefix(line, "BRF:"):
			brf += atoi(line[4:])
		case strings.HasPrefix(line, "BRH:"):
			brh += atoi(line[4:])
		}
	}
	report := &Report{Name: nameFor(path), LinesCovered: lh, LinesTotal: lf}
	if brf > 0 {
		report.BranchesCovered = intPtr(brh)
		report.BranchesTotal = intPtr(brf)
	}
	return report
}

func atoi(value string) int {
	number, err := strconv.Atoi(strings.TrimSpace(value))
	if err != nil {
		return 0
	}
	return number
}

// NameFor derives a display name from a report path.
func nameFor(path string) string {
	normalized := strings.ReplaceAll(path, `\`, "/")
	if name := testResultsName(normalized); name != "" {
		return name
	}
	if name := coverageDirName(normalized); name != "" {
		return name
	}
	return fallbackName(normalized)
}

func testResultsName(normalized string) string {
	index := strings.Index(normalized, "/TestResults/")
	if index < 0 {
		return ""
	}
	prefix := strings.TrimRight(normalized[:index], "/")
	parts := strings.Split(prefix, "/")
	if len(parts) >= 2 && parts[len(parts)-1] == "tests" {
		return parts[len(parts)-2]
	}
	if len(parts) > 0 {
		return parts[len(parts)-1]
	}
	return prefix
}

func coverageDirName(normalized string) string {
	index := strings.Index(normalized, "/coverage/")
	if index < 0 {
		return ""
	}
	prefix := strings.TrimRight(normalized[:index], "/")
	parts := strings.Split(prefix, "/")
	return parts[len(parts)-1]
}

func fallbackName(normalized string) string {
	base := filepath.Base(normalized)
	parent := filepath.Base(filepath.Dir(normalized))
	switch base {
	case "coverage.cobertura.xml", "coverage.xml", "lcov.info", "coverage-summary.json":
		if parent != "" && parent != "coverage" && parent != "TestResults" {
			return parent
		}
	}
	if parent != "" {
		return parent
	}
	return base
}

// LoadReports parses every discovered file and de-duplicates the results.
func LoadReports(paths []string) []Report {
	var reports []Report
	type key struct {
		name            string
		path            string
		linesCovered    int
		linesTotal      int
		branchesCovered string
		branchesTotal   string
	}
	seen := map[key]bool{}
	for _, path := range paths {
		base := filepath.Base(path)
		var report *Report
		switch {
		case strings.HasSuffix(base, ".xml") && strings.Contains(strings.ToLower(base), "coverage"):
			report = ParseCobertura(path)
		case base == "coverage-summary.json":
			report = ParseJSONSummary(path)
		case base == "lcov.info":
			report = ParseLCOV(path)
		}
		if report == nil {
			continue
		}
		k := key{
			name: report.Name, path: path,
			linesCovered: report.LinesCovered, linesTotal: report.LinesTotal,
			branchesCovered: optional(report.BranchesCovered), branchesTotal: optional(report.BranchesTotal),
		}
		if seen[k] {
			continue
		}
		seen[k] = true
		reports = append(reports, *report)
	}

	var deduped []Report
	seen2 := map[string]bool{}
	for _, report := range reports {
		k := fmt.Sprintf("%s|%d|%d|%s|%s", report.Name, report.LinesCovered, report.LinesTotal,
			optional(report.BranchesCovered), optional(report.BranchesTotal))
		if seen2[k] {
			continue
		}
		seen2[k] = true
		deduped = append(deduped, report)
	}
	sort.SliceStable(deduped, func(i, j int) bool {
		return strings.ToLower(deduped[i].Name) < strings.ToLower(deduped[j].Name)
	})
	return deduped
}

func optional(value *int) string {
	if value == nil {
		return "nil"
	}
	return strconv.Itoa(*value)
}

func escapeCell(value string) string { return strings.ReplaceAll(value, "|", `\|`) }

// RenderMarkdown renders the summary table.
func RenderMarkdown(label string, reports []Report) string {
	lines := []string{"### " + label + " coverage"}
	if len(reports) == 0 {
		return strings.Join(append(lines, "", "_No coverage reports found._", ""), "\n")
	}
	totalLinesCovered, totalLines := 0, 0
	totalBranchesCovered, totalBranches := 0, 0
	hasBranches := false
	for _, report := range reports {
		totalLinesCovered += report.LinesCovered
		totalLines += report.LinesTotal
		if report.BranchesCovered != nil {
			totalBranchesCovered += *report.BranchesCovered
		}
		if report.BranchesTotal != nil {
			totalBranches += *report.BranchesTotal
			if *report.BranchesTotal != 0 {
				hasBranches = true
			}
		}
	}

	lines = append(lines, "", "| Project | Lines | Line % | Branches | Branch % |", "|---|---:|---:|---:|---:|")
	for _, report := range reports {
		lines = append(lines, fmt.Sprintf(
			"| %s | %s | %s | %s | %s |",
			escapeCell(report.Name),
			fmtFraction(intPtr(report.LinesCovered), intPtr(report.LinesTotal)),
			fmtPct(report.LinePct()),
			fmtFraction(report.BranchesCovered, report.BranchesTotal),
			fmtPct(report.BranchPct()),
		))
	}
	if len(reports) > 1 {
		totalBranchFraction := "n/a"
		totalBranchPct := "n/a"
		if hasBranches {
			totalBranchFraction = fmtFraction(intPtr(totalBranchesCovered), intPtr(totalBranches))
			totalBranchPct = fmtPct(pct(totalBranchesCovered, totalBranches))
		}
		lines = append(lines, fmt.Sprintf(
			"| **Total** | **%s** | **%s** | **%s** | **%s** |",
			fmtFraction(intPtr(totalLinesCovered), intPtr(totalLines)),
			fmtPct(pct(totalLinesCovered, totalLines)),
			totalBranchFraction,
			totalBranchPct,
		))
	}
	lines = append(lines, "")
	return strings.Join(lines, "\n")
}

// Run discovers, parses and renders coverage, writing markdown to out.
func Run(label string, paths []string, out io.Writer) int {
	files := Discover(paths)
	reports := LoadReports(files)
	_, _ = io.WriteString(out, RenderMarkdown(label, reports))
	return 0
}

// JSONReportEntry is one coverage report in the machine-readable summary.
type JSONReportEntry struct {
	Name            string   `json:"name"`
	LinesCovered    int      `json:"linesCovered"`
	LinesTotal      int      `json:"linesTotal"`
	LinePercent     *float64 `json:"linePercent"`
	BranchesCovered *int     `json:"branchesCovered"`
	BranchesTotal   *int     `json:"branchesTotal"`
	BranchPercent   *float64 `json:"branchPercent"`
}

// JSONTotals aggregates all report entries with the same semantics as the
// Markdown table totals.
type JSONTotals struct {
	LinesCovered    int      `json:"linesCovered"`
	LinesTotal      int      `json:"linesTotal"`
	LinePercent     *float64 `json:"linePercent"`
	BranchesCovered *int     `json:"branchesCovered"`
	BranchesTotal   *int     `json:"branchesTotal"`
	BranchPercent   *float64 `json:"branchPercent"`
}

// JSONReport is the versioned structured coverage summary contract.
type JSONReport struct {
	SchemaVersion int               `json:"schemaVersion"`
	Label         string            `json:"label"`
	Reports       []JSONReportEntry `json:"reports"`
	Totals        JSONTotals        `json:"totals"`
}

// BuildJSON builds the structured coverage summary from parsed reports.
func BuildJSON(label string, reports []Report) JSONReport {
	out := JSONReport{
		SchemaVersion: 1,
		Label:         label,
		Reports:       make([]JSONReportEntry, 0, len(reports)),
	}
	totalLinesCovered, totalLines := 0, 0
	totalBranchesCovered, totalBranches := 0, 0
	hasBranches := false
	for _, report := range reports {
		out.Reports = append(out.Reports, JSONReportEntry{
			Name:            report.Name,
			LinesCovered:    report.LinesCovered,
			LinesTotal:      report.LinesTotal,
			LinePercent:     report.LinePct(),
			BranchesCovered: report.BranchesCovered,
			BranchesTotal:   report.BranchesTotal,
			BranchPercent:   report.BranchPct(),
		})
		totalLinesCovered += report.LinesCovered
		totalLines += report.LinesTotal
		if report.BranchesCovered != nil {
			totalBranchesCovered += *report.BranchesCovered
		}
		if report.BranchesTotal != nil {
			totalBranches += *report.BranchesTotal
			if *report.BranchesTotal != 0 {
				hasBranches = true
			}
		}
	}
	out.Totals = JSONTotals{
		LinesCovered: totalLinesCovered,
		LinesTotal:   totalLines,
		LinePercent:  pct(totalLinesCovered, totalLines),
	}
	if hasBranches {
		out.Totals.BranchesCovered = intPtr(totalBranchesCovered)
		out.Totals.BranchesTotal = intPtr(totalBranches)
		out.Totals.BranchPercent = pct(totalBranchesCovered, totalBranches)
	}
	return out
}

// WriteJSON writes the versioned JSON coverage summary to path.
func WriteJSON(label string, paths []string, path string) error {
	report := BuildJSON(label, LoadReports(Discover(paths)))
	data, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	if dir := filepath.Dir(path); dir != "" && dir != "." {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			return err
		}
	}
	return os.WriteFile(path, data, 0o644)
}
