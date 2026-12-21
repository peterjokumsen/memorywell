package visualdiff

import (
	"bytes"
	"encoding/json"
	"image"
	"image/color"
	"image/png"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

var (
	white = color.NRGBA{R: 255, G: 255, B: 255, A: 255}
	black = color.NRGBA{R: 0, G: 0, B: 0, A: 255}
)

func writeTestPNG(
	t *testing.T,
	target string,
	width, height int,
	fill color.NRGBA,
	overrides map[image.Point]color.NRGBA,
) {
	t.Helper()
	img := image.NewNRGBA(image.Rect(0, 0, width, height))
	for y := range height {
		for x := range width {
			img.SetNRGBA(x, y, fill)
		}
	}
	for point, pixel := range overrides {
		img.SetNRGBA(point.X, point.Y, pixel)
	}
	writeTestImage(t, target, img)
}

func writeTestImage(t *testing.T, target string, img image.Image) {
	t.Helper()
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

func TestCompareImages(t *testing.T) {
	t.Run("same size unchanged", func(t *testing.T) {
		root := t.TempDir()
		previous := filepath.Join(root, "previous.png")
		current := filepath.Join(root, "current.png")
		writeTestPNG(t, previous, 2, 2, white, nil)
		writeTestPNG(t, current, 2, 2, white, nil)

		result, err := compareImages(previous, current)
		if err != nil {
			t.Fatal(err)
		}
		if result.changed || result.diffPixels != 0 || result.comparisonPixels != 4 {
			t.Fatalf("unexpected result: %+v", result)
		}
		if result.previous.Width != 2 || result.current.Height != 2 {
			t.Fatalf("unexpected sizes: %+v %+v", result.previous, result.current)
		}
	})

	t.Run("same size changed", func(t *testing.T) {
		root := t.TempDir()
		previous := filepath.Join(root, "previous.png")
		current := filepath.Join(root, "current.png")
		writeTestPNG(t, previous, 2, 2, white, nil)
		writeTestPNG(t, current, 2, 2, white, map[image.Point]color.NRGBA{{X: 0, Y: 0}: black})

		result, err := compareImages(previous, current)
		if err != nil {
			t.Fatal(err)
		}
		if !result.changed || result.diffPixels != 1 {
			t.Fatalf("unexpected result: %+v", result)
		}
		if result.diff.NRGBAAt(0, 0) != diffColor {
			t.Fatalf("diff pixel = %+v, want %+v", result.diff.NRGBAAt(0, 0), diffColor)
		}
		if alpha := result.diff.NRGBAAt(1, 0).A; alpha != 0 {
			t.Fatalf("unchanged pixel alpha = %d, want 0", alpha)
		}
	})

	t.Run("different sizes", func(t *testing.T) {
		root := t.TempDir()
		previous := filepath.Join(root, "previous.png")
		current := filepath.Join(root, "current.png")
		writeTestPNG(t, previous, 2, 2, white, nil)
		writeTestPNG(t, current, 3, 3, white, nil)

		result, err := compareImages(previous, current)
		if err != nil {
			t.Fatal(err)
		}
		if !result.changed || result.diffPixels != 5 || result.comparisonPixels != 9 {
			t.Fatalf("unexpected result: %+v", result)
		}
		if result.previous.Width != 2 || result.current.Width != 3 {
			t.Fatalf("unexpected sizes: %+v %+v", result.previous, result.current)
		}
		if result.diff.NRGBAAt(2, 2) != diffColor || result.diff.NRGBAAt(0, 0).A != 0 {
			t.Fatalf("unexpected diff pixels")
		}
	})

	t.Run("invalid png", func(t *testing.T) {
		root := t.TempDir()
		previous := filepath.Join(root, "previous.png")
		current := filepath.Join(root, "current.png")
		writeTestPNG(t, previous, 2, 2, white, nil)
		if err := os.WriteFile(current, []byte("not png"), 0o644); err != nil {
			t.Fatal(err)
		}
		if _, err := compareImages(previous, current); err == nil {
			t.Fatal("expected decode error")
		}
	})
}

func TestCollectPngs(t *testing.T) {
	root := t.TempDir()
	writeTestPNG(t, filepath.Join(root, "web-dashboard", "desktop-chrome", "populated.png"), 2, 2, white, nil)
	writeTestPNG(t, filepath.Join(root, "extra", "nested", "deeper", "ignored.png"), 2, 2, white, nil)
	writeTestPNG(t, filepath.Join(root, "short.png"), 2, 2, white, nil)
	if err := os.WriteFile(filepath.Join(root, "web-dashboard", "desktop-chrome", "readme.txt"), []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}

	files, err := collectPngs(root)
	if err != nil {
		t.Fatal(err)
	}
	if len(files) != 1 {
		t.Fatalf("files = %+v", files)
	}
	file, ok := files["web-dashboard/desktop-chrome/populated"]
	if !ok || file.app != "web-dashboard" || file.device != "desktop-chrome" || file.state != "populated" {
		t.Fatalf("unexpected file: %+v", files)
	}

	for name, path := range map[string]string{
		"empty":   "",
		"missing": filepath.Join(root, "missing"),
		"file":    filepath.Join(root, "short.png"),
	} {
		t.Run(name, func(t *testing.T) {
			got, err := collectPngs(path)
			if err != nil {
				t.Fatal(err)
			}
			if len(got) != 0 {
				t.Fatalf("got %+v", got)
			}
		})
	}
}

func TestCompareEndToEnd(t *testing.T) {
	root := t.TempDir()
	baseline := filepath.Join(root, "baseline")
	current := filepath.Join(root, "current")
	output := filepath.Join(root, "diff")
	resultsFile := filepath.Join(output, "nested", "results.json")

	writeTestPNG(t, filepath.Join(baseline, "app", "desktop-chrome", "state.png"), 2, 2, white, nil)
	writeTestPNG(t, filepath.Join(baseline, "app", "desktop-chrome", "removed.png"), 2, 2, white, nil)
	writeTestPNG(t, filepath.Join(baseline, "app", "desktop-chrome", "unchanged.png"), 2, 2, white, nil)
	writeTestPNG(t, filepath.Join(baseline, "other", "desktop-chrome", "state.png"), 2, 2, white, nil)
	if err := os.MkdirAll(filepath.Dir(resultsFile), 0o755); err != nil {
		t.Fatal(err)
	}

	writeTestPNG(t, filepath.Join(current, "app", "desktop-chrome", "state.png"), 2, 2, white,
		map[image.Point]color.NRGBA{{X: 0, Y: 0}: black})
	writeTestPNG(t, filepath.Join(current, "app", "desktop-chrome", "unchanged.png"), 2, 2, white, nil)
	writeTestPNG(t, filepath.Join(current, "app", "desktop-chrome", "new.png"), 2, 2, white, nil)
	writeTestPNG(t, filepath.Join(current, "newapp", "pixel-7", "ready.png"), 2, 2, white, nil)

	var stdout bytes.Buffer
	err := Compare(CompareOptions{
		Current:       current,
		Baseline:      baseline,
		Output:        output,
		Results:       resultsFile,
		BaselineLabel: "baseline <test>",
		Out:           &stdout,
	})
	if err != nil {
		t.Fatal(err)
	}

	data, err := os.ReadFile(resultsFile)
	if err != nil {
		t.Fatal(err)
	}
	var results Results
	if err := json.Unmarshal(data, &results); err != nil {
		t.Fatal(err)
	}
	if results.Baseline.Label != "baseline <test>" || results.Baseline.ScreenshotCount != 4 {
		t.Fatalf("baseline = %+v", results.Baseline)
	}
	if results.Baseline.Directory == nil || *results.Baseline.Directory != baseline {
		t.Fatalf("baseline directory = %v", results.Baseline.Directory)
	}
	if results.Summary.Changed != 1 || results.Summary.New != 2 || results.Summary.Removed != 1 || results.Summary.Unchanged != 1 {
		t.Fatalf("summary = %+v", results.Summary)
	}
	if len(results.Scope.Apps) != 2 || results.Scope.Apps[0] != "app" || results.Scope.Apps[1] != "newapp" {
		t.Fatalf("scope = %+v", results.Scope)
	}
	if len(results.Changed) != 1 || results.Changed[0].DiffPixels != 1 || results.Changed[0].ComparisonPixels != 4 {
		t.Fatalf("changed = %+v", results.Changed)
	}
	if len(results.NewScreenshots) != 2 || len(results.Removed) != 1 {
		t.Fatalf("new = %+v removed = %+v", results.NewScreenshots, results.Removed)
	}

	for _, relative := range []string{
		"changes/app/desktop-chrome/state/previous.png",
		"changes/app/desktop-chrome/state/current.png",
		"changes/app/desktop-chrome/state/diff.png",
		"new/app/desktop-chrome/new.png",
		"new/newapp/pixel-7/ready.png",
		"removed/app/desktop-chrome/removed.png",
	} {
		if _, err := os.Stat(filepath.Join(output, filepath.FromSlash(relative))); err != nil {
			t.Errorf("missing asset %s: %v", relative, err)
		}
	}
	diffFile, err := os.Open(filepath.Join(output, "changes", "app", "desktop-chrome", "state", "diff.png"))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := png.Decode(diffFile); err != nil {
		diffFile.Close()
		t.Fatal(err)
	}
	diffFile.Close()

	report, err := os.ReadFile(filepath.Join(output, "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	reportText := string(report)
	for _, want := range []string{
		"baseline &lt;test&gt;",
		"Changed screenshots",
		"New screenshots (no baseline)",
		"Removed screenshots",
		"Pixel diff overlay",
	} {
		if !strings.Contains(reportText, want) {
			t.Errorf("report missing %q", want)
		}
	}
	summary, err := os.ReadFile(filepath.Join(output, "summary.md"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(summary), "Changed: **1**") {
		t.Fatalf("summary = %s", summary)
	}
	if !strings.Contains(stdout.String(), "Visual comparison complete: 1 changed, 2 new, 1 removed, 1 unchanged.") {
		t.Fatalf("stdout = %q", stdout.String())
	}
}

func TestCompareWithoutBaselineOrScreenshots(t *testing.T) {
	root := t.TempDir()
	output := filepath.Join(root, "out")
	resultsFile := filepath.Join(output, "results.json")
	err := Compare(CompareOptions{
		Current: filepath.Join(root, "missing-current"),
		Output:  output,
		Results: resultsFile,
	})
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(resultsFile)
	if err != nil {
		t.Fatal(err)
	}
	var results Results
	if err := json.Unmarshal(data, &results); err != nil {
		t.Fatal(err)
	}
	if results.Baseline.Directory != nil || results.Baseline.Label != "none (no baseline found)" {
		t.Fatalf("baseline = %+v", results.Baseline)
	}
	if results.Summary.Changed != 0 || results.Summary.New != 0 || results.Summary.Removed != 0 {
		t.Fatalf("summary = %+v", results.Summary)
	}
	report, err := os.ReadFile(filepath.Join(output, "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(report), "No changed screenshots.") {
		t.Fatalf("report = %s", report)
	}
	summary, err := os.ReadFile(filepath.Join(output, "summary.md"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(summary), "No visual screenshot changes detected.") {
		t.Fatalf("summary = %s", summary)
	}
}

func TestCompareReturnsImageError(t *testing.T) {
	root := t.TempDir()
	baseline := filepath.Join(root, "baseline")
	current := filepath.Join(root, "current")
	writeTestPNG(t, filepath.Join(baseline, "app", "desktop-chrome", "state.png"), 2, 2, white, nil)
	bad := filepath.Join(current, "app", "desktop-chrome", "state.png")
	if err := os.MkdirAll(filepath.Dir(bad), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(bad, []byte("broken"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := Compare(CompareOptions{Current: current, Baseline: baseline, Output: filepath.Join(root, "out")}); err == nil {
		t.Fatal("expected error")
	}
}

func TestAppendSummary(t *testing.T) {
	root := t.TempDir()
	resultsFile := filepath.Join(root, "results.json")
	results := Results{
		Baseline: BaselineInfo{Label: "baseline"},
		Summary:  Summary{Changed: 1, New: 1, Removed: 1, Unchanged: 2},
		Changed: []ChangedEntry{{
			App: "app", Device: "desktop-chrome", State: "state",
			DiffPixels: 1234, ComparisonPixels: 10000,
		}},
		NewScreenshots: []ScreenshotEntry{{App: "app", Device: "desktop-chrome", State: "new"}},
		Removed:        []ScreenshotEntry{{App: "app", Device: "desktop-chrome", State: "old"}},
	}
	data, err := json.Marshal(results)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(resultsFile, data, 0o644); err != nil {
		t.Fatal(err)
	}

	summaryFile := filepath.Join(root, "summary.md")
	for range 2 {
		if err := AppendSummary(SummaryOptions{
			Results: resultsFile, ReportURL: "https://example.test/report", SummaryFile: summaryFile,
		}); err != nil {
			t.Fatal(err)
		}
	}
	summary, err := os.ReadFile(summaryFile)
	if err != nil {
		t.Fatal(err)
	}
	text := string(summary)
	for _, want := range []string{
		"#### Changed screenshots", "1,234 px (12.34%)", "#### New screenshots", "#### Removed screenshots",
		"https://example.test/report",
	} {
		if !strings.Contains(text, want) {
			t.Errorf("summary missing %q: %s", want, text)
		}
	}
	if strings.Count(text, "### Visual screenshot comparison") != 2 {
		t.Fatalf("summary should be appended twice: %s", text)
	}

	var stdout bytes.Buffer
	if err := AppendSummary(SummaryOptions{Results: resultsFile, ReportURL: "", Out: &stdout}); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(stdout.String(), "[Visual diff report](index.html)") {
		t.Fatalf("stdout = %q", stdout.String())
	}
	if err := AppendSummary(SummaryOptions{Results: filepath.Join(root, "missing.json")}); err == nil {
		t.Fatal("expected missing results error")
	}
	if err := os.WriteFile(resultsFile, []byte("not json"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := AppendSummary(SummaryOptions{Results: resultsFile}); err == nil {
		t.Fatal("expected invalid JSON error")
	}
}

func TestHelpers(t *testing.T) {
	if got := formatInt(999); got != "999" {
		t.Fatalf("formatInt(999) = %q", got)
	}
	if got := formatInt(1234567); got != "1,234,567" {
		t.Fatalf("formatInt(1234567) = %q", got)
	}
	if got := percentage(1, 0); got != 100 {
		t.Fatalf("percentage(1, 0) = %v", got)
	}
	if got := anchorFor("change", "app", "desktop-chrome", "state"); got != "change-app-desktop-chrome-state" {
		t.Fatalf("anchorFor = %q", got)
	}
	if got := absInt(-4); got != 4 {
		t.Fatalf("absInt(-4) = %d", got)
	}
	collection := comparisonCollection{
		changed:        []ChangedEntry{},
		newScreenshots: []ScreenshotEntry{},
		removed:        []ScreenshotEntry{},
	}
	applyComparisonResult(&collection, nil)
	if collection.unchanged != 0 {
		t.Fatalf("nil result changed collection: %+v", collection)
	}
}
