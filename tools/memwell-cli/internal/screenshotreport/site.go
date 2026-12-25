package screenshotreport

import (
	"errors"
	"fmt"
	"html"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

// AssembleOptions configures publishing one report into the Pages site tree.
type AssembleOptions struct {
	Site      string
	Report    string
	Output    string
	Kind      string
	PRNumber  int
	MaxPRs    int
	UpdatedAt time.Time
	RunURL    string
	Out       io.Writer
}

type prReport struct {
	number int
	dir    string
	meta   ReportMeta
	at     time.Time
}

// AssembleSite copies an existing site snapshot, adds or replaces one report
// under nightly/ or pr/<number>/, prunes older PR reports, and rebuilds the
// root index page.
func AssembleSite(opts AssembleOptions) error {
	if err := validateAssembleOptions(opts); err != nil {
		return err
	}
	reportDir, err := filepath.Abs(opts.Report)
	if err != nil {
		return err
	}
	manifest, hasManifest, dashboard, err := loadAssembleReport(reportDir)
	if err != nil {
		return err
	}
	outputDir, err := filepath.Abs(opts.Output)
	if err != nil {
		return err
	}
	siteDir, err := absOptional(opts.Site)
	if err != nil {
		return err
	}
	if siteDir != "" && samePath(siteDir, outputDir) {
		return errors.New("site and output directories must differ")
	}
	if err := prepareSiteOutput(outputDir, siteDir); err != nil {
		return err
	}
	targetRel := reportTargetPath(opts)
	targetDir := filepath.Join(outputDir, targetRel)
	if err := replaceTargetReport(reportDir, targetDir); err != nil {
		return err
	}
	if err := writeReportMeta(targetDir, reportMetaFor(opts, manifest, hasManifest, dashboard)); err != nil {
		return err
	}
	maxPRs := opts.MaxPRs
	if maxPRs <= 0 {
		maxPRs = DefaultMaxPRs
	}
	prs, err := prunePRReports(outputDir, maxPRs)
	if err != nil {
		return err
	}
	if err := renderRootIndex(outputDir, prs, maxPRs); err != nil {
		return err
	}
	if opts.Out != nil {
		fmt.Fprintf(
			opts.Out,
			"Assembled screenshot report site at %s (%s, %d PR report(s) retained).\n",
			outputDir,
			targetRel,
			len(prs),
		)
	}
	return nil
}

func validateAssembleOptions(opts AssembleOptions) error {
	if opts.Report == "" || opts.Output == "" {
		return errors.New("assemble requires report and output directories")
	}
	if opts.Kind != "nightly" && opts.Kind != "pr" {
		return errors.New("kind must be nightly or pr")
	}
	if opts.Kind == "pr" && opts.PRNumber <= 0 {
		return errors.New("pr report requires a positive PR number")
	}
	return nil
}

func loadAssembleReport(reportDir string) (Manifest, bool, *dashboardMeta, error) {
	manifestPath := filepath.Join(reportDir, ManifestFileName)
	manifest, hasManifest, err := loadOptionalManifest(manifestPath)
	if err != nil {
		return Manifest{}, false, nil, err
	}
	dashboard, hasDashboard, err := loadDashboardMeta(reportDir)
	if err != nil {
		return Manifest{}, false, nil, err
	}
	if !hasManifest && !hasDashboard {
		return Manifest{}, false, nil, errors.New("invalid report manifest: report directory must contain manifest.json or dashboard.json")
	}
	return manifest, hasManifest, dashboard, nil
}

func loadOptionalManifest(path string) (Manifest, bool, error) {
	info, err := os.Lstat(path)
	if errors.Is(err, os.ErrNotExist) {
		return Manifest{}, false, nil
	}
	if err != nil {
		return Manifest{}, false, err
	}
	if info.Mode()&os.ModeSymlink != 0 || !info.Mode().IsRegular() {
		return Manifest{}, false, errors.New("manifest.json must be a regular non-symlink file")
	}
	manifest, err := LoadManifest(path)
	if err != nil {
		return Manifest{}, false, fmt.Errorf("invalid report manifest: %w", err)
	}
	return manifest, true, nil
}

func prepareSiteOutput(outputDir, siteDir string) error {
	if err := os.RemoveAll(outputDir); err != nil {
		return err
	}
	if siteDir != "" {
		if err := copyExistingSite(siteDir, outputDir); err != nil {
			return err
		}
	}
	return os.MkdirAll(outputDir, 0o755)
}

func copyExistingSite(siteDir, outputDir string) error {
	info, err := os.Stat(siteDir)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return nil
	}
	if err := os.MkdirAll(outputDir, 0o755); err != nil {
		return err
	}
	return copyTree(siteDir, outputDir)
}

func reportTargetPath(opts AssembleOptions) string {
	if opts.Kind == "pr" {
		return filepath.Join("pr", strconv.Itoa(opts.PRNumber))
	}
	return "nightly"
}

func replaceTargetReport(reportDir, targetDir string) error {
	if err := os.RemoveAll(targetDir); err != nil {
		return err
	}
	if err := os.MkdirAll(targetDir, 0o755); err != nil {
		return err
	}
	return copyTree(reportDir, targetDir)
}

func reportMetaFor(opts AssembleOptions, manifest Manifest, hasManifest bool, dashboard *dashboardMeta) ReportMeta {
	updatedAt := opts.UpdatedAt
	if updatedAt.IsZero() {
		updatedAt = time.Now().UTC()
	}
	meta := ReportMeta{
		Kind:           opts.Kind,
		UpdatedAt:      updatedAt.UTC().Format(time.RFC3339),
		RunURL:         opts.RunURL,
		HasScreenshots: hasManifest,
		Summary:        manifest.Summary,
		GeneratedAt:    manifest.GeneratedAt,
	}
	if opts.Kind == "pr" {
		meta.PRNumber = opts.PRNumber
	}
	if dashboard != nil {
		meta.Title = dashboard.Title
		meta.CandidateSha = dashboard.CandidateSha
		meta.Conclusion = dashboard.Conclusion
		meta.Status = dashboard.Status
		meta.RunAttempt = dashboard.RunAttempt
		if dashboard.GeneratedAt != "" {
			meta.GeneratedAt = dashboard.GeneratedAt
		}
	}
	return meta
}

func samePath(left, right string) bool {
	if left == right {
		return true
	}
	leftInfo, leftErr := os.Stat(left)
	rightInfo, rightErr := os.Stat(right)
	return leftErr == nil && rightErr == nil && os.SameFile(leftInfo, rightInfo)
}

func prunePRReports(siteDir string, maxPRs int) ([]prReport, error) {
	prRoot := filepath.Join(siteDir, "pr")
	entries, err := os.ReadDir(prRoot)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	reports := make([]prReport, 0, len(entries))
	for _, entry := range entries {
		if !entry.IsDir() {
			continue
		}
		number, parseErr := strconv.Atoi(entry.Name())
		if parseErr != nil || number <= 0 {
			continue
		}
		dir := filepath.Join(prRoot, entry.Name())
		meta := loadReportMeta(dir)
		reports = append(reports, prReport{
			number: number,
			dir:    dir,
			meta:   meta,
			at:     meta.updatedTime(),
		})
	}
	sort.Slice(reports, func(left, right int) bool {
		if !reports[left].at.Equal(reports[right].at) {
			return reports[left].at.After(reports[right].at)
		}
		return reports[left].number > reports[right].number
	})
	for index := maxPRs; index < len(reports); index++ {
		if err := os.RemoveAll(reports[index].dir); err != nil {
			return nil, err
		}
	}
	if len(reports) > maxPRs {
		reports = reports[:maxPRs]
	}
	return reports, nil
}

func renderRootIndex(siteDir string, prs []prReport, maxPRs int) error {
	if err := writeSiteThemeAssets(siteDir); err != nil {
		return err
	}
	nightlyDir := filepath.Join(siteDir, "nightly")
	hasNightly := false
	var nightlyMeta ReportMeta
	if info, err := os.Stat(nightlyDir); err == nil && info.IsDir() {
		hasNightly = true
		nightlyMeta = loadReportMeta(nightlyDir)
	}
	if len(prs) > maxPRs {
		prs = prs[:maxPRs]
	}

	var builder strings.Builder
	builder.WriteString(`<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="color-scheme" content="light dark" />
    <title>MemoryWell CI Dashboard</title>
    <link rel="stylesheet" href="./` + reportThemeCSSFileName + `" />
    <script src="./` + reportThemeJSFileName + `"></script>
    <script>
      if (window.MemoryWellReportTheme) {
        window.MemoryWellReportTheme.applyStoredReportTheme();
      }
    </script>
    <style>
      :root { font-family: var(--report-font-sans); }
      * { box-sizing: border-box; }
      body {
        margin: 0 auto;
        max-width: 880px;
        padding: var(--report-space-6);
        background: var(--report-bg);
        color: var(--report-text);
        line-height: var(--report-line-height);
      }
      header {
        display: flex;
        flex-wrap: wrap;
        align-items: flex-start;
        justify-content: space-between;
        gap: var(--report-space-4);
        margin-bottom: var(--report-space-4);
      }
      h1 {
        margin: 0;
        font-size: var(--report-font-size-xl);
        line-height: 1.15;
        letter-spacing: -0.02em;
      }
      h2 { margin-top: 0; font-size: var(--report-font-size-lg); }
      section {
        margin: var(--report-space-4) 0;
        padding: var(--report-space-4) var(--report-space-5);
        border: var(--report-border-width) solid var(--report-border);
        border-radius: var(--report-radius-lg);
        background: var(--report-surface);
        box-shadow: var(--report-shadow-sm);
      }
      ul { margin: 0; padding-left: 1.25rem; }
      li { margin: 0.5rem 0; }
      a { color: var(--report-primary); font-weight: 600; }
      .meta { color: var(--report-text-muted); font-size: var(--report-font-size-sm); }
      .empty { color: var(--report-text-muted); }
      .theme-picker {
        display: flex;
        flex-direction: column;
        gap: var(--report-space-1);
        min-width: 0;
        margin: 0;
        padding: var(--report-space-2);
        border: var(--report-border-width) solid var(--report-border);
        border-radius: var(--report-radius-md);
        background: var(--report-surface);
      }
      .theme-picker legend {
        padding: 0;
        color: var(--report-text-muted);
        font-size: var(--report-font-size-xs);
        font-weight: 700;
        letter-spacing: 0.04em;
        text-transform: uppercase;
      }
      .theme-options { display: flex; flex-wrap: wrap; gap: var(--report-space-1); }
      .theme-option {
        padding: 0.4rem 0.75rem;
        border: var(--report-border-width) solid var(--report-border);
        border-radius: var(--report-radius-sm);
        background: var(--report-surface-variant);
        color: var(--report-text);
        font-size: var(--report-font-size-sm);
        font-weight: 600;
        line-height: 1.25;
        cursor: pointer;
      }
      .theme-option.is-active,
      .theme-option[aria-pressed='true'] {
        border-color: var(--report-primary);
        background: var(--report-primary);
        color: var(--report-primary-contrast);
      }
      :where(a, button):focus-visible {
        outline: var(--report-focus-width) solid var(--report-focus);
        outline-offset: 2px;
      }
      @media (max-width: 600px) {
        body { padding: var(--report-space-4); }
        header { flex-direction: column; }
        .theme-picker { width: 100%; }
      }
    </style>
  </head>
  <body>
    <header>
      <h1>MemoryWell CI Dashboard</h1>
      <fieldset class="theme-picker" aria-labelledby="report-theme-label">
        <legend id="report-theme-label">Report theme</legend>
        <div class="theme-options">
          <button type="button" class="theme-option" data-report-theme-option="system" aria-pressed="true">System</button>
          <button type="button" class="theme-option" data-report-theme-option="light" aria-pressed="false">Light</button>
          <button type="button" class="theme-option" data-report-theme-option="dark" aria-pressed="false">Dark</button>
        </div>
      </fieldset>
    </header>
`)
	builder.WriteString("    <section>\n      <h2>Latest nightly report</h2>\n")
	if hasNightly {
		label := "Nightly screenshot gallery"
		if nightlyMeta.Title != "" {
			label = "Nightly CI dashboard — " + nightlyMeta.Title
		}
		writeReportLink(&builder, "nightly/", label, nightlyMeta)
	} else {
		builder.WriteString("      <p class=\"empty\">No nightly report has been published yet.</p>\n")
	}
	builder.WriteString("    </section>\n    <section>\n      <h2>Recent pull request reports (last ")
	builder.WriteString(strconv.Itoa(maxPRs))
	builder.WriteString(")</h2>\n")
	if len(prs) == 0 {
		builder.WriteString("      <p class=\"empty\">No pull request reports have been published yet.</p>\n")
	} else {
		builder.WriteString("      <ul>\n")
		for _, report := range prs {
			label := fmt.Sprintf("PR #%d screenshot gallery", report.number)
			if report.meta.Title != "" {
				label = fmt.Sprintf("PR #%d — %s", report.number, report.meta.Title)
			}
			builder.WriteString("        <li>")
			writeReportLink(&builder, fmt.Sprintf("pr/%d/", report.number), label, report.meta)
			builder.WriteString("</li>\n")
		}
		builder.WriteString("      </ul>\n")
	}
	builder.WriteString(`    </section>
    <script>
      if (window.MemoryWellReportTheme) {
        window.MemoryWellReportTheme.initReportTheme();
      }
    </script>
  </body>
</html>
`)
	return os.WriteFile(filepath.Join(siteDir, indexFileName), []byte(builder.String()), 0o644)
}

func writeReportLink(builder *strings.Builder, href, label string, meta ReportMeta) {
	fmt.Fprintf(builder, "<a href=\"%s\">%s</a>", html.EscapeString(href), html.EscapeString(label))
	if meta.UpdatedAt != "" {
		fmt.Fprintf(builder, " <span class=\"meta\">updated %s</span>", html.EscapeString(meta.UpdatedAt))
	}
	if meta.GeneratedAt != "" {
		fmt.Fprintf(builder, " <span class=\"meta\">· generated %s</span>", html.EscapeString(meta.GeneratedAt))
	}
	if meta.CandidateSha != "" {
		sha := meta.CandidateSha
		if len(sha) > 12 {
			sha = sha[:12]
		}
		fmt.Fprintf(builder, " <span class=\"meta\">· candidate <code>%s</code></span>", html.EscapeString(sha))
	}
	if meta.RunAttempt > 0 {
		fmt.Fprintf(builder, " <span class=\"meta\">· attempt %d</span>", meta.RunAttempt)
	}
	if meta.Conclusion != "" || meta.Status != "" {
		conclusion := meta.Conclusion
		if conclusion == "" {
			conclusion = meta.Status
		}
		fmt.Fprintf(builder, " <span class=\"meta\">· result %s</span>", html.EscapeString(conclusion))
	}
	if meta.HasScreenshots {
		fmt.Fprintf(
			builder,
			" <span class=\"meta\">· %d changed, %d new, %d removed, %d unchanged</span>",
			meta.Summary.Changed,
			meta.Summary.New,
			meta.Summary.Removed,
			meta.Summary.Unchanged,
		)
	} else if meta.Title != "" || meta.Status != "" {
		builder.WriteString(" <span class=\"meta\">· screenshots not included</span>")
	}
	if meta.RunURL != "" {
		fmt.Fprintf(builder, " <span class=\"meta\">· <a href=\"%s\">run</a></span>", html.EscapeString(meta.RunURL))
	}
}

const indexFileName = "index.html"
