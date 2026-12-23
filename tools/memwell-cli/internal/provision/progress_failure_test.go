package provision

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const provisionInvalidTemplateFixture = `ERROR: {"code": "InvalidTemplate", "message": "Deployment template validation failed: 'The template resource 'properties.template.resources[0]' of type 'Microsoft.Resources/resourceGroups' at line '1' and column '1332' is not valid. The name property cannot be null or empty. Please see https://aka.ms/arm-syntax-resources for usage details.'.", "additionalInfo": [{"type": "TemplateViolation", "info": {"lineNumber": 1, "linePosition": 1332, "path": "properties.template.resources[0]"}}]}`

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
		"[failed] Provision shared infrastructure", "template validation failed",
		"InvalidTemplate: The name property cannot be null or empty",
		"Microsoft.Resources/resourceGroups", "properties.template.resources[0]",
		"line 1", "column 1332", "Shared deployment failed; aborting before environment deployment.",
		"Provisioning failed (exit code: 1", "Failed step: Provision shared infrastructure",
		"Next step:", "Not run: Provisioning foundation", "Full log: ",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	logPath := opts.Log.RunLogPath()
	if logPath == "" || !strings.Contains(out, "Full log: "+logPath) {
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
		"InvalidTemplate: The name property cannot be null or empty",
		"Microsoft.Resources/resourceGroups", "properties.template.resources[0]",
		"line 1", "column 1332", "Shared deployment failed; aborting before environment deployment.",
		"Provisioning failed (exit code: 1", "Failed step: Provision shared infrastructure",
		"Next step:", "Not run: Provisioning foundation", "Full log: " + opts.Log.RunLogPath(),
	} {
		if !strings.Contains(out, want) {
			t.Errorf("TTY output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "see its output above") {
		t.Fatalf("generic output-above fallback leaked:\n%s", out)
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
	entries := map[string]cache.Entry{}
	fp := opts.infraFingerprint(strings.Join(MessagingQueues, ","), "out-1", "enablePostgres=false")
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
