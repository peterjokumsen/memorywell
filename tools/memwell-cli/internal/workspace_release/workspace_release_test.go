package workspace_release

import (
	"bytes"
	"context"
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"
)

func TestParseProjectsExcludesTestProjectSuffixOnly(t *testing.T) {
	graph := []byte(`{
		"graph": {
			"nodes": {
				"MemoryWell.Api": {"data": {"root": "backends/api"}},
				"MemoryWell.Api.Tests": {"data": {"root": "backends/api/tests"}},
				"MemoryWell.TestsShared": {"data": {"root": "libs/tests-shared"}}
			}
		}
	}`)

	got, err := parseProjects(graph)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 2 || got[0] != (Project{Name: "MemoryWell.Api", Root: "backends/api"}) ||
		got[1] != (Project{Name: "MemoryWell.TestsShared", Root: "libs/tests-shared"}) {
		t.Fatalf("projects = %#v", got)
	}
}

func TestVersionChangesOnlyReturnsChangedProjectVersions(t *testing.T) {
	projects := []Project{
		{Name: "api", Root: "backends/api"},
		{Name: "web", Root: "apps/web"},
	}
	base := map[string][]byte{
		"api": []byte(`{"version":"0.0.0"}`),
		"web": []byte(`{"version":"0.0.1"}`),
	}
	head := map[string][]byte{
		"api": []byte(`{"version":"0.1.0"}`),
		"web": []byte(`{"version":"0.0.1"}`),
	}

	got, err := versionChanges(projects, base, head)
	if err != nil {
		t.Fatal(err)
	}
	want := []VersionChange{
		{Project: "api", Root: "backends/api", PreviousVersion: "0.0.0", Version: "0.1.0"},
	}
	if len(got) != 1 || got[0] != want[0] {
		t.Fatalf("versionChanges() = %#v, want %#v", got, want)
	}
}

func TestVersionChangesTreatsNewProjectAsInitialVersion(t *testing.T) {
	got, err := versionChanges(
		[]Project{{Name: "api", Root: "backends/api"}},
		map[string][]byte{},
		map[string][]byte{"api": []byte(`{"version":"0.1.0"}`)},
	)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 1 || got[0].Version != "0.1.0" || got[0].PreviousVersion != "" {
		t.Fatalf("versionChanges() = %#v", got)
	}
}

func TestVersionChangesRejectsMissingVersionInExistingBaseManifest(t *testing.T) {
	_, err := versionChanges(
		[]Project{{Name: "api", Root: "backends/api"}},
		map[string][]byte{"api": []byte(`{}`)},
		map[string][]byte{"api": []byte(`{"version":"0.1.0"}`)},
	)
	if err == nil || !strings.Contains(err.Error(), "no version in its base manifest") {
		t.Fatalf("versionChanges() error = %v", err)
	}
}

func TestRenderPullRequestBodyListsUpdatedProjectsAndPublishNote(t *testing.T) {
	body := renderPullRequestBody([]VersionChange{
		{Project: "MemoryWell.Api", PreviousVersion: "0.1.0", Version: "0.2.0"},
		{Project: "web-shell", PreviousVersion: "", Version: "0.1.0"},
	})

	if !strings.Contains(body, "- `MemoryWell.Api`: 0.1.0 → 0.2.0") {
		t.Errorf("body missing updated project: %q", body)
	}
	if !strings.Contains(body, "- `web-shell`: (new) → 0.1.0") {
		t.Errorf("body missing first release project: %q", body)
	}
	if !strings.Contains(body, "Tags and GitHub Releases will be published after this PR is merged into `main`.") {
		t.Errorf("body missing publish note: %q", body)
	}
}

func TestRenderPullRequestBodyHandlesNoChanges(t *testing.T) {
	body := renderPullRequestBody(nil)
	if !strings.Contains(body, "No project versions changed.") {
		t.Errorf("body = %q", body)
	}
	if strings.Contains(body, "Updated projects:") {
		t.Errorf("body lists projects when none changed: %q", body)
	}
	if !strings.Contains(body, "Tags and GitHub Releases will be published after this PR is merged into `main`.") {
		t.Errorf("body missing publish note: %q", body)
	}
}

func TestPullRequestBodyReadsVersionChangesBetweenCommits(t *testing.T) {
	runner := newFakeRunner()
	graph := []byte(`{"graph":{"nodes":{"MemoryWell.Api":{"data":{"root":"backends/api"}},"MemoryWell.Web":{"data":{"root":"apps/web"}}}}}`)
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(graph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "apps/web/package.json"}, Result{Stdout: "apps/web/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "apps/web/package.json"}, Result{Stdout: "apps/web/package.json\n"})
	runner.handle("git", []string{"show", "base:apps/web/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:apps/web/package.json"}, Result{Stdout: `{"version":"0.2.0"}`})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})

	body, err := PullRequestBody(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(body, "- `MemoryWell.Api`: (new) → 0.1.0") {
		t.Errorf("body missing new project: %q", body)
	}
	if !strings.Contains(body, "- `MemoryWell.Web`: 0.1.0 → 0.2.0") {
		t.Errorf("body missing updated project: %q", body)
	}
}

func TestPullRequestBodyReportsNoChanges(t *testing.T) {
	runner := newFakeRunner()
	graph := []byte(`{"graph":{"nodes":{"MemoryWell.Api":{"data":{"root":"backends/api"}}}}}`)
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(graph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"show", "base:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})

	body, err := PullRequestBody(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(body, "No project versions changed.") {
		t.Errorf("body = %q", body)
	}
	if strings.Contains(body, "MemoryWell.Api") {
		t.Errorf("body listed unchanged project: %q", body)
	}
}

func TestPullRequestBodyRequiresBaseAndHead(t *testing.T) {
	_, err := PullRequestBody(context.Background(), Options{Runner: newFakeRunner()})
	if err == nil || !strings.Contains(err.Error(), "base and head commit SHAs are required") {
		t.Fatalf("PullRequestBody() error = %v", err)
	}
}

func TestPullRequestBodyPropagatesRevisionErrors(t *testing.T) {
	for _, test := range []struct {
		name    string
		failRef string
		baseSHA string
		headSHA string
	}{
		{name: "base", failRef: "base^{commit}", baseSHA: "base", headSHA: "head"},
		{name: "head", failRef: "head^{commit}", baseSHA: "base", headSHA: "head"},
	} {
		t.Run(test.name, func(t *testing.T) {
			runner := newFakeRunner()
			for _, ref := range []string{"base^{commit}", "head^{commit}"} {
				if ref == test.failRef {
					runner.handle("git", []string{"rev-parse", "--verify", ref}, Result{
						ExitCode: 128,
						Stderr:   "unknown revision",
					})
					continue
				}
				runner.handle("git", []string{"rev-parse", "--verify", ref}, Result{Stdout: "sha\n"})
			}

			_, err := PullRequestBody(context.Background(), Options{
				BaseSHA: test.baseSHA,
				HeadSHA: test.headSHA,
				Runner:  runner,
			})
			if err == nil || !strings.Contains(err.Error(), "unknown revision") {
				t.Fatalf("PullRequestBody() error = %v", err)
			}
		})
	}
}

func TestPullRequestBodyPropagatesGraphErrors(t *testing.T) {
	runner := newFakeRunner()
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{
		ExitCode: 1,
		Stderr:   "graph failed",
	})

	_, err := PullRequestBody(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Runner:  runner,
	})
	if err == nil || !strings.Contains(err.Error(), "graph failed") {
		t.Fatalf("PullRequestBody() error = %v", err)
	}
}

func TestPullRequestBodySortsProjectsByName(t *testing.T) {
	runner := newFakeRunner()
	graph := []byte(`{"graph":{"nodes":{"web-shell":{"data":{"root":"apps/web-shell"}},"@memorywell/api":{"data":{"root":"libs/api"}}}}}`)
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(graph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	for _, project := range []struct{ name, root string }{
		{name: "@memorywell/api", root: "libs/api"},
		{name: "web-shell", root: "apps/web-shell"},
	} {
		path := project.root + "/package.json"
		runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", path}, Result{Stdout: path + "\n"})
		runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", path}, Result{Stdout: path + "\n"})
		runner.handle("git", []string{"show", "base:" + path}, Result{Stdout: `{"version":"0.1.0"}`})
		runner.handle("git", []string{"show", "head:" + path}, Result{Stdout: `{"version":"0.2.0"}`})
	}

	body, err := PullRequestBody(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	apiIndex := strings.Index(body, "- `@memorywell/api`: 0.1.0 → 0.2.0")
	webIndex := strings.Index(body, "- `web-shell`: 0.1.0 → 0.2.0")
	if apiIndex < 0 || webIndex < 0 || apiIndex > webIndex {
		t.Fatalf("body projects out of order: %q", body)
	}
}

func TestChangelogEntryExtractsOnlyRequestedVersion(t *testing.T) {
	changelog := `# Changelog

## 0.1.0 (2026-12-21)

### Features

- Add release publishing.

## 0.0.1 (2026-12-01)

- Earlier release.
`

	got, err := changelogEntry(changelog, "0.1.0")
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(got, "Earlier release") {
		t.Fatalf("entry includes older release: %q", got)
	}
	if !strings.Contains(got, "Add release publishing") {
		t.Fatalf("entry missing current release: %q", got)
	}
}

func TestChangelogEntryRejectsMissingVersion(t *testing.T) {
	if _, err := changelogEntry("## 0.1.0\n\nrelease\n", "0.2.0"); err == nil {
		t.Fatal("expected an error for a missing release heading")
	}
}

func TestChangelogEntryHandlesWindowsLineEndings(t *testing.T) {
	got, err := changelogEntry("## 0.1.0 (2026-12-21)\r\n\r\n- Release.\r\n", "0.1.0")
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(got, "- Release.") {
		t.Fatalf("entry = %q", got)
	}
}

func TestPublishDryRunDoesNotMutateTagsOrGitHub(t *testing.T) {
	runner := newFakeRunner()
	apiGraph, _ := json.Marshal(map[string]any{
		"graph": map[string]any{
			"nodes": map[string]any{
				"MemoryWell.Api": map[string]any{
					"data": map[string]any{"root": "backends/api"},
				},
			},
		},
	})
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(apiGraph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"show", "base:backends/api/package.json"}, Result{Stdout: `{"version":"0.0.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/CHANGELOG.md"}, Result{Stdout: "## 0.1.0 (2026-12-21)\n\n- Release.\n"})
	runner.handle("git", []string{"tag", "--list", "MemoryWell.Api@0.1.0"}, Result{})
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{})

	var out bytes.Buffer
	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		DryRun:  true,
		Out:     &out,
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(out.String(), "Would create tag and GitHub Release: MemoryWell.Api@0.1.0 at head") {
		t.Fatalf("output = %q", out.String())
	}
	for _, command := range runner.commands {
		if command.Name == "gh" || (command.Name == "git" && mutatesTags(command.Args)) {
			t.Errorf("dry-run executed mutating command: %#v", command)
		}
	}
}

func TestPublishCreatesTagAndReleaseAfterMerge(t *testing.T) {
	runner := newFakeRunner()
	apiGraph, _ := json.Marshal(map[string]any{
		"graph": map[string]any{
			"nodes": map[string]any{
				"MemoryWell.Api": map[string]any{
					"data": map[string]any{"root": "backends/api"},
				},
			},
		},
	})
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(apiGraph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"show", "base:backends/api/package.json"}, Result{Stdout: `{"version":"0.0.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/CHANGELOG.md"}, Result{Stdout: "## 0.1.0 (2026-12-21)\n\n- Release notes.\n"})
	runner.handle("git", []string{"tag", "--list", "MemoryWell.Api@0.1.0"}, Result{})
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{})
	runner.handle("git", []string{"tag", "MemoryWell.Api@0.1.0", "head"}, Result{})
	runner.handle("git", []string{"push", "origin", "refs/tags/MemoryWell.Api@0.1.0"}, Result{})
	runner.handle("gh", []string{"release", "view", "MemoryWell.Api@0.1.0"}, Result{ExitCode: 1, Stderr: "HTTP 404: Not Found"})
	runner.handle("gh", []string{
		"release", "create", "MemoryWell.Api@0.1.0",
		"--title", "MemoryWell.Api@0.1.0",
		"--notes-file", "-",
		"--target", "head",
	}, Result{})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	createdRelease := false
	for _, command := range runner.commands {
		if command.Name == "gh" && len(command.Args) > 2 && command.Args[1] == "create" {
			createdRelease = true
			if !strings.Contains(string(command.Stdin), "Release notes.") {
				t.Errorf("release stdin = %q", command.Stdin)
			}
		}
	}
	if !createdRelease {
		t.Fatal("expected GitHub release creation")
	}
}

func TestPublishRejectsTagPointingAtAnotherCommit(t *testing.T) {
	runner := newFakeRunner()
	apiGraph, _ := json.Marshal(map[string]any{
		"graph": map[string]any{
			"nodes": map[string]any{
				"MemoryWell.Api": map[string]any{
					"data": map[string]any{"root": "backends/api"},
				},
			},
		},
	})
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(apiGraph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"show", "base:backends/api/package.json"}, Result{Stdout: `{"version":"0.0.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/CHANGELOG.md"}, Result{Stdout: "## 0.1.0 (2026-12-21)\n\n- Release.\n"})
	runner.handle("git", []string{"tag", "--list", "MemoryWell.Api@0.1.0"}, Result{})
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{
		Stdout: "other\trefs/tags/MemoryWell.Api@0.1.0\n",
	})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err == nil || !strings.Contains(err.Error(), "already points to other") {
		t.Fatalf("Publish() error = %v", err)
	}
}

func TestPublishRetriesWhenLocalTagAlreadyPointsAtHead(t *testing.T) {
	runner := newFakeRunner()
	apiGraph, _ := json.Marshal(map[string]any{
		"graph": map[string]any{
			"nodes": map[string]any{
				"MemoryWell.Api": map[string]any{
					"data": map[string]any{"root": "backends/api"},
				},
			},
		},
	})
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(apiGraph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"show", "base:backends/api/package.json"}, Result{Stdout: `{"version":"0.0.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/CHANGELOG.md"}, Result{Stdout: "## 0.1.0 (2026-12-21)\n\n- Release.\n"})
	runner.handle("git", []string{"tag", "--list", "MemoryWell.Api@0.1.0"}, Result{Stdout: "MemoryWell.Api@0.1.0\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "MemoryWell.Api@0.1.0^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{Stdout: "head\trefs/tags/MemoryWell.Api@0.1.0\n"})
	runner.handle("gh", []string{"release", "view", "MemoryWell.Api@0.1.0"}, Result{})

	var out bytes.Buffer
	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &out,
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, command := range runner.commands {
		if command.Name == "git" && mutatesTags(command.Args) {
			t.Errorf("retry mutated existing tag: %#v", command)
		}
	}
	if !strings.Contains(out.String(), "GitHub Release already exists") {
		t.Errorf("output = %q", out.String())
	}
}

func TestPublishIgnoresLocalTagsThatOnlyGlobMatch(t *testing.T) {
	runner := newFakeRunner()
	apiGraph, _ := json.Marshal(map[string]any{
		"graph": map[string]any{
			"nodes": map[string]any{
				"MemoryWell.Api": map[string]any{
					"data": map[string]any{"root": "backends/api"},
				},
			},
		},
	})
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(apiGraph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"show", "base:backends/api/package.json"}, Result{Stdout: `{"version":"0.0.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/CHANGELOG.md"}, Result{Stdout: "## 0.1.0 (2026-12-21)\n\n- Release.\n"})
	runner.handle("git", []string{"tag", "--list", "MemoryWell.Api@0.1.0"}, Result{Stdout: "MemoryWell.Api@0.1.0-rc.1\n"})
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{})
	runner.handle("git", []string{"tag", "MemoryWell.Api@0.1.0", "head"}, Result{})
	runner.handle("git", []string{"push", "origin", "refs/tags/MemoryWell.Api@0.1.0"}, Result{})
	runner.handle("gh", []string{"release", "view", "MemoryWell.Api@0.1.0"}, Result{ExitCode: 1, Stderr: "HTTP 404: Not Found"})
	runner.handle("gh", []string{
		"release", "create", "MemoryWell.Api@0.1.0",
		"--title", "MemoryWell.Api@0.1.0",
		"--notes-file", "-",
		"--target", "head",
	}, Result{})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestPublishSkipsProjectsWithoutPackageManifest(t *testing.T) {
	runner := newFakeRunner()
	graph := []byte(`{"graph":{"nodes":{"MemoryWell.Api":{"data":{"root":"backends/api"}}}}}`)
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(graph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, command := range runner.commands {
		if command.Name == "gh" || (command.Name == "git" && mutatesTags(command.Args)) {
			t.Errorf("project without package manifest was published: %#v", command)
		}
	}
}

func TestPublishPropagatesManifestLookupErrors(t *testing.T) {
	runner := newSingleProjectRunner()
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{
		ExitCode: 128,
		Stderr:   "fatal: unable to read tree",
	})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err == nil || !strings.Contains(err.Error(), "unable to read tree") {
		t.Fatalf("Publish() error = %v", err)
	}
}

func TestPublishDryRunRejectsRemoteTagConflict(t *testing.T) {
	runner := newSingleProjectRunner()
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{
		Stdout: "other\trefs/tags/MemoryWell.Api@0.1.0\n",
	})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		DryRun:  true,
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err == nil || !strings.Contains(err.Error(), "tag already points to other") {
		t.Fatalf("Publish() error = %v", err)
	}
	for _, command := range runner.commands {
		if command.Name == "gh" || (command.Name == "git" && mutatesTags(command.Args)) {
			t.Errorf("dry-run executed mutating command: %#v", command)
		}
	}
}

func TestPublishDoesNotCreateReleaseAfterUnexpectedViewError(t *testing.T) {
	runner := newSingleProjectRunner()
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{})
	runner.handle("git", []string{"tag", "MemoryWell.Api@0.1.0", "head"}, Result{})
	runner.handle("git", []string{"push", "origin", "refs/tags/MemoryWell.Api@0.1.0"}, Result{})
	runner.handle("gh", []string{"release", "view", "MemoryWell.Api@0.1.0"}, Result{
		ExitCode: 1,
		Stderr:   "HTTP 500: Internal Server Error",
	})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err == nil || !strings.Contains(err.Error(), "HTTP 500") {
		t.Fatalf("Publish() error = %v", err)
	}
	for _, command := range runner.commands {
		if command.Name == "gh" && len(command.Args) > 2 && command.Args[1] == "create" {
			t.Errorf("unexpectedly attempted release creation: %#v", command)
		}
	}
}

func TestPublishAcceptsRemoteAnnotatedTagAtHeadAndExistingRelease(t *testing.T) {
	runner := newSingleProjectRunner()
	runner.handle("git", []string{"ls-remote", "origin", "refs/tags/MemoryWell.Api@0.1.0", "refs/tags/MemoryWell.Api@0.1.0^{}"}, Result{
		Stdout: "tag-object\trefs/tags/MemoryWell.Api@0.1.0\nhead\trefs/tags/MemoryWell.Api@0.1.0^{}\n",
	})
	runner.handle("gh", []string{"release", "view", "MemoryWell.Api@0.1.0"}, Result{})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, command := range runner.commands {
		if command.Name == "git" && mutatesTags(command.Args) {
			t.Errorf("existing remote tag was modified: %#v", command)
		}
		if command.Name == "gh" && len(command.Args) > 2 && command.Args[1] == "create" {
			t.Errorf("existing release was recreated: %#v", command)
		}
	}
}

func TestPublishPrevalidatesChangelogsBeforePublishing(t *testing.T) {
	runner := newSingleProjectRunner()
	graph := []byte(`{"graph":{"nodes":{"MemoryWell.A":{"data":{"root":"apps/a"}},"MemoryWell.B":{"data":{"root":"apps/b"}}}}}`)
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(graph)})
	for _, project := range []struct {
		root string
	}{
		{root: "apps/a"},
		{root: "apps/b"},
	} {
		path := project.root + "/package.json"
		runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", path}, Result{Stdout: path + "\n"})
		runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", path}, Result{Stdout: path + "\n"})
		runner.handle("git", []string{"show", "base:" + path}, Result{Stdout: `{"version":"0.0.0"}`})
		runner.handle("git", []string{"show", "head:" + path}, Result{Stdout: `{"version":"0.1.0"}`})
	}
	runner.handle("git", []string{"show", "head:apps/a/CHANGELOG.md"}, Result{Stdout: "## 0.1.0\n\n- Valid.\n"})
	runner.handle("git", []string{"show", "head:apps/b/CHANGELOG.md"}, Result{
		ExitCode: 1,
		Stderr:   "missing changelog",
	})

	err := Publish(context.Background(), Options{
		Root:    "/repo",
		BaseSHA: "base",
		HeadSHA: "head",
		Out:     &bytes.Buffer{},
		Runner:  runner,
	})
	if err == nil || !strings.Contains(err.Error(), "missing changelog") {
		t.Fatalf("Publish() error = %v", err)
	}
	for _, command := range runner.commands {
		if command.Name == "gh" || (command.Name == "git" && mutatesTags(command.Args)) {
			t.Errorf("publisher mutated before validating all changelogs: %#v", command)
		}
	}
}

func newSingleProjectRunner() *fakeRunner {
	runner := newFakeRunner()
	graph := []byte(`{"graph":{"nodes":{"MemoryWell.Api":{"data":{"root":"backends/api"}}}}}`)
	runner.handle("pnpm", []string{"exec", "nx", "graph", "--print"}, Result{Stdout: string(graph)})
	runner.handle("git", []string{"rev-parse", "--verify", "base^{commit}"}, Result{Stdout: "base\n"})
	runner.handle("git", []string{"rev-parse", "--verify", "head^{commit}"}, Result{Stdout: "head\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "head", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"ls-tree", "-r", "--name-only", "base", "--", "backends/api/package.json"}, Result{Stdout: "backends/api/package.json\n"})
	runner.handle("git", []string{"show", "base:backends/api/package.json"}, Result{Stdout: `{"version":"0.0.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/package.json"}, Result{Stdout: `{"version":"0.1.0"}`})
	runner.handle("git", []string{"show", "head:backends/api/CHANGELOG.md"}, Result{Stdout: "## 0.1.0 (2026-12-21)\n\n- Release.\n"})
	runner.handle("git", []string{"tag", "--list", "MemoryWell.Api@0.1.0"}, Result{})
	return runner
}

type fakeRunner struct {
	handlers map[string]Result
	commands []Command
}

func newFakeRunner() *fakeRunner {
	return &fakeRunner{handlers: make(map[string]Result)}
}

func (f *fakeRunner) handle(name string, args []string, result Result) {
	f.handlers[commandKey(name, args)] = result
}

func (f *fakeRunner) Run(_ context.Context, command Command) Result {
	f.commands = append(f.commands, command)
	if result, ok := f.handlers[commandKey(command.Name, command.Args)]; ok {
		return result
	}
	return Result{ExitCode: 1, Stderr: "unexpected command"}
}

func commandKey(name string, args []string) string {
	return name + "\x00" + strings.Join(args, "\x00")
}

func mutatesTags(args []string) bool {
	if len(args) == 0 {
		return false
	}
	return args[0] == "push" || (args[0] == "tag" && (len(args) < 2 || args[1] != "--list"))
}

func TestExecRunnerRunCapturesOutputAndStdin(t *testing.T) {
	result := (execRunner{}).Run(context.Background(), Command{
		Name:  "sh",
		Args:  []string{"-c", "cat; printf stderr >&2"},
		Stdin: []byte("stdin"),
	})

	if result.ExitCode != 0 || result.Stdout != "stdin" || result.Stderr != "stderr" {
		t.Fatalf("Run() = %#v", result)
	}
}

func TestExecRunnerRunReturnsProcessExitCode(t *testing.T) {
	result := (execRunner{}).Run(context.Background(), Command{
		Name: "sh",
		Args: []string{"-c", "printf stdout; printf stderr >&2; exit 7"},
	})

	if result.ExitCode != 7 || result.Stdout != "stdout" || result.Stderr != "stderr" {
		t.Fatalf("Run() = %#v", result)
	}
}

func TestExecRunnerRunReportsProcessStartError(t *testing.T) {
	result := (execRunner{}).Run(context.Background(), Command{
		Name: filepath.Join(t.TempDir(), "missing-command"),
	})

	if result.ExitCode != 1 || !strings.Contains(result.Stderr, "missing-command") {
		t.Fatalf("Run() = %#v", result)
	}
}
