package screenshotreport

import (
	"bytes"
	"image"
	"image/color"
	"image/png"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/visualdiff"
)

var (
	testWhite = color.NRGBA{R: 255, G: 255, B: 255, A: 255}
	testBlack = color.NRGBA{R: 0, G: 0, B: 0, A: 255}
)

func writePNG(t *testing.T, target string, fill color.NRGBA) {
	t.Helper()
	img := image.NewNRGBA(image.Rect(0, 0, 2, 2))
	for y := range 2 {
		for x := range 2 {
			img.SetNRGBA(x, y, fill)
		}
	}
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		t.Fatal(err)
	}
	file, err := os.Create(target)
	if err != nil {
		t.Fatal(err)
	}
	if err := png.Encode(file, img); err != nil {
		file.Close()
		t.Fatal(err)
	}
	if err := file.Close(); err != nil {
		t.Fatal(err)
	}
}

func validManifest() Manifest {
	entries := []Entry{{
		Platform: PlatformWeb,
		App:      "web-dashboard",
		Device:   "desktop-chrome",
		State:    "populated",
		Status:   StatusChanged,
		Images: Images{
			Current:  "images/current/web-dashboard/desktop-chrome/populated.png",
			Previous: "images/previous/web-dashboard/desktop-chrome/populated.png",
			Diff:     "images/diff/web-dashboard/desktop-chrome/populated.png",
		},
		DiffPixels:       4,
		ComparisonPixels: 100,
	}}
	return Manifest{
		SchemaVersion: SchemaVersion,
		GeneratedAt:   "2026-12-21T12:00:00Z",
		Baseline:      &Baseline{Label: "nightly"},
		Summary:       SummaryForEntries(entries),
		Entries:       entries,
	}
}

func TestManifestValidate(t *testing.T) {
	if err := validManifest().Validate(); err != nil {
		t.Fatalf("valid manifest rejected: %v", err)
	}

	tests := map[string]func(*Manifest){
		"schema version": func(m *Manifest) { m.SchemaVersion = 2 },
		"generated at":   func(m *Manifest) { m.GeneratedAt = "yesterday" },
		"platform":       func(m *Manifest) { m.Entries[0].Platform = "desktop" },
		"status":         func(m *Manifest) { m.Entries[0].Status = "unknown"; m.Summary = SummaryForEntries(m.Entries) },
		"missing diff": func(m *Manifest) {
			m.Entries[0].Images.Diff = ""
		},
		"missing previous": func(m *Manifest) {
			m.Entries[0].Images.Previous = ""
		},
		"unsafe path": func(m *Manifest) {
			m.Entries[0].Images.Current = "../secret.png"
		},
		"absolute path": func(m *Manifest) {
			m.Entries[0].Images.Current = "/secret.png"
		},
		"summary mismatch": func(m *Manifest) {
			m.Summary.Changed = 9
		},
		"duplicate entry": func(m *Manifest) {
			m.Entries = append(m.Entries, m.Entries[0])
			m.Summary = SummaryForEntries(m.Entries)
		},
		"changed pixel counts": func(m *Manifest) {
			m.Entries[0].DiffPixels = 0
		},
	}
	for name, mutate := range tests {
		t.Run(name, func(t *testing.T) {
			manifest := validManifest()
			mutate(&manifest)
			if err := manifest.Validate(); err == nil {
				t.Fatal("expected validation error")
			}
		})
	}

	mobile := validManifest()
	mobile.Entries[0].Platform = PlatformMobile
	mobile.Entries[0].Status = StatusUnchanged
	mobile.Entries[0].Images = Images{Current: "images/current/app/mobile/state.png"}
	mobile.Entries[0].DiffPixels = 0
	mobile.Entries[0].ComparisonPixels = 0
	mobile.Summary = SummaryForEntries(mobile.Entries)
	if err := mobile.Validate(); err != nil {
		t.Fatalf("mobile manifest rejected: %v", err)
	}
}

func TestBuildWebReportEndToEnd(t *testing.T) {
	root := t.TempDir()
	current := filepath.Join(root, "current")
	baseline := filepath.Join(root, "baseline")
	diffOutput := filepath.Join(root, "diff")
	resultsFile := filepath.Join(diffOutput, "results.json")

	writePNG(t, filepath.Join(baseline, "web-dashboard", "desktop-chrome", "populated.png"), testWhite)
	writePNG(t, filepath.Join(baseline, "web-dashboard", "desktop-chrome", "removed.png"), testWhite)
	writePNG(t, filepath.Join(baseline, "web-dashboard", "desktop-chrome", "unchanged.png"), testWhite)
	writePNG(t, filepath.Join(current, "web-dashboard", "desktop-chrome", "populated.png"), testBlack)
	writePNG(t, filepath.Join(current, "web-dashboard", "desktop-chrome", "unchanged.png"), testWhite)
	writePNG(t, filepath.Join(current, "web-dashboard", "desktop-chrome", "new.png"), testWhite)

	if err := visualdiff.Compare(visualdiff.CompareOptions{
		Current:       current,
		Baseline:      baseline,
		Output:        diffOutput,
		Results:       resultsFile,
		BaselineLabel: "nightly baseline",
	}); err != nil {
		t.Fatal(err)
	}
	appDir := filepath.Join(root, "app")
	if err := os.MkdirAll(appDir, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(appDir, "index.html"), []byte("<h1>report</h1>"), 0o644); err != nil {
		t.Fatal(err)
	}
	output := filepath.Join(root, "report")
	var stdout bytes.Buffer
	manifest, err := BuildWebReport(BuildOptions{
		Current:     current,
		DiffDir:     diffOutput,
		Results:     resultsFile,
		AppDir:      appDir,
		Output:      output,
		GeneratedAt: time.Date(2026, 12, 21, 12, 0, 0, 0, time.UTC),
		Out:         &stdout,
	})
	if err != nil {
		t.Fatal(err)
	}
	if manifest.Summary.Changed != 1 || manifest.Summary.New != 1 ||
		manifest.Summary.Removed != 1 || manifest.Summary.Unchanged != 1 {
		t.Fatalf("summary = %+v", manifest.Summary)
	}
	if manifest.Baseline == nil || manifest.Baseline.Label != "nightly baseline" {
		t.Fatalf("baseline = %+v", manifest.Baseline)
	}
	if manifest.GeneratedAt != "2026-12-21T12:00:00Z" {
		t.Fatalf("generatedAt = %q", manifest.GeneratedAt)
	}
	if len(manifest.Entries) != 4 {
		t.Fatalf("entries = %+v", manifest.Entries)
	}
	for _, image := range []string{
		"index.html",
		ManifestFileName,
		"images/current/web-dashboard/desktop-chrome/populated.png",
		"images/previous/web-dashboard/desktop-chrome/populated.png",
		"images/diff/web-dashboard/desktop-chrome/populated.png",
		"images/current/web-dashboard/desktop-chrome/new.png",
		"images/current/web-dashboard/desktop-chrome/unchanged.png",
		"images/previous/web-dashboard/desktop-chrome/removed.png",
	} {
		if _, err := os.Stat(filepath.Join(output, filepath.FromSlash(image))); err != nil {
			t.Errorf("missing %s: %v", image, err)
		}
	}
	loaded, err := LoadManifest(filepath.Join(output, ManifestFileName))
	if err != nil {
		t.Fatal(err)
	}
	if loaded.Summary.Total != 4 {
		t.Fatalf("loaded summary = %+v", loaded.Summary)
	}
	if !strings.Contains(stdout.String(), "1 changed, 1 new, 1 removed, 1 unchanged") {
		t.Fatalf("stdout = %q", stdout.String())
	}
}

func TestBuildWebReportWithoutResultsMarksUnchanged(t *testing.T) {
	root := t.TempDir()
	current := filepath.Join(root, "current")
	writePNG(t, filepath.Join(current, "web-shell", "pixel-7", "ready.png"), testWhite)
	manifest, err := BuildWebReport(BuildOptions{
		Current: current,
		Results: filepath.Join(root, "missing", "results.json"),
		Output:  filepath.Join(root, "report"),
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(manifest.Entries) != 1 || manifest.Entries[0].Status != StatusUnchanged {
		t.Fatalf("entries = %+v", manifest.Entries)
	}
	if manifest.Baseline.Label != "none (no baseline found)" {
		t.Fatalf("baseline = %+v", manifest.Baseline)
	}
}

func writeTestReport(t *testing.T, dir string, updatedAt string, changed int) {
	t.Helper()
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	entries := make([]Entry, 0, changed)
	for index := range changed {
		entries = append(entries, Entry{
			Platform: PlatformWeb,
			App:      "app",
			Device:   "d",
			State:    "state-" + string(rune('a'+index)),
			Status:   StatusUnchanged,
			Images:   Images{Current: "images/current/app/d/state.png"},
		})
	}
	manifest := Manifest{
		SchemaVersion: SchemaVersion,
		GeneratedAt:   updatedAt,
		Summary:       SummaryForEntries(entries),
		Entries:       entries,
	}
	if err := writeManifest(filepath.Join(dir, ManifestFileName), manifest); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "index.html"), []byte("report"), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestAssembleSitePublishesPrunesAndBuildsRootIndex(t *testing.T) {
	root := t.TempDir()
	nightlyReport := filepath.Join(root, "nightly-report")
	writeTestReport(t, nightlyReport, "2026-12-21T03:00:00Z", 0)
	nightlySite := filepath.Join(root, "site-a")
	if err := AssembleSite(AssembleOptions{
		Report:    nightlyReport,
		Output:    nightlySite,
		Kind:      "nightly",
		UpdatedAt: time.Date(2026, 12, 21, 3, 0, 0, 0, time.UTC),
		RunURL:    "https://example.test/run/nightly",
	}); err != nil {
		t.Fatal(err)
	}

	site := nightlySite
	for pr := 1; pr <= 7; pr++ {
		report := filepath.Join(root, "pr-report-"+string(rune('0'+pr)))
		updated := time.Date(2026, 12, 21, 4, pr, 0, 0, time.UTC)
		writeTestReport(t, report, updated.Format(time.RFC3339), pr)
		next := filepath.Join(root, "site-"+string(rune('a'+pr)))
		if err := AssembleSite(AssembleOptions{
			Site:      site,
			Report:    report,
			Output:    next,
			Kind:      "pr",
			PRNumber:  pr,
			UpdatedAt: updated,
			RunURL:    "https://example.test/run/" + string(rune('0'+pr)),
		}); err != nil {
			t.Fatal(err)
		}
		site = next
	}
	for pr := 1; pr <= 2; pr++ {
		if _, err := os.Stat(filepath.Join(site, "pr", string(rune('0'+pr)))); !os.IsNotExist(err) {
			t.Fatalf("old PR %d should be pruned", pr)
		}
	}
	for pr := 3; pr <= 7; pr++ {
		if _, err := os.Stat(filepath.Join(site, "pr", string(rune('0'+pr)), ManifestFileName)); err != nil {
			t.Fatalf("recent PR %d missing: %v", pr, err)
		}
	}
	if _, err := os.Stat(filepath.Join(site, "nightly", ManifestFileName)); err != nil {
		t.Fatalf("nightly missing: %v", err)
	}
	index, err := os.ReadFile(filepath.Join(site, indexFileName))
	if err != nil {
		t.Fatal(err)
	}
	text := string(index)
	for _, want := range []string{"nightly/", "pr/7/", "pr/3/", "PR #7 screenshot gallery", "run/nightly"} {
		if !strings.Contains(text, want) {
			t.Errorf("root index missing %q: %s", want, text)
		}
	}
	for _, unwanted := range []string{"pr/1/", "pr/2/"} {
		if strings.Contains(text, unwanted) {
			t.Errorf("root index should not include %q", unwanted)
		}
	}
	for _, want := range []string{
		"./report-theme.css",
		"./report-theme.js",
		`data-report-theme-option="system"`,
		`data-report-theme-option="light"`,
		`data-report-theme-option="dark"`,
		"applyStoredReportTheme",
		"initReportTheme",
		`aria-pressed="true"`,
	} {
		if !strings.Contains(text, want) {
			t.Errorf("root index missing %q: %s", want, text)
		}
	}
	if strings.Contains(text, `href="/`) || strings.Contains(text, `src="/`) {
		t.Errorf("root index must keep relative asset/report links: %s", text)
	}
	assertRootThemeAssets(t, site)

	// Re-publishing an existing PR replaces it and moves it to the front.
	replacement := filepath.Join(root, "pr-report-3-new")
	updated := time.Date(2026, 12, 21, 5, 0, 0, 0, time.UTC)
	writeTestReport(t, replacement, updated.Format(time.RFC3339), 1)
	updatedSite := filepath.Join(root, "site-updated")
	if err := AssembleSite(AssembleOptions{
		Site:      site,
		Report:    replacement,
		Output:    updatedSite,
		Kind:      "pr",
		PRNumber:  3,
		UpdatedAt: updated,
	}); err != nil {
		t.Fatal(err)
	}
	meta := loadReportMeta(filepath.Join(updatedSite, "pr", "3"))
	if meta.UpdatedAt != updated.Format(time.RFC3339) || meta.Summary.Total != 1 {
		t.Fatalf("meta = %+v", meta)
	}
}

func TestAssembleSiteErrors(t *testing.T) {
	root := t.TempDir()
	report := filepath.Join(root, "report")
	writeTestReport(t, report, "2026-12-21T03:00:00Z", 0)
	output := filepath.Join(root, "site")

	tests := []AssembleOptions{
		{Report: report, Output: output, Kind: "other"},
		{Report: report, Output: output, Kind: "pr", PRNumber: 0},
		{Report: report, Output: output, Kind: "nightly", Site: output},
		{Report: filepath.Join(root, "missing"), Output: output, Kind: "nightly"},
	}
	for _, opts := range tests {
		if err := AssembleSite(opts); err == nil {
			t.Errorf("expected error for %+v", opts)
		}
	}
	invalid := filepath.Join(root, "invalid")
	if err := os.MkdirAll(invalid, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(invalid, ManifestFileName), []byte(`{"schemaVersion":1}`), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := AssembleSite(AssembleOptions{Report: invalid, Output: output, Kind: "nightly"}); err == nil {
		t.Fatal("expected invalid manifest error")
	}
}

func TestManifestProvenanceMetadataValidation(t *testing.T) {
	complete := true
	manifest := validManifest()
	manifest.Current = &RunProvenance{
		RunID:       123,
		RunURL:      "https://github.com/org/repo/actions/runs/123",
		Commit:      "abc1234",
		Branch:      "main",
		PullRequest: 42,
		CapturedAt:  "2026-12-21T03:00:00Z",
		Status:      "succeeded",
		Scope:       "full",
	}
	manifest.Baseline = &Baseline{
		Label: "nightly run #100",
		Run:   &RunProvenance{RunID: "100", Commit: "def5678"},
	}
	manifest.Capture = &CaptureInfo{Status: "succeeded", Scope: "full", Complete: &complete}
	manifest.Comparison = &ComparisonInfo{Status: "compared", Complete: &complete}
	if err := manifest.Validate(); err != nil {
		t.Fatalf("valid metadata rejected: %v", err)
	}

	cases := map[string]func(*Manifest){
		"unsafe url":            func(m *Manifest) { m.Current.RunURL = "javascript:alert(1)" },
		"bad run id":            func(m *Manifest) { m.Current.RunID = -1 },
		"bad captured at":       func(m *Manifest) { m.Current.CapturedAt = "yesterday" },
		"bad capture status":    func(m *Manifest) { m.Capture.Status = "weird" },
		"bad capture scope":     func(m *Manifest) { m.Capture.Scope = "partial" },
		"bad comparison status": func(m *Manifest) { m.Comparison.Status = "maybe" },
		"empty capture app":     func(m *Manifest) { m.Capture.Apps = []string{" "} },
		"bad baseline run":      func(m *Manifest) { m.Baseline.Run.RunURL = "ftp://example.test" },
	}
	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			copy := manifest
			copy.Current = &RunProvenance{}
			copy.Baseline = &Baseline{Label: manifest.Baseline.Label, Run: &RunProvenance{}}
			copy.Capture = &CaptureInfo{}
			copy.Comparison = &ComparisonInfo{}
			if manifest.Current != nil {
				*copy.Current = *manifest.Current
			}
			if manifest.Baseline.Run != nil {
				*copy.Baseline.Run = *manifest.Baseline.Run
			}
			*copy.Capture = *manifest.Capture
			*copy.Comparison = *manifest.Comparison
			mutate(&copy)
			if err := copy.Validate(); err == nil {
				t.Fatal("expected validation error")
			}
		})
	}
}

func TestDefaultWebExpectedCoverageAndValidation(t *testing.T) {
	scenarios := DefaultWebExpectedCoverage()
	if len(scenarios) == 0 {
		t.Fatal("expected default coverage scenarios")
	}
	seen := map[string]bool{}
	for _, scenario := range scenarios {
		key := scenario.Platform + "/" + scenario.App + "/" + scenario.Device + "/" + scenario.State + "/" + scenario.Theme
		if seen[key] {
			t.Fatalf("duplicate expected scenario %s", key)
		}
		seen[key] = true
		if scenario.App == "web-shell" && scenario.State == "mobile-overflow-open" {
			if scenario.Device == "pixel-7" && scenario.Outcome != "" {
				t.Fatalf("pixel mobile overflow should be expected, got %+v", scenario)
			}
			if scenario.Device != "pixel-7" && scenario.Outcome != "not-applicable" {
				t.Fatalf("non-pixel mobile overflow should be not-applicable, got %+v", scenario)
			}
		}
	}
	for _, app := range []string{
		"web-shell", "web-dashboard", "web-timeline", "web-capture",
		"web-chat", "web-review", "web-admin", "web-admin-invite-claim",
	} {
		foundDark := false
		for _, scenario := range scenarios {
			if scenario.App == app && scenario.Theme == "dark" {
				foundDark = true
			}
		}
		if !foundDark {
			t.Errorf("%s missing dark expected scenario", app)
		}
	}

	manifest := validManifest()
	manifest.Expected = scenarios
	if err := manifest.Validate(); err != nil {
		t.Fatalf("expected metadata rejected: %v", err)
	}
	if manifest.Summary.Total != 1 {
		t.Fatalf("expected metadata changed summary: %+v", manifest.Summary)
	}
	for name, mutate := range map[string]func(*Manifest){
		"bad platform":    func(m *Manifest) { m.Expected[0].Platform = "desktop" },
		"missing state":   func(m *Manifest) { m.Expected[0].State = " " },
		"bad theme":       func(m *Manifest) { m.Expected[0].Theme = "sepia" },
		"bad outcome":     func(m *Manifest) { m.Expected[0].Outcome = "ignored" },
		"duplicate entry": func(m *Manifest) { m.Expected = append(m.Expected, m.Expected[0]) },
	} {
		t.Run(name, func(t *testing.T) {
			copy := manifest
			copy.Expected = append([]ExpectedScenario(nil), manifest.Expected...)
			mutate(&copy)
			if err := copy.Validate(); err == nil {
				t.Fatal("expected validation error")
			}
		})
	}
}

func TestBuildWebReportIncludesOptionalProvenance(t *testing.T) {
	root := t.TempDir()
	current := filepath.Join(root, "current")
	writePNG(t, filepath.Join(current, "web-shell", "desktop-chrome", "ready.png"), testWhite)
	complete := true
	runURL := "https://github.com/org/repo/actions/runs/123"
	manifest, err := BuildWebReport(BuildOptions{
		Current: current,
		Output:  filepath.Join(root, "report"),
		CurrentRun: &RunProvenance{
			RunID:  123,
			RunURL: runURL,
			Commit: "abc1234",
			Status: "succeeded",
			Scope:  "full",
		},
		Capture:     &CaptureInfo{Status: "succeeded", Scope: "full", Complete: &complete},
		Comparison:  &ComparisonInfo{Status: "compared", Complete: &complete},
		GeneratedAt: time.Date(2026, 12, 21, 12, 0, 0, 0, time.UTC),
	})
	if err != nil {
		t.Fatal(err)
	}
	if manifest.Current == nil || manifest.Current.Commit != "abc1234" {
		t.Fatalf("current = %+v", manifest.Current)
	}
	if manifest.Capture == nil || manifest.Capture.Status != "succeeded" {
		t.Fatalf("capture = %+v", manifest.Capture)
	}
	if manifest.Comparison == nil || manifest.Comparison.Status != "compared" {
		t.Fatalf("comparison = %+v", manifest.Comparison)
	}
	loaded, err := LoadManifest(filepath.Join(root, "report", ManifestFileName))
	if err != nil {
		t.Fatal(err)
	}
	if loaded.Current == nil || loaded.Capture == nil || loaded.Comparison == nil {
		t.Fatalf("loaded manifest missing provenance: %+v", loaded)
	}
}

func TestBuildWebReportWritesExpectedCoverageSeparately(t *testing.T) {
	root := t.TempDir()
	current := filepath.Join(root, "current")
	writePNG(t, filepath.Join(current, "web-shell", "desktop-chrome", "ready.png"), testWhite)
	manifest, err := BuildWebReport(BuildOptions{Current: current, Output: filepath.Join(root, "report")})
	if err != nil {
		t.Fatal(err)
	}
	if len(manifest.Expected) == 0 {
		t.Fatal("expected coverage metadata missing")
	}
	if manifest.Summary.Total != 1 || len(manifest.Entries) != 1 {
		t.Fatalf("expected metadata must not manufacture entries: %+v %+v", manifest.Summary, manifest.Entries)
	}
	raw, err := os.ReadFile(filepath.Join(root, "report", ManifestFileName))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(raw), `"expected"`) {
		t.Fatal("manifest JSON missing expected coverage")
	}
}

func TestBuildWebReportConsumesProvenanceMetadata(t *testing.T) {
	expected := []ExpectedScenario{{
		Platform: PlatformWeb,
		App:      "web-shell",
		Device:   "desktop-chrome",
		State:    "ready",
		Theme:    "light",
	}}
	cases := []struct {
		name           string
		files          map[string]bool
		metadata       *ReportMetadata
		wantBaseline   string
		wantCapture    string
		wantComplete   bool
		wantComparison string
		wantCompareAll bool
	}{
		{
			name:  "valid baseline with current and previous run provenance",
			files: map[string]bool{"web-shell/desktop-chrome/ready.png": true},
			metadata: &ReportMetadata{
				Baseline: &Baseline{
					Label: "nightly-e2e.yml run #100",
					Run: &RunProvenance{
						RunID:      100,
						RunURL:     "https://github.com/org/repo/actions/runs/100",
						Commit:     "base123",
						Branch:     "main",
						CapturedAt: "2026-12-21T03:00:00Z",
						Status:     "succeeded",
						Scope:      "full",
					},
				},
				Current: &RunProvenance{
					RunID:       101,
					RunURL:      "https://github.com/org/repo/actions/runs/101",
					Commit:      "head456",
					Branch:      "feat/x",
					PullRequest: 42,
					CapturedAt:  "2026-12-22T03:00:00Z",
					Status:      "succeeded",
					Scope:       "affected",
				},
				Capture:    &CaptureInfo{Status: "succeeded", Scope: "affected"},
				Comparison: &ComparisonInfo{Status: "compared", Complete: boolPointer(true)},
			},
			wantBaseline:   "nightly-e2e.yml run #100",
			wantCapture:    "succeeded",
			wantComplete:   true,
			wantComparison: "compared",
			wantCompareAll: true,
		},
		{
			name:  "first run awaiting baseline",
			files: map[string]bool{"web-shell/desktop-chrome/ready.png": true},
			metadata: &ReportMetadata{
				Baseline: &Baseline{Label: baselineAwaitingLabel},
				Current: &RunProvenance{
					RunID:  101,
					RunURL: "https://github.com/org/repo/actions/runs/101",
					Commit: "head456",
					Branch: "main",
					Status: "succeeded",
					Scope:  "full",
				},
				Capture:    &CaptureInfo{Status: "succeeded", Scope: "full"},
				Comparison: &ComparisonInfo{Status: "awaiting-baseline", Complete: boolPointer(false)},
			},
			wantBaseline:   baselineAwaitingLabel,
			wantCapture:    "succeeded",
			wantComplete:   true,
			wantComparison: "awaiting-baseline",
		},
		{
			name:  "partial capture reports missing expected scenarios",
			files: map[string]bool{"web-shell/desktop-chrome/ready.png": true},
			metadata: &ReportMetadata{
				Baseline:   &Baseline{Label: "nightly-e2e.yml run #100"},
				Capture:    &CaptureInfo{Status: "succeeded", Scope: "full"},
				Comparison: &ComparisonInfo{Status: "compared", Complete: boolPointer(true)},
				Current:    &RunProvenance{RunID: 101, Status: "succeeded", Scope: "full"},
			},
			wantBaseline:   "nightly-e2e.yml run #100",
			wantCapture:    "partial",
			wantComplete:   false,
			wantComparison: "compared",
		},
		{
			name:  "failed capture with unavailable baseline",
			files: map[string]bool{},
			metadata: &ReportMetadata{
				Baseline:   &Baseline{Label: baselineUnavailableLabel},
				Capture:    &CaptureInfo{Status: "failed", Scope: "full"},
				Comparison: &ComparisonInfo{Status: "unavailable", Complete: boolPointer(false)},
				Current:    &RunProvenance{RunID: 101, Status: "failed", Scope: "full"},
			},
			wantBaseline:   baselineUnavailableLabel,
			wantCapture:    "failed",
			wantComplete:   false,
			wantComparison: "unavailable",
		},
	}
	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			root := t.TempDir()
			current := filepath.Join(root, "current")
			for relative := range test.files {
				writePNG(t, filepath.Join(current, filepath.FromSlash(relative)), testWhite)
			}
			if test.name == "partial capture reports missing expected scenarios" {
				expected = []ExpectedScenario{
					{Platform: PlatformWeb, App: "web-shell", Device: "desktop-chrome", State: "ready", Theme: "light"},
					{Platform: PlatformWeb, App: "web-shell", Device: "desktop-chrome", State: "missing", Theme: "light"},
				}
			}
			manifest, err := BuildWebReport(BuildOptions{
				Current:     current,
				Output:      filepath.Join(root, "report"),
				Expected:    expected,
				Metadata:    test.metadata,
				GeneratedAt: time.Date(2026, 12, 22, 4, 0, 0, 0, time.UTC),
			})
			if err != nil {
				t.Fatal(err)
			}
			if manifest.Baseline == nil || manifest.Baseline.Label != test.wantBaseline {
				t.Fatalf("baseline = %+v", manifest.Baseline)
			}
			if manifest.Capture == nil || manifest.Capture.Status != test.wantCapture ||
				manifest.Capture.Complete == nil || *manifest.Capture.Complete != test.wantComplete {
				t.Fatalf("capture = %+v", manifest.Capture)
			}
			if manifest.Comparison == nil || manifest.Comparison.Status != test.wantComparison {
				t.Fatalf("comparison = %+v", manifest.Comparison)
			}
			if test.wantCompareAll {
				if manifest.Current == nil || manifest.Current.Commit != "head456" ||
					manifest.Current.PullRequest != 42 ||
					manifest.Baseline.Run == nil || manifest.Baseline.Run.Commit != "base123" {
					t.Fatalf("provenance missing: current=%+v baseline=%+v", manifest.Current, manifest.Baseline)
				}
				if len(manifest.Capture.Apps) != 1 || manifest.Capture.Apps[0] != "web-shell" {
					t.Fatalf("capture apps = %+v", manifest.Capture.Apps)
				}
			}
			raw, err := os.ReadFile(filepath.Join(root, "report", ManifestFileName))
			if err != nil {
				t.Fatal(err)
			}
			text := string(raw)
			if !strings.Contains(text, `"capture"`) || !strings.Contains(text, `"comparison"`) {
				t.Fatalf("metadata missing from manifest: %s", text)
			}
		})
	}
}

func TestNormalizeCaptureInfoExplicitAndUnknownStates(t *testing.T) {
	files := map[string]screenshotFile{
		"web-shell/desktop-chrome/ready": {
			app: "web-shell", device: "desktop-chrome", state: "ready", path: "ready.png",
		},
	}
	expected := []ExpectedScenario{
		{Platform: PlatformWeb, App: "web-shell", Device: "desktop-chrome", State: "ready"},
		{Platform: PlatformWeb, App: "web-shell", Device: "desktop-chrome", State: "unsupported", Outcome: "unsupported"},
		{Platform: PlatformWeb, App: "web-shell", Device: "desktop-chrome", State: "na", Outcome: "not-applicable"},
		{Platform: PlatformWeb, App: "web-shell", Device: "desktop-chrome", State: "not-run", Outcome: "not-run"},
		{Platform: PlatformWeb, App: "web-shell", Device: "desktop-chrome", State: "unknown", Outcome: "unknown"},
	}
	complete := false
	partial := normalizeCaptureInfo(&CaptureInfo{Status: "succeeded", Scope: "full", Complete: &complete}, expected, files)
	if partial.Status != "partial" || partial.Complete == nil || *partial.Complete {
		t.Fatalf("partial = %+v", partial)
	}
	unknown := normalizeCaptureInfo(&CaptureInfo{Status: "unknown"}, expected, files)
	if unknown.Status != "unknown" || unknown.Complete != nil || unknown.Scope != "unknown" {
		t.Fatalf("unknown = %+v", unknown)
	}
	affected := normalizeCaptureInfo(&CaptureInfo{Status: "succeeded", Scope: "affected", Apps: []string{"web-shell"}}, expected, files)
	if affected.Status != "succeeded" || affected.Complete == nil || !*affected.Complete {
		t.Fatalf("affected = %+v", affected)
	}
}

func TestLoadReportMetadata(t *testing.T) {
	path := filepath.Join(t.TempDir(), "metadata.json")
	data := `{
		"baseline": {"label": "nightly run #1", "run": {"runId": 1, "commit": "abc"}},
		"current": {"runId": 2, "pullRequest": 9},
		"capture": {"status": "partial", "scope": "affected"},
		"comparison": {"status": "unavailable", "complete": false}
	}`
	if err := os.WriteFile(path, []byte(data), 0o644); err != nil {
		t.Fatal(err)
	}
	metadata, err := LoadReportMetadata(path)
	if err != nil {
		t.Fatal(err)
	}
	if metadata.Baseline == nil || metadata.Baseline.Run == nil || metadata.Baseline.Run.Commit != "abc" ||
		metadata.Current == nil || metadata.Current.PullRequest != 9 ||
		metadata.Capture == nil || metadata.Capture.Status != "partial" ||
		metadata.Comparison == nil || metadata.Comparison.Status != "unavailable" {
		t.Fatalf("metadata = %+v", metadata)
	}
	if _, err := LoadReportMetadata(filepath.Join(t.TempDir(), "missing.json")); err == nil {
		t.Fatal("expected missing metadata error")
	}
	if err := os.WriteFile(path, []byte("not json"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadReportMetadata(path); err == nil {
		t.Fatal("expected invalid metadata error")
	}
}

func boolPointer(value bool) *bool { return &value }

func assertRootThemeAssets(t *testing.T, siteDir string) {
	t.Helper()
	for name, want := range map[string][]byte{
		reportThemeCSSFileName: reportThemeCSS,
		reportThemeJSFileName:  reportThemeJS,
	} {
		got, err := os.ReadFile(filepath.Join(siteDir, name))
		if err != nil {
			t.Fatalf("missing root theme asset %s: %v", name, err)
		}
		if !bytes.Equal(got, want) {
			t.Errorf("root theme asset %s does not match embedded canonical asset", name)
		}
	}
	css := string(reportThemeCSS)
	if !strings.Contains(css, "--report-text") || !strings.Contains(css, "prefers-color-scheme: dark") {
		t.Errorf("embedded theme CSS missing shared tokens or system fallback")
	}
	js := string(reportThemeJS)
	for _, want := range []string{
		"mw-screenshot-report-theme",
		"data-report-theme",
		"createReportThemeController",
		"initReportTheme",
		"applyStoredReportTheme",
	} {
		if !strings.Contains(js, want) {
			t.Errorf("embedded theme runtime missing %q", want)
		}
	}
}

func TestRootIndexEmptyStatesAndMetadataEscaping(t *testing.T) {
	root := t.TempDir()
	emptySite := filepath.Join(root, "empty-site")
	if err := renderRootIndex(emptySite, nil, 5); err != nil {
		t.Fatal(err)
	}
	emptyIndex, err := os.ReadFile(filepath.Join(emptySite, indexFileName))
	if err != nil {
		t.Fatal(err)
	}
	emptyText := string(emptyIndex)
	for _, want := range []string{
		"Latest nightly report",
		"No nightly report has been published yet.",
		"Recent pull request reports (last 5)",
		"No pull request reports have been published yet.",
		"./report-theme.css",
		"./report-theme.js",
	} {
		if !strings.Contains(emptyText, want) {
			t.Errorf("empty root index missing %q: %s", want, emptyText)
		}
	}
	assertRootThemeAssets(t, emptySite)

	_, err = os.Stat(filepath.Join(emptySite, "pr"))
	if !os.IsNotExist(err) {
		t.Errorf("empty root index should not create report directories, err=%v", err)
	}

	prReport := filepath.Join(root, "pr-report")
	writeTestReport(t, prReport, "2026-12-21T05:00:00Z", 2)
	escapedSite := filepath.Join(root, "escaped-site")
	runURL := `https://example.test/run/"><script>alert(1)</script>`
	if err := AssembleSite(AssembleOptions{
		Report:    prReport,
		Output:    escapedSite,
		Kind:      "pr",
		PRNumber:  9,
		UpdatedAt: time.Date(2026, 12, 21, 5, 0, 0, 0, time.UTC),
		RunURL:    runURL,
	}); err != nil {
		t.Fatal(err)
	}
	escapedIndex, err := os.ReadFile(filepath.Join(escapedSite, indexFileName))
	if err != nil {
		t.Fatal(err)
	}
	escapedText := string(escapedIndex)
	if strings.Contains(escapedText, "<script>alert(1)</script>") {
		t.Fatalf("root index did not escape run URL metadata: %s", escapedText)
	}
	for _, want := range []string{
		"PR #9 screenshot gallery",
		`href="pr/9/"`,
		"0 changed, 0 new, 0 removed, 2 unchanged",
		"&lt;script&gt;alert(1)&lt;/script&gt;",
		"No nightly report has been published yet.",
	} {
		if !strings.Contains(escapedText, want) {
			t.Errorf("escaped root index missing %q: %s", want, escapedText)
		}
	}
	assertRootThemeAssets(t, escapedSite)
}

func TestAssembleSiteAddsRootThemeAssetsToRestoredSite(t *testing.T) {
	root := t.TempDir()
	existing := filepath.Join(root, "existing-site")
	oldPR := filepath.Join(existing, "pr", "4")
	if err := os.MkdirAll(oldPR, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(oldPR, "index.html"), []byte("<h1>legacy report</h1>"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(oldPR, ManifestFileName), []byte("{}\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(existing, "stale.txt"), []byte("stale"), 0o644); err != nil {
		t.Fatal(err)
	}

	nightlyReport := filepath.Join(root, "nightly-report")
	writeTestReport(t, nightlyReport, "2026-12-21T03:00:00Z", 1)
	output := filepath.Join(root, "assembled-site")
	if err := AssembleSite(AssembleOptions{
		Site:      existing,
		Report:    nightlyReport,
		Output:    output,
		Kind:      "nightly",
		UpdatedAt: time.Date(2026, 12, 21, 3, 0, 0, 0, time.UTC),
		RunURL:    "https://example.test/run/nightly",
	}); err != nil {
		t.Fatal(err)
	}

	legacyIndex, err := os.ReadFile(filepath.Join(output, "pr", "4", "index.html"))
	if err != nil {
		t.Fatalf("retained legacy PR report missing: %v", err)
	}
	if string(legacyIndex) != "<h1>legacy report</h1>" {
		t.Fatalf("legacy PR report was modified: %q", legacyIndex)
	}
	if _, err := os.Stat(filepath.Join(output, "stale.txt")); err != nil {
		t.Fatalf("restored site file missing: %v", err)
	}
	if _, err := os.Stat(filepath.Join(output, "nightly", ManifestFileName)); err != nil {
		t.Fatalf("new nightly report missing: %v", err)
	}
	assertRootThemeAssets(t, output)
	index, err := os.ReadFile(filepath.Join(output, indexFileName))
	if err != nil {
		t.Fatal(err)
	}
	text := string(index)
	for _, want := range []string{"nightly/", "pr/4/", "PR #4 screenshot gallery", "./report-theme.css"} {
		if !strings.Contains(text, want) {
			t.Errorf("restored root index missing %q: %s", want, text)
		}
	}
}

func TestSharedThemeAssetsMatchReportAppCopies(t *testing.T) {
	reportAppSource := filepath.Join("..", "..", "..", "..", "apps", "screenshot-report", "src")
	for name, expected := range map[string][]byte{
		reportThemeCSSFileName: reportThemeCSS,
		reportThemeJSFileName:  reportThemeJS,
	} {
		got, err := os.ReadFile(filepath.Join(reportAppSource, name))
		if err != nil {
			t.Fatalf("missing report app theme asset %s: %v", name, err)
		}
		if !bytes.Equal(got, expected) {
			t.Errorf(
				"%s differs from the canonical embedded theme asset; copy tools/memwell-cli/internal/screenshotreport/assets/%s to apps/screenshot-report/src/%s",
				name,
				name,
				name,
			)
		}
	}
}
