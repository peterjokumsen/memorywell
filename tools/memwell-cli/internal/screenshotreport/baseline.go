package screenshotreport

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
	"time"
)

const (
	BaselineStatusAvailable      = "available"
	BaselineStatusAwaiting       = "awaiting-baseline"
	BaselineStatusUnavailable    = "unavailable"
	BaselineReasonAvailable      = "available"
	BaselineReasonNoBaseline     = "no-prior-baseline"
	BaselineReasonMissing        = "artifact-missing"
	BaselineReasonExpired        = "artifact-expired"
	BaselineReasonDownloadFailed = "artifact-download-failed"
	BaselineReasonEmpty          = "artifact-empty"
	BaselineReasonQueryFailed    = "baseline-query-failed"
	baselineAwaitingLabel        = "none (first run - no baseline yet)"
	baselineUnavailableLabel     = "unavailable (baseline artifact missing or expired)"
	baselineQueryFailedLabel     = "unavailable (baseline selection failed)"
)

const (
	baselineOutcomeSelected       = "selected"
	baselineOutcomeSkipped        = "skipped"
	baselineOutcomeMissing        = "missing"
	baselineOutcomeExpired        = "expired"
	baselineOutcomeDownloadFailed = "download-failed"
	baselineOutcomeEmpty          = "empty"
	baselineOutcomeQueryFailed    = "query-failed"
)

// CommandRunner executes gh with the provided arguments and returns stdout.
type CommandRunner func(ctx context.Context, args ...string) ([]byte, error)

// BaselineOptions configures selecting a screenshot baseline artifact.
type BaselineOptions struct {
	Workflows    []string
	Branch       string
	ArtifactName string
	Destination  string
	Repository   string
	ExcludeRunID int64
	MaxRuns      int
	Runner       CommandRunner
}

// BaselineSelection describes the baseline choice and why it was made.
type BaselineSelection struct {
	Status      string         `json:"status"`
	Label       string         `json:"label"`
	Reason      string         `json:"reason"`
	Workflow    string         `json:"workflow,omitempty"`
	Run         *RunProvenance `json:"run,omitempty"`
	PNGCount    int            `json:"pngCount,omitempty"`
	Destination string         `json:"destination,omitempty"`
}

type ghRun struct {
	DatabaseID int64  `json:"databaseId"`
	Conclusion string `json:"conclusion"`
	CreatedAt  string `json:"createdAt"`
	HeadSha    string `json:"headSha"`
	URL        string `json:"url"`
	workflow   string
}

type ghArtifact struct {
	ID        int64  `json:"id"`
	Name      string `json:"name"`
	Expired   bool   `json:"expired"`
	CreatedAt string `json:"created_at"`
	ExpiresAt string `json:"expires_at"`
}

type ghArtifactResponse struct {
	Artifacts []ghArtifact `json:"artifacts"`
}

type baselineOutcomes struct {
	missing        bool
	expired        bool
	downloadFailed bool
	empty          bool
	queryFailed    bool
}

// GhCommandRunner executes the GitHub CLI and preserves useful stderr in errors.
func GhCommandRunner(ctx context.Context, args ...string) ([]byte, error) {
	executable, err := exec.LookPath("gh")
	if err != nil {
		return nil, err
	}
	return runGhCommand(ctx, executable, args...)
}

func runGhCommand(ctx context.Context, executable string, args ...string) ([]byte, error) {
	command := exec.CommandContext(ctx, executable, args...)
	var stdout, stderr bytes.Buffer
	command.Stdout = &stdout
	command.Stderr = &stderr
	if err := command.Run(); err != nil {
		message := strings.TrimSpace(stderr.String())
		if message != "" {
			return nil, fmt.Errorf("%w: %s", err, message)
		}
		return nil, err
	}
	return stdout.Bytes(), nil
}

// SelectBaseline chooses the latest successful main-branch screenshot artifact,
// skipping expired/missing/unreadable artifacts and the current run.
func SelectBaseline(ctx context.Context, opts BaselineOptions) (BaselineSelection, error) {
	opts, err := normalizeBaselineOptions(opts)
	if err != nil {
		return BaselineSelection{}, err
	}
	destination, err := filepath.Abs(opts.Destination)
	if err != nil {
		return BaselineSelection{}, err
	}
	if err := prepareBaselineDestination(destination); err != nil {
		return BaselineSelection{}, err
	}
	runs, queryFailed := listBaselineRuns(ctx, opts)
	outcomes := baselineOutcomes{queryFailed: queryFailed}
	for _, run := range runs {
		selection, outcome, err := tryBaselineRun(ctx, opts, run, destination)
		if err != nil {
			return BaselineSelection{}, err
		}
		if selection != nil {
			return *selection, nil
		}
		outcomes.record(outcome)
	}
	return outcomes.selection(destination), nil
}

func normalizeBaselineOptions(opts BaselineOptions) (BaselineOptions, error) {
	if opts.Runner == nil {
		opts.Runner = GhCommandRunner
	}
	if len(opts.Workflows) == 0 {
		return opts, errors.New("baseline selection requires at least one workflow")
	}
	if opts.Branch == "" {
		opts.Branch = "main"
	}
	if opts.ArtifactName == "" {
		opts.ArtifactName = "web-screenshots"
	}
	if opts.Destination == "" {
		return opts, errors.New("baseline selection requires a destination directory")
	}
	if opts.Repository == "" {
		return opts, errors.New("baseline selection requires a repository")
	}
	if opts.MaxRuns <= 0 {
		opts.MaxRuns = 30
	}
	return opts, nil
}

func prepareBaselineDestination(destination string) error {
	if err := os.RemoveAll(destination); err != nil {
		return err
	}
	return os.MkdirAll(destination, 0o755)
}

func tryBaselineRun(
	ctx context.Context,
	opts BaselineOptions,
	run ghRun,
	destination string,
) (*BaselineSelection, string, error) {
	if run.DatabaseID == opts.ExcludeRunID {
		return nil, baselineOutcomeSkipped, nil
	}
	artifacts, err := listRunArtifacts(ctx, opts, run.DatabaseID)
	if err != nil {
		return nil, baselineOutcomeQueryFailed, nil
	}
	artifact, found := findArtifact(artifacts, opts.ArtifactName)
	if !found {
		// Main CI runs do not upload screenshot artifacts. Ignore those
		// non-producer runs so first-run detection only reflects actual
		// screenshot workflows, while still selecting a main run that does
		// carry the artifact.
		if run.workflow == "ci.yml" {
			return nil, baselineOutcomeSkipped, nil
		}
		return nil, baselineOutcomeMissing, nil
	}
	if artifact.Expired {
		return nil, baselineOutcomeExpired, nil
	}
	tempDir, err := os.MkdirTemp("", "memwell-screenshot-baseline-*")
	if err != nil {
		return nil, "", err
	}
	defer removeAll(tempDir)
	if err := downloadArtifact(ctx, opts, run.DatabaseID, tempDir); err != nil {
		return nil, baselineOutcomeDownloadFailed, nil
	}
	pngCount, err := countValidScreenshots(tempDir)
	if err != nil || pngCount == 0 {
		return nil, baselineOutcomeEmpty, nil
	}
	if err := copyTree(tempDir, destination); err != nil {
		return nil, "", err
	}
	selection := buildBaselineSelection(opts, run, artifact, pngCount, destination)
	return &selection, baselineOutcomeSelected, nil
}

func buildBaselineSelection(
	opts BaselineOptions,
	run ghRun,
	artifact ghArtifact,
	pngCount int,
	destination string,
) BaselineSelection {
	provenance := &RunProvenance{
		RunID:  run.DatabaseID,
		RunURL: run.URL,
		Commit: run.HeadSha,
		Branch: opts.Branch,
		Status: "succeeded",
		Scope:  "full",
	}
	capturedAt := artifact.CreatedAt
	if capturedAt == "" {
		capturedAt = run.CreatedAt
	}
	if isValidRFC3339(capturedAt) {
		provenance.CapturedAt = capturedAt
	}
	return BaselineSelection{
		Status:      BaselineStatusAvailable,
		Label:       fmt.Sprintf("%s run #%d", run.workflow, run.DatabaseID),
		Reason:      BaselineReasonAvailable,
		Workflow:    run.workflow,
		Run:         provenance,
		PNGCount:    pngCount,
		Destination: destination,
	}
}

func (outcomes *baselineOutcomes) record(outcome string) {
	switch outcome {
	case baselineOutcomeMissing:
		outcomes.missing = true
	case baselineOutcomeExpired:
		outcomes.expired = true
	case baselineOutcomeDownloadFailed:
		outcomes.downloadFailed = true
	case baselineOutcomeEmpty:
		outcomes.empty = true
	case baselineOutcomeQueryFailed:
		outcomes.queryFailed = true
	}
}

func (outcomes baselineOutcomes) selection(destination string) BaselineSelection {
	selection := BaselineSelection{
		Status:      BaselineStatusAwaiting,
		Label:       baselineAwaitingLabel,
		Reason:      BaselineReasonNoBaseline,
		Destination: destination,
	}
	reason, label := outcomes.unavailableReason()
	if reason == "" {
		return selection
	}
	selection.Status = BaselineStatusUnavailable
	selection.Reason = reason
	selection.Label = label
	return selection
}

func (outcomes baselineOutcomes) unavailableReason() (string, string) {
	switch {
	case outcomes.expired:
		return BaselineReasonExpired, baselineUnavailableLabel
	case outcomes.missing:
		return BaselineReasonMissing, baselineUnavailableLabel
	case outcomes.downloadFailed:
		return BaselineReasonDownloadFailed, baselineUnavailableLabel
	case outcomes.empty:
		return BaselineReasonEmpty, baselineUnavailableLabel
	case outcomes.queryFailed:
		return BaselineReasonQueryFailed, baselineQueryFailedLabel
	default:
		return "", ""
	}
}

// WriteBaselineSelection writes a baseline selection JSON report.
func WriteBaselineSelection(path string, selection BaselineSelection) error {
	data, err := json.MarshalIndent(selection, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o644)
}

func listBaselineRuns(ctx context.Context, opts BaselineOptions) ([]ghRun, bool) {
	var runs []ghRun
	queryFailed := false
	workflows := append([]string(nil), opts.Workflows...)
	sort.Strings(workflows)
	for _, workflow := range workflows {
		listed, failed := listWorkflowRuns(ctx, opts, workflow)
		if failed {
			queryFailed = true
		}
		runs = append(runs, listed...)
	}
	sort.Slice(runs, func(left, right int) bool {
		leftTime, _ := time.Parse(time.RFC3339, runs[left].CreatedAt)
		rightTime, _ := time.Parse(time.RFC3339, runs[right].CreatedAt)
		if !leftTime.Equal(rightTime) {
			return leftTime.After(rightTime)
		}
		return runs[left].DatabaseID > runs[right].DatabaseID
	})
	return runs, queryFailed
}

func listWorkflowRuns(ctx context.Context, opts BaselineOptions, workflow string) ([]ghRun, bool) {
	output, err := opts.Runner(
		ctx,
		"run", "list",
		"--workflow", workflow,
		"--branch", opts.Branch,
		"--status", "completed",
		"--limit", fmt.Sprintf("%d", opts.MaxRuns),
		"--json", "databaseId,conclusion,createdAt,headSha,url",
	)
	if err != nil {
		return nil, true
	}
	var listed []ghRun
	if err := json.Unmarshal(output, &listed); err != nil {
		return nil, true
	}
	runs := make([]ghRun, 0, len(listed))
	for _, run := range listed {
		if run.Conclusion == "success" {
			run.workflow = workflow
			runs = append(runs, run)
		}
	}
	return runs, false
}

func listRunArtifacts(ctx context.Context, opts BaselineOptions, runID int64) ([]ghArtifact, error) {
	output, err := opts.Runner(
		ctx,
		"api",
		fmt.Sprintf("repos/%s/actions/runs/%d/artifacts?per_page=100", opts.Repository, runID),
	)
	if err != nil {
		return nil, err
	}
	var response ghArtifactResponse
	if err := json.Unmarshal(output, &response); err != nil {
		return nil, err
	}
	return response.Artifacts, nil
}

func findArtifact(artifacts []ghArtifact, name string) (ghArtifact, bool) {
	for _, artifact := range artifacts {
		if artifact.Name == name {
			return artifact, true
		}
	}
	return ghArtifact{}, false
}

func downloadArtifact(ctx context.Context, opts BaselineOptions, runID int64, destination string) error {
	_, err := opts.Runner(
		ctx,
		"run", "download", fmt.Sprintf("%d", runID),
		"--name", opts.ArtifactName,
		"--dir", destination,
		"--repo", opts.Repository,
	)
	return err
}

func countValidScreenshots(root string) (int, error) {
	count := 0
	err := filepath.WalkDir(root, func(fullPath string, entry os.DirEntry, walkErr error) error {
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
		for _, part := range parts {
			if strings.TrimSpace(part) == "" {
				return nil
			}
		}
		count++
		return nil
	})
	return count, err
}

func isValidRFC3339(value string) bool {
	if value == "" {
		return false
	}
	_, err := time.Parse(time.RFC3339, value)
	return err == nil
}

func removeAll(path string) {
	_ = os.RemoveAll(path)
}
