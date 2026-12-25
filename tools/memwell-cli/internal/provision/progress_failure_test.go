package provision

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/failure"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const provisionInvalidTemplateFixture = `ERROR: {"code": "InvalidTemplate", "message": "Deployment template validation failed: 'The template resource 'properties.template.resources[0]' of type 'Microsoft.Resources/resourceGroups' at line '1' and column '1332' is not valid. The name property cannot be null or empty. Please see https://aka.ms/arm-syntax-resources for usage details.'.", "additionalInfo": [{"type": "TemplateViolation", "info": {"lineNumber": 1, "linePosition": 1332, "path": "properties.template.resources[0]"}}]}`

const provisionServerBusyFixture = `ERROR: {"status":"Failed","error":{"code":"DeploymentFailed","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Resources/deployments/mw-d-databases","message":"At least one resource deployment operation failed. Please list deployment operations for details. Please see https://aka.ms/arm-deployment-operations for usage details. Correlation ID: corr-1","details":[{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Resources/deployments/mw-d-databases-postgres","message":"The resource write operation failed to complete successfully, because it reached terminal provisioning state 'Failed'.","details":[{"code":"DeploymentFailed","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Resources/deployments/mw-d-databases-postgres","message":"At least one resource deployment operation failed. Please list deployment operations for details.","details":[{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.DBforPostgreSQL/flexibleServers/pg-memwell-dev/configurations/azure.extensions","message":"The resource write operation failed to complete successfully, because it reached terminal provisioning state 'Failed'.","details":[{"code":"ServerIsBusy","message":"Cannot complete operation while server 'pg-memwell-dev' is busy processing another operation. Try again later."}]}]}]}]}}`

const provisionMultipleRootCausesFixture = `ERROR: {"error":{"code":"DeploymentFailed","message":"At least one resource deployment operation failed.","details":[{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Storage/storageAccounts/stmwdev","message":"resource failed","details":[{"code":"AuthorizationFailed","message":"The client does not have authorization to perform action."}]},{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.DocumentDB/databaseAccounts/cosmosmwdev","message":"resource failed","details":[{"code":"QuotaExceeded","message":"The subscription exceeds the limit for this resource."}]}]}}`

func failingDeployStart(stderr string) deploy.StartProcess {
	return func(context.Context, az.Command) (deploy.Process, error) {
		return &fakeProcess{exitCode: 1, stderr: stderr}, nil
	}
}

func TestProvisionAllFailureSummaryWithInvalidTemplate(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Sub.Start = failingDeployStart(provisionInvalidTemplateFixture)
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, want := range []string{
		"MemoryWell provisioning - all", "Environment:", "Subscription:", "Region:",
		"Action:       create (requested)", "Cache:", "Plan:",
		"[failed] Provision shared infrastructure", "Deployment template validation failed",
		"Phase:     Provision shared infrastructure", "Code:      InvalidTemplate",
		"The name property cannot be null or empty.",
		"Resource:  Microsoft.Resources/resourceGroups", "Template path: properties.template.resources[0]",
		"line 1", "column 1332",
		"Provisioning failed (0s)", "Recommended action:", "Summary:",
		"0 completed", "1 failed", "4 not run", "Exit code: 1",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	for _, forbidden := range []string{"Failed step:", "Failure:", "Full log:", "az deployment", "https://aka.ms"} {
		if strings.Contains(out, forbidden) {
			t.Errorf("default output leaked %q:\n%s", forbidden, out)
		}
	}
	logPath := opts.Log.RunLogPath()
	if logPath == "" || !strings.Contains(out, "Log: "+logPath) {
		t.Fatalf("expected resolved log path %q in output:\n%s", logPath, out)
	}
	if _, err := os.Stat(logPath); err != nil {
		t.Fatalf("run log %q missing: %v", logPath, err)
	}
}

func TestProvisionAllFailureSummaryTTYPreservesDiagnostics(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	tty := true
	opts.Log = log.New(log.Options{
		Root:    opts.Config.Root,
		Format:  log.FormatLocal,
		Out:     buf,
		Data:    &bytes.Buffer{},
		TTY:     &tty,
		Unicode: true,
		Now:     fixedNow,
	})
	opts.Sub.Start = failingDeployStart(provisionInvalidTemplateFixture)
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	out := stripANSIForTest(buf.String())
	for _, want := range []string{
		"MemoryWell provisioning - all", "Action:       create (requested)",
		"✗ Deployment template validation failed", "InvalidTemplate",
		"The name property cannot be null or empty.",
		"Microsoft.Resources/resourceGroups", "Template path: properties.template.resources[0]",
		"line 1", "column 1332",
		"Provisioning failed (0s)", "Recommended action:", "Summary:",
		"0 completed", "1 failed", "4 not run", "Exit code: 1",
		"Log: " + opts.Log.ConciseRunLogPath(),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("TTY output missing %q:\n%s", want, out)
		}
	}
	for _, forbidden := range []string{"see its output above", "Failed step:", "Full log:", "az deployment"} {
		if strings.Contains(out, forbidden) {
			t.Fatalf("TTY output leaked %q:\n%s", forbidden, out)
		}
	}
}

func TestProvisionServerBusySummaryIsRootCauseFirst(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, false, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	calls := 0
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		calls++
		if calls < 3 {
			return &fakeProcess{exitCode: 0}, nil
		}
		return &fakeProcess{exitCode: 1, stderr: provisionServerBusyFixture}, nil
	}
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"Provisioning failed (0s)",
		"x PostgreSQL server is busy",
		"Phase:     Provisioning databases",
		"Resource:  pg-memwell-dev",
		"Code:      ServerIsBusy",
		"Status:    Conflict",
		"Another operation is currently being processed by the PostgreSQL server.",
		"Recommended action:",
		"Wait for the existing operation to complete, then retry provisioning.",
		"./tools/shims/provision all",
		"Summary:",
		"+ 2 completed",
		"x 1 failed",
		". 2 not run",
		"Log: " + logger.ConciseRunLogPath(),
		"Exit code: 1",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("default failure output missing %q:\n%s", want, out)
		}
	}
	summaryStart := strings.Index(out, "Provisioning failed (")
	if summaryStart < 0 {
		t.Fatalf("failure summary heading missing:\n%s", out)
	}
	summaryOut := out[summaryStart:]
	ordered := []string{
		"Provisioning failed (0s)",
		"PostgreSQL server is busy",
		"Phase:     Provisioning databases",
		"Code:      ServerIsBusy",
		"Recommended action:",
		"Summary:",
		"Log: ",
		"Exit code: 1",
	}
	last := -1
	for _, item := range ordered {
		idx := strings.Index(summaryOut, item)
		if idx < 0 || idx <= last {
			t.Fatalf("failure summary order broken at %q (index %d, previous %d):\n%s", item, idx, last, out)
		}
		last = idx
	}
	for _, forbidden := range []string{
		"DeploymentFailed", "ResourceDeploymentFailure", "/subscriptions/", "corr-1",
		"https://aka.ms", "az deployment", "Investigate:", "Diagnostics:",
	} {
		if strings.Contains(out, forbidden) {
			t.Errorf("default output leaked diagnostic detail %q:\n%s", forbidden, out)
		}
	}
	for _, once := range []string{"Recommended action:", "Summary:", "Exit code:", "./tools/shims/provision all"} {
		if strings.Count(out, once) != 1 {
			t.Errorf("%q appeared %d times, want 1:\n%s", once, strings.Count(out, once), out)
		}
	}
	logData, err := os.ReadFile(logger.RunLogPath())
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{
		"DeploymentFailed", "ResourceDeploymentFailure", "ServerIsBusy",
		"Correlation ID: corr-1", "/subscriptions/sub/",
	} {
		if !strings.Contains(string(logData), want) {
			t.Errorf("run log missing complete diagnostic detail %q:\n%s", want, logData)
		}
	}
}

func TestProvisionFailureVerbosePreservesDiagnosticsAndUnverifiedOutputs(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	outputs := &config.Outputs{BFF: map[string]any{"functionAppFqdn": "https://stale.example.com"}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 160, false, false, true, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	calls := 0
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		calls++
		if calls < 3 {
			return &fakeProcess{exitCode: 0}, nil
		}
		return &fakeProcess{exitCode: 1, stderr: provisionServerBusyFixture}, nil
	}
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"PostgreSQL server is busy", "Diagnostics:", "DeploymentFailed", "ResourceDeploymentFailure",
		"ServerIsBusy", "Correlation ID: corr-1", "/subscriptions/sub/",
		"Unverified outputs (not proof of success):", "BFF: https://stale.example.com",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("verbose failure output missing %q:\n%s", want, out)
		}
	}
	logData, err := os.ReadFile(logger.RunLogPath())
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(logData), "BFF: https://stale.example.com") {
		t.Fatalf("run log missing unverified output reference:\n%s", logData)
	}
}

func TestProvisionFailurePresentsMultipleIndependentRootCauses(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 160, false, false, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	calls := 0
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		calls++
		if calls == 1 {
			return &fakeProcess{exitCode: 0}, nil
		}
		return &fakeProcess{exitCode: 1, stderr: provisionMultipleRootCausesFixture}, nil
	}
	if code := ProvisionEnv(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"Azure authorization failed", "Resource:  stmwdev", "Code:      AuthorizationFailed",
		"Azure quota or capacity limit reached", "Resource:  cosmosmwdev", "Code:      QuotaExceeded",
		"Grant the required Azure role", "Free capacity or request a quota increase",
		"Retry after resolving the cause(s):", "./tools/shims/provision env",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("multiple-cause output missing %q:\n%s", want, out)
		}
	}
	for _, forbidden := range []string{"DeploymentFailed", "ResourceDeploymentFailure", "/subscriptions/sub/"} {
		if strings.Contains(out, forbidden) {
			t.Errorf("multiple-cause default output leaked %q:\n%s", forbidden, out)
		}
	}
	if strings.Count(out, "./tools/shims/provision env") != 1 {
		t.Fatalf("retry command repeated:\n%s", out)
	}
}

func TestProvisionMalformedFailureClearlyReportsUnknownCause(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, false, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	calls := 0
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		calls++
		if calls == 1 {
			return &fakeProcess{exitCode: 0}, nil
		}
		return &fakeProcess{exitCode: 1, stderr: `ERROR: {"error": {"code":`}, nil
	}
	if code := ProvisionEnv(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"Root cause could not be determined",
		"Recommended action:",
		"Inspect the diagnostic log for the complete Azure response before retrying.",
		"Exit code: 1",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("malformed failure output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "./tools/shims/provision") {
		t.Fatalf("unknown cause should not promise a retry command:\n%s", out)
	}
}

func TestProvisionViewFailureFromDeployPreservesDiagnosticsAndHintsInVerbose(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 160, false, false, true, log.FormatLocal))
	opts.Log = logger
	opts.target = "all"
	v := log.NewView(logger, "MemoryWell provisioning - all", nil, logger.RunLogPath(), []log.ViewPhaseSpec{
		{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)},
	})
	opts.view = v
	v.Start()
	v.BeginPhase(phaseFoundation, "")
	v.FailPhase(phaseFoundation, "authorization failed")
	finding := failure.Analyze(failure.Cause{Code: "AuthorizationFailed", Message: "The client does not have authorization to perform action."})
	opts.view.SetFailure(opts.viewFailureFromDeploy(phaseFoundation, &deploy.DeploymentFailure{
		Operation: "Deploy foundation.bicep", Reason: "authorization failed",
		Code: "AuthorizationFailed", Message: finding.Message, Status: finding.Status,
		Causes:   []failure.Finding{finding},
		Details:  []string{"DeploymentFailed: wrapper", "AuthorizationFailed: denied"},
		Context:  []string{"deployment: mw-dep", "subscription: sub"},
		Hints:    []string{"az deployment sub show --name mw-dep --query properties.provisioningState"},
		NextStep: finding.Action,
	}, 1))
	v.Finish(1)
	out := buf.String()
	for _, want := range []string{
		"Azure authorization failed", "Diagnostics:", "DeploymentFailed: wrapper",
		"Context:", "deployment: mw-dep", "Investigate:", "az deployment sub show",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("verbose failure output missing %q:\n%s", want, out)
		}
	}
}

func TestProvisionServerBusyBeforeAfterFixtures(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, true, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	calls := 0
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		calls++
		if calls < 3 {
			return &fakeProcess{exitCode: 0}, nil
		}
		return &fakeProcess{exitCode: 1, stderr: provisionServerBusyFixture}, nil
	}
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	out := buf.String()
	summaryStart := strings.Index(out, "Provisioning failed (")
	if summaryStart < 0 {
		t.Fatalf("summary missing:\n%s", out)
	}
	summary := out[summaryStart:]
	for _, path := range []string{logger.RunLogPath(), logger.ConciseRunLogPath()} {
		if path != "" {
			summary = strings.ReplaceAll(summary, path, "<log>")
		}
	}
	afterPath := filepath.Join("testdata", "provision_failure_after_server_busy.txt")
	if os.Getenv("UPDATE_PROVISION_FIXTURES") == "1" {
		if err := os.WriteFile(afterPath, []byte(summary), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	wantAfter, err := os.ReadFile(afterPath)
	if err != nil {
		t.Fatal(err)
	}
	if string(wantAfter) != summary {
		t.Fatalf("after fixture mismatch:\n--- want ---\n%s\n--- got ---\n%s", wantAfter, summary)
	}
	beforePath := filepath.Join("testdata", "provision_failure_before_server_busy.txt")
	before, err := os.ReadFile(beforePath)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"DeploymentFailed", "ResourceDeploymentFailure", "ServerIsBusy", "Investigate:", "Target: /subscriptions/"} {
		if !strings.Contains(string(before), want) {
			t.Errorf("before fixture missing legacy noisy detail %q", want)
		}
	}
}

func TestProvisionOutputRetryWarningRendersUnderSaveDatabaseOutputs(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, false, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	outputCalls := 0
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "deployment sub show") &&
			strings.Contains(joined, "databases") &&
			strings.Contains(joined, "properties.outputs") &&
			strings.Contains(joined, "--query") {
			outputCalls++
			if outputCalls == 1 {
				return az.Result{Stdout: "out-0\n"}
			}
		}
		return provisioningHandler(cmd)
	}}
	opts.Az = fake
	opts.Sub.Az = fake
	opts.Sub.OutputAttempts = 2
	opts.Sub.OutputDelay = 10 * time.Second
	opts.Only = "databases"
	opts.SkipVerify = true
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	out := buf.String()
	running := strings.Index(out, "[running] Save database outputs")
	warning := strings.Index(out, "[warning] Attempt 1/2: outputs not yet available, retrying in 10s...")
	succeeded := strings.Index(out, "[succeeded] Save database outputs")
	if running < 0 || warning < 0 || succeeded < 0 || !(running < warning && warning < succeeded) {
		t.Fatalf("retry warning not rendered under Save database outputs:\n%s", out)
	}
	if strings.Contains(out[:running], "Attempt 1/2") {
		t.Fatalf("retry warning rendered above the active operation:\n%s", out)
	}
	if !strings.Contains(out, "    [warning] Attempt 1/2: outputs not yet available, retrying in 10s...") {
		t.Fatalf("retry warning indentation missing:\n%s", out)
	}
}

func TestProvisionEnvProgressHierarchyAndCacheHitSkip(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	tty := true
	opts.Log = log.New(log.Options{
		Root:    opts.Config.Root,
		Format:  log.FormatLocal,
		Out:     buf,
		Data:    &bytes.Buffer{},
		TTY:     &tty,
		Unicode: true,
		Now:     fixedNow,
	})
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	opts.BicepOnly = true

	// Cache-hit functions, normal foundation/databases.
	if code := opts.saveFoundationOutputs(context.Background(), "mw-d-seed-foundation", false); code != 0 {
		t.Fatalf("seed foundation outputs code = %d", code)
	}
	if code := opts.saveDatabasesOutputs(context.Background(), "mw-d-seed-databases", false); code != 0 {
		t.Fatalf("seed databases outputs code = %d", code)
	}
	if code := opts.saveEventGridOutputs(context.Background(), "mw-d-seed-eventgrid", false); code != 0 {
		t.Fatalf("seed eventgrid outputs code = %d", code)
	}
	entries := map[string]cache.Entry{}
	fp := opts.functionsFingerprint(opts.loadOutputs())
	cache.Record(entries, "env:functions", fp, "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 3 {
		t.Fatalf("deployments = %d, want 3 (functions cache-hit)\n%s", len(rec.deployments), buf.String())
	}
	out := stripANSIForTest(buf.String())
	for _, want := range []string{
		"MemoryWell provisioning - environment",
		"Provisioning foundation",
		"Provisioning functions",
		"[cache-hit]",
		"Completed: 3  Skipped: 1  Failed: 0",
		"Skipped phases: Provisioning functions ([cache-hit])",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "Checking func-mw-dev prerequisites") {
		t.Fatalf("cache-hit should not create child progress/actions:\n%s", out)
	}
	if strings.Contains(out, "0%") {
		t.Fatalf("provisioning output should not use static percentage bars:\n%s", out)
	}
}

func TestProvisionSharedStandaloneProgress(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Publisher = nil
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"MemoryWell provisioning - shared",
		"Plan: Provision shared infrastructure",
		"[succeeded] Provision shared infrastructure",
		"Completed: 1  Skipped: 0  Failed: 0",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("missing %q:\n%s", want, out)
		}
	}
}

func TestProvisionEnvDryRunDoesNotWriteFilesOrCache(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Log.SetDryRun(true)
	opts.BicepOnly = true
	opts.SkipVerify = true
	root := opts.Config.Root
	cacheDir := opts.Config.CacheDir
	beforeRoot := snapshotDir(t, root)
	beforeCache := snapshotDir(t, cacheDir)

	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if after := snapshotDir(t, root); after != beforeRoot {
		t.Fatalf("dry-run wrote into repository root:\nbefore=%s\nafter=%s\n%s", beforeRoot, after, buf.String())
	}
	if after := snapshotDir(t, cacheDir); after != beforeCache {
		t.Fatalf("dry-run wrote into cache dir:\nbefore=%s\nafter=%s", beforeCache, after)
	}
	out := buf.String()
	for _, want := range []string{
		"MemoryWell provisioning - environment",
		"Provisioning foundation",
		"Provisioning eventgrid",
		"Provisioning functions",
		"Completed: 4  Skipped: 0  Failed: 0",
		"Plan: Provisioning foundation",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("dry-run output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "0%") {
		t.Fatalf("dry-run output should not show static percentage bars:\n%s", out)
	}
}

var provisionANSIEscapeRE = regexp.MustCompile("\x1b\\[[0-9;?]*[A-Za-z]")

func stripANSIForTest(value string) string {
	return provisionANSIEscapeRE.ReplaceAllString(value, "")
}

func snapshotDir(t *testing.T, dir string) string {
	t.Helper()
	var entries []string
	err := filepath.Walk(dir, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			if os.IsNotExist(err) {
				return nil
			}
			return err
		}
		rel, _ := filepath.Rel(dir, path)
		entries = append(entries, rel+":"+info.Mode().String()+":"+info.ModTime().String())
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return strings.Join(entries, "\n")
}

type errorLoggingValidator struct {
	log    *log.Logger
	calls  int
	detail string
}

func (v *errorLoggingValidator) Resources(context.Context) int {
	v.calls++
	v.log.Error(v.detail)
	return 1
}

func TestProvisionAllDefersValidationAndScopesErrorsToOperation(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	validator := &errorLoggingValidator{log: opts.Log, detail: "BFF /api/openapi.json: HTTP 0"}
	opts.Validator = validator
	opts.Publisher = &stubPublisher{}
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	if validator.calls != 1 {
		t.Fatalf("validator calls = %d, want 1 (environment phase only)", validator.calls)
	}
	out := buf.String()
	if !strings.Contains(out, "[succeeded] Provision shared infrastructure") {
		t.Fatalf("shared phase did not complete before validation:\n%s", out)
	}
	running := strings.Index(out, "[running] Inspect deployed resources")
	errIndex := strings.Index(out, "[error] BFF /api/openapi.json: HTTP 0")
	failed := strings.Index(out, "[failed] Inspect deployed resources")
	if running < 0 || errIndex < 0 || failed < 0 || !(running < errIndex && errIndex < failed) {
		t.Fatalf("validation error not scoped under operation:\n%s", out)
	}
	if strings.Contains(out[:running], "BFF /api/openapi.json") {
		t.Fatalf("validation error appeared above the active operation:\n%s", out)
	}
}
