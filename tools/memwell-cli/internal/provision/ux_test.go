package provision

import (
	"bytes"
	"context"
	"io"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type syncBuffer struct {
	mu sync.Mutex
	b  bytes.Buffer
}

func (s *syncBuffer) Write(p []byte) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.Write(p)
}

func (s *syncBuffer) String() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.String()
}

func (s *syncBuffer) Len() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.Len()
}

type waitProcess struct {
	waitFn func() error
	stdout string
	stderr string
}

func (p *waitProcess) Wait() error {
	if p.waitFn != nil {
		return p.waitFn()
	}
	return nil
}

func (p *waitProcess) Output() (string, string) { return p.stdout, p.stderr }

func fixedLogOptions(root string, out io.Writer, width int, tty, unicode, verbose bool, format log.Format) log.Options {
	opts := log.Options{
		Root: root, Format: format, Out: out, Data: &bytes.Buffer{},
		Verbose: verbose, TraceCommands: verbose, Width: width, Now: fixedNow,
		Unicode: unicode,
	}
	if tty {
		opts.TTY = &tty
	}
	return opts
}

func TestProvisionEnvVerboseOutputIncludesContextAndStaysRedacted(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.PostgresAdminPassword = "topsecret-password"
	t.Setenv("REUSE_DEPLOYMENT", "1")
	cachePath := opts.Config.DeploymentCachePath()
	if err := os.MkdirAll(filepath.Dir(cachePath), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(cachePath, []byte("mw-d-test"), 0o600); err != nil {
		t.Fatal(err)
	}
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, false, true, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	opts.SkipVerify = true
	opts.DeploymentMode = "all"
	opts.Only = "databases"
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) < 1 {
		t.Fatalf("expected deployments")
	}
	out := buf.String()
	for _, want := range []string{
		"Subscription ID: sub",
		"Environment RG: rg-mw-dev",
		"Shared RG:    rg-mw-shared",
		"Base name:    mw",
		"mw-d-test-foundation",
		"foundation.bicep",
		"+ az deployment sub create",
		"deployment mw-d-test-foundation",
		"scope: sub",
		"subscription sub",
		"template: foundation.bicep",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("verbose output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "topsecret-password") {
		t.Fatalf("sensitive parameter leaked in verbose output:\n%s", out)
	}
}

func TestProvisionNonInteractiveAndCIOutputIsPlainAppendOnly(t *testing.T) {
	for _, tc := range []struct {
		name   string
		format log.Format
		tty    bool
	}{
		{"non-tty", log.FormatLocal, false},
		{"ci-github-format", log.FormatGitHub, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			opts, buf, _ := newProvisionOptions(t)
			logger := log.New(fixedLogOptions(opts.Config.Root, buf, 100, tc.tty, false, false, tc.format))
			opts.Log = logger
			opts.Sub.Log = logger
			opts.SkipVerify = true
			opts.BicepOnly = true
			if code := ProvisionEnv(context.Background(), opts); code != 0 {
				t.Fatalf("code = %d\n%s", code, buf.String())
			}
			out := buf.String()
			if strings.Contains(out, "\x1b") || strings.Contains(out, "\r") {
				t.Fatalf("non-interactive/CI output contains control sequences: %q", out)
			}
			for _, forbidden := range []string{"⠋", "✓", "○", "✗", "░", "█"} {
				if strings.Contains(out, forbidden) {
					t.Fatalf("non-interactive/CI output contains TTY animation/marker %q:\n%s", forbidden, out)
				}
			}
			for _, want := range []string{
				"MemoryWell provisioning - environment",
				"Environment:  dev",
				"Action:       create (requested)",
				"Cache:        enabled",
				"Plan: Provisioning foundation",
				"[running] Provisioning foundation",
				"[succeeded] Provisioning foundation",
				"Provisioning complete",
				"Completed: 4  Skipped: 0  Failed: 0",
			} {
				if !strings.Contains(out, want) {
					t.Errorf("output missing %q:\n%s", want, out)
				}
			}
		})
	}
}

func TestProvisionLongRunningDeploymentProgress(t *testing.T) {
	t.Run("tty live operation board", func(t *testing.T) {
		opts, buf, _ := newProvisionOptions(t)
		var mu sync.Mutex
		statusCalls := 0
		opCalls := 0
		release := make(chan struct{})
		var releaseOnce sync.Once
		releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
		handler := func(cmd az.Command) az.Result {
			text := strings.Join(cmd.Args, " ")
			switch {
			case strings.Contains(text, "operation") && strings.Contains(text, "list"):
				mu.Lock()
				opCalls++
				call := opCalls
				mu.Unlock()
				if call < 2 {
					return az.Result{Stdout: `[{"resource":"plan-mw-dev","type":"Microsoft.App/plans","state":"Running","status":"Accepted"}]`}
				}
				return az.Result{Stdout: `[{"resource":"plan-mw-dev","type":"Microsoft.App/plans","state":"Succeeded","status":"OK"}]`}
			case strings.Contains(text, "deployment sub show") && strings.Contains(text, "properties.provisioningState"):
				mu.Lock()
				statusCalls++
				call := statusCalls
				mu.Unlock()
				if call >= 2 {
					releaseProcess()
				}
				if call < 3 {
					return az.Result{Stdout: "Running\n"}
				}
				return az.Result{Stdout: "Succeeded\n"}
			}
			return provisioningHandler(cmd)
		}
		opts.Az = &az.Fake{Handler: handler}
		opts.Sub = deploy.New(opts.Az, opts.Log)
		opts.Sub.PollEvery = 2 * time.Millisecond
		opts.Sub.Timeout = time.Minute
		opts.Sub.Sleep = func(time.Duration) {}
		opts.Sub.OutputAttempts = 2
		opts.Sub.OutputDelay = 0
		var tick int64
		var tickMu sync.Mutex
		clock := func() time.Time {
			tickMu.Lock()
			defer tickMu.Unlock()
			tick++
			return fixedNow().Add(time.Duration(tick) * time.Millisecond)
		}
		logOpts := fixedLogOptions(opts.Config.Root, buf, 100, true, true, false, log.FormatLocal)
		logOpts.Now = clock
		logger := log.New(logOpts)
		opts.Log = logger
		opts.Sub.Log = logger
		opts.SkipVerify = true
		opts.Only = "foundation"
		opts.Sub.Now = clock
		opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
			return &waitProcess{waitFn: func() error { <-release; return nil }}, nil
		}
		go func() {
			time.Sleep(time.Second)
			releaseProcess()
		}()
		if code := ProvisionEnv(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d\n%s", code, buf.String())
		}
		out := stripANSIForTest(buf.String())
		for _, want := range []string{
			"Provisioning foundation", "Provisioning resources",
			"Granting Key Vault write access", "Deploy foundation.bicep",
			"plan-mw-dev", "5 operation(s): 5 succeeded",
			"Completed: 1  Skipped: 0  Failed: 0",
		} {
			if !strings.Contains(out, want) {
				t.Errorf("TTY long-running output missing %q:\n%s", want, out)
			}
		}
		if strings.Contains(out, "0%") || strings.Contains(out, "[#") {
			t.Fatalf("long-running output contains static bar:\n%s", out)
		}
	})

	t.Run("non-tty periodic waiting updates", func(t *testing.T) {
		opts, buf, _ := newProvisionOptions(t)
		opCalls := 0
		fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
			text := strings.Join(cmd.Args, " ")
			switch {
			case strings.Contains(text, "operation") && strings.Contains(text, "list"):
				opCalls++
				if opCalls < 2 {
					return az.Result{Stdout: `[{"resource":"plan-mw-dev","type":"Microsoft.App/plans","state":"Running","status":"Accepted"}]`}
				}
				return az.Result{Stdout: `[{"resource":"plan-mw-dev","type":"Microsoft.App/plans","state":"Succeeded","status":"OK"}]`}
			case strings.Contains(text, "deployment sub show") && strings.Contains(text, "properties.provisioningState"):
				return az.Result{Stdout: "Running\n"}
			}
			return provisioningHandler(cmd)
		}}
		release := make(chan struct{})
		var releaseOnce sync.Once
		releaseProcess := func() { releaseOnce.Do(func() { close(release) }) }
		var statusMu sync.Mutex
		statusCalls := 0
		base := fake.Handler
		fake.Handler = func(cmd az.Command) az.Result {
			text := strings.Join(cmd.Args, " ")
			if strings.Contains(text, "deployment sub show") && strings.Contains(text, "properties.provisioningState") {
				statusMu.Lock()
				statusCalls++
				call := statusCalls
				statusMu.Unlock()
				if call >= 2 {
					releaseProcess()
				}
			}
			return base(cmd)
		}
		opts.Az = fake
		opts.Sub = deploy.New(opts.Az, opts.Log)
		opts.Sub.PollEvery = 2 * time.Millisecond
		opts.Sub.HeartbeatEvery = time.Microsecond
		opts.Sub.Timeout = time.Minute
		opts.Sub.Sleep = func(time.Duration) {}
		opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
			return &waitProcess{waitFn: func() error { <-release; return nil }}, nil
		}
		go func() {
			time.Sleep(time.Second)
			releaseProcess()
		}()
		logger := log.New(fixedLogOptions(opts.Config.Root, buf, 100, false, false, false, log.FormatLocal))
		opts.Log = logger
		opts.Sub.Log = logger
		opts.SkipVerify = true
		opts.Only = "foundation"
		var clockTick int64
		var clockMu sync.Mutex
		opts.Sub.Now = func() time.Time {
			clockMu.Lock()
			clockTick++
			tick := clockTick
			clockMu.Unlock()
			return fixedNow().Add(time.Duration(tick) * 300 * time.Microsecond)
		}
		if code := ProvisionEnv(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d\n%s", code, buf.String())
		}
		out := buf.String()
		for _, want := range []string{
			"waiting: Deploy foundation.bicep — Provisioning resources (Azure state: Running)",
			"Provisioning resources (Azure state: Running); last check:",
			"Granting Key Vault write access",
			"[running] plan-mw-dev",
			"[succeeded] plan-mw-dev",
		} {
			if !strings.Contains(out, want) {
				t.Errorf("waiting output missing %q:\n%s", want, out)
			}
		}
		if strings.Contains(out, "\x1b") || strings.Contains(out, "0%") {
			t.Fatalf("non-TTY long-running output noisy/static:\n%s", out)
		}
	})
}

func TestProvisionEnvPartialFailureSummaryAndExitCode(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	calls := 0
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		calls++
		if calls == 1 {
			return &fakeProcess{exitCode: 0}, nil
		}
		return &fakeProcess{exitCode: 1, stderr: provisionInvalidTemplateFixture}, nil
	}
	opts.Sub.PollEvery = time.Hour
	opts.Sub.Timeout = time.Hour
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 100, false, false, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	if code := ProvisionEnv(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"[succeeded] Provisioning foundation",
		"[failed] Provisioning databases",
		"Provisioning failed (0s)",
		"Deployment template validation failed",
		"Phase:     Provisioning databases",
		"Code:      InvalidTemplate",
		"The name property cannot be null or empty.",
		"Recommended action:",
		"[not-run] Provisioning functions",
		"[not-run] Provisioning eventgrid",
		"+ 1 completed", "x 1 failed", ". 2 not run",
		"Log: " + logger.ConciseRunLogPath(),
		"Exit code: 1",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("partial failure output missing %q:\n%s", want, out)
		}
	}
	for _, forbidden := range []string{"Failed step:", "Failure:", "Full log:", "az deployment"} {
		if strings.Contains(out, forbidden) {
			t.Errorf("partial failure default output leaked %q:\n%s", forbidden, out)
		}
	}
	if _, err := os.Stat(logger.RunLogPath()); err != nil {
		t.Fatalf("log path not discoverable: %v", err)
	}
}

func TestProvisionRedactsSecretsInOutputAndLogs(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	secretFixture := `ERROR: {"code":"InvalidTemplate","message":"Deployment template validation failed: 'The template resource 'properties.template.resources[0]' of type 'Microsoft.Resources/resourceGroups' at line '1' and column '1332' is not valid. The name property cannot be null or empty. password=hunter2 token=swa-token. Please see https://aka.ms/arm-syntax-resources for usage details.'.", "additionalInfo": [{"type": "TemplateViolation", "info": {"lineNumber": 1, "linePosition": 1332, "path": "properties.template.resources[0]"}}]}`
	opts.Sub.Start = failingDeployStart(secretFixture)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, false, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, secret := range []string{"hunter2", "swa-token"} {
		if strings.Contains(out, secret) {
			t.Fatalf("secret %q leaked to console:\n%s", secret, out)
		}
	}
	logData, err := os.ReadFile(logger.RunLogPath())
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{"hunter2", "swa-token"} {
		if strings.Contains(string(logData), secret) {
			t.Fatalf("secret %q leaked to run log:\n%s", secret, logData)
		}
	}
}

func TestProvisionOutputFixtures(t *testing.T) {
	update := os.Getenv("UPDATE_PROVISION_FIXTURES") == "1"
	normalize := func(output, root, logPath string) string {
		if logPath != "" {
			output = strings.ReplaceAll(output, logPath, "<log>")
			if rel, err := filepath.Rel(root, logPath); err == nil {
				output = strings.ReplaceAll(output, filepath.ToSlash(rel), "<log>")
			}
		}
		return output
	}
	compare := func(name, got string) {
		t.Helper()
		path := filepath.Join("testdata", name)
		if update {
			if err := os.MkdirAll("testdata", 0o755); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(path, []byte(got), 0o644); err != nil {
				t.Fatal(err)
			}
			return
		}
		want, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("read fixture %s: %v", path, err)
		}
		if string(want) != got {
			t.Fatalf("fixture %s mismatch:\n--- want ---\n%s\n--- got ---\n%s", name, want, got)
		}
	}

	// Successful non-interactive provisioning fixture.
	func() {
		opts, buf, _ := newProvisionOptions(t)
		logger := log.New(fixedLogOptions(opts.Config.Root, buf, 100, false, false, false, log.FormatLocal))
		opts.Log = logger
		opts.Sub.Log = logger
		opts.Sub.PollEvery = time.Hour
		opts.Sub.Timeout = time.Hour
		opts.Publisher = &stubPublisher{}
		opts.SkipVerify = true
		opts.BicepOnly = true
		if code := ProvisionEnv(context.Background(), opts); code != 0 {
			t.Fatalf("success fixture code = %d\n%s", code, buf.String())
		}
		compare("provision_success.txt", normalize(buf.String(), opts.Config.Root, logger.RunLogPath()))
	}()

	// Failed provisioning fixture with structured ARM diagnostics.
	func() {
		opts, buf, _ := newProvisionOptions(t)
		logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, false, false, log.FormatLocal))
		opts.Log = logger
		opts.Sub.Log = logger
		opts.Sub.PollEvery = time.Hour
		opts.Sub.Timeout = time.Hour
		opts.Sub.Start = failingDeployStart(provisionInvalidTemplateFixture)
		if code := ProvisionAll(context.Background(), opts); code != 1 {
			t.Fatalf("failed fixture code = %d\n%s", code, buf.String())
		}
		compare("provision_failed.txt", normalize(buf.String(), opts.Config.Root, logger.RunLogPath()))
	}()

	// Server-busy nested deployment failure fixture: concise root-cause-first summary.
	func() {
		opts, buf, _ := newProvisionOptions(t)
		logger := log.New(fixedLogOptions(opts.Config.Root, buf, 120, false, false, false, log.FormatLocal))
		opts.Log = logger
		opts.Sub.Log = logger
		opts.Sub.PollEvery = time.Hour
		opts.Sub.Timeout = time.Hour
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
			t.Fatalf("server-busy fixture code = %d\n%s", code, buf.String())
		}
		compare("provision_failure_server_busy.txt", normalize(buf.String(), opts.Config.Root, logger.RunLogPath()))
	}()

	// In-progress TTY board fixture: completed operations remain visible under
	// the active phase while the next deployment operation is running.
	func() {
		buf := &bytes.Buffer{}
		logOpts := fixedLogOptions(t.TempDir(), buf, 100, true, true, false, log.FormatLocal)
		logOpts.RefreshInterval = time.Hour
		logger := log.New(logOpts)
		v := log.NewView(logger, "MemoryWell provisioning - all", []log.ViewField{
			{Label: "Environment", Value: "dev"},
			{Label: "Subscription", Value: "sub"},
			{Label: "Region", Value: "westeurope"},
			{Label: "Action", Value: "create (requested)"},
			{Label: "Cache", Value: "enabled (unchanged phases reused)"},
		}, "logs/provision-all.log", []log.ViewPhaseSpec{
			{ID: phaseShared, Title: phaseTitle(phaseShared)},
			{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)},
			{ID: phaseDatabases, Title: phaseTitle(phaseDatabases)},
		})
		v.Start()
		v.BeginPhase(phaseShared, "")
		v.StartOperation(phaseShared, "", "check", "Check shared resource group state")
		v.SucceedOperation(phaseShared, "", "check", "existing state: Succeeded")
		v.FinishPhase(phaseShared, "")
		v.BeginPhase(phaseFoundation, "")
		v.StartOperation(phaseFoundation, "", "check", "Check foundation resource group")
		v.SucceedOperation(phaseFoundation, "", "check", "existing state: Succeeded")
		v.StartOperation(phaseFoundation, "", "grant", "Granting Key Vault write access")
		v.SucceedOperation(phaseFoundation, "", "grant", "")
		v.StartOperation(phaseFoundation, "", opDeploy, "Deploy foundation.bicep")
		v.UpdateOperation(phaseFoundation, "", opDeploy, "Provisioning resources (Azure state: Running); last check: 2026-12-22T12:00:00Z")
		v.StartOperation(phaseFoundation, opDeploy, "az:plan", "plan-mw-dev")
		v.StartOperation(phaseFoundation, opDeploy, "az:network", "deployment: network")
		got := strings.Join(v.Snapshot(), "\n") + "\n"
		v.Finish(0)
		compare("provision_in_progress.txt", got)
	}()

	// Concurrent Azure resource operations fixture.
	func() {
		buf := &bytes.Buffer{}
		logOpts := fixedLogOptions(t.TempDir(), buf, 100, true, true, false, log.FormatLocal)
		logOpts.RefreshInterval = time.Hour
		logger := log.New(logOpts)
		v := log.NewView(logger, "MemoryWell provisioning - all", nil, "logs/provision-all.log", []log.ViewPhaseSpec{
			{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)},
		})
		v.Start()
		v.BeginPhase(phaseFoundation, "")
		v.StartOperation(phaseFoundation, "", opDeploy, "Deploy foundation.bicep")
		v.UpdateOperation(phaseFoundation, "", opDeploy, "Provisioning resources (Azure state: Running)")
		v.StartOperation(phaseFoundation, opDeploy, "az:plan", "plan-mw-dev")
		v.StartOperation(phaseFoundation, opDeploy, "az:network", "deployment: network")
		v.StartOperation(phaseFoundation, opDeploy, "az:storage", "deployment: storage")
		v.SucceedOperation(phaseFoundation, opDeploy, "az:storage", "")
		got := strings.Join(v.Snapshot(), "\n") + "\n"
		v.Finish(0)
		compare("provision_azure_resources.txt", got)
	}()

	// Completed phase collapsed into duration + operation counts while keeping
	// the next phase pending.
	func() {
		buf := &bytes.Buffer{}
		logOpts := fixedLogOptions(t.TempDir(), buf, 100, true, true, false, log.FormatLocal)
		logOpts.RefreshInterval = time.Hour
		logger := log.New(logOpts)
		v := log.NewView(logger, "MemoryWell provisioning - all", nil, "logs/provision-all.log", []log.ViewPhaseSpec{
			{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)},
			{ID: phaseDatabases, Title: phaseTitle(phaseDatabases)},
		})
		v.Start()
		v.BeginPhase(phaseFoundation, "")
		v.StartOperation(phaseFoundation, "", "check", "Check foundation resource group")
		v.SucceedOperation(phaseFoundation, "", "check", "")
		v.StartOperation(phaseFoundation, "", "grant", "Granting Key Vault write access")
		v.SucceedOperation(phaseFoundation, "", "grant", "")
		v.StartOperation(phaseFoundation, "", opDeploy, "Deploy foundation.bicep")
		v.SucceedOperation(phaseFoundation, "", opDeploy, "")
		v.FinishPhase(phaseFoundation, "")
		got := strings.Join(v.Snapshot(), "\n") + "\n"
		v.Finish(0)
		compare("provision_phase_collapsed.txt", got)
	}()

	// Partially failed phase fixture: completed operations stay with the failed
	// operation and diagnostic context.
	func() {
		buf := &bytes.Buffer{}
		logger := log.New(fixedLogOptions(t.TempDir(), buf, 120, false, false, false, log.FormatLocal))
		v := log.NewView(logger, "MemoryWell provisioning - all", []log.ViewField{
			{Label: "Environment", Value: "dev"},
			{Label: "Action", Value: "create (requested)"},
			{Label: "Cache", Value: "enabled (unchanged phases reused)"},
		}, "logs/provision-all.log", []log.ViewPhaseSpec{
			{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)},
			{ID: phaseDatabases, Title: phaseTitle(phaseDatabases)},
			{ID: phaseFunctions, Title: phaseTitle(phaseFunctions)},
		})
		v.Start()
		v.BeginPhase(phaseFoundation, "")
		v.StartOperation(phaseFoundation, "", "check", "Check foundation resource group")
		v.SucceedOperation(phaseFoundation, "", "check", "existing state: Succeeded")
		v.StartOperation(phaseFoundation, "", "grant", "Granting Key Vault write access")
		v.SucceedOperation(phaseFoundation, "", "grant", "")
		v.StartOperation(phaseFoundation, "", opDeploy, "Deploy foundation.bicep")
		v.FailOperation(phaseFoundation, "", opDeploy, "template validation failed")
		v.FailPhase(phaseFoundation, "template validation failed")
		v.SetFailure(log.ViewFailure{
			PhaseID: phaseFoundation, PhaseTitle: phaseTitle(phaseFoundation),
			Operation: "Deploy foundation.bicep", Reason: "template validation failed",
			Causes: []log.ViewFailureCause{{
				Category: "invalid-template", Title: "Deployment template validation failed",
				Explanation: "The name property cannot be null or empty.",
				Action:      "Fix the template or required parameter mapping, then retry provisioning.",
				Code:        "InvalidTemplate", Message: "The name property cannot be null or empty.",
				Status: "Bad Request", ResourceType: "Microsoft.Resources/resourceGroups",
				Path: "properties.template.resources[0]", Line: 1, Column: 1332,
			}},
			Diagnostics: []string{
				"InvalidTemplate: The name property cannot be null or empty.",
			},
		})
		v.Finish(1)
		compare("provision_partial_failure.txt", buf.String())
	}()
}

func TestProvisionSharedCacheHitSummary(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	fp := opts.infraFingerprint()
	entries := map[string]cache.Entry{}
	cache.Record(entries, "shared", fp, "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	// Cache hit refreshes outputs from the latest matching deployment.
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "deployment sub list") {
			return az.Result{Stdout: `[{"name":"mw-shared-20261219-103000","base":"mw","env":""}]`}
		}
		return provisioningHandler(cmd)
	}}
	opts.Sub = deploy.New(opts.Az, opts.Log)
	logger := log.New(fixedLogOptions(opts.Config.Root, buf, 100, false, false, false, log.FormatLocal))
	opts.Log = logger
	opts.Sub.Log = logger
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("cache hit should not redeploy: %d", len(rec.deployments))
	}
	out := buf.String()
	for _, want := range []string{
		"[skipped] Provision shared infrastructure — [cache-hit]",
		"Completed: 0  Skipped: 1  Failed: 0",
		"Skipped phases: Provision shared infrastructure ([cache-hit])",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("cache-hit output missing %q:\n%s", want, out)
		}
	}
}

func TestProvisionLiveRefreshDuringBlockedSubprocessWithoutExtraAzureCalls(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	buf := &syncBuffer{}
	var offsetMu sync.Mutex
	offset := time.Duration(0)
	clock := func() time.Time {
		offsetMu.Lock()
		defer offsetMu.Unlock()
		return fixedNow().Add(offset)
	}
	var callsMu sync.Mutex
	calls := 0
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		callsMu.Lock()
		calls++
		callsMu.Unlock()
		return provisioningHandler(cmd)
	}}
	logOpts := fixedLogOptions(opts.Config.Root, buf, 100, true, true, false, log.FormatLocal)
	logOpts.Now = clock
	logOpts.RefreshInterval = 5 * time.Millisecond
	logger := log.New(logOpts)
	opts.Log = logger
	opts.Sub = deploy.New(opts.Az, logger)
	opts.Sub.PollEvery = time.Hour
	opts.Sub.Timeout = time.Hour
	opts.Sub.Now = clock
	opts.Sub.Sleep = func(time.Duration) {}
	started := make(chan struct{})
	release := make(chan struct{})
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		close(started)
		return &waitProcess{waitFn: func() error { <-release; return nil }}, nil
	}
	opts.SkipVerify = true
	opts.Only = "foundation"
	done := make(chan int, 1)
	go func() { done <- ProvisionEnv(context.Background(), opts) }()
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		t.Fatal("deployment subprocess did not start")
	}
	waitForProvisionCondition(t, 2*time.Second, func() bool {
		return strings.Contains(stripANSIForTest(buf.String()), "Provisioning foundation")
	})
	time.Sleep(25 * time.Millisecond)
	callsMu.Lock()
	callsBefore := calls
	callsMu.Unlock()
	offsetMu.Lock()
	offset = 2 * time.Second
	offsetMu.Unlock()
	waitForProvisionCondition(t, 2*time.Second, func() bool {
		return strings.Contains(stripANSIForTest(buf.String()), "(2s)")
	})
	time.Sleep(25 * time.Millisecond)
	callsMu.Lock()
	callsAfter := calls
	callsMu.Unlock()
	if callsAfter != callsBefore {
		t.Fatalf("live refresh triggered Azure calls: before=%d after=%d", callsBefore, callsAfter)
	}
	if strings.Count(buf.String(), "\x1b[2K") < 4 {
		t.Fatalf("expected continuous in-place redraws while blocked:\n%s", stripANSIForTest(buf.String()))
	}
	close(release)
	select {
	case code := <-done:
		if code != 0 {
			t.Fatalf("code = %d\n%s", code, stripANSIForTest(buf.String()))
		}
	case <-time.After(2 * time.Second):
		t.Fatal("provisioning did not finish after releasing subprocess")
	}
}

func TestCacheBehaviourLabels(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.setDefaults()
	if got := cacheBehaviour(opts); got != "enabled (unchanged phases reused)" {
		t.Fatalf("default cache label = %q", got)
	}
	opts.IgnoreCache = true
	if got := cacheBehaviour(opts); got != "ignored (--ignore-cache / env)" {
		t.Fatalf("ignored cache label = %q", got)
	}
	opts.IgnoreCache = false
	opts.ClearCache = true
	if got := cacheBehaviour(opts); got != "cleared before run by --clear-cache; then enabled for successful phases" {
		t.Fatalf("clear-cache label = %q", got)
	}
	opts.Log.SetDryRun(true)
	if got := cacheBehaviour(opts); got != "unchanged in dry-run (--clear-cache not applied)" {
		t.Fatalf("dry-run clear-cache label = %q", got)
	}
	opts.Log.SetDryRun(false)
	opts.Action = "what-if"
	if got := cacheBehaviour(opts); got != "not used (what-if)" {
		t.Fatalf("what-if cache label = %q", got)
	}
}

func waitForProvisionCondition(t *testing.T, timeout time.Duration, condition func() bool) {
	t.Helper()
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if condition() {
			return
		}
		time.Sleep(time.Millisecond)
	}
	t.Fatalf("condition not met within %s", timeout)
}

func TestProvisionCancellationCleansUpViewAndReturns130(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Log = log.New(fixedLogOptions(opts.Config.Root, buf, 100, true, true, false, log.FormatLocal))
	opts.Sub.Log = opts.Log
	opts.Sub.PollEvery = 2 * time.Millisecond
	opts.Sub.Timeout = time.Minute
	opts.Sub.Sleep = func(time.Duration) {}
	release := make(chan struct{})
	defer close(release)
	started := make(chan struct{})
	opts.Sub.Start = func(context.Context, az.Command) (deploy.Process, error) {
		close(started)
		return &waitProcess{waitFn: func() error { <-release; return nil }}, nil
	}
	opts.SkipVerify = true
	opts.Only = "foundation"
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan int, 1)
	go func() { done <- ProvisionEnv(ctx, opts) }()
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		t.Fatal("deployment did not start")
	}
	cancel()
	select {
	case code := <-done:
		if code != 130 {
			t.Fatalf("code = %d, want 130\n%s", code, stripANSIForTest(buf.String()))
		}
	case <-time.After(2 * time.Second):
		t.Fatal("provisioning did not return after cancellation")
	}
	out := stripANSIForTest(buf.String())
	for _, want := range []string{
		"deployment canceled",
		"Provisioning failed (",
		"Phase:     Provisioning foundation",
		"Exit code: 130",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("cancellation output missing %q:\n%s", want, out)
		}
	}
}

func TestAzureResourceProgressReconcilesLifecycleWithoutDuplicates(t *testing.T) {
	buf := &bytes.Buffer{}
	logOpts := fixedLogOptions(t.TempDir(), buf, 120, true, true, false, log.FormatLocal)
	logOpts.RefreshInterval = time.Hour
	logger := log.New(logOpts)
	v := log.NewView(logger, "MemoryWell provisioning - all", nil, "logs/run.log", []log.ViewPhaseSpec{
		{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)},
	})
	v.Start()
	v.BeginPhase(phaseFoundation, "")
	v.StartOperation(phaseFoundation, "", opDeploy, "Deploy foundation.bicep")
	rep := &viewDeploymentReporter{
		opts:        &Options{view: v},
		phaseID:     phaseFoundation,
		operationID: opDeploy,
	}
	plan := deploy.ProgressResource{ID: "/sub/plans/plan", Name: "plan-mw-dev", Type: "Microsoft.App/plans", State: "Running", Status: "Accepted"}
	network := deploy.ProgressResource{ID: "/sub/deployments/network", Name: "mw-d-deploy-network", Type: "Microsoft.Resources/deployments", State: "Succeeded", Status: "OK"}
	unknown := deploy.ProgressResource{ID: "/sub/storage", Name: "storage-mw", Type: "Microsoft.Storage/storageAccounts"}
	event := deploy.DeploymentProgress{
		Kind: deploy.ProgressStatus, Deployment: "mw-d-deploy", State: "Running",
		OperationsAvailable: true, OperationsTotal: 3, Operations: []deploy.ProgressResource{plan, network, unknown},
	}
	rep.DeploymentProgress(event)
	rep.DeploymentProgress(event) // repeated poll must not duplicate resources
	out := strings.Join(v.Snapshot(), "\n")
	if strings.Count(out, "plan-mw-dev") != 1 || strings.Count(out, "deployment: network") != 1 || strings.Count(out, "storage-mw") != 1 {
		t.Fatalf("repeated polling duplicated resource operations:\n%s", out)
	}
	if v.OperationState(phaseFoundation, resourceOperationID(plan)) != log.ViewRunning {
		t.Fatalf("plan state = %q", v.OperationState(phaseFoundation, resourceOperationID(plan)))
	}
	if v.OperationState(phaseFoundation, resourceOperationID(network)) != log.ViewDone {
		t.Fatalf("network state = %q", v.OperationState(phaseFoundation, resourceOperationID(network)))
	}
	if v.OperationState(phaseFoundation, resourceOperationID(unknown)) != log.ViewPending {
		t.Fatalf("unknown state = %q", v.OperationState(phaseFoundation, resourceOperationID(unknown)))
	}
	if !strings.Contains(out, "storage-mw — state: unknown") {
		t.Fatalf("unknown state not reported truthfully:\n%s", out)
	}
	if strings.Contains(out, "Microsoft.App/plans") || strings.Contains(out, "/sub/deployments") {
		t.Fatalf("default output should use concise descriptions only:\n%s", out)
	}

	planDone := plan
	planDone.State = "Succeeded"
	planDone.Status = "OK"
	failed := deploy.ProgressResource{ID: "/sub/db", Name: "db-mw", Type: "Microsoft.DBforPostgreSQL/flexibleServers", State: "Failed", Status: "Conflict"}
	event2 := deploy.DeploymentProgress{
		Kind: deploy.ProgressStatus, Deployment: "mw-d-deploy", State: "Failed",
		OperationsAvailable: true, OperationsTotal: 2, Operations: []deploy.ProgressResource{planDone, failed},
	}
	rep.DeploymentProgress(event2)
	out2 := strings.Join(v.Snapshot(), "\n")
	if strings.Count(out2, "deployment: network") != 1 {
		t.Fatalf("completed resource was not retained:\n%s", out2)
	}
	if v.OperationState(phaseFoundation, resourceOperationID(network)) != log.ViewDone ||
		v.OperationState(phaseFoundation, resourceOperationID(planDone)) != log.ViewDone {
		t.Fatalf("completed resource states did not remain stable:\n%s", out2)
	}
	if v.OperationState(phaseFoundation, resourceOperationID(failed)) != log.ViewFailed {
		t.Fatalf("failed resource state = %q", v.OperationState(phaseFoundation, resourceOperationID(failed)))
	}
	if !strings.Contains(out2, "✗ db-mw — state: Failed; status: Conflict") {
		t.Fatalf("failed resource lost diagnostic reason:\n%s", out2)
	}
	v.Finish(0)
}

func TestAzureResourceProgressVerboseAndLogDetails(t *testing.T) {
	buf := &bytes.Buffer{}
	logPath := filepath.Join(t.TempDir(), "run.log")
	logOpts := fixedLogOptions(t.TempDir(), buf, 180, false, false, true, log.FormatLocal)
	logger := log.New(logOpts)
	logger.SetRunLogPath(logPath)
	v := log.NewView(logger, "MemoryWell provisioning - foundation", nil, logPath, []log.ViewPhaseSpec{
		{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)},
	})
	v.Start()
	v.BeginPhase(phaseFoundation, "")
	v.StartOperation(phaseFoundation, "", opDeploy, "Deploy foundation.bicep")
	rep := &viewDeploymentReporter{opts: &Options{view: v}, phaseID: phaseFoundation, operationID: opDeploy}
	resource := deploy.ProgressResource{
		ID:   "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Resources/deployments/mw-dep-network",
		Name: "mw-dep-network", Type: "Microsoft.Resources/deployments", State: "Failed", Status: "Conflict",
	}
	rep.DeploymentProgress(deploy.DeploymentProgress{
		Kind: deploy.ProgressStatus, Deployment: "mw-dep", State: "Failed",
		OperationsAvailable: true, OperationsTotal: 1, Operations: []deploy.ProgressResource{resource},
	})
	v.FailPhase(phaseFoundation, "deployment failed")
	v.SetFailure(log.ViewFailure{PhaseID: phaseFoundation, PhaseTitle: phaseTitle(phaseFoundation), Reason: "deployment failed"})
	v.Finish(1)
	out := buf.String()
	for _, want := range []string{
		"resource name: mw-dep-network",
		"resource type: Microsoft.Resources/deployments",
		"resource id: /subscriptions/sub/resourceGroups/rg/providers/Microsoft.Resources/deployments/mw-dep-network",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("verbose output missing %q:\n%s", want, out)
		}
	}
	logData, err := os.ReadFile(logPath)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{
		"resource name: mw-dep-network",
		"resource type: Microsoft.Resources/deployments",
		"/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Resources/deployments/mw-dep-network",
	} {
		if !strings.Contains(string(logData), want) {
			t.Errorf("run log missing full Azure detail %q:\n%s", want, logData)
		}
	}
}
