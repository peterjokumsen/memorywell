// Package visualdiff compares Playwright screenshots against a baseline,
// writes a side-by-side HTML diff report, and renders a GitHub Actions summary.
package visualdiff

import (
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"image"
	"image/color"
	"image/draw"
	"image/png"
	"io"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

const (
	defaultCurrentDir = "dist/.playwright/screenshots"
	defaultOutputDir  = "dist/.playwright/visual-diff"
	indexFileName     = "index.html"
	defaultReportURL  = indexFileName
	colorThreshold    = 30
)

// CompareOptions configures a screenshot comparison run.
type CompareOptions struct {
	Current       string
	Baseline      string
	Output        string
	Results       string
	BaselineLabel string
	Out           io.Writer
}

// SummaryOptions configures rendering a summary from an existing results file.
type SummaryOptions struct {
	Results     string
	ReportURL   string
	GalleryURL  string
	SummaryFile string
	Out         io.Writer
}

// ImageSize is the pixel dimension of one screenshot.
type ImageSize struct {
	Width  int `json:"width"`
	Height int `json:"height"`
}

// BaselineInfo describes the baseline screenshot source.
type BaselineInfo struct {
	Label           string  `json:"label"`
	Directory       *string `json:"directory"`
	ScreenshotCount int     `json:"screenshotCount"`
}

// CurrentInfo describes the current screenshot source.
type CurrentInfo struct {
	Directory       string `json:"directory"`
	ScreenshotCount int    `json:"screenshotCount"`
}

// Scope records the apps represented in the current run.
type Scope struct {
	Apps []string `json:"apps"`
}

// Summary holds the result counts.
type Summary struct {
	Changed   int `json:"changed"`
	New       int `json:"new"`
	Removed   int `json:"removed"`
	Unchanged int `json:"unchanged"`
	Current   int `json:"current"`
	Baseline  int `json:"baseline"`
}

// Assets are the relative report paths for one changed screenshot.
type Assets struct {
	Previous string `json:"previous"`
	Current  string `json:"current"`
	Diff     string `json:"diff"`
}

// ChangedEntry describes a screenshot present in both runs with pixel changes.
type ChangedEntry struct {
	App              string    `json:"app"`
	Device           string    `json:"device"`
	State            string    `json:"state"`
	Key              string    `json:"key"`
	Anchor           string    `json:"anchor"`
	DiffPixels       int       `json:"diffPixels"`
	ComparisonPixels int       `json:"comparisonPixels"`
	Previous         ImageSize `json:"previous"`
	Current          ImageSize `json:"current"`
	Assets           Assets    `json:"assets"`
}

// ScreenshotEntry describes a new or removed screenshot.
type ScreenshotEntry struct {
	App    string `json:"app"`
	Device string `json:"device"`
	State  string `json:"state"`
	Key    string `json:"key"`
	Anchor string `json:"anchor"`
	Asset  string `json:"asset"`
}

// Results is the machine-readable comparison output.
type Results struct {
	Baseline       BaselineInfo      `json:"baseline"`
	Current        CurrentInfo       `json:"current"`
	Scope          Scope             `json:"scope"`
	Summary        Summary           `json:"summary"`
	Changed        []ChangedEntry    `json:"changed"`
	NewScreenshots []ScreenshotEntry `json:"newScreenshots"`
	Removed        []ScreenshotEntry `json:"removed"`
}

type screenshotFile struct {
	app    string
	device string
	state  string
	path   string
}

type rgbaImage struct {
	width  int
	height int
	pix    []byte
}

type imageComparison struct {
	changed          bool
	diffPixels       int
	comparisonPixels int
	previous         ImageSize
	current          ImageSize
	diff             *image.NRGBA
}

type comparisonEntry struct {
	kind       string
	changed    *ChangedEntry
	screenshot *ScreenshotEntry
}

type comparisonCollection struct {
	currentApps    map[string]bool
	changed        []ChangedEntry
	newScreenshots []ScreenshotEntry
	removed        []ScreenshotEntry
	unchanged      int
}

var nonAnchorCharacters = regexp.MustCompile(`[^a-zA-Z0-9_-]+`)

var diffColor = color.NRGBA{R: 220, G: 38, B: 38, A: 255}

// Compare compares the current screenshot directory with a baseline directory.
func Compare(opts CompareOptions) error {
	currentDir, err := absDefault(opts.Current, defaultCurrentDir)
	if err != nil {
		return err
	}
	baselineDir, err := absOptional(opts.Baseline)
	if err != nil {
		return err
	}
	outputDir, err := absDefault(opts.Output, defaultOutputDir)
	if err != nil {
		return err
	}
	resultsFile := opts.Results
	if resultsFile == "" {
		resultsFile = filepath.Join(outputDir, "results.json")
	} else if resultsFile, err = filepath.Abs(resultsFile); err != nil {
		return err
	}

	baselineLabel := opts.BaselineLabel
	if baselineLabel == "" {
		baselineLabel = baselineDir
	}
	if baselineLabel == "" {
		baselineLabel = "none (no baseline found)"
	}

	currentFiles, err := collectPngs(currentDir)
	if err != nil {
		return err
	}
	baselineFiles, err := collectPngs(baselineDir)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(outputDir, 0o755); err != nil {
		return err
	}
	collection, err := collectComparison(currentFiles, baselineFiles, outputDir)
	if err != nil {
		return err
	}

	results := buildResults(resultsInput{
		currentDir:    currentDir,
		baselineDir:   baselineDir,
		baselineLabel: baselineLabel,
		currentFiles:  currentFiles,
		baselineFiles: baselineFiles,
		collection:    collection,
	})
	if err := writeComparisonOutputs(outputDir, resultsFile, results); err != nil {
		return err
	}
	if opts.Out != nil {
		fmt.Fprintf(
			opts.Out,
			"Visual comparison complete: %d changed, %d new, %d removed, %d unchanged.\nReport: %s\nResults: %s\n",
			results.Summary.Changed,
			results.Summary.New,
			results.Summary.Removed,
			results.Summary.Unchanged,
			filepath.Join(outputDir, indexFileName),
			resultsFile,
		)
	}
	return nil
}

type resultsInput struct {
	currentDir    string
	baselineDir   string
	baselineLabel string
	currentFiles  map[string]screenshotFile
	baselineFiles map[string]screenshotFile
	collection    comparisonCollection
}

func buildResults(input resultsInput) Results {
	var baselineDirectory *string
	if input.baselineDir != "" {
		value := input.baselineDir
		baselineDirectory = &value
	}
	apps := make([]string, 0, len(input.collection.currentApps))
	for app := range input.collection.currentApps {
		apps = append(apps, app)
	}
	sort.Strings(apps)
	return Results{
		Baseline: BaselineInfo{
			Label:           input.baselineLabel,
			Directory:       baselineDirectory,
			ScreenshotCount: len(input.baselineFiles),
		},
		Current: CurrentInfo{
			Directory:       input.currentDir,
			ScreenshotCount: len(input.currentFiles),
		},
		Scope: Scope{Apps: apps},
		Summary: Summary{
			Changed:   len(input.collection.changed),
			New:       len(input.collection.newScreenshots),
			Removed:   len(input.collection.removed),
			Unchanged: input.collection.unchanged,
			Current:   len(input.currentFiles),
			Baseline:  len(input.baselineFiles),
		},
		Changed:        input.collection.changed,
		NewScreenshots: input.collection.newScreenshots,
		Removed:        input.collection.removed,
	}
}

func writeComparisonOutputs(outputDir, resultsFile string, results Results) error {
	data, err := json.MarshalIndent(results, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	if err := os.WriteFile(resultsFile, data, 0o644); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(outputDir, indexFileName), []byte(renderReport(results)), 0o644); err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(outputDir, "summary.md"), []byte(RenderSummary(results, defaultReportURL)), 0o644)
}

func absDefault(value, fallback string) (string, error) {
	if value == "" {
		value = fallback
	}
	return filepath.Abs(value)
}

func absOptional(value string) (string, error) {
	if value == "" {
		return "", nil
	}
	return filepath.Abs(value)
}

func collectPngs(root string) (map[string]screenshotFile, error) {
	files := map[string]screenshotFile{}
	if root == "" {
		return files, nil
	}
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
	walkErr := filepath.WalkDir(root, func(fullPath string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if entry.IsDir() {
			return nil
		}
		return collectPng(root, fullPath, entry.Name(), files)
	})
	if walkErr != nil {
		return nil, walkErr
	}
	return files, nil
}

func collectPng(root, fullPath, name string, files map[string]screenshotFile) error {
	if !strings.HasSuffix(strings.ToLower(name), ".png") {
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
	state := name[:len(name)-len(filepath.Ext(name))]
	key := parts[0] + "/" + parts[1] + "/" + state
	files[key] = screenshotFile{app: parts[0], device: parts[1], state: state, path: fullPath}
	return nil
}

func collectComparison(
	currentFiles, baselineFiles map[string]screenshotFile,
	outputDir string,
) (comparisonCollection, error) {
	currentApps := map[string]bool{}
	for _, file := range currentFiles {
		currentApps[file.app] = true
	}
	keys := make([]string, 0, len(currentFiles)+len(baselineFiles))
	for key := range currentFiles {
		keys = append(keys, key)
	}
	for key := range baselineFiles {
		if _, exists := currentFiles[key]; !exists {
			keys = append(keys, key)
		}
	}
	sort.Strings(keys)

	collection := comparisonCollection{
		currentApps:    currentApps,
		changed:        make([]ChangedEntry, 0),
		newScreenshots: make([]ScreenshotEntry, 0),
		removed:        make([]ScreenshotEntry, 0),
	}
	for _, key := range keys {
		result, err := compareEntry(key, currentFiles, baselineFiles, currentApps, outputDir)
		if err != nil {
			return comparisonCollection{}, err
		}
		applyComparisonResult(&collection, result)
	}
	return collection, nil
}

func applyComparisonResult(collection *comparisonCollection, result *comparisonEntry) {
	if result == nil {
		return
	}
	switch result.kind {
	case "changed":
		collection.changed = append(collection.changed, *result.changed)
	case "new":
		collection.newScreenshots = append(collection.newScreenshots, *result.screenshot)
	case "removed":
		collection.removed = append(collection.removed, *result.screenshot)
	default:
		collection.unchanged++
	}
}

func compareEntry(
	key string,
	currentFiles, baselineFiles map[string]screenshotFile,
	currentApps map[string]bool,
	outputDir string,
) (*comparisonEntry, error) {
	current, hasCurrent := currentFiles[key]
	previous, hasPrevious := baselineFiles[key]
	if hasCurrent && !hasPrevious {
		entry, err := recordNewScreenshot(current, key, outputDir)
		if err != nil {
			return nil, err
		}
		return &comparisonEntry{kind: "new", screenshot: &entry}, nil
	}
	if !hasCurrent && hasPrevious {
		if !currentApps[previous.app] {
			return nil, nil
		}
		entry, err := recordRemovedScreenshot(previous, key, outputDir)
		if err != nil {
			return nil, err
		}
		return &comparisonEntry{kind: "removed", screenshot: &entry}, nil
	}
	if !hasCurrent || !hasPrevious {
		return nil, nil
	}

	comparison, err := compareImages(previous.path, current.path)
	if err != nil {
		return nil, err
	}
	if !comparison.changed {
		return &comparisonEntry{kind: "unchanged"}, nil
	}
	entry, err := recordChangedScreenshot(current, previous, comparison, key, outputDir)
	if err != nil {
		return nil, err
	}
	return &comparisonEntry{kind: "changed", changed: &entry}, nil
}

func compareImages(previousPath, currentPath string) (*imageComparison, error) {
	previous, err := loadPNG(previousPath)
	if err != nil {
		return nil, err
	}
	current, err := loadPNG(currentPath)
	if err != nil {
		return nil, err
	}
	width := max(previous.width, current.width)
	height := max(previous.height, current.height)
	diff := image.NewNRGBA(image.Rect(0, 0, width, height))
	diffPixels := 0
	for y := range height {
		for x := range width {
			if pixelsDifferAt(previous, current, x, y) {
				diffPixels++
				diff.SetNRGBA(x, y, diffColor)
			}
		}
	}
	return &imageComparison{
		changed:          diffPixels > 0,
		diffPixels:       diffPixels,
		comparisonPixels: width * height,
		previous:         ImageSize{Width: previous.width, Height: previous.height},
		current:          ImageSize{Width: current.width, Height: current.height},
		diff:             diff,
	}, nil
}

func pixelsDifferAt(previous, current *rgbaImage, x, y int) bool {
	if x >= previous.width || y >= previous.height || x >= current.width || y >= current.height {
		return true
	}
	previousIndex := (y*previous.width + x) * 4
	currentIndex := (y*current.width + x) * 4
	total := 0
	for channel := range 4 {
		total += absInt(int(previous.pix[previousIndex+channel]) - int(current.pix[currentIndex+channel]))
	}
	return total > colorThreshold
}

func absInt(value int) int {
	if value < 0 {
		return -value
	}
	return value
}

func loadPNG(path string) (*rgbaImage, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	decoded, err := png.Decode(file)
	if err != nil {
		return nil, err
	}
	bounds := decoded.Bounds()
	width, height := bounds.Dx(), bounds.Dy()
	target := image.NewNRGBA(image.Rect(0, 0, width, height))
	draw.Draw(target, target.Bounds(), decoded, bounds.Min, draw.Src)
	return &rgbaImage{width: width, height: height, pix: target.Pix}, nil
}

func recordNewScreenshot(current screenshotFile, key, outputDir string) (ScreenshotEntry, error) {
	asset := path.Join("new", current.app, current.device, current.state+".png")
	if err := copyAsset(current.path, outputDir, asset); err != nil {
		return ScreenshotEntry{}, err
	}
	return ScreenshotEntry{
		App:    current.app,
		Device: current.device,
		State:  current.state,
		Key:    key,
		Anchor: anchorFor("new", current.app, current.device, current.state),
		Asset:  asset,
	}, nil
}

func recordRemovedScreenshot(previous screenshotFile, key, outputDir string) (ScreenshotEntry, error) {
	asset := path.Join("removed", previous.app, previous.device, previous.state+".png")
	if err := copyAsset(previous.path, outputDir, asset); err != nil {
		return ScreenshotEntry{}, err
	}
	return ScreenshotEntry{
		App:    previous.app,
		Device: previous.device,
		State:  previous.state,
		Key:    key,
		Anchor: anchorFor("removed", previous.app, previous.device, previous.state),
		Asset:  asset,
	}, nil
}

func recordChangedScreenshot(
	current, previous screenshotFile,
	comparison *imageComparison,
	key, outputDir string,
) (ChangedEntry, error) {
	baseAsset := path.Join("changes", current.app, current.device, current.state)
	previousAsset := path.Join(baseAsset, "previous.png")
	currentAsset := path.Join(baseAsset, "current.png")
	diffAsset := path.Join(baseAsset, "diff.png")
	if err := copyAsset(previous.path, outputDir, previousAsset); err != nil {
		return ChangedEntry{}, err
	}
	if err := copyAsset(current.path, outputDir, currentAsset); err != nil {
		return ChangedEntry{}, err
	}
	if err := writePNG(filepath.Join(outputDir, filepath.FromSlash(diffAsset)), comparison.diff); err != nil {
		return ChangedEntry{}, err
	}
	return ChangedEntry{
		App:              current.app,
		Device:           current.device,
		State:            current.state,
		Key:              key,
		Anchor:           anchorFor("change", current.app, current.device, current.state),
		DiffPixels:       comparison.diffPixels,
		ComparisonPixels: comparison.comparisonPixels,
		Previous:         comparison.previous,
		Current:          comparison.current,
		Assets:           Assets{Previous: previousAsset, Current: currentAsset, Diff: diffAsset},
	}, nil
}

func copyAsset(sourcePath, outputDir, asset string) error {
	data, err := os.ReadFile(sourcePath)
	if err != nil {
		return err
	}
	target := filepath.Join(outputDir, filepath.FromSlash(asset))
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return err
	}
	return os.WriteFile(target, data, 0o644)
}

func writePNG(target string, img image.Image) error {
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return err
	}
	file, err := os.Create(target)
	if err != nil {
		return err
	}
	if err := png.Encode(file, img); err != nil {
		file.Close()
		return err
	}
	return file.Close()
}

func anchorFor(prefix, app, device, state string) string {
	return nonAnchorCharacters.ReplaceAllString(prefix+"-"+app+"-"+device+"-"+state, "-")
}

func renderReport(results Results) string {
	var builder strings.Builder
	builder.WriteString(`<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>MemoryWell visual screenshot diff</title>
    <style>
      :root { color-scheme: light; font-family: system-ui, sans-serif; }
      body { margin: 0 auto; max-width: 1600px; padding: 2rem; color: #1f2933; background: #f8fafc; }
      h1 { margin-top: 0; }
      .summary { display: flex; flex-wrap: wrap; gap: 1rem; margin: 1rem 0 2rem; }
      .summary span { background: #fff; border: 1px solid #d9e2ec; border-radius: 8px; padding: 0.75rem 1rem; }
      .change { background: #fff; border: 1px solid #d9e2ec; border-radius: 12px; margin-bottom: 2rem; padding: 1rem 1.25rem; }
      .change h2 { margin-top: 0; font-size: 1.15rem; }
      .compare { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1rem; align-items: start; }
      figure { margin: 0; }
      figure img { display: block; width: 100%; height: auto; border: 1px solid #d9e2ec; background: #fff; }
      figcaption { font-size: 0.85rem; font-weight: 600; margin-bottom: 0.4rem; }
      .tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 1rem; }
      .tile { background: #fff; border: 1px solid #d9e2ec; border-radius: 8px; padding: 0.75rem; }
      .empty { color: #52606d; }
      @media (max-width: 960px) { .compare { grid-template-columns: 1fr; } }
    </style>
  </head>
  <body>
    <h1>MemoryWell visual screenshot diff</h1>
`)
	fmt.Fprintf(&builder, "    <p>Baseline: %s</p>\n", html.EscapeString(results.Baseline.Label))
	fmt.Fprintf(
		&builder,
		"    <div class=\"summary\">\n      <span>Changed: <strong>%d</strong></span>\n      <span>New: <strong>%d</strong></span>\n      <span>Removed: <strong>%d</strong></span>\n      <span>Unchanged omitted: <strong>%d</strong></span>\n    </div>\n",
		results.Summary.Changed,
		results.Summary.New,
		results.Summary.Removed,
		results.Summary.Unchanged,
	)
	renderReportSections(&builder, results)
	builder.WriteString("  </body>\n</html>\n")
	return builder.String()
}

func renderReportSections(builder *strings.Builder, results Results) {
	if len(results.Changed) == 0 {
		builder.WriteString(`    <p class="empty">No changed screenshots.</p>` + "\n")
	} else {
		builder.WriteString("    <h2>Changed screenshots</h2>\n")
		for _, entry := range results.Changed {
			renderChangedSection(builder, entry)
		}
	}
	if len(results.NewScreenshots) > 0 {
		builder.WriteString("    <h2>New screenshots (no baseline)</h2>\n    <div class=\"tiles\">\n")
		for _, entry := range results.NewScreenshots {
			renderTile(builder, entry, "new")
		}
		builder.WriteString("    </div>\n")
	}
	if len(results.Removed) > 0 {
		builder.WriteString("    <h2>Removed screenshots</h2>\n    <div class=\"tiles\">\n")
		for _, entry := range results.Removed {
			renderTile(builder, entry, "removed")
		}
		builder.WriteString("    </div>\n")
	}
}

func renderChangedSection(builder *strings.Builder, entry ChangedEntry) {
	label := html.EscapeString(entry.App + " / " + entry.Device + " / " + entry.State)
	percent := percentage(entry.DiffPixels, entry.ComparisonPixels)
	fmt.Fprintf(
		builder,
		"    <section class=\"change\" id=\"%s\">\n      <h2>%s</h2>\n      <p>%s changed pixels (%.2f%%) · previous %d×%d · current %d×%d</p>\n      <div class=\"compare\">\n",
		html.EscapeString(entry.Anchor),
		label,
		formatInt(entry.DiffPixels),
		percent,
		entry.Previous.Width,
		entry.Previous.Height,
		entry.Current.Width,
		entry.Current.Height,
	)
	renderFigure(builder, "Previous", entry.Assets.Previous, "Previous "+entry.Key)
	renderFigure(builder, "Current", entry.Assets.Current, "Current "+entry.Key)
	renderFigure(builder, "Pixel diff overlay", entry.Assets.Diff, "Pixel diff "+entry.Key)
	builder.WriteString("      </div>\n    </section>\n")
}

func renderFigure(builder *strings.Builder, caption, source, alt string) {
	fmt.Fprintf(
		builder,
		"        <figure>\n          <figcaption>%s</figcaption>\n          <img src=\"%s\" alt=\"%s\" loading=\"lazy\" />\n        </figure>\n",
		html.EscapeString(caption),
		html.EscapeString(source),
		html.EscapeString(alt),
	)
}

func renderTile(builder *strings.Builder, entry ScreenshotEntry, kind string) {
	label := html.EscapeString(entry.App + " / " + entry.Device + " / " + entry.State + " (" + kind + ")")
	fmt.Fprintf(
		builder,
		"      <figure class=\"tile\" id=\"%s\">\n        <figcaption>%s</figcaption>\n        <img src=\"%s\" alt=\"%s\" loading=\"lazy\" />\n      </figure>\n",
		html.EscapeString(entry.Anchor),
		label,
		html.EscapeString(entry.Asset),
		html.EscapeString(kind+" "+entry.Key),
	)
}

func percentage(part, total int) float64 {
	if total <= 0 {
		total = 1
	}
	return float64(part) / float64(total) * 100
}

func formatInt(value int) string {
	text := strconv.Itoa(value)
	if len(text) <= 3 {
		return text
	}
	first := len(text) % 3
	if first == 0 {
		first = 3
	}
	var builder strings.Builder
	builder.WriteString(text[:first])
	for index := first; index < len(text); index += 3 {
		builder.WriteByte(',')
		builder.WriteString(text[index : index+3])
	}
	return builder.String()
}

// RenderSummary renders a concise GitHub Actions Markdown summary.
func RenderSummary(results Results, reportURL string) string {
	return renderSummary(results, reportURL, "")
}

func renderSummary(results Results, reportURL, galleryURL string) string {
	if reportURL == "" {
		reportURL = defaultReportURL
	}
	lines := []string{
		"### Visual screenshot comparison",
		"",
		"- Baseline: " + results.Baseline.Label,
		fmt.Sprintf("- Changed: **%d**", results.Summary.Changed),
		fmt.Sprintf("- New: **%d**", results.Summary.New),
		fmt.Sprintf("- Removed: **%d**", results.Summary.Removed),
		fmt.Sprintf("- Unchanged (omitted): %d", results.Summary.Unchanged),
		fmt.Sprintf("- [Visual diff report](%s) (`web-screenshot-diff` artifact → `index.html`)", reportURL),
	}
	if galleryURL != "" {
		lines = append(lines, fmt.Sprintf("- [Browse screenshot gallery](%s)", galleryURL))
	}
	lines = append(lines, "")
	if len(results.Changed) == 0 && len(results.NewScreenshots) == 0 && len(results.Removed) == 0 {
		lines = append(lines, "No visual screenshot changes detected.", "")
		return strings.Join(lines, "\n") + "\n"
	}
	if len(results.Changed) > 0 {
		lines = appendChangedSummary(lines, results.Changed, reportURL)
	}
	if len(results.NewScreenshots) > 0 {
		lines = append(lines,
			"#### New screenshots",
			"",
			"| App | Device | State | Details |",
			"| --- | --- | --- | --- |",
		)
		for _, entry := range results.NewScreenshots {
			lines = append(lines, fmt.Sprintf("| %s | %s | %s | [screenshot](%s) |", entry.App, entry.Device, entry.State, reportURL))
		}
		lines = append(lines, "")
	}
	if len(results.Removed) > 0 {
		lines = append(lines,
			"#### Removed screenshots",
			"",
			"| App | Device | State | Details |",
			"| --- | --- | --- | --- |",
		)
		for _, entry := range results.Removed {
			lines = append(lines, fmt.Sprintf("| %s | %s | %s | [previous screenshot](%s) |", entry.App, entry.Device, entry.State, reportURL))
		}
		lines = append(lines, "")
	}
	return strings.Join(lines, "\n") + "\n"
}

func appendChangedSummary(lines []string, entries []ChangedEntry, reportURL string) []string {
	lines = append(lines,
		"#### Changed screenshots",
		"",
		"| App | Device | State | Pixel diff | Details |",
		"| --- | --- | --- | --- | --- |",
	)
	for _, entry := range entries {
		percent := percentage(entry.DiffPixels, entry.ComparisonPixels)
		lines = append(lines, fmt.Sprintf(
			"| %s | %s | %s | %s px (%.2f%%) | [previous / current / diff](%s) |",
			entry.App,
			entry.Device,
			entry.State,
			formatInt(entry.DiffPixels),
			percent,
			reportURL,
		))
	}
	return append(lines, "")
}

// AppendSummary appends a summary rendered from a results file.
func AppendSummary(opts SummaryOptions) error {
	data, err := os.ReadFile(opts.Results)
	if err != nil {
		return err
	}
	var results Results
	if err := json.Unmarshal(data, &results); err != nil {
		return err
	}
	markdown := renderSummary(results, opts.ReportURL, opts.GalleryURL)
	if opts.SummaryFile == "" {
		out := opts.Out
		if out == nil {
			out = os.Stdout
		}
		_, err = io.WriteString(out, markdown)
		return err
	}
	file, err := os.OpenFile(opts.SummaryFile, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return err
	}
	if _, err := io.WriteString(file, markdown); err != nil {
		file.Close()
		return err
	}
	return file.Close()
}
