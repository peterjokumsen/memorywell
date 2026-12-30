package teardown

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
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

func TestRunListsSubscriptionGroups(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		if strings.Contains(strings.Join(cmd.Args, " "), "group list") {
			return az.Result{Stdout: "rg-mw-dev\nrg-mw-shared\n"}, true
		}
		return az.Result{}, false
	}))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	heading := strings.Index(out, "Groups in subscription:")
	first := strings.Index(out, "  rg-mw-dev")
	second := strings.Index(out, "  rg-mw-shared")
	if heading < 0 || first < 0 || second < 0 || !(heading < first && first < second) {
		t.Fatalf("subscription groups missing or out of order:\n%s", out)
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

func TestTeardownAllowsOnlyGeneratedSmartDetectionActionGroup(t *testing.T) {
	resources := []resourceInfo{{
		Name: "Application Insights Smart Detection",
		Type: "microsoft.insights/actiongroups",
	}}
	opts, _ := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
			return az.Result{Stdout: resourcesJSON(resources)}, true
		}
		return az.Result{}, false
	}))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d, generated App Insights action group should be allowed", code)
	}

	resources[0] = resourceInfo{Name: "custom-alerts", Type: "microsoft.insights/actiongroups"}
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
			return az.Result{Stdout: resourcesJSON(resources)}, true
		}
		return az.Result{}, false
	}))
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, untagged custom action group must still be refused", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "has no classification tags") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunAllowsLegacyManagedAppPartialClassificationTags(t *testing.T) {
	legacy := map[string]string{
		tagEnvironment: "dev",
		tagBaseName:    "mw",
	}
	opts, _ := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
			return az.Result{Stdout: resourcesJSON([]resourceInfo{
				{Name: "st-mw-dev", Type: "Microsoft.Storage/storageAccounts", Tags: disposableTags("dev")},
				{Name: "managed-env-mw-dev", Type: "Microsoft.App/managedEnvironments", Tags: legacy},
				{Name: "ca-mw-dev", Type: "Microsoft.App/containerApps", Tags: legacy},
			})}, true
		}
		return az.Result{}, false
	}))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d, want legacy managed-app resources accepted", code)
	}

	tests := []struct {
		name     string
		resource resourceInfo
	}{
		{
			name: "wrong environment",
			resource: resourceInfo{Name: "managed-env-mw-dev", Type: "Microsoft.App/managedEnvironments", Tags: map[string]string{
				tagEnvironment: "test", tagBaseName: "mw",
			}},
		},
		{
			name: "wrong base name",
			resource: resourceInfo{Name: "managed-env-mw-dev", Type: "Microsoft.App/managedEnvironments", Tags: map[string]string{
				tagEnvironment: "dev", tagBaseName: "other",
			}},
		},
		{
			name: "conflicting lifecycle",
			resource: resourceInfo{Name: "managed-env-mw-dev", Type: "Microsoft.App/managedEnvironments", Tags: map[string]string{
				tagEnvironment: "dev", tagBaseName: "mw", tagLifecycle: "persistent",
			}},
		},
		{
			name: "conflicting data class",
			resource: resourceInfo{Name: "ca-mw-dev", Type: "Microsoft.App/containerApps", Tags: map[string]string{
				tagEnvironment: "dev", tagBaseName: "mw", tagDataClass: "family",
			}},
		},
		{
			name: "other partial resource type",
			resource: resourceInfo{Name: "st-mw-dev", Type: "Microsoft.Storage/storageAccounts", Tags: map[string]string{
				tagEnvironment: "dev", tagBaseName: "mw",
			}},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
				if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
					return az.Result{Stdout: resourcesJSON([]resourceInfo{tt.resource})}, true
				}
				return az.Result{}, false
			}))
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d, want refusal", code)
			}
			assertNoMutations(t, opts)
			if !strings.Contains(buf.String(), "mixed resource") {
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

func TestPrepareReadsWaitMinutesEnvAndAllowsEnvAllowlist(t *testing.T) {
	opts, _ := newOptions(t, defaultHandler(nil))
	opts.WaitMinutes = 0
	opts.Sleep = nil
	opts.IsTTY = nil
	t.Setenv("VAULT_PURGE_WAIT_MINUTES", "3")
	opts.prepare()
	if opts.WaitMinutes != 3 || opts.Sleep == nil || opts.IsTTY == nil {
		t.Fatalf("prepared = %+v", opts)
	}

	t.Setenv(allowlistEnv, "dev, dev-test ,")
	opts.AllowedEnvironments = nil
	got := opts.allowedEnvironments()
	if len(got) != 2 || got[0] != "dev" || got[1] != "dev-test" {
		t.Fatalf("allowed = %v", got)
	}
	opts.Config.Environment = "dev-test"
	if code := opts.validateSelection(); code != 0 {
		t.Fatalf("validateSelection = %d", code)
	}
}

func TestValidateSelectionRejectsMissingEnvironment(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Config.Environment = ""
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "ENVIRONMENT is not set") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestInteractiveConfirmationPaths(t *testing.T) {
	t.Run("decline", func(t *testing.T) {
		opts, buf := newOptions(t, defaultHandler(nil))
		opts.Yes = false
		opts.IsTTY = func(io.Reader) bool { return true }
		opts.Stdin = strings.NewReader("n\n")
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
		assertNoMutations(t, opts)
		if !strings.Contains(buf.String(), "Teardown cancelled") {
			t.Fatalf("output = %q", buf.String())
		}
	})
	t.Run("approve", func(t *testing.T) {
		opts, _ := newOptions(t, defaultHandler(nil))
		opts.Yes = false
		opts.IsTTY = func(io.Reader) bool { return true }
		opts.Stdin = strings.NewReader("yes\n")
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
	})
}

func TestDryRunBranches(t *testing.T) {
	t.Run("group exists check failure", func(t *testing.T) {
		opts, _ := newOptions(t, func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "group exists") {
				return az.Result{ExitCode: 1}
			}
			return az.Result{}
		})
		opts.Log.SetDryRun(true)
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
	})
	t.Run("inspection failure", func(t *testing.T) {
		opts, _ := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
			if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
				return az.Result{ExitCode: 1}, true
			}
			return az.Result{}, false
		}))
		opts.Log.SetDryRun(true)
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
	})
	t.Run("missing group with vault and shared planned", func(t *testing.T) {
		opts, buf := newOptions(t, func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "group exists") {
				return az.Result{Stdout: "false\n"}
			}
			return az.Result{}
		})
		opts.Log.SetDryRun(true)
		opts.PurgeVault = true
		opts.Shared = true
		opts.AllowSharedDelete = true
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "only a pending vault purge may apply") ||
			!strings.Contains(buf.String(), "Key Vault purge planned") ||
			!strings.Contains(buf.String(), "Shared resource group deletion planned") {
			t.Fatalf("output = %q", buf.String())
		}
	})
}

func TestInspectEnvironmentErrorAndTaglessBranches(t *testing.T) {
	tests := []struct {
		name    string
		handler func(az.Command) (az.Result, bool)
		want    string
	}{
		{
			name: "group show failure",
			handler: func(cmd az.Command) (az.Result, bool) {
				if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
					return az.Result{ExitCode: 1}, true
				}
				return az.Result{}, false
			},
			want: "Could not read resource group tags",
		},
		{
			name: "resource list failure",
			handler: func(cmd az.Command) (az.Result, bool) {
				if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
					return az.Result{ExitCode: 1}, true
				}
				return az.Result{}, false
			},
			want: "Could not inventory resources",
		},
		{
			name: "malformed resource list",
			handler: func(cmd az.Command) (az.Result, bool) {
				if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
					return az.Result{Stdout: "{bad"}, true
				}
				return az.Result{}, false
			},
			want: "Could not parse resource inventory",
		},
		{
			name: "empty tag map formatting",
			handler: func(cmd az.Command) (az.Result, bool) {
				if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
					return az.Result{Stdout: `{"tags":{}}`}, true
				}
				return az.Result{}, false
			},
			want: "no classification tags",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newOptions(t, defaultHandler(tt.handler))
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
			assertNoMutations(t, opts)
			if !strings.Contains(buf.String(), tt.want) {
				t.Fatalf("output missing %q: %s", tt.want, buf.String())
			}
		})
	}

	t.Run("tagless child resource allowed", func(t *testing.T) {
		opts, _ := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
			if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
				return az.Result{Stdout: resourcesJSON([]resourceInfo{
					{Name: "secret", Type: "Microsoft.KeyVault/vaults/secrets"},
					{Name: "st", Type: "Microsoft.Storage/storageAccounts", Tags: disposableTags("dev")},
				})}, true
			}
			return az.Result{}, false
		}))
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
	})
	if formatTags(nil) != "(none)" {
		t.Fatalf("formatTags(nil) = %q", formatTags(nil))
	}
}

func TestDeleteSharedErrorAndMissingBranches(t *testing.T) {
	t.Run("group exists failure", func(t *testing.T) {
		opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
			if strings.Contains(strings.Join(cmd.Args, " "), "group exists") && strings.Contains(strings.Join(cmd.Args, " "), "shared") {
				return az.Result{ExitCode: 1}, true
			}
			return az.Result{}, false
		}))
		deleteShared(context.Background(), opts)
		if !strings.Contains(buf.String(), "Could not delete the shared resource group") {
			t.Fatalf("output = %q", buf.String())
		}
	})
	t.Run("missing shared group", func(t *testing.T) {
		opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
			if strings.Contains(strings.Join(cmd.Args, " "), "group exists") {
				return az.Result{Stdout: "false\n"}, true
			}
			return az.Result{}, false
		}))
		deleteShared(context.Background(), opts)
		if !strings.Contains(buf.String(), "not found; skipping delete") {
			t.Fatalf("output = %q", buf.String())
		}
	})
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

func TestTeardownRefusesPersistentExternalIdentityResources(t *testing.T) {
	for _, resourceType := range []string{
		"Microsoft.AzureActiveDirectory/ciamDirectories",
		"Microsoft.AzureActiveDirectory/b2cDirectories",
		"Microsoft.AzureActiveDirectory/guestUsages",
	} {
		t.Run(resourceType, func(t *testing.T) {
			opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
				if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
					return az.Result{Stdout: resourcesJSON([]resourceInfo{
						{Name: "st-mw-dev", Type: "Microsoft.Storage/storageAccounts", Tags: disposableTags("dev")},
						{Name: "memorywell-dev", Type: resourceType, Tags: disposableTags("dev")},
					})}, true
				}
				return az.Result{}, false
			}))
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d, want 1", code)
			}
			assertNoMutations(t, opts)
			if !strings.Contains(buf.String(), "persistent identity resource") {
				t.Fatalf("output = %q", buf.String())
			}
		})
	}
	t.Run("dry run also refuses before any mutation", func(t *testing.T) {
		opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
			if strings.Contains(strings.Join(cmd.Args, " "), "resource list") {
				return az.Result{Stdout: resourcesJSON([]resourceInfo{
					{Name: "memorywell-dev", Type: "Microsoft.AzureActiveDirectory/ciamDirectories", Tags: disposableTags("dev")},
				})}, true
			}
			return az.Result{}, false
		}))
		opts.DryRun = true
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		assertNoMutations(t, opts)
		if !strings.Contains(buf.String(), "persistent identity resource") {
			t.Fatalf("output = %q", buf.String())
		}
	})
}

func TestDryRunOptionInventoriesWithoutMutating(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.DryRun = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	assertNoMutations(t, opts)
	if !strings.Contains(buf.String(), "Disposable resources to delete: 1") {
		t.Fatalf("output = %q", buf.String())
	}
}
