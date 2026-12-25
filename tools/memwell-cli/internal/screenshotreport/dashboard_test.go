package screenshotreport

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func dashboardDocument(title, sha, conclusion, status string) map[string]any {
	emptySummary := map[string]any{
		"total": 0, "passed": 0, "failed": 0, "skipped": 0, "cancelled": 0, "unknown": 0,
		"localCacheHits": 0, "remoteCacheHits": 0, "cacheMisses": 0, "nonCacheable": 0,
		"unknownCache": 0, "cacheableObserved": 0, "cacheHitRatePercent": nil,
		"cacheHitRateDenominator": "cacheableObserved", "tasksAvailable": true,
		"tasksTruncated": false, "incompatibleData": false, "availableInvocations": 1,
		"unavailableInvocations": 0, "incompleteInvocations": 0,
	}
	return map[string]any{
		"schemaVersion":   1,
		"kind":            DashboardKind,
		"generatedAt":     "2026-12-25T10:00:00Z",
		"repository":      "peterjokumsen/memorywell",
		"status":          status,
		"reportingStatus": "complete",
		"noAffected":      false,
		"run": map[string]any{
			"id": 100, "attempt": 2, "url": "https://github.com/peterjokumsen/memorywell/actions/runs/100",
			"event": "pull_request", "workflow": "ci", "status": "completed",
			"conclusion": conclusion, "title": title, "elapsedSeconds": 12.5,
		},
		"candidate": map[string]any{
			"sha": sha, "ref": "feat/x", "baseRef": "main",
			"baseSha": strings.Repeat("a", 40), "pullRequest": 9,
		},
		"scope": map[string]any{
			"mode": "affected", "reason": "pr-cumulative", "validationMode": "affected",
			"validationReason": "pr-cumulative", "base": strings.Repeat("a", 40),
			"head": sha, "incrementalBase": strings.Repeat("a", 40), "cumulativeBase": strings.Repeat("a", 40),
			"incremental": map[string]any{
				"mode": "affected", "base": strings.Repeat("a", 40), "head": sha, "reason": "pr-incremental",
				"status": "planned", "planStatus": "planned", "targets": []string{"build"}, "taskCount": 1,
				"affectedProjects": []string{"web-dashboard"}, "affectedProjectCount": 1,
				"affectedProjectsKnown": true, "affectedProjectsTruncated": false,
				"e2eWebStatus": "applicable", "e2eBffStatus": "not-applicable-no-tasks",
			},
			"cumulative": map[string]any{
				"mode": "affected", "base": strings.Repeat("a", 40), "head": sha, "reason": "pr-cumulative",
				"status": "planned", "planStatus": "planned", "targets": []string{"test:coverage"}, "taskCount": 1,
				"affectedProjects": []string{"web-dashboard"}, "affectedProjectCount": 1,
				"affectedProjectsKnown": true, "affectedProjectsTruncated": false,
				"e2eWebStatus": nil, "e2eBffStatus": nil,
			},
			"overlap": map[string]any{
				"available": true, "overlapProjectCount": 1, "cumulativeOnlyProjectCount": 0,
				"cumulativeOnlyProjects": []string{},
			},
		},
		"gate": map[string]any{
			"status": status, "authoritative": true, "required": true,
			"failedJobs": []string{}, "results": []any{},
		},
		"checks": []any{},
		"nx": map[string]any{
			"status": "available", "reason": nil, "executionMode": "local", "executionReason": "local",
			"cloud":     map[string]any{"state": "disabled", "reason": "no cloud", "runUrl": ""},
			"aggregate": emptySummary, "invocations": []any{}, "slowestTasks": []any{},
			"failedTasks": []any{}, "byProject": []any{}, "byTarget": []any{},
			"timeline":      map[string]any{"status": "unavailable", "reason": "none", "spanSeconds": nil, "peakConcurrency": nil, "summedTaskSeconds": nil, "unaccountedWallSeconds": nil},
			"criticalPath":  map[string]any{"status": "unavailable", "reason": "none", "durationSeconds": nil, "basis": "", "path": []string{}},
			"resourceUsage": map[string]any{"status": "unavailable", "mode": "non-distributed", "reason": "none", "source": "unknown", "sampleCount": nil},
			"workers":       map[string]any{"requested": nil, "started": nil, "stopReason": ""},
			"credits":       map[string]any{"measured": nil, "estimateCredits": nil, "estimateKind": nil, "reason": nil},
		},
		"tests":    []any{},
		"coverage": map[string]any{"status": "not-applicable", "reason": "none", "groups": []any{}},
		"sonar":    map[string]any{"status": "not-applicable", "gateStatus": "", "analysisId": "", "projectKey": "", "reason": "none", "dashboardUrl": ""},
		"visual": map[string]any{
			"status": "not-applicable", "scope": "affected", "reason": "none",
			"baseline":   map[string]any{"status": "unavailable", "label": "not captured", "reason": "none", "provenance": nil},
			"capture":    map[string]any{"status": "not-run", "scope": "affected", "complete": false},
			"comparison": map[string]any{"status": "not-run", "complete": false, "comparable": false, "reason": "none", "counts": nil},
			"counts":     nil,
		},
		"timings":     map[string]any{"status": "unavailable", "elapsedSeconds": nil, "completedJobSeconds": nil, "reason": "none", "jobs": []any{}},
		"diagnostics": []any{},
		"links":       []any{},
		"producers":   []any{},
	}
}

func writeDashboardReport(t *testing.T, dir string, document map[string]any) {
	t.Helper()
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	data, err := json.Marshal(document)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, DashboardFileName), data, 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestAssembleSitePublishesDashboardOnlyReportAndLandingMetadata(t *testing.T) {
	root := t.TempDir()
	reportDir := filepath.Join(root, "report")
	sha := "f9e8d7c6b5a4938271605f4e3d2c1b0a99887766"
	writeDashboardReport(t, reportDir, dashboardDocument(`<script>alert(1)</script>`, sha, "failure", "failure"))
	output := filepath.Join(root, "site")
	if err := AssembleSite(AssembleOptions{
		Report:    reportDir,
		Output:    output,
		Kind:      "pr",
		PRNumber:  9,
		RunURL:    "https://github.com/peterjokumsen/memorywell/actions/runs/100",
		UpdatedAt: time.Date(2026, 12, 25, 10, 0, 0, 0, time.UTC),
	}); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(output, "pr", "9", DashboardFileName)); err != nil {
		t.Fatalf("dashboard.json missing from published report: %v", err)
	}
	if _, err := os.Stat(filepath.Join(output, "pr", "9", ManifestFileName)); !os.IsNotExist(err) {
		t.Fatalf("dashboard-only report should not create manifest.json")
	}
	metaRaw, err := os.ReadFile(filepath.Join(output, "pr", "9", MetaFileName))
	if err != nil {
		t.Fatal(err)
	}
	var meta ReportMeta
	if err := json.Unmarshal(metaRaw, &meta); err != nil {
		t.Fatal(err)
	}
	if meta.HasScreenshots || meta.CandidateSha != sha || meta.Conclusion != "failure" ||
		meta.Status != "failure" || meta.RunAttempt != 2 || meta.Title == "" {
		t.Fatalf("unexpected dashboard meta: %+v", meta)
	}
	indexRaw, err := os.ReadFile(filepath.Join(output, indexFileName))
	if err != nil {
		t.Fatal(err)
	}
	text := string(indexRaw)
	for _, want := range []string{
		"MemoryWell CI Dashboard",
		"PR #9 — &lt;script&gt;alert(1)&lt;/script&gt;",
		"candidate <code>f9e8d7c6b5a4</code>",
		"result failure",
		"attempt 2",
		"screenshots not included",
		"pr/9/",
	} {
		if !strings.Contains(text, want) {
			t.Errorf("root index missing %q: %s", want, text)
		}
	}
	if strings.Contains(text, "<script>alert(1)</script>") {
		t.Fatalf("root index did not escape dashboard metadata: %s", text)
	}
}

func TestAssembleSitePreservesScreenshotAndDashboardAssetsTogether(t *testing.T) {
	root := t.TempDir()
	reportDir := filepath.Join(root, "report")
	writeTestReport(t, reportDir, "2026-12-25T10:00:00Z", 1)
	writeDashboardReport(t, reportDir, dashboardDocument("Dashboard title", strings.Repeat("b", 40), "success", "success"))
	output := filepath.Join(root, "site")
	if err := AssembleSite(AssembleOptions{Report: reportDir, Output: output, Kind: "pr", PRNumber: 3}); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{ManifestFileName, DashboardFileName, MetaFileName} {
		if _, err := os.Stat(filepath.Join(output, "pr", "3", name)); err != nil {
			t.Fatalf("published report missing %s: %v", name, err)
		}
	}
	meta := loadReportMeta(filepath.Join(output, "pr", "3"))
	if !meta.HasScreenshots || meta.Title != "Dashboard title" {
		t.Fatalf("combined report meta lost assets: %+v", meta)
	}
}

func TestDashboardReportValidationRejectsUnsafeOrMalformedInput(t *testing.T) {
	cases := map[string]func(string) error{
		"schema": func(dir string) error {
			doc := dashboardDocument("Safe", strings.Repeat("a", 40), "success", "success")
			doc["schemaVersion"] = 2
			writeDashboardReport(t, dir, doc)
			return nil
		},
		"kind": func(dir string) error {
			doc := dashboardDocument("Safe", strings.Repeat("a", 40), "success", "success")
			doc["kind"] = "other"
			writeDashboardReport(t, dir, doc)
			return nil
		},
		"missing-field": func(dir string) error {
			doc := dashboardDocument("Safe", strings.Repeat("a", 40), "success", "success")
			delete(doc, "visual")
			writeDashboardReport(t, dir, doc)
			return nil
		},
		"bad-run-url": func(dir string) error {
			doc := dashboardDocument("Safe", strings.Repeat("a", 40), "success", "success")
			doc["run"].(map[string]any)["url"] = "javascript:alert(1)"
			writeDashboardReport(t, dir, doc)
			return nil
		},
		"symlink": func(dir string) error {
			if err := os.MkdirAll(dir, 0o755); err != nil {
				return err
			}
			target := filepath.Join(filepath.Dir(dir), "target.json")
			doc, _ := json.Marshal(dashboardDocument("Safe", strings.Repeat("a", 40), "success", "success"))
			if err := os.WriteFile(target, doc, 0o644); err != nil {
				return err
			}
			return os.Symlink(target, filepath.Join(dir, DashboardFileName))
		},
		"oversized": func(dir string) error {
			if err := os.MkdirAll(dir, 0o755); err != nil {
				return err
			}
			return os.WriteFile(filepath.Join(dir, DashboardFileName), []byte(strings.Repeat(" ", maxDashboardReportBytes+1)), 0o644)
		},
	}
	for name, setup := range cases {
		t.Run(name, func(t *testing.T) {
			root := t.TempDir()
			reportDir := filepath.Join(root, "report")
			if err := setup(reportDir); err != nil {
				t.Fatal(err)
			}
			if err := AssembleSite(AssembleOptions{
				Report: reportDir, Output: filepath.Join(root, "site"), Kind: "nightly",
			}); err == nil {
				t.Fatal("expected invalid dashboard report to fail")
			}
		})
	}
}
