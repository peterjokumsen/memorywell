package teardown

import (
	"bytes"
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func disposableTags(environment string) map[string]string {
	return map[string]string{
		tagLifecycle:   disposableValue,
		tagDataClass:   syntheticValue,
		tagEnvironment: environment,
		tagBaseName:    "mw",
	}
}

func tagsJSON(tags map[string]string) string {
	data, _ := json.Marshal(map[string]any{"tags": tags})
	return string(data)
}

func resourcesJSON(resources []resourceInfo) string {
	data, _ := json.Marshal(resources)
	return string(data)
}

func newOptions(t *testing.T, h func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	cfg := config.FromEnv(t.TempDir(), map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub",
	})
	fake := &az.Fake{Handler: h}
	return Options{
		Config:      cfg,
		Log:         logger,
		Az:          fake,
		Sub:         deploy.New(fake, logger),
		Stdin:       strings.NewReader(""),
		Yes:         true,
		Sleep:       func(time.Duration) {},
		WaitMinutes: 1,
	}, buf
}

func defaultHandler(extra func(az.Command) (az.Result, bool)) func(az.Command) az.Result {
	return func(cmd az.Command) az.Result {
		if extra != nil {
			if result, handled := extra(cmd); handled {
				return result
			}
		}
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group exists"):
			return az.Result{Stdout: "true\n"}
		case strings.Contains(joined, "group show"):
			return az.Result{Stdout: tagsJSON(disposableTags("dev"))}
		case strings.Contains(joined, "resource list"):
			return az.Result{Stdout: resourcesJSON([]resourceInfo{{
				Name: "st-mw-dev",
				Type: "Microsoft.Storage/storageAccounts",
				Tags: disposableTags("dev"),
			}})}
		case strings.Contains(joined, "keyvault list-deleted"):
			return az.Result{}
		case strings.Contains(joined, "keyvault show"):
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	}
}

func assertNoMutations(t *testing.T, opts Options) {
	t.Helper()
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "delete") || strings.Contains(joined, "purge") || strings.Contains(joined, "update") {
			t.Fatalf("unexpected mutating command: %s", joined)
		}
	}
}

func TestRunDeletesEnvironmentGroup(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	ran := opts.Az.(*az.Fake).Ran()
	var deletes int
	for _, cmd := range ran {
		if len(cmd.Args) > 1 && cmd.Args[0] == "group" && cmd.Args[1] == "delete" {
			deletes++
			if cmd.Args[2] != "--name" || cmd.Args[3] != "rg-mw-dev" {
				t.Fatalf("unexpected delete: %v", cmd.Args)
			}
		}
	}
	if deletes != 1 {
		t.Fatalf("deletes = %d", deletes)
	}
	if !strings.Contains(buf.String(), "kept (pass --shared") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunRefusesMissingGroupTags(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
			return az.Result{Stdout: `{"tags":{}}`}, true
		}
		return az.Result{}, false
	}))
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "no classification tags") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunRefusesMixedResources(t *testing.T) {
	tests := []struct {
		name      string
		resources []resourceInfo
		want      string
	}{
		{
			name: "missing tags",
			resources: []resourceInfo{
				{Name: "st-mw-dev", Type: "Microsoft.Storage/storageAccounts", Tags: disposableTags("dev")},
				{Name: "cs-mw-dev", Type: "Microsoft.DocumentDB/databaseAccounts"},
			},
			want: "has no classification tags",
		},
		{
			name: "persistent resource",
			resources: []resourceInfo{
				{Name: "st-mw-dev", Type: "Microsoft.Storage/storageAccounts", Tags: disposableTags("dev")},
				{Name: "st-family", Type: "Microsoft.Storage/storageAccounts", Tags: map[string]string{
					tagLifecycle: "persistent", tagDataClass: "family", tagEnvironment: "dev", tagBaseName: "mw",
				}},
			},
			want: "mixed resource",
		},
		{
			name: "different environment tag",
			resources: []resourceInfo{
				{Name: "st-mw-dev", Type: "Microsoft.Storage/storageAccounts", Tags: disposableTags("test")},
			},
			want: "mixed resource",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
				if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
					return az.Result{Stdout: resourcesJSON(tt.resources)}, true
				}
				return az.Result{}, false
			}))
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
			assertNoMutations(t, opts)
			if !strings.Contains(buf.String(), tt.want) {
				t.Fatalf("output = %q", buf.String())
			}
		})
	}
}

func TestRunRefusesProductionSelection(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Config.Environment = "prod"
	opts.Config.RGName = "rg-mw-prod"
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "production environments are never disposable") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunRefusesEnvironmentOutsideAllowlist(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Config.Environment = "test"
	opts.AllowedEnvironments = []string{"dev"}
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "not in the disposable allowlist") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunRefusesInvalidAllowlist(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.AllowedEnvironments = []string{"prod"}
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "only disposable dev environments are allowed") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunSkipsMissingGroup(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group exists") {
			return az.Result{Stdout: "false\n"}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "not found; skipping delete") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunGroupExistsFailure(t *testing.T) {
	opts, _ := newOptions(t, func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group exists") {
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
}

func TestRunPurgesLiveVault(t *testing.T) {
	polls := 0
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "keyvault show"):
			return az.Result{}, true
		case strings.Contains(joined, "keyvault list-deleted"):
			polls++
			if polls >= 3 {
				return az.Result{Stdout: "kv-mw-dev\n"}, true
			}
			return az.Result{}, true
		}
		return az.Result{}, false
	}))
	opts.PurgeVault = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var purged bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 1 && cmd.Args[0] == "keyvault" && cmd.Args[1] == "purge" {
			purged = true
		}
	}
	if !purged {
		t.Fatal("vault was not purged")
	}
	if !strings.Contains(buf.String(), "vault purged") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunRefusesVaultPurgeForProtectedEnvironment(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.PurgeVault = true
	opts.Config.Environment = "test"
	opts.Config.RGName = "rg-mw-test"
	opts.Config.VaultName = "kv-mw-test"
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "not in the disposable allowlist") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunPurgesAlreadyDeletedVault(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group exists"):
			return az.Result{Stdout: "false\n"}
		case strings.Contains(joined, "keyvault list-deleted"):
			return az.Result{Stdout: "kv-mw-dev\n"}
		}
		return az.Result{}
	})
	opts.PurgeVault = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Key Vault kv-mw-dev purged.") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunVaultNothingToPurge(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.PurgeVault = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "neither live nor soft-deleted") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunPurgeWaitTimesOut(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "keyvault show"):
			return az.Result{}, true
		case strings.Contains(joined, "keyvault list-deleted"):
			return az.Result{}, true
		}
		return az.Result{}, false
	}))
	opts.PurgeVault = true
	opts.WaitMinutes = 1
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "not soft-deleted in time") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunDeletesSharedGroup(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Shared = true
	opts.AllowSharedDelete = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var sharedDeleted bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 3 && cmd.Args[0] == "group" && cmd.Args[1] == "delete" && cmd.Args[3] == "rg-mw-shared" {
			sharedDeleted = true
		}
	}
	if !sharedDeleted {
		t.Fatal("shared group was not deleted")
	}
	if !strings.Contains(buf.String(), "Teardown complete") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunRefusesUngatedSharedDelete(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Shared = true
	opts.AllowSharedDelete = false
	t.Setenv(allowSharedDelete, "")
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "Refusing to delete persistent shared resource group") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunRefusesNonInteractiveWithoutYes(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Yes = false
	opts.Stdin = strings.NewReader("")
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "non-interactively") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunDryRunInventoriesWithoutMutating(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Log.SetDryRun(true)
	opts.Yes = false
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	out := buf.String()
	if !strings.Contains(out, "Dry-run teardown inventory") ||
		!strings.Contains(out, "Disposable resources to delete: 1") ||
		!strings.Contains(out, "Dry run complete") {
		t.Fatalf("output = %q", out)
	}
}

func TestRunFailsClosedOnMalformedTags(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
			return az.Result{Stdout: "{not-json"}, true
		}
		return az.Result{}, false
	}))
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "Could not parse resource group tags") {
		t.Fatalf("output = %q", buf.String())
	}
}
