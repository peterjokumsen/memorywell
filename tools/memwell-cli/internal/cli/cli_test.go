package cli

import (
	"bytes"
	"context"
	"flag"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/check"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/publish"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/validate"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/workspace_release"
)

func newRunContext(t *testing.T) (*RunContext, *bytes.Buffer, *bytes.Buffer) {
	t.Helper()
	stdout := &bytes.Buffer{}
	stderr := &bytes.Buffer{}
	logger := log.New(log.Options{Out: stderr, Data: stdout, Format: log.FormatLocal})
	cfg := config.FromEnv(t.TempDir(), map[string]string{
		"BASE_NAME": "mw", "SUBSCRIPTION_ID": "sub",
	})
	cfg.CacheDir = t.TempDir()
	return &RunContext{
		Config:   cfg,
		Logger:   logger,
		Az:       &az.Fake{},
		Stdout:   stdout,
		Stderr:   stderr,
		Stdin:    strings.NewReader(""),
		Version:  "1.2.3",
		LookPath: func(string) bool { return true },
	}, stdout, stderr
}

func TestCheckLogging(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	code := Run(context.Background(), rc, []string{"check", "logging"})
	if code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := stderr.String()
	for _, want := range []string{"check-logging", "success line", "Logging self-check passed."} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestCheckStateRuns(t *testing.T) {
	rc, _, _ := newRunContext(t)
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Args[0] == "group" && cmd.Args[1] == "show" {
			return az.Result{Stdout: "Succeeded\n"}
		}
		return az.Result{}
	}}
	if code := Run(context.Background(), rc, []string{"check", "state", "--rg", "rg-mw-dev"}); code != check.ExitAllSucceeded {
		t.Fatalf("code = %d", code)
	}
}

func TestHelp(t *testing.T) {
	for _, args := range [][]string{{"--help"}, {"help"}, {}} {
		rc, stdout, _ := newRunContext(t)
		if code := Run(context.Background(), rc, args); code != 0 {
			t.Fatalf("args %v: code = %d", args, code)
		}
		if !strings.Contains(stdout.String(), "memwell - MemoryWell automation CLI") {
			t.Fatalf("args %v: stdout = %q", args, stdout.String())
		}
	}
}

func TestIdentityCommandUsageAndAuthorizationGate(t *testing.T) {
	tests := []struct {
		args []string
		want int
		msg  string
	}{
		{[]string{"identity"}, 2, "Usage: memwell identity"},
		{[]string{"identity", "bogus"}, 2, "Unknown identity command"},
		{[]string{"identity", "bootstrap", "extra"}, 2, "Unexpected argument"},
	}
	for _, tt := range tests {
		rc, _, stderr := newRunContext(t)
		if code := Run(context.Background(), rc, tt.args); code != tt.want {
			t.Fatalf("args %v: code = %d, want %d, stderr=%s", tt.args, code, tt.want, stderr.String())
		}
		if tt.msg != "" && !strings.Contains(stderr.String(), tt.msg) {
			t.Fatalf("args %v: stderr = %q, want %q", tt.args, stderr.String(), tt.msg)
		}
	}
	t.Setenv("ENTRA_TENANT_ID", "11111111-1111-1111-1111-111111111111")
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"identity", "bootstrap"}); code != 1 {
		t.Fatalf("bootstrap without authorization code = %d, want 1", code)
	}
	if !strings.Contains(stderr.String(), "--authorize") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestOwnerCommandUsage(t *testing.T) {
	tests := []struct {
		args []string
		want int
		msg  string
	}{
		{[]string{"owner"}, 2, "Usage: memwell owner"},
		{[]string{"owner", "nope"}, 2, "Unknown owner command"},
		{[]string{"owner", "bootstrap"}, 2, "--identity-provider and --user-id are required"},
		{[]string{"owner", "repair", "--identity-provider", "aad"}, 2, "--identity-provider and --user-id are required"},
		{[]string{"owner", "status", "--bogus"}, 2, ""},
	}
	for _, tt := range tests {
		rc, _, stderr := newRunContext(t)
		code := Run(context.Background(), rc, tt.args)
		if code != tt.want {
			t.Fatalf("args %v: code = %d, want %d, stderr = %s", tt.args, code, tt.want, stderr.String())
		}
		if tt.msg != "" && !strings.Contains(stderr.String(), tt.msg) {
			t.Fatalf("args %v: stderr = %q, want %q", tt.args, stderr.String(), tt.msg)
		}
	}
}

func TestVersion(t *testing.T) {
	rc, stdout, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"version"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if strings.TrimSpace(stdout.String()) != "1.2.3" {
		t.Fatalf("stdout = %q", stdout.String())
	}
}

func TestUnknownCommand(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"nope"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Unknown command: nope") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestUnknownOption(t *testing.T) {
	rc, _, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"--nope"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
}

func TestWorkspaceReleasePublishRequiresBaseAndHead(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"workspace-release", "publish"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "requires --base-sha and --head-sha") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleaseRequiresTarget(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"workspace-release"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Usage: memwell workspace-release publish") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleaseRejectsUnknownTarget(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"workspace-release", "unknown"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Usage: memwell workspace-release publish") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleasePublishRejectsPositionalArguments(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"workspace-release", "publish", "--base-sha", "base", "--head-sha", "head", "unexpected",
	}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "does not accept positional arguments") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleasePublishHelp(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"workspace-release", "publish", "--help"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "base-sha") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleasePublishRunsInDryRunMode(t *testing.T) {
	rc, stdout, _ := newRunContext(t)
	rc.ReleaseRunner = workspaceReleaseRunnerFunc(func(_ context.Context, command workspace_release.Command) workspace_release.Result {
		switch command.Name {
		case "git":
			return workspace_release.Result{Stdout: strings.TrimSuffix(command.Args[2], "^{commit}") + "\n"}
		case "pnpm":
			return workspace_release.Result{Stdout: `{"graph":{"nodes":{}}}`}
		default:
			return workspace_release.Result{ExitCode: 1, Stderr: "unexpected command"}
		}
	})

	code := Run(context.Background(), rc, []string{
		"workspace-release", "publish", "--base-sha", "base", "--head-sha", "head", "--dry-run",
	})
	if code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stdout.String(), "No project versions changed") {
		t.Fatalf("stdout = %q", stdout.String())
	}
}

func TestWorkspaceReleasePRBodyRequiresBaseAndHead(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"workspace-release", "pr-body"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "requires --base-sha and --head-sha") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleasePRBodyRejectsPositionalArguments(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"workspace-release", "pr-body", "--base-sha", "base", "--head-sha", "head", "unexpected",
	}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "does not accept positional arguments") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleasePRBodyPrintsMarkdown(t *testing.T) {
	rc, stdout, _ := newRunContext(t)
	rc.ReleaseRunner = workspaceReleaseRunnerFunc(func(_ context.Context, command workspace_release.Command) workspace_release.Result {
		switch command.Name {
		case "git":
			switch command.Args[0] {
			case "rev-parse":
				return workspace_release.Result{Stdout: strings.TrimSuffix(command.Args[2], "^{commit}") + "\n"}
			case "ls-tree":
				path := command.Args[len(command.Args)-1]
				return workspace_release.Result{Stdout: path + "\n"}
			case "show":
				if strings.HasPrefix(command.Args[1], "base:") {
					return workspace_release.Result{Stdout: `{"version":"0.1.0"}`}
				}
				return workspace_release.Result{Stdout: `{"version":"0.2.0"}`}
			}
		case "pnpm":
			return workspace_release.Result{Stdout: `{"graph":{"nodes":{"backends-bff":{"data":{"root":"backends/bff"}}}}}`}
		}
		return workspace_release.Result{ExitCode: 1, Stderr: "unexpected command"}
	})

	code := Run(context.Background(), rc, []string{
		"workspace-release", "pr-body", "--base-sha", "base", "--head-sha", "head",
	})
	if code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := stdout.String()
	if !strings.Contains(out, "- `backends-bff`: 0.1.0 → 0.2.0") {
		t.Fatalf("stdout = %q", out)
	}
	if !strings.Contains(out, "Tags and GitHub Releases will be published after this PR is merged into `main`.") {
		t.Fatalf("stdout = %q", out)
	}
}

func TestWorkspaceReleasePRBodyReturnsBodyError(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	rc.ReleaseRunner = workspaceReleaseRunnerFunc(func(context.Context, workspace_release.Command) workspace_release.Result {
		return workspace_release.Result{ExitCode: 1, Stderr: "invalid revision"}
	})

	code := Run(context.Background(), rc, []string{
		"workspace-release", "pr-body", "--base-sha", "base", "--head-sha", "head",
	})
	if code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "invalid revision") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestWorkspaceReleasePublishReturnsPublisherError(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	rc.ReleaseRunner = workspaceReleaseRunnerFunc(func(context.Context, workspace_release.Command) workspace_release.Result {
		return workspace_release.Result{ExitCode: 1, Stderr: "invalid revision"}
	})

	code := Run(context.Background(), rc, []string{
		"workspace-release", "publish", "--base-sha", "base", "--head-sha", "head", "--dry-run",
	})
	if code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "invalid revision") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestCostCommand(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Args[0] == "consumption" {
			return az.Result{Stdout: `[{"pretaxCost": 2.5}]`}
		}
		return az.Result{}
	}}
	if code := Run(context.Background(), rc, []string{"cost", "--days", "2"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "$2.50") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

type workspaceReleaseRunnerFunc func(context.Context, workspace_release.Command) workspace_release.Result

func (run workspaceReleaseRunnerFunc) Run(ctx context.Context, command workspace_release.Command) workspace_release.Result {
	return run(ctx, command)
}

func TestClearCacheCommand(t *testing.T) {
	rc, _, _ := newRunContext(t)
	provision := filepath.Join(t.TempDir(), "provision.json")
	t.Setenv("PROVISION_CACHE_FILE", provision)
	if err := os.WriteFile(provision, []byte("{}"), 0o644); err != nil {
		t.Fatal(err)
	}
	publishPath := rc.Config.PublishCachePath()
	if err := os.MkdirAll(filepath.Dir(publishPath), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(publishPath, []byte("{}"), 0o644); err != nil {
		t.Fatal(err)
	}
	if code := Run(context.Background(), rc, []string{"clear-cache", "publish"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if _, err := os.Stat(publishPath); !os.IsNotExist(err) {
		t.Fatal("publish cache should be removed")
	}
	if _, err := os.Stat(provision); err != nil {
		t.Fatal("provision cache should remain")
	}
	if code := Run(context.Background(), rc, []string{"clear-cache", "bogus"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
}

func TestGenerateEnvCommand(t *testing.T) {
	rc, _, _ := newRunContext(t)
	example := "BASE_NAME=memwell\nENVIRONMENT=dev\nLOCATION=westeurope\n" +
		"SUBSCRIPTION_ID=\nDEVELOPER_OBJECT_ID=\n"
	if err := os.WriteFile(filepath.Join(rc.Config.Root, ".env.example"), []byte(example), 0o644); err != nil {
		t.Fatal(err)
	}
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		switch cmd.Args[0] {
		case "account":
			return az.Result{Stdout: "sub-1\n"}
		case "ad":
			return az.Result{Stdout: "oid-1\n"}
		}
		return az.Result{}
	}}
	if code := Run(context.Background(), rc, []string{"generate-env", "--force"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	data, err := os.ReadFile(filepath.Join(rc.Config.Root, ".env"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(data), "SUBSCRIPTION_ID=sub-1") {
		t.Fatalf(".env = %s", data)
	}
}

func TestValidateBicepCommand(t *testing.T) {
	rc, _, _ := newRunContext(t)
	infra := filepath.Join(rc.Config.Root, "infra")
	if err := os.MkdirAll(filepath.Join(infra, "modules"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(infra, "main.bicep"), []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(infra, "modules", "storage.bicep"), []byte("y"), 0o644); err != nil {
		t.Fatal(err)
	}
	rc.Az = &az.Fake{Handler: func(az.Command) az.Result { return az.Result{Stdout: "{}"} }}
	out := t.TempDir()
	if code := Run(context.Background(), rc, []string{"validate", "bicep", "--outdir", out, "--skip-params"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if _, err := os.Stat(filepath.Join(out, "infra", "main.json")); err != nil {
		t.Fatalf("expected compiled output: %v", err)
	}
	if code := Run(context.Background(), rc, []string{"validate", "bogus"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
}

func TestValidateBicepCommandOperationFlags(t *testing.T) {
	t.Setenv("BICEP_MODE", "bicep")
	rc, _, _ := newRunContext(t)
	infra := filepath.Join(rc.Config.Root, "infra")
	if err := os.MkdirAll(infra, 0o755); err != nil {
		t.Fatal(err)
	}
	formatted := "targetScope = 'subscription'\n"
	if err := os.WriteFile(filepath.Join(infra, "main.bicep"), []byte(formatted), 0o644); err != nil {
		t.Fatal(err)
	}
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Name != "bicep" {
			t.Fatalf("unexpected command %s", cmd.String())
		}
		switch cmd.Args[0] {
		case "lint":
			return az.Result{}
		case "format":
			return az.Result{Stdout: formatted}
		default:
			t.Fatalf("unexpected command %s", cmd.String())
			return az.Result{}
		}
	}}
	args := []string{"validate", "bicep", "--root", "infra", "--files", "infra/main.bicep", "--operation", "format-check"}
	if code := Run(context.Background(), rc, args); code != 0 {
		t.Fatalf("format-check code = %d", code)
	}
	args = []string{"validate", "bicep", "--root", "infra", "--files", "infra/main.bicep", "--operation", "lint"}
	if code := Run(context.Background(), rc, args); code != 0 {
		t.Fatalf("lint code = %d", code)
	}
	args = []string{"validate", "bicep", "--operation", "bogus"}
	if code := Run(context.Background(), rc, args); code != 1 {
		t.Fatalf("bogus operation code = %d", code)
	}
}

func TestBackupCommand(t *testing.T) {
	rc, _, _ := newRunContext(t)
	rc.Az = &az.Fake{Handler: func(az.Command) az.Result { return az.Result{ExitCode: 1} }}
	if code := Run(context.Background(), rc, []string{"backup", "verify"}); code != 0 {
		t.Fatalf("backup verify code = %d", code)
	}
	if code := Run(context.Background(), rc, []string{"backup", "bogus"}); code != 2 {
		t.Fatalf("bogus backup code = %d", code)
	}
}

func TestTeardownCommand(t *testing.T) {
	rc, _, _ := newRunContext(t)
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group exists"):
			return az.Result{Stdout: "false\n"}
		case strings.Contains(joined, "keyvault show"):
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	}}
	if code := Run(context.Background(), rc, []string{"teardown", "--yes"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if code := Run(context.Background(), rc, []string{"teardown", "--purge-vault", "--yes"}); code != 0 {
		t.Fatalf("purge code = %d", code)
	}
	if code := Run(context.Background(), rc, []string{"teardown", "--dry-run"}); code != 0 {
		t.Fatalf("dry-run code = %d", code)
	}
	if code := Run(context.Background(), rc, []string{"teardown", "--help"}); code != 0 {
		t.Fatalf("help code = %d", code)
	}
}

func TestTeardownCommandSharedImpliesAllowSharedDelete(t *testing.T) {
	rc, _, _ := newRunContext(t)
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group exists") && strings.Contains(joined, "rg-mw-shared"):
			return az.Result{Stdout: "true\n"}
		case strings.Contains(joined, "group exists"):
			return az.Result{Stdout: "false\n"}
		case strings.Contains(joined, "group show") && strings.Contains(joined, "rg-mw-shared"):
			return az.Result{Stdout: `{"tags":{}}`}
		case strings.Contains(joined, "resource list") && strings.Contains(joined, "rg-mw-shared"):
			return az.Result{Stdout: "[]"}
		}
		return az.Result{}
	}}
	if code := Run(context.Background(), rc, []string{"teardown", "--shared", "--yes"}); code != 0 {
		t.Fatalf("teardown --shared --yes code = %d", code)
	}
	deletedShared := false
	for _, cmd := range rc.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 3 && cmd.Args[0] == "group" && cmd.Args[1] == "delete" && cmd.Args[3] == "rg-mw-shared" {
			deletedShared = true
		}
	}
	if !deletedShared {
		t.Fatal("teardown --shared did not delete the shared resource group")
	}
}

func TestPublishCommandRetiresContainersTarget(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"publish", "containers", "--dry-run"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Unknown publish target") {
		t.Fatalf("stderr = %q", stderr.String())
	}
	if code := Run(context.Background(), rc, []string{"publish", "--help"}); code != 0 {
		t.Fatalf("help code = %d", code)
	}
}

func TestProvisionCommandDryRun(t *testing.T) {
	rc, _, _ := newRunContext(t)
	code := Run(context.Background(), rc, []string{
		"provision", "env", "--only", "databases", "--skip-preflight", "--skip-verify", "--dry-run",
	})
	if code != 0 {
		t.Fatalf("code = %d", code)
	}
	if code := Run(context.Background(), rc, []string{"provision", "--help"}); code != 0 {
		t.Fatalf("help code = %d", code)
	}
}

func TestPublishMenu(t *testing.T) {
	tests := map[string]string{
		"1\n": "all", "2\n": "bff", "3\n": "web",
		"\n": "all", "bff\n": "bff", "web\n": "web", "bogus\n": "all",
	}
	for input, want := range tests {
		rc, _, _ := newRunContext(t)
		rc.Stdin = strings.NewReader(input)
		if got := publishMenu(rc); len(got) != 1 || got[0] != want {
			t.Errorf("input %q: got %v, want %s", input, got, want)
		}
	}
}

func TestProvisionMenu(t *testing.T) {
	tests := map[string]string{"1\n": "all", "2\n": "shared", "3\n": "env", "\n": "all", "shared\n": "shared"}
	for input, want := range tests {
		rc, _, _ := newRunContext(t)
		rc.Stdin = strings.NewReader(input)
		if got := provisionMenu(rc); len(got) != 1 || got[0] != want {
			t.Errorf("input %q: got %v, want %s", input, got, want)
		}
	}
}

func TestGroupChecker(t *testing.T) {
	rc, _, _ := newRunContext(t)
	checker := groupChecker{opts: check.Options{
		Config: rc.Config, Log: rc.Logger, Az: rc.Az, Sub: deploy.New(rc.Az, rc.Logger),
	}}
	if code := checker.CheckGroup(context.Background(), "rg-x", false); code != check.ExitNotSucceeded {
		t.Fatalf("code = %d", code)
	}
}

func TestAdapters(t *testing.T) {
	rc, _, _ := newRunContext(t)
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "app-insights") ||
			strings.Contains(joined, "functionapp config appsettings") ||
			strings.Contains(joined, "workspace show") {
			return az.Result{ExitCode: 1}
		}
		if strings.Contains(joined, "staticwebapp secrets") {
			return az.Result{Stdout: "token-123\n"}
		}
		return az.Result{}
	}}
	t.Setenv("PUBLISH_APPS", "web-shell")
	t.Setenv("MEMORYWELL_API_BASE_URL", "https://api.example")
	t.Setenv("MEMORYWELL_WEB_ORIGIN", "https://web.example")
	t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "https://tenant.ciamlogin.com/tenant/v2.0")
	t.Setenv("ENTRA_API_CLIENT_ID", "api-client")
	t.Setenv("ENTRA_SPA_CLIENT_ID", "spa-client")
	shellDist := filepath.Join(rc.Config.Root, "dist", "apps", "web-shell", "browser")
	if err := os.MkdirAll(shellDist, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(shellDist, "index.html"), []byte("<html><head></head><body></body></html>"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(shellDist, "robots.txt"), []byte("User-agent: *\nAllow: /$\nDisallow: /\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(shellDist, "staticwebapp.config.json"), []byte(`{"globalHeaders":{}}`), 0o644); err != nil {
		t.Fatal(err)
	}
	pub := publishAdapter{opts: publish.Options{Config: rc.Config, Log: rc.Logger, Az: rc.Az}}
	if code := pub.Web(context.Background()); code != 0 {
		t.Fatalf("web code = %d", code)
	}
	val := validateAdapter{opts: validate.Options{Config: rc.Config, Log: rc.Logger, Az: rc.Az}}
	if code := val.Resources(context.Background()); code != 0 {
		t.Fatalf("resources code = %d", code)
	}
}

func TestNewAzureRunner(t *testing.T) {
	rc, _, _ := newRunContext(t)
	if NewAzureRunner(rc.Logger) == nil {
		t.Fatal("runner is nil")
	}
}

func TestVisualDiffCommand(t *testing.T) {
	if code := Run(context.Background(), mustRunContext(t), []string{"visual-diff"}); code != 2 {
		t.Fatalf("missing subcommand code = %d", code)
	}
	if code := Run(context.Background(), mustRunContext(t), []string{"visual-diff", "bogus"}); code != 2 {
		t.Fatalf("unknown subcommand code = %d", code)
	}
	if code := Run(context.Background(), mustRunContext(t), []string{"visual-diff", "compare", "--help"}); code != 0 {
		t.Fatalf("compare help code = %d", code)
	}
	if code := Run(context.Background(), mustRunContext(t), []string{"visual-diff", "summary"}); code != 2 {
		t.Fatalf("missing results code = %d", code)
	}

	root := t.TempDir()
	output := filepath.Join(root, "diff")
	resultsFile := filepath.Join(output, "results.json")
	rc, stdout, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"visual-diff", "compare",
		"--current", filepath.Join(root, "missing-current"),
		"--baseline", filepath.Join(root, "missing-baseline"),
		"--output", output,
		"--results", resultsFile,
		"--baseline-label", "unit baseline",
	}); code != 0 {
		t.Fatalf("compare code = %d", code)
	}
	if !strings.Contains(stdout.String(), "Visual comparison complete: 0 changed") {
		t.Fatalf("stdout = %q", stdout.String())
	}

	rc, stdout, _ = newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"visual-diff", "summary", "--results", resultsFile, "--report-url", "https://example.test/report",
		"--gallery-url", "https://example.test/gallery",
	}); code != 0 {
		t.Fatalf("summary code = %d", code)
	}
	if !strings.Contains(stdout.String(), "Visual screenshot comparison") ||
		!strings.Contains(stdout.String(), "https://example.test/report") ||
		!strings.Contains(stdout.String(), "https://example.test/gallery") {
		t.Fatalf("stdout = %q", stdout.String())
	}

	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"visual-diff", "summary", "--results", filepath.Join(root, "missing.json"),
	}); code != 1 {
		t.Fatalf("missing results code = %d", code)
	}
	if !strings.Contains(stderr.String(), "no such file") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestScreenshotReportCommand(t *testing.T) {
	for _, args := range [][]string{
		{"screenshot-report"},
		{"screenshot-report", "bogus"},
		{"screenshot-report", "build", "unexpected"},
		{"screenshot-report", "baseline", "unexpected"},
		{"screenshot-report", "baseline", "--workflows", ","},
		{"screenshot-report", "assemble"},
		{"screenshot-report", "assemble", "--report", "r", "--output", "o", "--updated-at", "nope"},
	} {
		if code := Run(context.Background(), mustRunContext(t), args); code != 2 {
			t.Fatalf("args %v: code = %d, want 2", args, code)
		}
	}

	root := t.TempDir()
	metadataFile := filepath.Join(root, "metadata.json")
	metadata := `{
		"baseline": {"label": "nightly run #10", "run": {"runId": 10, "commit": "base123"}},
		"current": {"runId": 11, "commit": "head456", "branch": "feat/x", "pullRequest": 42},
		"capture": {"status": "succeeded", "scope": "affected"},
		"comparison": {"status": "compared", "complete": true}
	}`
	if err := os.WriteFile(metadataFile, []byte(metadata), 0o644); err != nil {
		t.Fatal(err)
	}
	reportDir := filepath.Join(root, "report")
	rc, stdout, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"screenshot-report", "build",
		"--current", filepath.Join(root, "missing-current"),
		"--results", filepath.Join(root, "missing-results.json"),
		"--output", reportDir,
		"--metadata", metadataFile,
	}); code != 0 {
		t.Fatalf("build code = %d", code)
	}
	if !strings.Contains(stdout.String(), "Screenshot report manifest written") {
		t.Fatalf("stdout = %q", stdout.String())
	}
	manifestBytes, err := os.ReadFile(filepath.Join(reportDir, "manifest.json"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(manifestBytes), `"commit": "head456"`) ||
		!strings.Contains(string(manifestBytes), `"label": "nightly run #10"`) {
		t.Fatalf("manifest missing metadata: %s", manifestBytes)
	}

	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"screenshot-report", "build",
		"--output", filepath.Join(root, "missing-meta-report"),
		"--metadata", filepath.Join(root, "missing-metadata.json"),
	}); code != 1 {
		t.Fatalf("missing metadata code = %d, want 1", code)
	}
	if !strings.Contains(stderr.String(), "no such file") {
		t.Fatalf("stderr = %q", stderr.String())
	}

	siteDir := filepath.Join(root, "site")
	rc, stdout, _ = newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"screenshot-report", "assemble",
		"--report", reportDir,
		"--output", siteDir,
		"--kind", "pr",
		"--pr", "42",
		"--updated-at", "2026-12-21T12:00:00Z",
	}); code != 0 {
		t.Fatalf("assemble code = %d", code)
	}
	if !strings.Contains(stdout.String(), "Assembled screenshot report site") {
		t.Fatalf("stdout = %q", stdout.String())
	}
	if _, err := os.Stat(filepath.Join(siteDir, "pr", "42", "manifest.json")); err != nil {
		t.Fatal(err)
	}

	rc, _, stderr = newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"screenshot-report", "assemble",
		"--report", filepath.Join(root, "missing-report"),
		"--output", filepath.Join(root, "other-site"),
		"--kind", "nightly",
	}); code != 1 {
		t.Fatalf("missing report code = %d", code)
	}
	if !strings.Contains(stderr.String(), "invalid report manifest") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestScreenshotReportBaselineCommand(t *testing.T) {
	binDir := t.TempDir()
	script := `#!/usr/bin/env bash
set -euo pipefail
case "$1 $2" in
  "run list")
    printf '%s' '[{"databaseId":10,"conclusion":"success","createdAt":"2026-12-22T03:00:00Z","headSha":"abc123","url":"https://github.com/org/repo/actions/runs/10"}]'
    ;;
  "api "*)
    printf '%s' '{"artifacts":[{"id":1,"name":"web-screenshots","expired":false,"created_at":"2026-12-22T03:01:00Z"}]}'
    ;;
  "run download")
    dir=""
    previous=""
    for arg in "$@"; do
      if [[ "$previous" == "--dir" ]]; then dir="$arg"; fi
      previous="$arg"
    done
    mkdir -p "$dir/web-dashboard/desktop-chrome"
    printf png > "$dir/web-dashboard/desktop-chrome/populated.png"
    ;;
  *)
    echo "unexpected gh args: $*" >&2
    exit 2
    ;;
esac
`
	if err := os.WriteFile(filepath.Join(binDir, "gh"), []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", binDir+string(os.PathListSeparator)+os.Getenv("PATH"))
	t.Setenv("GITHUB_RUN_ID", "42")
	root := t.TempDir()
	outputJSON := filepath.Join(root, "baseline.json")
	destination := filepath.Join(root, "baseline")
	rc, stdout, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"screenshot-report", "baseline",
		"--workflows", "nightly-e2e.yml",
		"--branch", "main",
		"--artifact", "web-screenshots",
		"--destination", destination,
		"--repository", "org/repo",
		"--exclude-run-id", "99",
		"--output-json", outputJSON,
	}); code != 0 {
		t.Fatalf("baseline code = %d", code)
	}
	if !strings.Contains(stdout.String(), "nightly-e2e.yml run #10") {
		t.Fatalf("stdout = %q", stdout.String())
	}
	raw, err := os.ReadFile(outputJSON)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{`"status": "available"`, `"runId": 10`, `"label": "nightly-e2e.yml run #10"`} {
		if !strings.Contains(string(raw), want) {
			t.Fatalf("baseline JSON missing %q: %s", want, raw)
		}
	}
	if _, err := os.Stat(filepath.Join(destination, "web-dashboard", "desktop-chrome", "populated.png")); err != nil {
		t.Fatalf("baseline download missing: %v", err)
	}

	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{
		"screenshot-report", "baseline",
		"--workflows", "nightly-e2e.yml",
		"--destination", filepath.Join(root, "bad-baseline"),
		"--repository", "",
	}); code != 1 {
		t.Fatalf("missing repository code = %d", code)
	}
	if !strings.Contains(stderr.String(), "requires a repository") {
		t.Fatalf("stderr = %q", stderr.String())
	}
	if envInt64("UNSET_TEST_VALUE") != 0 || envInt64("GITHUB_RUN_ID") != 42 {
		t.Fatal("envInt64 did not parse expected values")
	}
	t.Setenv("GITHUB_RUN_ID", "not-a-number")
	if envInt64("GITHUB_RUN_ID") != 0 {
		t.Fatal("invalid envInt64 should default to zero")
	}
}

func mustRunContext(t *testing.T) *RunContext {
	t.Helper()
	rc, _, _ := newRunContext(t)
	return rc
}

func TestRunWithGlobalFlags(t *testing.T) {
	rc, stdout, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"--dry-run", "--verbose", "version"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if strings.TrimSpace(stdout.String()) != "1.2.3" {
		t.Fatalf("stdout = %q", stdout.String())
	}
}

func TestProvisionClearCacheBehaviourInDryRun(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if err := os.MkdirAll(rc.Config.CacheDir, 0o755); err != nil {
		t.Fatal(err)
	}
	cachePath := rc.Config.ProvisionCachePath()
	if err := os.WriteFile(cachePath, []byte("{}"), 0o600); err != nil {
		t.Fatal(err)
	}
	code := Run(context.Background(), rc, []string{
		"provision", "env", "--dry-run", "--clear-cache", "--only", "databases", "--bicep-only", "--skip-verify", "--skip-preflight",
	})
	if code != 0 {
		t.Fatalf("code = %d\n%s", code, stderr.String())
	}
	out := stderr.String()
	if !strings.Contains(out, "Cache:        unchanged in dry-run (--clear-cache not applied)") {
		t.Fatalf("clear-cache dry-run header inaccurate:\n%s", out)
	}
	if _, err := os.Stat(cachePath); err != nil {
		t.Fatalf("dry-run clear-cache removed cache file: %v", err)
	}
}

func TestOwnerCommandHelpers(t *testing.T) {
	rc, _, _ := newRunContext(t)
	repairSet := flag.NewFlagSet("owner repair", flag.ContinueOnError)
	flags, ok := defineOwnerFlags("repair", repairSet)
	if !ok {
		t.Fatal("repair flags were not defined")
	}
	if err := repairSet.Parse([]string{
		"--dry-run", "--yes", "--replace", "--identity-provider", "aad",
		"--user-id", "owner-1", "--household", "h1", "--stale-after", "30s",
	}); err != nil {
		t.Fatalf("parse repair flags: %v", err)
	}
	opts := buildOwnerOptions(rc, "repair", flags, nil)
	if opts.Command != "repair" || !opts.Yes || !opts.Replace ||
		opts.IdentityProvider != "aad" || opts.UserID != "owner-1" ||
		opts.HouseholdID != "h1" || opts.StaleAfter != 30*time.Second {
		t.Fatalf("mapped repair options = %+v", opts)
	}
	if !hasOwnerIdentity("repair", flags) || !hasOwnerIdentity("status", ownerFlags{}) {
		t.Fatal("expected owner identities to validate")
	}
	if hasOwnerIdentity("bootstrap", ownerFlags{}) {
		t.Fatal("bootstrap without identity should not validate")
	}

	statusSet := flag.NewFlagSet("owner status", flag.ContinueOnError)
	statusFlags, ok := defineOwnerFlags("status", statusSet)
	if !ok {
		t.Fatal("status flags were not defined")
	}
	if err := statusSet.Parse([]string{"--json"}); err != nil {
		t.Fatalf("parse status flags: %v", err)
	}
	if !buildOwnerOptions(rc, "status", statusFlags, nil).JSON {
		t.Fatal("status --json was not mapped")
	}

	allValues := ownerFlags{
		dryRun:      boolPointer(true),
		yes:         boolPointer(true),
		replace:     boolPointer(true),
		jsonOut:     boolPointer(true),
		provider:    stringPointer("aad"),
		userID:      stringPointer("owner-1"),
		householdID: stringPointer("h1"),
		staleAfter:  durationPointer(45 * time.Second),
	}
	full := buildOwnerOptions(rc, "repair", allValues, nil)
	if full.IdentityProvider != "aad" || full.UserID != "owner-1" || full.HouseholdID != "h1" ||
		!full.Replace || !full.JSON || full.StaleAfter != 45*time.Second {
		t.Fatalf("full owner options = %+v", full)
	}
	if _, ok := defineOwnerFlags("unknown", flag.NewFlagSet("owner unknown", flag.ContinueOnError)); ok {
		t.Fatal("unknown owner subcommand should not define flags")
	}
}

func boolPointer(value bool) *bool       { return &value }
func stringPointer(value string) *string { return &value }
func durationPointer(value time.Duration) *time.Duration {
	return &value
}

func TestOwnerCommandRuntimeValidation(t *testing.T) {
	ctx := context.Background()
	rc, _, stderr := newRunContext(t)
	if code := Run(ctx, rc, []string{"owner", "status", "extra"}); code != 2 ||
		!strings.Contains(stderr.String(), "Unexpected argument") {
		t.Fatalf("positional error code=%d stderr=%s", code, stderr.String())
	}

	rc, _, stderr = newRunContext(t)
	rc.Config.BaseName = ""
	if code := Run(ctx, rc, []string{"owner", "status"}); code != 1 ||
		!strings.Contains(stderr.String(), "BASE_NAME is not set") {
		t.Fatalf("invalid base name code=%d stderr=%s", code, stderr.String())
	}

	rc, _, stderr = newRunContext(t)
	rc.Config.CosmosEndpoint = ""
	if code := Run(ctx, rc, []string{"owner", "status", "--dry-run", "--yes"}); code != 1 ||
		!strings.Contains(stderr.String(), "Cosmos endpoint is not configured") {
		t.Fatalf("unconfigured status code=%d stderr=%s", code, stderr.String())
	}

	rc, _, stderr = newRunContext(t)
	rc.Config.CosmosEndpoint = ""
	if code := Run(ctx, rc, []string{
		"owner", "bootstrap", "--identity-provider", "aad", "--user-id", "owner-1", "--yes",
	}); code != 1 || !strings.Contains(stderr.String(), "Cosmos endpoint is not configured") {
		t.Fatalf("unconfigured bootstrap code=%d stderr=%s", code, stderr.String())
	}

	rc, _, stderr = newRunContext(t)
	rc.Config.CosmosEndpoint = ""
	runner := newOwnerProvisionRunner(rc)
	logger := log.New(log.Options{Out: stderr, Data: &bytes.Buffer{}, Format: log.FormatLocal})
	if code := runner(ctx, rc.Config, logger, "aad", "owner-1"); code != 1 ||
		!strings.Contains(stderr.String(), "Cosmos endpoint is not configured") {
		t.Fatalf("provision runner code=%d stderr=%s", code, stderr.String())
	}
}
