// Package screenshotreport converts Playwright screenshots and visual-diff
// results into a platform-agnostic gallery manifest and assembles the
// GitHub Pages site that hosts the report app.
package screenshotreport

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
	"time"
)

const (
	SchemaVersion = 1

	PlatformWeb    = "web"
	PlatformMobile = "mobile"

	StatusChanged   = "changed"
	StatusNew       = "new"
	StatusRemoved   = "removed"
	StatusUnchanged = "unchanged"

	statusNotRun = "not-run"

	ManifestFileName = "manifest.json"
	MetaFileName     = "meta.json"
	DefaultMaxPRs    = 5
)

// Baseline describes the comparison baseline used for a manifest.
type Baseline struct {
	Label string         `json:"label"`
	Run   *RunProvenance `json:"run,omitempty"`
}

// RunProvenance records verified source-run identifiers when available.
type RunProvenance struct {
	RunID       any    `json:"runId,omitempty"`
	RunURL      string `json:"runUrl,omitempty"`
	Commit      string `json:"commit,omitempty"`
	Branch      string `json:"branch,omitempty"`
	PullRequest int    `json:"pullRequest,omitempty"`
	CapturedAt  string `json:"capturedAt,omitempty"`
	Status      string `json:"status,omitempty"`
	Scope       string `json:"scope,omitempty"`
}

// CaptureInfo records capture completeness separately from comparison data.
type CaptureInfo struct {
	Status   string         `json:"status,omitempty"`
	Scope    string         `json:"scope,omitempty"`
	Complete *bool          `json:"complete,omitempty"`
	Apps     []string       `json:"apps,omitempty"`
	Run      *RunProvenance `json:"run,omitempty"`
}

// ComparisonInfo records comparison completeness separately from capture data.
type ComparisonInfo struct {
	Status   string         `json:"status,omitempty"`
	Complete *bool          `json:"complete,omitempty"`
	Run      *RunProvenance `json:"run,omitempty"`
}

// Summary counts entries by status.
type Summary struct {
	Changed   int `json:"changed"`
	New       int `json:"new"`
	Removed   int `json:"removed"`
	Unchanged int `json:"unchanged"`
	Total     int `json:"total"`
}

// Images holds relative paths to the images for one screenshot entry.
type Images struct {
	Current  string `json:"current,omitempty"`
	Previous string `json:"previous,omitempty"`
	Diff     string `json:"diff,omitempty"`
}

// Entry is one generic platform/app/device/state screenshot in a manifest.
type Entry struct {
	Platform         string `json:"platform"`
	App              string `json:"app"`
	Device           string `json:"device"`
	State            string `json:"state"`
	Status           string `json:"status"`
	Images           Images `json:"images"`
	DiffPixels       int    `json:"diffPixels,omitempty"`
	ComparisonPixels int    `json:"comparisonPixels,omitempty"`
}

// Manifest is the platform-agnostic screenshot report contract.
type Manifest struct {
	SchemaVersion int                `json:"schemaVersion"`
	GeneratedAt   string             `json:"generatedAt"`
	Baseline      *Baseline          `json:"baseline,omitempty"`
	Current       *RunProvenance     `json:"current,omitempty"`
	Capture       *CaptureInfo       `json:"capture,omitempty"`
	Comparison    *ComparisonInfo    `json:"comparison,omitempty"`
	Expected      []ExpectedScenario `json:"expected,omitempty"`
	Summary       Summary            `json:"summary"`
	Entries       []Entry            `json:"entries"`
}

// ReportMetadata carries optional capture-job provenance consumed by the
// manifest builder without changing the manifest contract.
type ReportMetadata struct {
	Baseline   *Baseline       `json:"baseline,omitempty"`
	Current    *RunProvenance  `json:"current,omitempty"`
	Capture    *CaptureInfo    `json:"capture,omitempty"`
	Comparison *ComparisonInfo `json:"comparison,omitempty"`
}

// LoadReportMetadata reads an optional provenance metadata file.
func LoadReportMetadata(file string) (*ReportMetadata, error) {
	data, err := os.ReadFile(file)
	if err != nil {
		return nil, err
	}
	var metadata ReportMetadata
	if err := json.Unmarshal(data, &metadata); err != nil {
		return nil, fmt.Errorf("parse report metadata %s: %w", file, err)
	}
	return &metadata, nil
}

// SummaryForEntries computes manifest counts from a list of entries.
func SummaryForEntries(entries []Entry) Summary {
	var summary Summary
	for _, entry := range entries {
		switch entry.Status {
		case StatusChanged:
			summary.Changed++
		case StatusNew:
			summary.New++
		case StatusRemoved:
			summary.Removed++
		case StatusUnchanged:
			summary.Unchanged++
		}
	}
	summary.Total = len(entries)
	return summary
}

// Validate checks a manifest against the documented contract.
func (manifest Manifest) Validate() error {
	problems := manifestProblems(manifest)
	if len(problems) == 0 {
		return nil
	}
	return errors.New(strings.Join(problems, "; "))
}

func manifestProblems(manifest Manifest) []string {
	var problems []string
	add := func(format string, args ...any) {
		problems = append(problems, fmt.Sprintf(format, args...))
	}
	if manifest.SchemaVersion != SchemaVersion {
		add("schemaVersion must be %d", SchemaVersion)
	}
	if _, err := time.Parse(time.RFC3339, manifest.GeneratedAt); err != nil {
		add("generatedAt must be an RFC3339 timestamp")
	}
	if manifest.Baseline != nil && strings.TrimSpace(manifest.Baseline.Label) == "" {
		add("baseline.label must not be empty")
	}
	validateRunProvenance("current", manifest.Current, add)
	validateRunProvenance("baseline.run", manifest.Baseline.RunOrNil(), add)
	validateCaptureInfo(manifest.Capture, add)
	validateComparisonInfo(manifest.Comparison, add)
	if manifest.Entries == nil {
		add("entries must be an array")
	}
	validateExpectedScenarios(manifest.Expected, add)
	seen := map[string]bool{}
	for index, entry := range manifest.Entries {
		manifestEntryProblems(index, entry, seen, add)
	}
	expected := SummaryForEntries(manifest.Entries)
	if manifest.Summary != expected {
		add("summary %+v does not match entries %+v", manifest.Summary, expected)
	}
	return problems
}

func manifestEntryProblems(index int, entry Entry, seen map[string]bool, add func(string, ...any)) {
	prefix := fmt.Sprintf("entries[%d]", index)
	if entry.Platform != PlatformWeb && entry.Platform != PlatformMobile {
		add("%s.platform must be web or mobile", prefix)
	}
	for name, value := range map[string]string{
		"app":    entry.App,
		"device": entry.Device,
		"state":  entry.State,
	} {
		if strings.TrimSpace(value) == "" {
			add("%s.%s must not be empty", prefix, name)
		}
	}
	if entry.App != "" && entry.Device != "" && entry.State != "" {
		key := entry.Platform + "/" + entry.App + "/" + entry.Device + "/" + entry.State
		if seen[key] {
			add("%s duplicates %s", prefix, key)
		}
		seen[key] = true
	}
	if !validStatus(entry.Status) {
		add("%s.status must be changed, new, removed, or unchanged", prefix)
		return
	}
	validateImages(prefix, entry, add)
	if entry.Status == StatusChanged {
		if entry.DiffPixels <= 0 {
			add("%s.diffPixels must be greater than 0 for changed entries", prefix)
		}
		if entry.ComparisonPixels <= 0 {
			add("%s.comparisonPixels must be greater than 0 for changed entries", prefix)
		}
	}
}

func (baseline *Baseline) RunOrNil() *RunProvenance {
	if baseline == nil {
		return nil
	}
	return baseline.Run
}

var captureStatuses = map[string]bool{
	"succeeded": true, "failed": true, "partial": true, statusNotRun: true, "unknown": true,
}

var comparisonStatuses = map[string]bool{
	"compared": true, "awaiting-baseline": true, "unavailable": true, "failed": true, statusNotRun: true, "unknown": true,
}

var captureScopes = map[string]bool{"full": true, "affected": true, "unknown": true}

func validRunID(value any) bool {
	switch typed := value.(type) {
	case string:
		return strings.TrimSpace(typed) != ""
	case int:
		return typed >= 0
	case int64:
		return typed >= 0
	case float64:
		return typed >= 0 && typed == float64(int64(typed))
	default:
		return false
	}
}

func validHTTPURL(value string) bool {
	parsed, err := url.Parse(value)
	if err != nil {
		return false
	}
	return (parsed.Scheme == "https" || parsed.Scheme == "http") && parsed.Host != ""
}

func parsePublicURL(value string) (bool, error) {
	parsed, err := url.Parse(value)
	if err != nil {
		return false, err
	}
	if parsed.Scheme != "https" || parsed.Host == "" || parsed.User != nil {
		return false, errors.New("unsupported public URL")
	}
	host := strings.ToLower(parsed.Hostname())
	if host != "github.com" && host != "api.github.com" && host != "cloud.nx.app" &&
		host != "sonarcloud.io" && host != "www.sonarcloud.io" &&
		!strings.HasSuffix(host, ".github.io") {
		return false, errors.New("public URL host is not allowlisted")
	}
	return true, nil
}

func validateRunProvenance(prefix string, run *RunProvenance, add func(string, ...any)) {
	if run == nil {
		return
	}
	if run.RunID != nil && !validRunID(run.RunID) {
		add("%s.runId must be a non-empty string or non-negative integer", prefix)
	}
	if run.RunURL != "" && !validHTTPURL(run.RunURL) {
		add("%s.runUrl must be an http(s) URL", prefix)
	}
	if run.CapturedAt != "" {
		if _, err := time.Parse(time.RFC3339, run.CapturedAt); err != nil {
			add("%s.capturedAt must be an RFC3339 timestamp", prefix)
		}
	}
	if run.PullRequest < 0 {
		add("%s.pullRequest must be a positive integer", prefix)
	}
	if run.Status != "" && !captureStatuses[run.Status] {
		add("%s.status is not a supported run status", prefix)
	}
	if run.Scope != "" && !captureScopes[run.Scope] {
		add("%s.scope is not a supported capture scope", prefix)
	}
}

func validateCaptureInfo(capture *CaptureInfo, add func(string, ...any)) {
	if capture == nil {
		return
	}
	if capture.Status != "" && !captureStatuses[capture.Status] {
		add("capture.status is not a supported capture status")
	}
	if capture.Scope != "" && !captureScopes[capture.Scope] {
		add("capture.scope is not a supported capture scope")
	}
	for _, app := range capture.Apps {
		if strings.TrimSpace(app) == "" {
			add("capture.apps must contain non-empty strings")
			break
		}
	}
	validateRunProvenance("capture.run", capture.Run, add)
}

func validateComparisonInfo(comparison *ComparisonInfo, add func(string, ...any)) {
	if comparison == nil {
		return
	}
	if comparison.Status != "" && !comparisonStatuses[comparison.Status] {
		add("comparison.status is not a supported comparison status")
	}
	validateRunProvenance("comparison.run", comparison.Run, add)
}

var expectedThemes = map[string]bool{"light": true, "dark": true, "both": true, "any": true}

var expectedOutcomes = map[string]bool{
	"expected": true, "unsupported": true, "not-applicable": true, statusNotRun: true, "unknown": true,
}

func validateExpectedScenario(prefix string, scenario ExpectedScenario, add func(string, ...any)) {
	if scenario.Platform != PlatformWeb && scenario.Platform != PlatformMobile {
		add("%s.platform must be web or mobile", prefix)
	}
	for field, value := range map[string]string{
		"app": scenario.App, "device": scenario.Device, "state": scenario.State,
	} {
		if strings.TrimSpace(value) == "" {
			add("%s.%s must be a non-empty string", prefix, field)
		}
	}
	if scenario.Theme != "" && !expectedThemes[scenario.Theme] {
		add("%s.theme is not a supported theme", prefix)
	}
	if scenario.Outcome != "" && !expectedOutcomes[scenario.Outcome] {
		add("%s.outcome is not a supported expected outcome", prefix)
	}
}

func validateExpectedScenarios(scenarios []ExpectedScenario, add func(string, ...any)) {
	seen := map[string]bool{}
	for index, scenario := range scenarios {
		prefix := fmt.Sprintf("expected[%d]", index)
		validateExpectedScenario(prefix, scenario, add)
		key := scenario.Platform + "/" + scenario.App + "/" + scenario.Device + "/" + scenario.State + "/" + scenario.Theme
		if seen[key] {
			add("%s duplicates %s", prefix, key)
		}
		seen[key] = true
	}
}

func validStatus(status string) bool {
	switch status {
	case StatusChanged, StatusNew, StatusRemoved, StatusUnchanged:
		return true
	default:
		return false
	}
}

func validateImages(prefix string, entry Entry, add func(string, ...any)) {
	requireCurrent := entry.Status == StatusNew || entry.Status == StatusUnchanged
	requirePrevious := entry.Status == StatusRemoved
	requireDiff := entry.Status == StatusChanged
	requireCurrent = requireCurrent || entry.Status == StatusChanged
	if requireCurrent && entry.Images.Current == "" {
		add("%s.images.current is required for %s entries", prefix, entry.Status)
	}
	if requirePrevious && entry.Images.Previous == "" {
		add("%s.images.previous is required for %s entries", prefix, entry.Status)
	}
	if requireDiff && entry.Images.Diff == "" {
		add("%s.images.diff is required for %s entries", prefix, entry.Status)
	}
	if entry.Status == StatusChanged && entry.Images.Previous == "" {
		add("%s.images.previous is required for changed entries", prefix)
	}
	for field, value := range map[string]string{
		"current":  entry.Images.Current,
		"previous": entry.Images.Previous,
		"diff":     entry.Images.Diff,
	} {
		if value != "" && !safeRelativePath(value) {
			add("%s.images.%s must be a relative path inside the report", prefix, field)
		}
	}
}

func safeRelativePath(value string) bool {
	if strings.Contains(value, "\\") || strings.Contains(value, ":") {
		return false
	}
	if strings.HasPrefix(value, "/") || path.IsAbs(value) {
		return false
	}
	cleaned := path.Clean(value)
	return cleaned != "." && cleaned != ".." && !strings.HasPrefix(cleaned, "../")
}

// ReportMeta records publication metadata for one published report directory.
type ReportMeta struct {
	Kind           string  `json:"kind"`
	PRNumber       int     `json:"prNumber,omitempty"`
	UpdatedAt      string  `json:"updatedAt"`
	GeneratedAt    string  `json:"generatedAt,omitempty"`
	Title          string  `json:"title,omitempty"`
	CandidateSha   string  `json:"candidateSha,omitempty"`
	Conclusion     string  `json:"conclusion,omitempty"`
	Status         string  `json:"status,omitempty"`
	RunAttempt     int     `json:"runAttempt,omitempty"`
	RunURL         string  `json:"runUrl,omitempty"`
	HasScreenshots bool    `json:"hasScreenshots,omitempty"`
	Summary        Summary `json:"summary"`
}

func (meta ReportMeta) updatedTime() time.Time {
	parsed, err := time.Parse(time.RFC3339, meta.UpdatedAt)
	if err != nil {
		return time.Time{}
	}
	return parsed
}

// LoadManifest reads and validates a manifest file.
func LoadManifest(file string) (Manifest, error) {
	data, err := os.ReadFile(file)
	if err != nil {
		return Manifest{}, err
	}
	var manifest Manifest
	if err := json.Unmarshal(data, &manifest); err != nil {
		return Manifest{}, err
	}
	if err := manifest.Validate(); err != nil {
		return Manifest{}, err
	}
	return manifest, nil
}

func writeManifest(file string, manifest Manifest) error {
	data, err := json.MarshalIndent(manifest, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	return os.WriteFile(file, data, 0o644)
}

func writeReportMeta(reportDir string, meta ReportMeta) error {
	data, err := json.MarshalIndent(meta, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	return os.WriteFile(filepath.Join(reportDir, MetaFileName), data, 0o644)
}

func loadReportMeta(reportDir string) ReportMeta {
	data, err := os.ReadFile(filepath.Join(reportDir, MetaFileName))
	if err == nil {
		var meta ReportMeta
		if json.Unmarshal(data, &meta) == nil {
			return meta
		}
	}
	meta := ReportMeta{}
	if manifest, err := LoadManifest(filepath.Join(reportDir, ManifestFileName)); err == nil {
		meta.Summary = manifest.Summary
		meta.HasScreenshots = true
	}
	if info, err := os.Stat(reportDir); err == nil {
		meta.UpdatedAt = info.ModTime().UTC().Format(time.RFC3339)
	}
	return meta
}

func sortedKeys[V any](values map[string]V) []string {
	keys := make([]string, 0, len(values))
	for key := range values {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	return keys
}
