package screenshotreport

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

type fakeDownload struct {
	pngs         int
	topLevelOnly bool
	err          error
}

type fakeGh struct {
	runs       map[string]string
	artifacts  map[string]string
	downloads  map[string]fakeDownload
	calls      []string
	runnerFail map[string]error
}

func (fake *fakeGh) runner(ctx context.Context, args ...string) ([]byte, error) {
	_ = ctx
	fake.calls = append(fake.calls, strings.Join(args, " "))
	if len(args) == 0 {
		return nil, errors.New("missing args")
	}
	switch {
	case len(args) >= 2 && args[0] == "run" && args[1] == "list":
		workflow := flagValue(args, "--workflow")
		if err := fake.runnerFail["list:"+workflow]; err != nil {
			return nil, err
		}
		body, ok := fake.runs[workflow]
		if !ok {
			return []byte("[]"), nil
		}
		if body == "ERR" {
			return nil, errors.New("gh list failed")
		}
		return []byte(body), nil
	case args[0] == "api":
		matches := regexp.MustCompile(`runs/([0-9]+)/artifacts`).FindStringSubmatch(args[1])
		if len(matches) != 2 {
			return nil, fmt.Errorf("unexpected api path %q", args[1])
		}
		body, ok := fake.artifacts[matches[1]]
		if !ok {
			return []byte(`{"artifacts":[]}`), nil
		}
		return []byte(body), nil
	case len(args) >= 3 && args[0] == "run" && args[1] == "download":
		runID := args[2]
		dir := flagValue(args, "--dir")
		download := fake.downloads[runID]
		if download.err != nil {
			return nil, download.err
		}
		for index := range download.pngs {
			path := filepath.Join(dir, "web-dashboard", "desktop-chrome", fmt.Sprintf("state-%d.png", index))
			if download.topLevelOnly {
				path = filepath.Join(dir, fmt.Sprintf("state-%d.png", index))
			}
			if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
				return nil, err
			}
			if err := os.WriteFile(path, []byte("png"), 0o644); err != nil {
				return nil, err
			}
		}
		return nil, nil
	default:
		return nil, fmt.Errorf("unexpected gh args %v", args)
	}
}

func flagValue(args []string, name string) string {
	for index := 0; index < len(args)-1; index++ {
		if args[index] == name {
			return args[index+1]
		}
	}
	return ""
}

func TestSelectBaselineChoosesLatestValidAcrossWorkflows(t *testing.T) {
	root := t.TempDir()
	destination := filepath.Join(root, "baseline")
	if err := os.MkdirAll(filepath.Join(destination, "stale"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(destination, "stale", "old.png"), []byte("old"), 0o644); err != nil {
		t.Fatal(err)
	}
	fake := &fakeGh{
		runs: map[string]string{
			"nightly-e2e.yml": `[
				{"databaseId":100,"conclusion":"success","createdAt":"2026-12-21T18:00:00Z","headSha":"nightly-sha","url":"https://example.test/runs/100"},
				{"databaseId":101,"conclusion":"success","createdAt":"2026-12-20T18:00:00Z","headSha":"older-sha","url":"https://example.test/runs/101"}
			]`,
			"ci.yml": `[
				{"databaseId":201,"conclusion":"failure","createdAt":"2026-12-22T11:00:00Z","headSha":"failed-sha","url":"https://example.test/runs/201"},
				{"databaseId":200,"conclusion":"success","createdAt":"2026-12-22T10:00:00Z","headSha":"expired-sha","url":"https://example.test/runs/200"}
			]`,
			"ignored.yml": `[
				{"databaseId":900,"conclusion":"success","createdAt":"2026-12-22T12:00:00Z","headSha":"other-sha","url":"https://example.test/runs/900"}
			]`,
		},
		artifacts: map[string]string{
			"200": `{"artifacts":[{"id":1,"name":"web-screenshots","expired":true,"created_at":"2026-12-22T10:01:00Z","expires_at":"2026-03-22T10:00:00Z"}]}`,
			"201": `{"artifacts":[{"id":2,"name":"web-screenshots","expired":false}]}`,
			"100": `{"artifacts":[{"id":3,"name":"playwright-report-web"},{"id":4,"name":"web-screenshots","expired":false,"created_at":"2026-12-21T18:01:00Z","expires_at":"2027-03-21T18:00:00Z"}]}`,
		},
		downloads: map[string]fakeDownload{
			"100": {pngs: 3},
		},
	}
	selection, err := SelectBaseline(context.Background(), BaselineOptions{
		Workflows:    []string{"nightly-e2e.yml", "ci.yml"},
		ArtifactName: "web-screenshots",
		Destination:  destination,
		Repository:   "org/repo",
		ExcludeRunID: 999,
		MaxRuns:      10,
		Runner:       fake.runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if selection.Status != BaselineStatusAvailable {
		t.Fatalf("status = %q, want available", selection.Status)
	}
	if selection.Label != "nightly-e2e.yml run #100" {
		t.Fatalf("label = %q", selection.Label)
	}
	if selection.PNGCount != 3 || selection.Workflow != "nightly-e2e.yml" {
		t.Fatalf("selection = %+v", selection)
	}
	if selection.Run == nil || selection.Run.Commit != "nightly-sha" ||
		selection.Run.RunURL != "https://example.test/runs/100" ||
		selection.Run.Branch != "main" ||
		selection.Run.CapturedAt != "2026-12-21T18:01:00Z" ||
		selection.Run.Status != "succeeded" || selection.Run.Scope != "full" {
		t.Fatalf("run = %+v", selection.Run)
	}
	if _, err := os.Stat(filepath.Join(destination, "stale", "old.png")); !os.IsNotExist(err) {
		t.Fatalf("stale baseline file should have been removed: %v", err)
	}
	if _, err := os.Stat(filepath.Join(destination, "web-dashboard", "desktop-chrome", "state-0.png")); err != nil {
		t.Fatalf("downloaded baseline missing: %v", err)
	}
	joinedCalls := strings.Join(fake.calls, "\n")
	if !strings.Contains(joinedCalls, "api repos/org/repo/actions/runs/200/artifacts") ||
		!strings.Contains(joinedCalls, "api repos/org/repo/actions/runs/100/artifacts") {
		t.Fatalf("expected newest successful runs to be inspected first: %s", joinedCalls)
	}
	if strings.Contains(joinedCalls, "runs/101/artifacts") {
		t.Fatalf("should stop after selecting valid latest artifact: %s", joinedCalls)
	}
}

func TestSelectBaselineSkipsCurrentRunAndFallsBackPastBadArtifacts(t *testing.T) {
	root := t.TempDir()
	fake := &fakeGh{
		runs: map[string]string{
			"nightly-e2e.yml": `[
				{"databaseId":400,"conclusion":"success","createdAt":"2026-12-22T12:00:00Z","headSha":"current","url":"https://example.test/runs/400"},
				{"databaseId":399,"conclusion":"success","createdAt":"2026-12-22T11:00:00Z","headSha":"empty","url":"https://example.test/runs/399"},
				{"databaseId":398,"conclusion":"success","createdAt":"2026-12-22T10:00:00Z","headSha":"download-fail","url":"https://example.test/runs/398"},
				{"databaseId":397,"conclusion":"success","createdAt":"2026-12-22T09:00:00Z","headSha":"valid","url":"https://example.test/runs/397"}
			]`,
		},
		artifacts: map[string]string{
			"400": `{"artifacts":[{"id":1,"name":"web-screenshots","expired":false}]}`,
			"399": `{"artifacts":[{"id":2,"name":"web-screenshots","expired":false}]}`,
			"398": `{"artifacts":[{"id":3,"name":"web-screenshots","expired":false}]}`,
			"397": `{"artifacts":[{"id":4,"name":"web-screenshots","expired":false,"created_at":"2026-12-22T09:01:00Z"}]}`,
		},
		downloads: map[string]fakeDownload{
			"400": {pngs: 0},
			"399": {pngs: 2, topLevelOnly: true},
			"398": {err: errors.New("download failed")},
			"397": {pngs: 1},
		},
	}
	selection, err := SelectBaseline(context.Background(), BaselineOptions{
		Workflows:    []string{"nightly-e2e.yml"},
		Destination:  filepath.Join(root, "baseline"),
		Repository:   "org/repo",
		ExcludeRunID: 400,
		Runner:       fake.runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if selection.Status != BaselineStatusAvailable || selection.Run == nil ||
		selection.Run.Commit != "valid" || selection.PNGCount != 1 {
		t.Fatalf("selection = %+v run = %+v", selection, selection.Run)
	}
}

func TestSelectBaselineDistinguishesFirstRunMissingAndUnavailable(t *testing.T) {
	tests := []struct {
		name       string
		fake       *fakeGh
		wantStatus string
		wantReason string
		wantLabel  string
		wantRunID  int64
		wantPNG    int
	}{
		{
			name:       "no prior successful run is first run",
			fake:       &fakeGh{runs: map[string]string{"nightly-e2e.yml": `[]`}},
			wantStatus: BaselineStatusAwaiting,
			wantReason: BaselineReasonNoBaseline,
			wantLabel:  baselineAwaitingLabel,
		},
		{
			name: "successful run without screenshot artifact is unavailable",
			fake: &fakeGh{
				runs: map[string]string{
					"nightly-e2e.yml": `[{"databaseId":10,"conclusion":"success","createdAt":"2026-12-22T03:00:00Z","headSha":"a","url":"https://example.test/10"}]`,
				},
				artifacts: map[string]string{
					"10": `{"artifacts":[{"id":1,"name":"playwright-report-web","expired":false}]}`,
				},
			},
			wantStatus: BaselineStatusUnavailable,
			wantReason: BaselineReasonMissing,
			wantLabel:  baselineUnavailableLabel,
		},
		{
			name: "expired screenshot artifact is unavailable",
			fake: &fakeGh{
				runs: map[string]string{
					"nightly-e2e.yml": `[{"databaseId":11,"conclusion":"success","createdAt":"2026-12-22T03:00:00Z","headSha":"b","url":"https://example.test/11"}]`,
				},
				artifacts: map[string]string{
					"11": `{"artifacts":[{"id":2,"name":"web-screenshots","expired":true}]}`,
				},
			},
			wantStatus: BaselineStatusUnavailable,
			wantReason: BaselineReasonExpired,
			wantLabel:  baselineUnavailableLabel,
		},
		{
			name: "download failure is unavailable",
			fake: &fakeGh{
				runs: map[string]string{
					"nightly-e2e.yml": `[{"databaseId":12,"conclusion":"success","createdAt":"2026-12-22T03:00:00Z","headSha":"c","url":"https://example.test/12"}]`,
				},
				artifacts: map[string]string{
					"12": `{"artifacts":[{"id":3,"name":"web-screenshots","expired":false}]}`,
				},
				downloads: map[string]fakeDownload{"12": {err: errors.New("network")}},
			},
			wantStatus: BaselineStatusUnavailable,
			wantReason: BaselineReasonDownloadFailed,
			wantLabel:  baselineUnavailableLabel,
		},
		{
			name: "artifact without valid screenshot paths is unavailable",
			fake: &fakeGh{
				runs: map[string]string{
					"nightly-e2e.yml": `[{"databaseId":13,"conclusion":"success","createdAt":"2026-12-22T03:00:00Z","headSha":"d","url":"https://example.test/13"}]`,
				},
				artifacts: map[string]string{
					"13": `{"artifacts":[{"id":4,"name":"web-screenshots","expired":false}]}`,
				},
				downloads: map[string]fakeDownload{"13": {pngs: 1, topLevelOnly: true}},
			},
			wantStatus: BaselineStatusUnavailable,
			wantReason: BaselineReasonEmpty,
			wantLabel:  baselineUnavailableLabel,
		},
		{
			name: "query failure is unavailable",
			fake: &fakeGh{
				runs: map[string]string{"nightly-e2e.yml": `ERR`},
			},
			wantStatus: BaselineStatusUnavailable,
			wantReason: BaselineReasonQueryFailed,
			wantLabel:  baselineQueryFailedLabel,
		},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			selection, err := SelectBaseline(context.Background(), BaselineOptions{
				Workflows:    []string{"nightly-e2e.yml"},
				Destination:  filepath.Join(t.TempDir(), "baseline"),
				Repository:   "org/repo",
				ExcludeRunID: 999,
				Runner:       test.fake.runner,
			})
			if err != nil {
				t.Fatal(err)
			}
			if selection.Status != test.wantStatus || selection.Reason != test.wantReason ||
				selection.Label != test.wantLabel {
				t.Fatalf("selection = %+v", selection)
			}
			if selection.Run != nil {
				t.Fatalf("selection should not invent run provenance: %+v", selection.Run)
			}
			if selection.PNGCount != test.wantPNG {
				t.Fatalf("png count = %d, want %d", selection.PNGCount, test.wantPNG)
			}
		})
	}
}

func TestSelectBaselineIgnoresFailedRunsAndValidatesOptions(t *testing.T) {
	root := t.TempDir()
	fake := &fakeGh{
		runs: map[string]string{
			"nightly-e2e.yml": `[
				{"databaseId":20,"conclusion":"failure","createdAt":"2026-12-22T03:00:00Z","headSha":"f","url":"https://example.test/20"},
				{"databaseId":21,"conclusion":"cancelled","createdAt":"2026-12-22T04:00:00Z","headSha":"c","url":"https://example.test/21"}
			]`,
		},
	}
	selection, err := SelectBaseline(context.Background(), BaselineOptions{
		Workflows:   []string{"nightly-e2e.yml"},
		Destination: filepath.Join(root, "baseline"),
		Repository:  "org/repo",
		Runner:      fake.runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if selection.Status != BaselineStatusAwaiting {
		t.Fatalf("selection = %+v", selection)
	}
	if len(fake.calls) != 1 {
		t.Fatalf("should not query artifacts for failed runs: %v", fake.calls)
	}

	badOptions := []BaselineOptions{
		{Workflows: nil, Destination: filepath.Join(root, "x"), Repository: "org/repo", Runner: fake.runner},
		{Workflows: []string{"nightly-e2e.yml"}, Destination: "", Repository: "org/repo", Runner: fake.runner},
		{Workflows: []string{"nightly-e2e.yml"}, Destination: filepath.Join(root, "x"), Repository: "", Runner: fake.runner},
	}
	for _, opts := range badOptions {
		if _, err := SelectBaseline(context.Background(), opts); err == nil {
			t.Fatalf("expected validation error for %+v", opts)
		}
	}
}

func TestSelectBaselineIgnoresMainCiRunsWithoutScreenshotArtifacts(t *testing.T) {
	fake := &fakeGh{
		runs: map[string]string{
			"ci.yml": `[{"databaseId":500,"conclusion":"success","createdAt":"2026-12-22T03:00:00Z","headSha":"main-sha","url":"https://example.test/500"}]`,
		},
		artifacts: map[string]string{
			"500": `{"artifacts":[{"id":1,"name":"playwright-report-web","expired":false}]}`,
		},
	}
	selection, err := SelectBaseline(context.Background(), BaselineOptions{
		Workflows:   []string{"nightly-e2e.yml", "ci.yml"},
		Destination: filepath.Join(t.TempDir(), "baseline"),
		Repository:  "org/repo",
		Runner:      fake.runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if selection.Status != BaselineStatusAwaiting || selection.Reason != BaselineReasonNoBaseline {
		t.Fatalf("selection = %+v", selection)
	}
}

func TestGhCommandRunnerUsesResolvedGhAndPreservesErrors(t *testing.T) {
	binDir := t.TempDir()
	ghPath := filepath.Join(binDir, "gh")
	script := "#!/bin/sh\nif [ \"$1\" = \"fail\" ]; then echo boom >&2; exit 2; fi\nprintf '{\"ok\":true}'\n"
	if err := os.WriteFile(ghPath, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", binDir+string(os.PathListSeparator)+"/usr/bin:/bin")
	output, err := GhCommandRunner(context.Background(), "api", "test")
	if err != nil {
		t.Fatal(err)
	}
	if string(output) != `{"ok":true}` {
		t.Fatalf("output = %q", output)
	}
	if _, err := GhCommandRunner(context.Background(), "fail"); err == nil ||
		!strings.Contains(err.Error(), "boom") {
		t.Fatalf("error = %v", err)
	}
	t.Setenv("PATH", t.TempDir())
	if _, err := GhCommandRunner(context.Background(), "api"); err == nil {
		t.Fatal("expected missing gh error")
	}
}

func TestWriteBaselineSelection(t *testing.T) {
	path := filepath.Join(t.TempDir(), "nested", "baseline.json")
	selection := BaselineSelection{
		Status: BaselineStatusAvailable,
		Label:  "nightly-e2e.yml run #10",
		Reason: BaselineReasonAvailable,
		Run:    &RunProvenance{RunID: 10, Commit: "abc1234"},
	}
	if err := WriteBaselineSelection(path, selection); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	text := string(data)
	for _, want := range []string{`"status": "available"`, `"runId": 10`, `"commit": "abc1234"`} {
		if !strings.Contains(text, want) {
			t.Fatalf("baseline JSON missing %q: %s", want, text)
		}
	}
}
func TestSelectBaselineRetainsLegacyWorkflowFallback(t *testing.T) {
	root := t.TempDir()
	fake := &fakeGh{
		runs: map[string]string{
			"nightly-e2e.yml": `[]`,
			"nightly-web-screenshots.yml": `[
				{"databaseId":320,"conclusion":"success","createdAt":"2026-12-22T03:00:00Z","headSha":"legacy-sha","url":"https://example.test/runs/320"}
			]`,
		},
		artifacts: map[string]string{
			"320": `{"artifacts":[{"id":1,"name":"web-screenshots","expired":false,"created_at":"2026-12-22T03:01:00Z"}]}`,
		},
		downloads: map[string]fakeDownload{
			"320": {pngs: 2},
		},
	}
	selection, err := SelectBaseline(context.Background(), BaselineOptions{
		Workflows:    []string{"nightly-e2e.yml", "nightly-web-screenshots.yml", "ci.yml"},
		ArtifactName: "web-screenshots",
		Destination:  filepath.Join(root, "baseline"),
		Repository:   "org/repo",
		Runner:       fake.runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if selection.Status != BaselineStatusAvailable || selection.Workflow != "nightly-web-screenshots.yml" {
		t.Fatalf("selection = %+v", selection)
	}
	if selection.Label != "nightly-web-screenshots.yml run #320" {
		t.Fatalf("label = %q", selection.Label)
	}
	if !strings.Contains(strings.Join(fake.calls, "\n"), "run list --workflow nightly-e2e.yml") {
		t.Fatalf("expected new workflow to be queried: %v", fake.calls)
	}
}
