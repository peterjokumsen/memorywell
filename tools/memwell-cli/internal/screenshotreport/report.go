package screenshotreport

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/visualdiff"
)

const (
	defaultCurrentDir = "dist/.playwright/screenshots"
	defaultOutputDir  = "dist/screenshot-report/report"
)

// BuildOptions configures converting Playwright screenshots and visual-diff
// results into a generic screenshot report directory.
type BuildOptions struct {
	Current       string
	DiffDir       string
	Results       string
	AppDir        string
	Output        string
	BaselineLabel string
	GeneratedAt   time.Time
	Out           io.Writer
	CurrentRun    *RunProvenance
	Capture       *CaptureInfo
	Comparison    *ComparisonInfo
	Expected      []ExpectedScenario
	Metadata      *ReportMetadata
}

type screenshotFile struct {
	app    string
	device string
	state  string
	path   string
}

// BuildWebReport copies the report app and screenshot assets into Output and
// writes a validated browser manifest for the Playwright screenshot output.
func BuildWebReport(opts BuildOptions) (Manifest, error) {
	currentDir, err := absolutePath(opts.Current, defaultCurrentDir)
	if err != nil {
		return Manifest{}, err
	}
	outputDir, err := absolutePath(opts.Output, defaultOutputDir)
	if err != nil {
		return Manifest{}, err
	}
	if err := prepareOutput(outputDir, opts.AppDir); err != nil {
		return Manifest{}, err
	}

	results, resultsDir, err := loadResults(opts.Results, opts.DiffDir)
	if err != nil {
		return Manifest{}, err
	}

	currentFiles, err := collectScreenshotFiles(currentDir)
	if err != nil {
		return Manifest{}, err
	}
	changed, newScreenshots, removed := indexResults(results)
	entries, err := buildWebEntries(outputDir, currentFiles, changed, newScreenshots, removed, resultsDir)
	if err != nil {
		return Manifest{}, err
	}
	sortManifestEntries(entries)

	generatedAt := opts.GeneratedAt
	if generatedAt.IsZero() {
		generatedAt = time.Now().UTC()
	}
	expected := opts.Expected
	if expected == nil {
		expected = DefaultWebExpectedCoverage()
	}
	provenance := resolveBuildProvenance(opts, results, expected, currentFiles)
	manifest := Manifest{
		SchemaVersion: SchemaVersion,
		GeneratedAt:   generatedAt.UTC().Format(time.RFC3339),
		Baseline:      &Baseline{Label: provenance.baselineLabel, Run: provenance.baselineRun},
		Current:       provenance.current,
		Capture:       provenance.capture,
		Comparison:    provenance.comparison,
		Expected:      expected,
		Summary:       SummaryForEntries(entries),
		Entries:       entries,
	}
	if err := manifest.Validate(); err != nil {
		return Manifest{}, err
	}
	if err := writeManifest(filepath.Join(outputDir, ManifestFileName), manifest); err != nil {
		return Manifest{}, err
	}
	if opts.Out != nil {
		fmt.Fprintf(
			opts.Out,
			"Screenshot report manifest written: %d changed, %d new, %d removed, %d unchanged.\nReport: %s\nManifest: %s\n",
			manifest.Summary.Changed,
			manifest.Summary.New,
			manifest.Summary.Removed,
			manifest.Summary.Unchanged,
			outputDir,
			filepath.Join(outputDir, ManifestFileName),
		)
	}
	return manifest, nil
}

type buildProvenance struct {
	baselineLabel string
	baselineRun   *RunProvenance
	current       *RunProvenance
	capture       *CaptureInfo
	comparison    *ComparisonInfo
}

func sortManifestEntries(entries []Entry) {
	sort.Slice(entries, func(left, right int) bool {
		a, b := entries[left], entries[right]
		if a.Platform != b.Platform {
			return a.Platform < b.Platform
		}
		if a.App != b.App {
			return a.App < b.App
		}
		if a.Device != b.Device {
			return a.Device < b.Device
		}
		return a.State < b.State
	})
}

func resolveBuildProvenance(
	opts BuildOptions,
	results *visualdiff.Results,
	expected []ExpectedScenario,
	currentFiles map[string]screenshotFile,
) buildProvenance {
	baselineLabel, baselineRun := resolveBaseline(opts, results)
	provenance := buildProvenance{
		baselineLabel: baselineLabel,
		baselineRun:   baselineRun,
		current:       opts.CurrentRun,
		capture:       opts.Capture,
		comparison:    opts.Comparison,
	}
	if opts.Metadata != nil {
		if provenance.current == nil {
			provenance.current = opts.Metadata.Current
		}
		if provenance.capture == nil {
			provenance.capture = opts.Metadata.Capture
		}
		if provenance.comparison == nil {
			provenance.comparison = opts.Metadata.Comparison
		}
	}
	if provenance.capture != nil {
		provenance.capture = normalizeCaptureInfo(provenance.capture, expected, currentFiles)
	}
	return provenance
}

func resolveBaseline(opts BuildOptions, results *visualdiff.Results) (string, *RunProvenance) {
	var label string
	var run *RunProvenance
	if opts.Metadata != nil && opts.Metadata.Baseline != nil {
		label = opts.Metadata.Baseline.Label
		run = opts.Metadata.Baseline.Run
	}
	if opts.BaselineLabel != "" {
		label = opts.BaselineLabel
	} else if label == "" && results != nil {
		label = results.Baseline.Label
	}
	if label == "" {
		label = "none (no baseline found)"
	}
	return label, run
}

func absolutePath(value, fallback string) (string, error) {
	if value == "" {
		value = fallback
	}
	return filepath.Abs(value)
}

func prepareOutput(outputDir, appDir string) error {
	if appDir == "" {
		return os.MkdirAll(outputDir, 0o755)
	}
	appPath, err := filepath.Abs(appDir)
	if err != nil {
		return err
	}
	info, err := os.Stat(appPath)
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return fmt.Errorf("report app directory is not a directory: %s", appPath)
	}
	if err := os.RemoveAll(outputDir); err != nil {
		return err
	}
	if err := os.MkdirAll(outputDir, 0o755); err != nil {
		return err
	}
	return copyTree(appPath, outputDir)
}

func loadResults(resultsFile, diffDir string) (*visualdiff.Results, string, error) {
	if resultsFile == "" {
		resolved, err := absOptional(diffDir)
		return nil, resolved, err
	}
	resultsPath, err := filepath.Abs(resultsFile)
	if err != nil {
		return nil, "", err
	}
	resolvedDiffDir := diffDir
	if resolvedDiffDir == "" {
		resolvedDiffDir = filepath.Dir(resultsPath)
	}
	resolvedDiffDir, err = filepath.Abs(resolvedDiffDir)
	if err != nil {
		return nil, "", err
	}
	data, err := os.ReadFile(resultsPath)
	if errors.Is(err, os.ErrNotExist) {
		return nil, resolvedDiffDir, nil
	}
	if err != nil {
		return nil, "", err
	}
	var results visualdiff.Results
	if err := json.Unmarshal(data, &results); err != nil {
		return nil, "", err
	}
	return &results, resolvedDiffDir, nil
}

func absOptional(value string) (string, error) {
	if value == "" {
		return "", nil
	}
	return filepath.Abs(value)
}

func indexResults(results *visualdiff.Results) (map[string]visualdiff.ChangedEntry, map[string]bool, []visualdiff.ScreenshotEntry) {
	changed := map[string]visualdiff.ChangedEntry{}
	newScreenshots := map[string]bool{}
	if results == nil {
		return changed, newScreenshots, nil
	}
	for _, entry := range results.Changed {
		changed[entryKey(entry.App, entry.Device, entry.State)] = entry
	}
	for _, entry := range results.NewScreenshots {
		newScreenshots[entryKey(entry.App, entry.Device, entry.State)] = true
	}
	return changed, newScreenshots, results.Removed
}

func entryKey(app, device, state string) string {
	return app + "/" + device + "/" + state
}

func collectScreenshotFiles(root string) (map[string]screenshotFile, error) {
	files := map[string]screenshotFile{}
	info, err := os.Stat(root)
	if errors.Is(err, os.ErrNotExist) {
		return files, nil
	}
	if err != nil {
		return nil, err
	}
	if !info.IsDir() {
		return files, nil
	}
	err = filepath.WalkDir(root, func(fullPath string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		if entry.IsDir() || !strings.HasSuffix(strings.ToLower(entry.Name()), ".png") {
			return nil
		}
		rel, err := filepath.Rel(root, fullPath)
		if err != nil {
			return err
		}
		parts := strings.Split(filepath.ToSlash(rel), "/")
		if len(parts) != 3 {
			return nil
		}
		state := strings.TrimSuffix(entry.Name(), filepath.Ext(entry.Name()))
		key := entryKey(parts[0], parts[1], state)
		files[key] = screenshotFile{
			app: parts[0], device: parts[1], state: state, path: fullPath,
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return files, nil
}

func buildWebEntries(
	outputDir string,
	currentFiles map[string]screenshotFile,
	changed map[string]visualdiff.ChangedEntry,
	newScreenshots map[string]bool,
	removed []visualdiff.ScreenshotEntry,
	resultsDir string,
) ([]Entry, error) {
	entries := make([]Entry, 0, len(currentFiles)+len(removed))
	seen := map[string]bool{}
	for _, key := range sortedKeys(currentFiles) {
		file := currentFiles[key]
		entry, err := buildCurrentEntry(outputDir, file, changed[key], newScreenshots[key], resultsDir)
		if err != nil {
			return nil, err
		}
		entries = append(entries, entry)
		seen[key] = true
	}
	for _, previous := range removed {
		key := entryKey(previous.App, previous.Device, previous.State)
		if seen[key] {
			continue
		}
		entry, err := buildRemovedEntry(outputDir, previous, resultsDir)
		if err != nil {
			return nil, err
		}
		entries = append(entries, entry)
		seen[key] = true
	}
	return entries, nil
}

func buildCurrentEntry(
	outputDir string,
	file screenshotFile,
	changed visualdiff.ChangedEntry,
	isNew bool,
	resultsDir string,
) (Entry, error) {
	entry := Entry{
		Platform: PlatformWeb,
		App:      file.app,
		Device:   file.device,
		State:    file.state,
		Status:   StatusUnchanged,
	}
	currentAsset := path.Join("images", "current", file.app, file.device, file.state+".png")
	if err := copyFile(file.path, filepath.Join(outputDir, filepath.FromSlash(currentAsset))); err != nil {
		return Entry{}, err
	}
	entry.Images.Current = currentAsset
	switch {
	case changed.App != "":
		entry.Status = StatusChanged
		entry.DiffPixels = changed.DiffPixels
		entry.ComparisonPixels = changed.ComparisonPixels
		previousAsset, err := copyResultAsset(outputDir, resultsDir, changed.Assets.Previous, "previous", file)
		if err != nil {
			return Entry{}, err
		}
		diffAsset, err := copyResultAsset(outputDir, resultsDir, changed.Assets.Diff, "diff", file)
		if err != nil {
			return Entry{}, err
		}
		entry.Images.Previous = previousAsset
		entry.Images.Diff = diffAsset
	case isNew:
		entry.Status = StatusNew
	}
	return entry, nil
}

func buildRemovedEntry(outputDir string, previous visualdiff.ScreenshotEntry, resultsDir string) (Entry, error) {
	file := screenshotFile{app: previous.App, device: previous.Device, state: previous.State}
	asset, err := copyResultAsset(outputDir, resultsDir, previous.Asset, "previous", file)
	if err != nil {
		return Entry{}, err
	}
	return Entry{
		Platform: PlatformWeb,
		App:      previous.App,
		Device:   previous.Device,
		State:    previous.State,
		Status:   StatusRemoved,
		Images:   Images{Previous: asset},
	}, nil
}

func copyResultAsset(outputDir, resultsDir, relative, category string, file screenshotFile) (string, error) {
	if relative == "" {
		return "", fmt.Errorf("missing %s asset for %s/%s/%s", category, file.app, file.device, file.state)
	}
	source := filepath.Join(resultsDir, filepath.FromSlash(relative))
	asset := path.Join("images", category, file.app, file.device, file.state+".png")
	target := filepath.Join(outputDir, filepath.FromSlash(asset))
	if err := copyFile(source, target); err != nil {
		return "", err
	}
	return asset, nil
}

func scenarioRequiresCapture(scenario ExpectedScenario) bool {
	switch scenario.Outcome {
	case "not-applicable", "unsupported", "not-run", "unknown":
		return false
	default:
		return true
	}
}

func normalizeCaptureInfo(
	capture *CaptureInfo,
	expected []ExpectedScenario,
	files map[string]screenshotFile,
) *CaptureInfo {
	result := *capture
	if capture.Apps != nil {
		result.Apps = append([]string(nil), capture.Apps...)
	}
	if result.Scope == "" {
		result.Scope = "unknown"
	}
	if result.Status == "" {
		result.Status = "unknown"
	}
	actualApps, actualKeys := collectCaptureActuals(files)
	if len(result.Apps) == 0 {
		result.Apps = sortedKeys(actualApps)
	}
	if result.Complete != nil {
		if result.Status == "succeeded" && !*result.Complete {
			result.Status = "partial"
		}
		return &result
	}
	if result.Status == "unknown" {
		return &result
	}
	complete := result.Status == "succeeded" &&
		!hasMissingExpectedScenario(&result, expected, actualKeys)
	if result.Status == "succeeded" && !complete {
		result.Status = "partial"
	}
	result.Complete = &complete
	return &result
}

func collectCaptureActuals(files map[string]screenshotFile) (map[string]bool, map[string]bool) {
	actualApps := map[string]bool{}
	actualKeys := map[string]bool{}
	for _, file := range files {
		actualApps[file.app] = true
		actualKeys[file.app+"/"+file.device+"/"+file.state] = true
	}
	return actualApps, actualKeys
}

func hasMissingExpectedScenario(
	capture *CaptureInfo,
	expected []ExpectedScenario,
	actualKeys map[string]bool,
) bool {
	appFilter := map[string]bool{}
	for _, app := range capture.Apps {
		appFilter[app] = true
	}
	for _, scenario := range expected {
		if !scenarioRequiresCapture(scenario) {
			continue
		}
		if capture.Scope == "affected" && !appFilter[scenario.App] {
			continue
		}
		if !actualKeys[scenario.App+"/"+scenario.Device+"/"+scenario.State] {
			return true
		}
	}
	return false
}

func copyTree(source, target string) error {
	return filepath.WalkDir(source, func(fullPath string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		rel, err := filepath.Rel(source, fullPath)
		if err != nil {
			return err
		}
		if rel == "." {
			return nil
		}
		destination := filepath.Join(target, rel)
		if entry.IsDir() {
			return os.MkdirAll(destination, 0o755)
		}
		if !entry.Type().IsRegular() {
			return nil
		}
		return copyFile(fullPath, destination)
	})
}

func copyFile(source, target string) error {
	data, err := os.ReadFile(source)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return err
	}
	return os.WriteFile(target, data, 0o644)
}
