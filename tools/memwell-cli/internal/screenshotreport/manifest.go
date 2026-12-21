// Package screenshotreport converts Playwright screenshots and visual-diff
// results into a platform-agnostic gallery manifest and assembles the
// GitHub Pages site that hosts the report app.
package screenshotreport

import (
	"encoding/json"
	"errors"
	"fmt"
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

	ManifestFileName = "manifest.json"
	MetaFileName     = "meta.json"
	DefaultMaxPRs    = 5
)

// Baseline describes the comparison baseline used for a manifest.
type Baseline struct {
	Label string `json:"label"`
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
	SchemaVersion int       `json:"schemaVersion"`
	GeneratedAt   string    `json:"generatedAt"`
	Baseline      *Baseline `json:"baseline,omitempty"`
	Summary       Summary   `json:"summary"`
	Entries       []Entry   `json:"entries"`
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
	if manifest.Entries == nil {
		add("entries must be an array")
	}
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
	Kind      string  `json:"kind"`
	PRNumber  int     `json:"prNumber,omitempty"`
	UpdatedAt string  `json:"updatedAt"`
	RunURL    string  `json:"runUrl,omitempty"`
	Summary   Summary `json:"summary"`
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
