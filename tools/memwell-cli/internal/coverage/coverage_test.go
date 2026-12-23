package coverage

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestPctAndFormatting(t *testing.T) {
	if pct(1, 0) != nil {
		t.Fatal("zero total should be nil")
	}
	if got := fmtPct(pct(1, 2)); got != "50.0%" {
		t.Fatalf("fmtPct = %q", got)
	}
	if got := fmtPct(nil); got != "n/a" {
		t.Fatalf("fmtPct(nil) = %q", got)
	}
	if got := fmtFraction(intPtr(1), intPtr(2)); got != "1/2" {
		t.Fatalf("fmtFraction = %q", got)
	}
	if got := fmtFraction(nil, intPtr(2)); got != "n/a" {
		t.Fatalf("fmtFraction(nil) = %q", got)
	}
}

func TestHasTraversal(t *testing.T) {
	tests := map[string]bool{
		"a/b":          false,
		"a/../b":       true,
		`a\..\b`:       true,
		"a\x00b":       true,
		"..":           true,
		".":            false,
		"coverage.xml": false,
	}
	for path, want := range tests {
		if got := HasTraversal(path); got != want {
			t.Errorf("HasTraversal(%q) = %t, want %t", path, got, want)
		}
	}
}

func TestDiscover(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "coverage", "a.xml"), "<coverage/>")
	writeFile(t, filepath.Join(dir, "coverage", "lcov.info"), "LF:1")
	writeFile(t, filepath.Join(dir, "coverage", "nested", "b.json"), "{}")
	writeFile(t, filepath.Join(dir, "other.txt"), "x")

	found := Discover([]string{filepath.Join(dir, "coverage")})
	if len(found) != 3 {
		t.Fatalf("found = %v", found)
	}
	for _, path := range found {
		if strings.HasSuffix(path, "other.txt") {
			t.Fatalf("unexpected file: %s", path)
		}
	}

	if got := Discover([]string{filepath.Join(dir, "coverage", "*.xml")}); len(got) != 1 || !strings.HasSuffix(got[0], "a.xml") {
		t.Fatalf("glob = %v", got)
	}
	if got := Discover([]string{"../../etc/passwd"}); len(got) != 0 {
		t.Fatalf("traversal should be rejected: %v", got)
	}
	duplicated := Discover([]string{filepath.Join(dir, "coverage"), filepath.Join(dir, "coverage")})
	seen := map[string]bool{}
	for _, path := range duplicated {
		if seen[path] {
			t.Fatalf("duplicate path: %s", path)
		}
		seen[path] = true
	}
}

func TestDiscoverSupportsWildcardParentDirectories(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "coverage", "backends", "api", "tests", "run-1", "coverage.cobertura.xml"), "<coverage/>")
	writeFile(t, filepath.Join(dir, "coverage", "apps", "web-dashboard", "coverage-summary.json"), "{}")
	writeFile(t, filepath.Join(dir, "coverage", "apps", "web-dashboard", "lcov.info"), "LF:1")

	dotnet := Discover([]string{filepath.Join(dir, "coverage", "backends", "*", "tests", "**", "coverage.cobertura.xml")})
	if len(dotnet) != 1 || !strings.HasSuffix(dotnet[0], filepath.Join("run-1", "coverage.cobertura.xml")) {
		t.Fatalf("dotnet glob = %v", dotnet)
	}
	web := Discover([]string{filepath.Join(dir, "coverage", "apps", "**", "coverage-summary.json")})
	if len(web) != 1 || !strings.HasSuffix(web[0], filepath.Join("web-dashboard", "coverage-summary.json")) {
		t.Fatalf("web glob = %v", web)
	}
}

func TestParseCobertura(t *testing.T) {
	dir := t.TempDir()
	withAttrs := filepath.Join(dir, "coverage.cobertura.xml")
	writeFile(t, withAttrs, `<coverage lines-valid="10" lines-covered="8" branches-valid="4" branches-covered="2">
  <packages><package><classes><class><lines><line number="1" hits="1"/></lines></class></classes></package></packages>
</coverage>`)
	report := ParseCobertura(withAttrs)
	if report == nil || report.LinesCovered != 8 || report.LinesTotal != 10 ||
		report.BranchesCovered == nil || *report.BranchesCovered != 2 ||
		report.BranchesTotal == nil || *report.BranchesTotal != 4 {
		t.Fatalf("report = %+v", report)
	}

	withoutAttrs := filepath.Join(dir, "coverage.xml")
	writeFile(t, withoutAttrs, `<coverage>
  <packages><package><classes><class><lines>
    <line number="1" hits="1" branch="true" condition-coverage="50% (1/2)"/>
    <line number="2" hits="0"/>
    <line number="3" hits="2" branch="true" condition-coverage="100% (2/2)"/>
  </lines></class></classes></package></packages>
</coverage>`)
	report = ParseCobertura(withoutAttrs)
	if report == nil || report.LinesCovered != 2 || report.LinesTotal != 3 {
		t.Fatalf("report = %+v", report)
	}
	if report.BranchesCovered == nil || *report.BranchesCovered != 1 ||
		report.BranchesTotal == nil || *report.BranchesTotal != 2 {
		t.Fatalf("branches = %v/%v", report.BranchesCovered, report.BranchesTotal)
	}

	noLines := filepath.Join(dir, "coverage-empty.xml")
	writeFile(t, noLines, `<coverage></coverage>`)
	if report := ParseCobertura(noLines); report != nil {
		t.Fatalf("report = %+v", report)
	}
	wrongRoot := filepath.Join(dir, "other.xml")
	writeFile(t, wrongRoot, `<notcoverage/>`)
	if report := ParseCobertura(wrongRoot); report != nil {
		t.Fatalf("report = %+v", report)
	}
	invalid := filepath.Join(dir, "broken.xml")
	writeFile(t, invalid, `<coverage`)
	if report := ParseCobertura(invalid); report != nil {
		t.Fatalf("report = %+v", report)
	}
}

func TestParseJSONSummary(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "coverage-summary.json")
	writeFile(t, path, `{"total":{"lines":{"covered":8,"total":10},"branches":{"covered":2,"total":4}}}`)
	report := ParseJSONSummary(path)
	if report == nil || report.LinesCovered != 8 || report.LinesTotal != 10 ||
		report.BranchesCovered == nil || *report.BranchesCovered != 2 {
		t.Fatalf("report = %+v", report)
	}

	writeFile(t, path, `{"total":{"lines":{"covered":8,"total":10}}}`)
	report = ParseJSONSummary(path)
	if report == nil || report.BranchesCovered != nil {
		t.Fatalf("report = %+v", report)
	}

	writeFile(t, path, `{"total":{}}`)
	if report := ParseJSONSummary(path); report != nil {
		t.Fatalf("report = %+v", report)
	}
	writeFile(t, path, `{not json`)
	if report := ParseJSONSummary(path); report != nil {
		t.Fatalf("report = %+v", report)
	}
}

func TestParseLCOV(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "lcov.info")
	writeFile(t, path, "TN:\nSF:a\nLF:10\nLH:8\nBRF:4\nBRH:2\nend_of_record\n")
	report := ParseLCOV(path)
	if report == nil || report.LinesCovered != 8 || report.LinesTotal != 10 ||
		report.BranchesCovered == nil || *report.BranchesCovered != 2 || *report.BranchesTotal != 4 {
		t.Fatalf("report = %+v", report)
	}
	writeFile(t, path, "TN:\nSF:a\nend_of_record\n")
	if report := ParseLCOV(path); report != nil {
		t.Fatalf("report = %+v", report)
	}
}

func TestNameFor(t *testing.T) {
	tests := map[string]string{
		"/repo/backends/bff/tests/TestResults/coverage.cobertura.xml": "bff",
		"/repo/apps/web/coverage/coverage-summary.json":               "web",
		"/repo/apps/web/coverage/lcov.info":                           "web",
		"/x/y/coverage.xml":                                           "y",
		"/x/coverage/coverage.xml":                                    "x",
		"coverage/coverage.xml":                                       "coverage",
		"/tmp/lcov.info":                                              "tmp",
		"/x/plain.txt":                                                "x",
	}
	for path, want := range tests {
		if got := nameFor(path); got != want {
			t.Errorf("nameFor(%q) = %q, want %q", path, got, want)
		}
	}
}

func TestLoadReportsDedupesAndSorts(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "zeta", "coverage-summary.json"), `{"total":{"lines":{"covered":1,"total":2}}}`)
	writeFile(t, filepath.Join(dir, "alpha", "coverage-summary.json"), `{"total":{"lines":{"covered":1,"total":2}}}`)
	writeFile(t, filepath.Join(dir, "alpha", "copy.json"), `{"total":{"lines":{"covered":1,"total":2}}}`)
	writeFile(t, filepath.Join(dir, "ignored.txt"), "x")

	paths := Discover([]string{dir})
	reports := LoadReports(paths)
	if len(reports) != 2 {
		t.Fatalf("reports = %+v", reports)
	}
	if reports[0].Name != "alpha" || reports[1].Name != "zeta" {
		t.Fatalf("order = %s, %s", reports[0].Name, reports[1].Name)
	}
}

func TestRenderMarkdown(t *testing.T) {
	empty := RenderMarkdown("Test", nil)
	if !strings.Contains(empty, "_No coverage reports found._") {
		t.Fatalf("empty = %q", empty)
	}

	one := RenderMarkdown("Web", []Report{{Name: "app", LinesCovered: 8, LinesTotal: 10}})
	if strings.Contains(one, "Total") {
		t.Fatalf("single report should not have a total row:\n%s", one)
	}
	if !strings.Contains(one, "| app | 8/10 | 80.0% | n/a | n/a |") {
		t.Fatalf("one = %s", one)
	}

	two := RenderMarkdown("All", []Report{
		{Name: "a", LinesCovered: 1, LinesTotal: 2, BranchesCovered: intPtr(1), BranchesTotal: intPtr(4)},
		{Name: "b", LinesCovered: 3, LinesTotal: 4, BranchesCovered: intPtr(1), BranchesTotal: intPtr(2)},
	})
	if !strings.Contains(two, "| **Total** | **4/6** | **66.7%** | **2/6** | **33.3%** |") {
		t.Fatalf("two = %s", two)
	}
}

func TestRunWritesMarkdown(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "coverage-summary.json"), `{"total":{"lines":{"covered":1,"total":2}}}`)
	buf := &bytes.Buffer{}
	if code := Run("Lib", []string{dir}, buf); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "### Lib coverage") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestBuildAndWriteJSON(t *testing.T) {
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "coverage-summary.json"), `{"total":{"lines":{"covered":8,"total":10},"branches":{"covered":2,"total":4}}}`)
	out := filepath.Join(dir, "nested", "coverage.json")
	if err := WriteJSON(".NET", []string{dir}, out); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	var parsed JSONReport
	if err := json.Unmarshal(data, &parsed); err != nil {
		t.Fatal(err)
	}
	if parsed.SchemaVersion != 1 || parsed.Label != ".NET" || len(parsed.Reports) != 1 {
		t.Fatalf("parsed = %+v", parsed)
	}
	if parsed.Totals.LinesCovered != 8 || parsed.Totals.LinesTotal != 10 ||
		parsed.Totals.LinePercent == nil || *parsed.Totals.LinePercent != 80 ||
		parsed.Totals.BranchesCovered == nil || *parsed.Totals.BranchesCovered != 2 ||
		parsed.Totals.BranchesTotal == nil || *parsed.Totals.BranchesTotal != 4 ||
		parsed.Totals.BranchPercent == nil || *parsed.Totals.BranchPercent != 50 {
		t.Fatalf("totals = %+v", parsed.Totals)
	}

	empty := BuildJSON("Empty", nil)
	if empty.SchemaVersion != 1 || len(empty.Reports) != 0 || empty.Totals.LinePercent != nil ||
		empty.Totals.BranchesTotal != nil {
		t.Fatalf("empty = %+v", empty)
	}
	if err := WriteJSON("Bad", []string{dir}, filepath.Join(out, "child.json")); err == nil {
		t.Fatal("expected write failure beneath a file")
	}
}
