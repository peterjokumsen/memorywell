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
	manifest, err := LoadManifest(filepath.Join(reportDir, ManifestFileName))
	if err != nil {
		return fmt.Errorf("invalid report manifest: %w", err)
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
	if err := writeReportMeta(targetDir, reportMetaFor(opts, manifest)); err != nil {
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

func reportMetaFor(opts AssembleOptions, manifest Manifest) ReportMeta {
	updatedAt := opts.UpdatedAt
	if updatedAt.IsZero() {
		updatedAt = time.Now().UTC()
	}
	meta := ReportMeta{
		Kind:      opts.Kind,
		UpdatedAt: updatedAt.UTC().Format(time.RFC3339),
		RunURL:    opts.RunURL,
		Summary:   manifest.Summary,
	}
	if opts.Kind == "pr" {
		meta.PRNumber = opts.PRNumber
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
    <title>MemoryWell screenshot reports</title>
    <style>
      :root { color-scheme: light; font-family: system-ui, sans-serif; }
      body { margin: 0 auto; max-width: 880px; padding: 2rem; color: #1c201d; background: #f4f3ee; }
      h1 { margin-top: 0; }
      section { background: #fff; border: 1px solid #dcd8cd; border-radius: 12px; padding: 1rem 1.25rem; margin: 1rem 0; }
      h2 { margin-top: 0; font-size: 1.15rem; }
      ul { margin: 0; padding-left: 1.25rem; }
      li { margin: 0.5rem 0; }
      a { color: #4a6048; font-weight: 600; }
      .meta { color: #666e65; font-size: 0.85rem; }
      .empty { color: #666e65; }
    </style>
  </head>
  <body>
    <h1>MemoryWell screenshot reports</h1>
`)
	builder.WriteString("    <section>\n      <h2>Latest nightly report</h2>\n")
	if hasNightly {
		writeReportLink(&builder, "nightly/", "Nightly screenshot gallery", nightlyMeta)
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
			builder.WriteString("        <li>")
			writeReportLink(&builder, fmt.Sprintf("pr/%d/", report.number), fmt.Sprintf("PR #%d screenshot gallery", report.number), report.meta)
			builder.WriteString("</li>\n")
		}
		builder.WriteString("      </ul>\n")
	}
	builder.WriteString("    </section>\n  </body>\n</html>\n")
	return os.WriteFile(filepath.Join(siteDir, indexFileName), []byte(builder.String()), 0o644)
}

func writeReportLink(builder *strings.Builder, href, label string, meta ReportMeta) {
	fmt.Fprintf(builder, "<a href=\"%s\">%s</a>", html.EscapeString(href), html.EscapeString(label))
	if meta.UpdatedAt != "" {
		fmt.Fprintf(builder, " <span class=\"meta\">updated %s</span>", html.EscapeString(meta.UpdatedAt))
	}
	if meta.Summary.Total > 0 || meta.UpdatedAt != "" {
		fmt.Fprintf(
			builder,
			" <span class=\"meta\">· %d changed, %d new, %d removed, %d unchanged</span>",
			meta.Summary.Changed,
			meta.Summary.New,
			meta.Summary.Removed,
			meta.Summary.Unchanged,
		)
	}
	if meta.RunURL != "" {
		fmt.Fprintf(builder, " <span class=\"meta\">· <a href=\"%s\">run</a></span>", html.EscapeString(meta.RunURL))
	}
}

const indexFileName = "index.html"
