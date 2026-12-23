package deploy

import (
	"bytes"
	"context"
	"errors"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const invalidTemplateFixture = `ERROR: {"code": "InvalidTemplate", "message": "Deployment template validation failed: 'The template resource 'properties.template.resources[0]' of type 'Microsoft.Resources/resourceGroups' at line '1' and column '1332' is not valid. The name property cannot be null or empty. Please see https://aka.ms/arm-syntax-resources for usage details.'.", "additionalInfo": [{"type": "TemplateViolation", "info": {"lineNumber": 1, "linePosition": 1332, "path": "properties.template.resources[0]"}}]}`

const serverBusyFixture = `ERROR: {"status":"Failed","error":{"code":"DeploymentFailed","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Resources/deployments/mw-d-databases","message":"At least one resource deployment operation failed. Please list deployment operations for details. Please see https://aka.ms/arm-deployment-operations for usage details. Correlation ID: corr-1","details":[{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Resources/deployments/mw-d-databases-postgres","message":"The resource write operation failed to complete successfully, because it reached terminal provisioning state 'Failed'.","details":[{"code":"DeploymentFailed","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Resources/deployments/mw-d-databases-postgres","message":"At least one resource deployment operation failed. Please list deployment operations for details.","details":[{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.DBforPostgreSQL/flexibleServers/pg-memwell-dev/configurations/azure.extensions","message":"The resource write operation failed to complete successfully, because it reached terminal provisioning state 'Failed'.","details":[{"code":"ServerIsBusy","message":"Cannot complete operation while server 'pg-memwell-dev' is busy processing another operation. Try again later."}]}]}]}]}}`

const multipleRootCausesFixture = `ERROR: {"error":{"code":"DeploymentFailed","message":"At least one resource deployment operation failed.","details":[{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.Storage/storageAccounts/stmwdev","message":"resource failed","details":[{"code":"AuthorizationFailed","message":"The client does not have authorization to perform action."}]},{"code":"ResourceDeploymentFailure","target":"/subscriptions/sub/resourceGroups/rg-mw-dev/providers/Microsoft.DocumentDB/databaseAccounts/cosmosmwdev","message":"resource failed","details":[{"code":"QuotaExceeded","message":"The subscription exceeds the limit for this resource."}]}]}}`

func newDiagnosticLogger(t *testing.T, tty bool) (*log.Logger, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	opts := log.Options{Root: t.TempDir(), Out: buf, Format: log.FormatLocal, Unicode: tty, Now: func() time.Time {
		return time.Date(2026, 12, 22, 12, 0, 0, 0, time.UTC)
	}}
	if tty {
		opts.TTY = &tty
	}
	logger := log.New(opts)
	logger.InitCommandLog("diagnostic-test")
	return logger, buf
}

func joined(cmd az.Command) string { return strings.Join(cmd.Args, " ") }

func TestParseInvalidTemplateFixture(t *testing.T) {
	diag := ParseDeploymentDiagnostic(invalidTemplateFixture, 1)
	if !diag.HasStructured() {
		t.Fatalf("no structured error: %+v", diag)
	}
	primary := diag.Primary()
	if primary.Code != "InvalidTemplate" {
		t.Fatalf("code = %q", primary.Code)
	}
	if primary.Message != "The name property cannot be null or empty." {
		t.Fatalf("message = %q", primary.Message)
	}
	if primary.ResourceType != "Microsoft.Resources/resourceGroups" {
		t.Fatalf("resource type = %q", primary.ResourceType)
	}
	if primary.Path != "properties.template.resources[0]" || primary.Line != 1 || primary.Column != 1332 {
		t.Fatalf("path/line = %q %d %d", primary.Path, primary.Line, primary.Column)
	}
	if diag.FailureReason() != "template validation failed" {
		t.Fatalf("reason = %q", diag.FailureReason())
	}
	lines := strings.Join(diag.Lines(), "\n")
	for _, want := range []string{
		"InvalidTemplate: The name property cannot be null or empty.",
		"Resource type: Microsoft.Resources/resourceGroups",
		"Template path: properties.template.resources[0] (line 1, column 1332)",
	} {
		if !strings.Contains(lines, want) {
			t.Errorf("lines missing %q:\n%s", want, lines)
		}
	}
}

func TestParseNestedARMDiagnosticsAndDedupe(t *testing.T) {
	raw := `ERROR: {"error":{"code":"DeploymentFailed","message":"At least one resource deployment operation failed.","details":[{"code":"Conflict","message":"duplicate message","target":"storage","details":[{"code":"StorageAccountAlreadyExists","message":"The storage account already exists."}]},{"code":"Conflict","message":"duplicate message","target":"storage"}]}}`
	diag := ParseDeploymentDiagnostic(raw, 1)
	lines := strings.Join(diag.Lines(), "\n")
	for _, want := range []string{"DeploymentFailed", "Conflict: duplicate message", "StorageAccountAlreadyExists", "The storage account already exists."} {
		if !strings.Contains(lines, want) {
			t.Errorf("lines missing %q:\n%s", want, lines)
		}
	}
	if strings.Count(lines, "duplicate message") != 1 {
		t.Fatalf("duplicate message not deduplicated:\n%s", lines)
	}
}

func TestParseNestedServerBusySelectsRootCause(t *testing.T) {
	diag := ParseDeploymentDiagnostic(serverBusyFixture, 1)
	roots := diag.RootErrors()
	if len(roots) != 1 {
		t.Fatalf("roots = %+v, want one root cause", roots)
	}
	root := roots[0]
	if root.Code != "ServerIsBusy" {
		t.Fatalf("root code = %q", root.Code)
	}
	if root.Resource != "pg-memwell-dev" {
		t.Fatalf("root resource = %q", root.Resource)
	}
	if root.ResourceType != "Microsoft.DBforPostgreSQL/flexibleServers" {
		t.Fatalf("root resource type = %q", root.ResourceType)
	}
	if root.Status != "Conflict" {
		t.Fatalf("root status = %q", root.Status)
	}
	if diag.Primary().Code != "ServerIsBusy" {
		t.Fatalf("primary = %+v", diag.Primary())
	}
	if diag.FailureReason() != "PostgreSQL server is busy" {
		t.Fatalf("reason = %q", diag.FailureReason())
	}
	lines := strings.Join(diag.Lines(), "\n")
	for _, want := range []string{"DeploymentFailed", "ResourceDeploymentFailure", "ServerIsBusy", "busy processing another operation", "Correlation ID: corr-1"} {
		if !strings.Contains(lines, want) {
			t.Errorf("full diagnostic chain missing %q:\n%s", want, lines)
		}
	}
}

func TestParseMultipleIndependentRootCauses(t *testing.T) {
	diag := ParseDeploymentDiagnostic(multipleRootCausesFixture, 1)
	roots := diag.RootErrors()
	if len(roots) != 2 {
		t.Fatalf("roots = %+v, want 2 independent causes", roots)
	}
	if roots[0].Code != "AuthorizationFailed" || roots[1].Code != "QuotaExceeded" {
		t.Fatalf("root order/codes = %+v", roots)
	}
	if roots[0].Resource != "stmwdev" || roots[1].Resource != "cosmosmwdev" {
		t.Fatalf("root resources = %+v", roots)
	}
	lines := strings.Join(diag.Lines(), "\n")
	if strings.Count(lines, "At least one resource deployment operation failed") != 1 {
		t.Fatalf("duplicate generic wrapper in full diagnostics:\n%s", lines)
	}
}

func TestInputFailureWithoutResourceDetailsAndMalformedFallback(t *testing.T) {
	bare := ParseDeploymentDiagnostic(`{"code":"InvalidParameter","message":"The value is invalid."}`, 1)
	roots := bare.RootErrors()
	if len(roots) != 1 || roots[0].Resource != "" || roots[0].Code != "InvalidParameter" {
		t.Fatalf("bare roots = %+v", roots)
	}
	if bare.FailureReason() != "deployment rejected" {
		t.Fatalf("bare reason = %q", bare.FailureReason())
	}

	malformed := ParseDeploymentDiagnostic(`ERROR: {"error": {"code":`, 1)
	roots = malformed.RootErrors()
	if len(roots) != 1 || !strings.Contains(roots[0].Message, "code") {
		t.Fatalf("malformed roots = %+v", roots)
	}
	if malformed.FailureReason() != "deployment failed" {
		t.Fatalf("malformed reason = %q", malformed.FailureReason())
	}
}

func TestParseNestedWrapperOnlyReportsUnknownRootCause(t *testing.T) {
	raw := `ERROR: {"error":{"code":"DeploymentFailed","message":"At least one resource deployment operation failed."}}`
	diag := ParseDeploymentDiagnostic(raw, 1)
	roots := diag.RootErrors()
	if len(roots) != 1 || roots[0].Code != "DeploymentFailed" {
		t.Fatalf("wrapper-only roots = %+v", roots)
	}
	if diag.FailureReason() != "deployment failed" {
		t.Fatalf("reason = %q", diag.FailureReason())
	}
}

func TestParseInnerErrorRecursesToSpecificCause(t *testing.T) {
	raw := `ERROR: {"error":{"code":"DeploymentFailed","message":"At least one resource deployment operation failed.","innerError":{"code":"ResourceDeploymentFailure","message":"resource failed","innerError":{"code":"TooManyRequests","message":"Too many requests. Try again later."}}}}`
	diag := ParseDeploymentDiagnostic(raw, 1)
	roots := diag.RootErrors()
	if len(roots) != 1 || roots[0].Code != "TooManyRequests" {
		t.Fatalf("innererror roots = %+v", roots)
	}
	if diag.FailureReason() != "request throttled" {
		t.Fatalf("reason = %q", diag.FailureReason())
	}
	if !strings.Contains(strings.Join(diag.Lines(), "\n"), "TooManyRequests: Too many requests. Try again later.") {
		t.Fatalf("full chain missing innererror:\n%s", strings.Join(diag.Lines(), "\n"))
	}
}

func TestParseOperationStatusAndPlainFallback(t *testing.T) {
	raw := `{"properties":{"provisioningState":"Failed","statusCode":"ResourceNotFound","message":"missing thing","targetResource":{"resourceName":"site-a","resourceType":"Microsoft.Web/sites"}}}`
	diag := ParseDeploymentDiagnostic(raw, 1)
	lines := strings.Join(diag.Lines(), "\n")
	for _, want := range []string{"ResourceNotFound", "missing thing", "Resource name: site-a", "Resource type: Microsoft.Web/sites"} {
		if !strings.Contains(lines, want) {
			t.Errorf("lines missing %q:\n%s", want, lines)
		}
	}
	plain := ParseDeploymentDiagnostic("ERROR: something odd happened\npassword=hunter2", 1)
	plainLines := strings.Join(plain.Lines(), "\n")
	if !strings.Contains(plainLines, "something odd happened") || strings.Contains(plainLines, "hunter2") {
		t.Fatalf("plain fallback = %q", plainLines)
	}
	empty := ParseDeploymentDiagnostic("", 3)
	if !strings.Contains(strings.Join(empty.Lines(), "\n"), "exited 3 without diagnostic output") {
		t.Fatalf("empty fallback = %v", empty.Lines())
	}
}

func TestInvalidTemplateRejectedOutputIsRootCauseFirst(t *testing.T) {
	for _, tty := range []bool{false, true} {
		t.Run(map[bool]string{false: "non-tty", true: "tty"}[tty], func(t *testing.T) {
			logger, buf := newDiagnosticLogger(t, tty)
			fake := &az.Fake{Handler: func(az.Command) az.Result {
				t.Fatal("rejected deployment must not query deployment status/operations")
				return az.Result{}
			}}
			dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Hour, Timeout: time.Hour}
			dep.Start = func(context.Context, az.Command) (Process, error) {
				return &fakeProcess{wait: func() error { return errors.New("exit 1") }, stderr: invalidTemplateFixture}, nil
			}
			code := dep.Run(context.Background(), "rg-mw-dev", "mw-dep", "create", "--name", "mw-dep", "--template-file", "infra/foundation.bicep")
			if code != 1 {
				t.Fatalf("code = %d", code)
			}
			logPath := logger.RunLogPath()
			out := buf.String()
			if !tty && strings.Contains(out, "\x1b") {
				t.Fatalf("non-TTY output contains ANSI: %q", out)
			}
			for _, want := range []string{
				"Deployment template validation failed",
				"InvalidTemplate", "The name property cannot be null or empty",
				"Resource: Microsoft.Resources/resourceGroups",
				"Template path: properties.template.resources[0] (line 1, column 1332)",
				"Recommended action:", "Log: logs/", "Exit code: 1",
				"preparing/validating", "submitting",
			} {
				if !strings.Contains(out, want) {
					t.Errorf("output missing %q:\n%s", want, out)
				}
			}
			for _, forbidden := range []string{"DeploymentFailed", "az deployment sub show", "deployment operation", "aka.ms", "Investigate:"} {
				if strings.Contains(out, forbidden) {
					t.Errorf("default output leaked %q:\n%s", forbidden, out)
				}
			}
			if _, err := os.Stat(logPath); err != nil {
				t.Fatalf("run log %q missing: %v", logPath, err)
			}
		})
	}
}

func TestAcceptedFailureShowsOperationDiagnosticsAndHints(t *testing.T) {
	logger, buf := newDiagnosticLogger(t, false)
	release := make(chan struct{})
	var releaseOnce sync.Once
	releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		text := joined(cmd)
		switch {
		case strings.Contains(text, "operation") && strings.Contains(text, "list"):
			return az.Result{Stdout: `[{"resource":"my-site","type":"Microsoft.Web/sites","state":"Failed","status":"Conflict"}]`}
		case strings.Contains(text, "properties.error"):
			return az.Result{Stdout: `{"error":{"code":"ResourceDeploymentFailure","message":"resource failed","details":[{"code":"BadThing","message":"leaf problem"}]}}`}
		case strings.Contains(text, "properties.provisioningState"):
			releaseProcess()
			return az.Result{Stdout: "Failed\n"}
		}
		return az.Result{}
	}}
	dep := &Deployment{
		Az: fake, Log: logger, PollEvery: time.Millisecond, Timeout: time.Minute,
		SubscriptionID: "sub-123", Environment: "dev",
	}
	dep.Start = func(context.Context, az.Command) (Process, error) {
		return &fakeProcess{wait: func() error { <-release; return errors.New("exit 1") }, stderr: "failed"}, nil
	}
	go func() {
		time.Sleep(time.Second)
		releaseProcess()
	}()
	code := dep.Run(context.Background(), "rg-mw-dev", "mw-dep", "create", "--name", "mw-dep", "--template-file", "infra/foundation.bicep")
	if code != 1 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, want := range []string{
		"accepted/waiting", "Azure reported an unclassified error", "BadThing", "leaf problem",
		"Resource: my-site", "Status: Conflict", "Recommended action:",
		"Log: logs/", "Exit code: 1",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	for _, forbidden := range []string{
		"ResourceDeploymentFailure", "az deployment sub show", "az deployment operation",
		"Mozilla", "Hints", "Investigate:",
	} {
		if strings.Contains(out, forbidden) {
			t.Errorf("default accepted failure output leaked %q:\n%s", forbidden, out)
		}
	}
	logData, err := readRunLog(logger)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{
		"ResourceDeploymentFailure", "BadThing", "leaf problem",
		"az deployment sub show --name mw-dep --subscription sub-123 --query properties.provisioningState",
		"az deployment operation sub list --name mw-dep --subscription sub-123",
		"environment: dev", "resource group: rg-mw-dev", "Failed resource: my-site",
	} {
		if !strings.Contains(logData, want) {
			t.Errorf("run log missing %q:\n%s", want, logData)
		}
	}
	// No mutating retries or extra deployment creations.
	for _, cmd := range fake.Captured() {
		if strings.Contains(joined(cmd), " create ") {
			t.Fatalf("unexpected mutating command: %s", joined(cmd))
		}
	}
}

func TestAcceptedFailureVerbosePreservesChainAndHints(t *testing.T) {
	logger, buf := newDiagnosticLogger(t, false)
	logger.SetVerbose(true)
	release := make(chan struct{})
	var releaseOnce sync.Once
	releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		text := joined(cmd)
		switch {
		case strings.Contains(text, "operation") && strings.Contains(text, "list"):
			return az.Result{Stdout: `[{"resource":"my-site","type":"Microsoft.Web/sites","state":"Failed","status":"Conflict"}]`}
		case strings.Contains(text, "properties.error"):
			return az.Result{Stdout: `{"error":{"code":"ResourceDeploymentFailure","message":"resource failed","details":[{"code":"AuthorizationFailed","message":"The client does not have authorization to perform action."}]}}`}
		case strings.Contains(text, "properties.provisioningState"):
			releaseProcess()
			return az.Result{Stdout: "Failed\n"}
		}
		return az.Result{}
	}}
	dep := &Deployment{
		Az: fake, Log: logger, PollEvery: time.Millisecond, Timeout: time.Minute,
		SubscriptionID: "sub-123", Environment: "dev",
	}
	dep.Start = func(context.Context, az.Command) (Process, error) {
		return &fakeProcess{wait: func() error { <-release; return errors.New("exit 1") }, stderr: "failed"}, nil
	}
	go func() {
		time.Sleep(time.Second)
		releaseProcess()
	}()
	if code := dep.Run(context.Background(), "rg-mw-dev", "mw-dep", "create", "--name", "mw-dep", "--template-file", "infra/foundation.bicep"); code != 1 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, want := range []string{
		"Azure authorization failed", "AuthorizationFailed", "ResourceDeploymentFailure",
		"az deployment sub show --name mw-dep --subscription sub-123",
		"Deployment: mw-dep", "template: foundation.bicep", "sub-123", "ResourceDeploymentFailure",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("verbose output missing %q:\n%s", want, out)
		}
	}
}

func TestDeploymentResourceInventoryUnknownAndUnavailable(t *testing.T) {
	t.Run("unknown empty inventory", func(t *testing.T) {
		logger, buf := newDiagnosticLogger(t, false)
		release := make(chan struct{})
		var releaseOnce sync.Once
		releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
		fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
			text := joined(cmd)
			switch {
			case strings.Contains(text, "operation") && strings.Contains(text, "list"):
				return az.Result{Stdout: "[]\n"}
			case strings.Contains(text, "properties.provisioningState"):
				releaseProcess()
				return az.Result{Stdout: "Running\n"}
			}
			return az.Result{}
		}}
		dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, Timeout: time.Minute}
		dep.Start = func(context.Context, az.Command) (Process, error) {
			return &fakeProcess{wait: func() error { <-release; return nil }}, nil
		}
		go func() { time.Sleep(time.Second); releaseProcess() }()
		if code := dep.Run(context.Background(), "rg-mw-dev", "dep-u", "create", "--name", "dep-u"); code != 0 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "none reported yet (inventory incomplete)") {
			t.Fatalf("unknown inventory not reported:\n%s", buf.String())
		}
	})

	t.Run("inaccessible operations preserves result", func(t *testing.T) {
		logger, buf := newDiagnosticLogger(t, false)
		release := make(chan struct{})
		var releaseOnce sync.Once
		releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
		fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
			text := joined(cmd)
			switch {
			case strings.Contains(text, "operation") && strings.Contains(text, "list"):
				return az.Result{ExitCode: 1, Stderr: "AuthorizationFailed: denied"}
			case strings.Contains(text, "properties.provisioningState"):
				releaseProcess()
				return az.Result{Stdout: "Running\n"}
			}
			return az.Result{}
		}}
		dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, Timeout: time.Minute}
		dep.Start = func(context.Context, az.Command) (Process, error) {
			return &fakeProcess{wait: func() error { <-release; return nil }}, nil
		}
		go func() { time.Sleep(time.Second); releaseProcess() }()
		if code := dep.Run(context.Background(), "rg-mw-dev", "dep-a", "create", "--name", "dep-a"); code != 0 {
			t.Fatalf("code = %d, deployment result should be preserved", code)
		}
		out := buf.String()
		if !strings.Contains(out, "resources: unavailable") || !strings.Contains(out, "succeeded") {
			t.Fatalf("unavailable operations not reported clearly:\n%s", out)
		}
	})
}

func TestDeploymentTransientStatusQueryErrorsPreserveResult(t *testing.T) {
	logger, buf := newDiagnosticLogger(t, false)
	var mu sync.Mutex
	calls := 0
	release := make(chan struct{})
	var releaseOnce sync.Once
	releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		mu.Lock()
		defer mu.Unlock()
		text := joined(cmd)
		if strings.Contains(text, "operation") && strings.Contains(text, "list") {
			return az.Result{Stdout: "[]\n"}
		}
		if strings.Contains(text, "properties.provisioningState") {
			calls++
			if calls >= 4 {
				releaseProcess()
			}
			switch calls {
			case 1, 2:
				return az.Result{Stdout: "Running\n"}
			case 3:
				return az.Result{ExitCode: 1, Stderr: "throttled transient"}
			default:
				return az.Result{Stdout: "Succeeded\n"}
			}
		}
		return az.Result{}
	}}
	dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, HeartbeatEvery: time.Nanosecond, Timeout: time.Minute}
	dep.Start = func(context.Context, az.Command) (Process, error) {
		return &fakeProcess{wait: func() error { <-release; return nil }}, nil
	}
	go func() { time.Sleep(time.Second); releaseProcess() }()
	if code := dep.Run(context.Background(), "rg-mw-dev", "dep-t", "create", "--name", "dep-t"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "status check failed") || !strings.Contains(out, "deployment result is unchanged") {
		t.Fatalf("transient error not reported clearly:\n%s", out)
	}
	if !strings.Contains(out, "Deployment dep-t: succeeded") {
		t.Fatalf("result not preserved:\n%s", out)
	}
}

func TestDeploymentTimeoutAndCancellation(t *testing.T) {
	t.Run("timeout", func(t *testing.T) {
		logger, buf := newDiagnosticLogger(t, false)
		base := time.Date(2026, 12, 22, 12, 0, 0, 0, time.UTC)
		var mu sync.Mutex
		calls := 0
		now := func() time.Time {
			mu.Lock()
			defer mu.Unlock()
			calls++
			return base.Add(time.Duration(calls) * 100 * time.Millisecond)
		}
		fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
			if strings.Contains(joined(cmd), "properties.provisioningState") {
				return az.Result{Stdout: "Running\n"}
			}
			return az.Result{Stdout: "[]\n"}
		}}
		dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, Timeout: 250 * time.Millisecond, Now: now}
		dep.Start = func(context.Context, az.Command) (Process, error) {
			return &fakeProcess{wait: func() error { select {} }}, nil
		}
		if code := dep.Run(context.Background(), "rg-mw-dev", "dep-timeout", "create", "--name", "dep-timeout"); code != 124 {
			t.Fatalf("code = %d, want 124", code)
		}
		if !strings.Contains(buf.String(), "timed out") || !strings.Contains(buf.String(), "no automatic retry") {
			t.Fatalf("timeout output = %q", buf.String())
		}
	})

	t.Run("cancellation", func(t *testing.T) {
		logger, buf := newDiagnosticLogger(t, false)
		fake := &az.Fake{Handler: func(cmd az.Command) az.Result { return az.Result{Stdout: "Running\n"} }}
		dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, Timeout: time.Minute}
		ctx, cancel := context.WithCancel(context.Background())
		started := make(chan struct{})
		dep.Start = func(context.Context, az.Command) (Process, error) {
			close(started)
			return &fakeProcess{wait: func() error { select {} }}, nil
		}
		go func() {
			<-started
			time.Sleep(5 * time.Millisecond)
			cancel()
		}()
		if code := dep.Run(ctx, "rg-mw-dev", "dep-cancel", "create", "--name", "dep-cancel"); code != 130 {
			t.Fatalf("code = %d, want 130", code)
		}
		if !strings.Contains(buf.String(), "canceled") {
			t.Fatalf("cancel output = %q", buf.String())
		}
	})
}

func TestInvestigationHintsAreScopeCorrectAndQuoted(t *testing.T) {
	logger, _ := newDiagnosticLogger(t, false)
	dep := &Deployment{Log: logger}
	run := &deploymentRun{
		scope:          "group",
		rgName:         "rg-test's group",
		deploymentName: "dep-name",
		subscription:   "sub 123",
		accepted:       true,
	}
	hints := dep.investigationHints(run)
	joinedHints := strings.Join(hints, "\n")
	if !strings.Contains(joinedHints, `az deployment group show --resource-group 'rg-test'\''s group' --name dep-name --subscription 'sub 123' --query properties.provisioningState`) {
		t.Fatalf("group show hint = %q", joinedHints)
	}
	if !strings.Contains(joinedHints, `az deployment operation group list`) {
		t.Fatalf("group operations hint missing: %q", joinedHints)
	}
	run.scope = "sub"
	run.rgName = "rg-test"
	run.subscription = "(current)"
	hints = dep.investigationHints(run)
	joinedHints = strings.Join(hints, "\n")
	if strings.Contains(joinedHints, "--subscription") || !strings.Contains(joinedHints, "az deployment sub show --name dep-name --query properties.provisioningState") {
		t.Fatalf("sub hint = %q", joinedHints)
	}
	run.accepted = false
	if hints := dep.investigationHints(run); len(hints) != 0 {
		t.Fatalf("rejected deployment hints should be empty, got %v", hints)
	}
}

func TestDiagnosticsRedactSecrets(t *testing.T) {
	logger, buf := newDiagnosticLogger(t, false)
	fixture := `ERROR: {"code":"Bad","message":"server=db;Password=hunter2;AccountKey=abc123 token=swa-token"}`
	fake := &az.Fake{}
	dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Hour, Timeout: time.Hour}
	dep.Start = func(context.Context, az.Command) (Process, error) {
		return &fakeProcess{wait: func() error { return errors.New("exit 1") }, stderr: fixture}, nil
	}
	if code := dep.Run(context.Background(), "rg-mw-dev", "dep-secret", "create", "--name", "dep-secret"); code != 1 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, secret := range []string{"hunter2", "abc123", "swa-token"} {
		if strings.Contains(out, secret) {
			t.Fatalf("secret %q leaked:\n%s", secret, out)
		}
	}
	logData, err := readRunLog(logger)
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{"hunter2", "abc123", "swa-token"} {
		if strings.Contains(logData, secret) {
			t.Fatalf("secret %q leaked to run log:\n%s", secret, logData)
		}
	}
}

func readRunLog(logger *log.Logger) (string, error) {
	path := logger.RunLogPath()
	if path == "" {
		return "", errors.New("no run log path")
	}
	data, err := os.ReadFile(path)
	return string(data), err
}

type recordingProgress struct {
	events []DeploymentProgress
}

func (r *recordingProgress) DeploymentProgress(event DeploymentProgress) {
	r.events = append(r.events, event)
}

func TestDeploymentStructuredProgressEvents(t *testing.T) {
	logger, _ := newDiagnosticLogger(t, false)
	reporter := &recordingProgress{}
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		text := joined(cmd)
		switch {
		case strings.Contains(text, "operation") && strings.Contains(text, "list"):
			return az.Result{Stdout: `[{"resource":"plan-mw-dev","type":"Microsoft.App/plans","state":"Running","status":"Accepted"}]`}
		case strings.Contains(text, "properties.provisioningState"):
			return az.Result{Stdout: "Running\n"}
		}
		return az.Result{}
	}}
	dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, HeartbeatEvery: time.Millisecond, Timeout: time.Minute, Progress: reporter}
	release := make(chan struct{})
	var releaseOnce sync.Once
	releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
	var statusMu sync.Mutex
	statusCount := 0
	baseHandler := fake.Handler
	fake.Handler = func(cmd az.Command) az.Result {
		text := joined(cmd)
		if strings.Contains(text, "deployment sub show") && strings.Contains(text, "properties.provisioningState") {
			statusMu.Lock()
			statusCount++
			count := statusCount
			statusMu.Unlock()
			if count >= 2 {
				releaseProcess()
			}
		}
		return baseHandler(cmd)
	}
	dep.Start = func(context.Context, az.Command) (Process, error) {
		return &fakeProcess{wait: func() error { <-release; return nil }}, nil
	}
	go func() {
		time.Sleep(time.Second)
		releaseProcess()
	}()
	if code := dep.Run(context.Background(), "rg-mw-dev", "dep-progress", "create", "--name", "dep-progress", "--template-file", "infra/foundation.bicep"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	kinds := map[ProgressKind]bool{}
	var accepted, running, terminal *DeploymentProgress
	for i := range reporter.events {
		event := &reporter.events[i]
		kinds[event.Kind] = true
		switch event.Kind {
		case ProgressAccepted:
			accepted = event
		case ProgressStatus:
			if event.OperationsAvailable && event.OperationsRunning == 1 {
				running = event
			}
		case ProgressTerminal:
			terminal = event
		}
	}
	for _, want := range []ProgressKind{ProgressPreparing, ProgressSubmitting, ProgressAccepted, ProgressStatus, ProgressTerminal} {
		if !kinds[want] {
			t.Errorf("missing progress kind %q: %+v", want, reporter.events)
		}
	}
	if accepted == nil || accepted.State != "Running" || !accepted.Accepted {
		t.Fatalf("accepted event = %+v", accepted)
	}
	if running == nil || len(running.Operations) == 0 || running.Operations[0].Name != "plan-mw-dev" {
		t.Fatalf("running operation event = %+v", running)
	}
	if running.LastCheck.IsZero() || running.Elapsed < 0 {
		t.Fatalf("running status missing timing: %+v", running)
	}
	if terminal == nil || terminal.Outcome != "succeeded" || terminal.ExitCode != 0 || len(terminal.Verbose) == 0 {
		t.Fatalf("terminal event = %+v", terminal)
	}
}

func TestRejectedDeploymentProgressHasStructuredFailureWithoutPolling(t *testing.T) {
	logger, buf := newDiagnosticLogger(t, false)
	reporter := &recordingProgress{}
	fake := &az.Fake{Handler: func(az.Command) az.Result {
		t.Fatal("rejected deployment must not query deployment state or operations")
		return az.Result{}
	}}
	dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Hour, Timeout: time.Hour, Progress: reporter}
	dep.Start = func(context.Context, az.Command) (Process, error) {
		return &fakeProcess{wait: func() error { return errors.New("exit 1") }, stderr: invalidTemplateFixture}, nil
	}
	if code := dep.Run(context.Background(), "rg-mw-dev", "dep-rejected", "create", "--name", "dep-rejected", "--template-file", "infra/foundation.bicep"); code != 1 {
		t.Fatalf("code = %d", code)
	}
	var terminal *DeploymentProgress
	for i := range reporter.events {
		event := &reporter.events[i]
		if event.Kind == ProgressAccepted || event.Kind == ProgressStatus {
			t.Fatalf("rejected deployment emitted accepted/status event: %+v", event)
		}
		if event.Kind == ProgressTerminal {
			terminal = event
		}
	}
	if terminal == nil || terminal.Failure == nil || terminal.Failure.Code != "InvalidTemplate" {
		t.Fatalf("terminal failure = %+v", terminal)
	}
	if len(terminal.Failure.Hints) != 0 {
		t.Fatalf("rejected deployment produced deployment lookup hints: %v", terminal.Failure.Hints)
	}
	if !strings.Contains(buf.String(), "Deployment dep-rejected failed") && !strings.Contains(buf.String(), "InvalidTemplate") {
		// Console output may be quiet in View mode; the run log/failure event carries details.
		logData, _ := readRunLog(logger)
		if !strings.Contains(logData, "InvalidTemplate") {
			t.Fatalf("failure diagnostics missing from log:\n%s", logData)
		}
	}
}
