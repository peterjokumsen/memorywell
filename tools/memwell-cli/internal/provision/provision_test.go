package provision

import (
	"bytes"
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type fakeProcess struct {
	exitCode int
	stdout   string
	stderr   string
}

func (p *fakeProcess) Wait() error {
	if p.exitCode != 0 {
		return fmt.Errorf("exit %d", p.exitCode)
	}
	return nil
}

func (p *fakeProcess) Output() (string, string) { return p.stdout, p.stderr }

type recorder struct{ deployments []az.Command }

func fixedNow() time.Time { return time.Date(2026, 12, 19, 10, 30, 0, 0, time.UTC) }

func provisioningHandler(cmd az.Command) az.Result {
	joined := strings.Join(cmd.Args, " ")
	switch {
	case cmd.Name == "openssl":
		return az.Result{Stdout: "abc123\n"}
	case cmd.Name == "curl":
		return az.Result{Stdout: "1.2.3.4\n"}
	case strings.Contains(joined, "account show"):
		return az.Result{Stdout: "sub-id\n"}
	case strings.Contains(joined, "account set"):
		return az.Result{}
	case strings.Contains(joined, "group show"):
		return az.Result{Stdout: "Succeeded\n"}
	case strings.Contains(joined, "group create"):
		return az.Result{}
	case strings.Contains(joined, "ad signed-in-user"):
		return az.Result{Stdout: "user-oid\n"}
	case strings.Contains(joined, "role assignment"):
		return az.Result{}
	case strings.Contains(joined, "deployment sub show") && strings.Contains(joined, "properties.provisioningState"):
		return az.Result{Stdout: "Succeeded\n"}
	case strings.Contains(joined, "deployment sub list"):
		return az.Result{Stdout: `[
			{"name":"mw-shared-20261219-103000","base":"mw","env":""},
			{"name":"mw-d-latest-foundation","base":"mw","env":"dev"},
			{"name":"mw-d-latest-databases","base":"mw","env":"dev"},
			{"name":"mw-d-latest-functions","base":"mw","env":"dev"},
			{"name":"mw-d-latest-eventgrid","base":"mw","env":"dev"}
		]`}
	case strings.Contains(joined, "deployment sub show") && strings.Contains(joined, "--query"):
		query := flagValue(cmd.Args, "--query")
		names := queryOutputNames(query)
		fields := make([]string, len(names))
		for i, name := range names {
			switch name {
			case "messagingQueueNamesCsv":
				fields[i] = strings.Join(MessagingQueues, ",")
			case "poisonQueueNamesCsv":
				fields[i] = "poison"
			default:
				fields[i] = fmt.Sprintf("out-%d", i)
			}
		}
		return az.Result{Stdout: strings.Join(fields, "\t") + "\n"}
	case strings.Contains(joined, "deployment sub show"):
		return az.Result{Stdout: "Succeeded\n"}
	}
	return az.Result{}
}

func flagValue(args []string, flag string) string {
	for i, arg := range args {
		if arg == flag && i+1 < len(args) {
			return args[i+1]
		}
	}
	return ""
}

func queryOutputNames(query string) []string {
	var names []string
	const prefix = "properties.outputs."
	remaining := query
	for {
		idx := strings.Index(remaining, prefix)
		if idx < 0 {
			break
		}
		remaining = remaining[idx+len(prefix):]
		end := strings.Index(remaining, ".value")
		if end < 0 {
			break
		}
		names = append(names, remaining[:end])
		remaining = remaining[end:]
	}
	return names
}

func newProvisionOptions(t *testing.T) (Options, *bytes.Buffer, *recorder) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	cfg := config.FromEnv(t.TempDir(), map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "LOCATION": "westeurope", "SUBSCRIPTION_ID": "sub",
	})
	cfg.CacheDir = t.TempDir()
	rec := &recorder{}
	fake := &az.Fake{Handler: provisioningHandler}
	sub := deploy.New(fake, logger)
	sub.Sleep = func(time.Duration) {}
	sub.OutputAttempts = 2
	sub.OutputDelay = 0
	sub.PollEvery = time.Millisecond
	sub.Start = func(_ context.Context, cmd az.Command) (deploy.Process, error) {
		rec.deployments = append(rec.deployments, cmd)
		result := provisioningHandler(cmd)
		return &fakeProcess{exitCode: result.ExitCode, stdout: result.Stdout, stderr: result.Stderr}, nil
	}
	opts := Options{
		Config: cfg,
		Log:    logger,
		Az:     fake,
		Sub:    sub,
		Sleep:  func(time.Duration) {},
		Now:    fixedNow,
		Lookup: os.Getenv,
	}
	opts.SkipPreflight = true
	return opts, buf, rec
}

func TestPreflight(t *testing.T) {
	tests := []struct {
		name    string
		mutate  func(*Options)
		want    int
		wantMsg string
	}{
		{name: "missing base", mutate: func(o *Options) { o.Config.BaseName = "" }, want: 1, wantMsg: "BASE_NAME is not set"},
		{name: "invalid base name", mutate: func(o *Options) { o.Config.BaseName = "Bad Name" }, want: 1, wantMsg: "invalid BASE_NAME"},
		{name: "blank shared rg", mutate: func(o *Options) { o.Config.SharedRGName = "  " }, want: 1, wantMsg: "SHARED_RG_NAME must not be empty or whitespace"},
		{name: "blank environment rg", mutate: func(o *Options) { o.Config.RGName = "" }, want: 1, wantMsg: "RG_NAME must not be empty or whitespace"},
		{name: "missing subscription", mutate: func(o *Options) { o.Config.SubscriptionID = "" }, want: 1, wantMsg: "SUBSCRIPTION_ID is not set"},
		{name: "missing az", mutate: func(o *Options) { o.LookPath = func(string) bool { return false } }, want: 1, wantMsg: "Required tool not found"},
		{
			name: "not logged in",
			mutate: func(o *Options) {
				o.Az = &az.Fake{Handler: func(az.Command) az.Result { return az.Result{ExitCode: 1} }}
			},
			want: 1, wantMsg: "not logged in",
		},
		{name: "ok", mutate: func(*Options) {}, want: 0},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf, _ := newProvisionOptions(t)
			tt.mutate(&opts)
			if code := Preflight(context.Background(), &opts, "all"); code != tt.want {
				t.Fatalf("code = %d, want %d", code, tt.want)
			}
			if tt.wantMsg != "" && !strings.Contains(buf.String(), tt.wantMsg) {
				t.Fatalf("output = %q, want %q", buf.String(), tt.wantMsg)
			}
		})
	}
}

func TestDeploymentNameMintsAndCaches(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.setDefaults()
	name := opts.deploymentName(context.Background())
	if !strings.HasPrefix(name, "mw-d-") || len(name) != 11 {
		t.Fatalf("name = %q", name)
	}
	data, err := os.ReadFile(opts.Config.DeploymentCachePath())
	if err != nil || string(data) != name {
		t.Fatalf("cache = %q, err = %v", data, err)
	}
	if again := opts.deploymentName(context.Background()); again != name {
		t.Fatalf("second call = %q", again)
	}
	if captures := opts.Az.(*az.Fake).Captured(); len(captures) != 0 {
		t.Fatalf("captures = %d, want none", len(captures))
	}
}

func TestEnsureResourceGroupClassificationTags(t *testing.T) {
	t.Run("creates missing disposable group with tags", func(t *testing.T) {
		opts, _, _ := newProvisionOptions(t)
		opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
				return az.Result{ExitCode: 1}
			}
			return az.Result{}
		}}
		state, code := opts.ensureResourceGroup(context.Background())
		if code != 0 || state != "absent" {
			t.Fatalf("state=%q code=%d", state, code)
		}
		var found bool
		for _, cmd := range opts.Az.(*az.Fake).Ran() {
			joined := strings.Join(cmd.Args, " ")
			if strings.Contains(joined, "group create") {
				found = true
				for _, want := range []string{"Environment=dev", "BaseName=mw", "Lifecycle=disposable", "DataClass=synthetic"} {
					if !strings.Contains(joined, want) {
						t.Fatalf("create missing tag %q: %s", want, joined)
					}
				}
			}
		}
		if !found {
			t.Fatal("group create not run")
		}
	})

	t.Run("updates existing persistent group tags", func(t *testing.T) {
		opts, _, _ := newProvisionOptions(t)
		opts.Config.Environment = "prod"
		opts.Config.RGName = "rg-mw-prod"
		opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
				return az.Result{Stdout: "Succeeded\n"}
			}
			return az.Result{}
		}}
		if _, code := opts.ensureResourceGroup(context.Background()); code != 0 {
			t.Fatalf("code = %d", code)
		}
		var found bool
		for _, cmd := range opts.Az.(*az.Fake).Ran() {
			joined := strings.Join(cmd.Args, " ")
			if strings.Contains(joined, "group update") {
				found = true
				for _, want := range []string{"tags.Environment=prod", "tags.Lifecycle=persistent", "tags.DataClass=family"} {
					if !strings.Contains(joined, want) {
						t.Fatalf("update missing tag %q: %s", want, joined)
					}
				}
			}
		}
		if !found {
			t.Fatal("group update not run")
		}
	})

	t.Run("deleting group fails", func(t *testing.T) {
		opts, buf, _ := newProvisionOptions(t)
		opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
				return az.Result{Stdout: "Deleting\n"}
			}
			return az.Result{}
		}}
		if _, code := opts.ensureResourceGroup(context.Background()); code != 1 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "still deleting") {
			t.Fatalf("output = %q", buf.String())
		}
	})
}

func TestDeploymentNameReusesCache(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.setDefaults()
	opts.Lookup = func(name string) string {
		if name == "REUSE_DEPLOYMENT" {
			return "1"
		}
		return ""
	}
	if err := os.MkdirAll(opts.Config.CacheDir, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(opts.Config.DeploymentCachePath(), []byte("cached-name"), 0o644); err != nil {
		t.Fatal(err)
	}
	if name := opts.deploymentName(context.Background()); name != "cached-name" {
		t.Fatalf("name = %q", name)
	}
	if captures := opts.Az.(*az.Fake).Captured(); len(captures) != 0 {
		t.Fatalf("captures = %d, want none", len(captures))
	}
}

func TestSharedDeploymentName(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.setDefaults()
	if name := opts.sharedDeploymentName(); name != "mw-shared-20261219-103000" {
		t.Fatalf("name = %q", name)
	}
	opts.Lookup = func(name string) string {
		if name == "REUSE_DEPLOYMENT" {
			return "1"
		}
		return ""
	}
	if err := os.WriteFile(opts.Config.SharedDeploymentCachePath(), []byte("shared-cached"), 0o644); err != nil {
		t.Fatal(err)
	}
	if name := opts.sharedDeploymentName(); name != "shared-cached" {
		t.Fatalf("reused name = %q", name)
	}
}

func TestProvisionShared(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d", len(rec.deployments))
	}
	for _, want := range []string{
		"BASE_NAME=mw", "LOCATION=westeurope", "SHARED_RG_NAME=rg-mw-shared",
		"RG_NAME=rg-mw-dev",
	} {
		if !containsValue(rec.deployments[0].Env, want) {
			t.Fatalf("deployment env missing %q: %v", want, rec.deployments[0].Env)
		}
	}
	if entries := cache.Load(opts.Config.ProvisionCachePath()); !entries["shared"].Success {
		t.Fatalf("cache = %+v", entries)
	}
}

func TestProvisionSharedPassesConfiguredNamesToBicepParams(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	opts.Config = config.FromEnv(opts.Config.Root, map[string]string{
		"BASE_NAME": "myapp", "ENVIRONMENT": "test", "LOCATION": "northeurope", "SUBSCRIPTION_ID": "sub",
	})
	opts.BicepOnly = true
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d", len(rec.deployments))
	}
	for _, want := range []string{
		"BASE_NAME=myapp", "LOCATION=northeurope", "SHARED_RG_NAME=rg-myapp-shared",
	} {
		if !containsValue(rec.deployments[0].Env, want) {
			t.Fatalf("deployment env missing %q: %v", want, rec.deployments[0].Env)
		}
	}
}

func TestProvisionSharedRejectsBlankResourceGroupBeforeMutation(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.SharedRGName = "  "
	if code := ProvisionShared(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if ran := opts.Az.(*az.Fake).Ran(); len(ran) != 0 {
		t.Fatalf("az commands = %d, want none", len(ran))
	}
	if !strings.Contains(buf.String(), "SHARED_RG_NAME must not be empty or whitespace") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionSharedIgnoreCacheStillPassesDerivedEnv(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	fingerprint := cache.InfraFingerprint(opts.Config.Root)
	entries := map[string]cache.Entry{}
	cache.Record(entries, "shared", fingerprint, "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	opts.IgnoreCache = true
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want 1", len(rec.deployments))
	}
	if !containsValue(rec.deployments[0].Env, "SHARED_RG_NAME=rg-mw-shared") {
		t.Fatalf("env = %v", rec.deployments[0].Env)
	}
}

func TestPreflightDoesNotRequireRegistryCredentials(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	if code := Preflight(context.Background(), &opts, "all"); code != 0 {
		t.Fatalf("code = %d, want 0", code)
	}
}

func TestProvisionDatabasesDoesNotRequireRegistrySecret(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	opts.Config.CosmosMode = "serverless"
	opts.SkipVerify = true
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d", len(rec.deployments))
	}
	args := strings.Join(rec.deployments[0].Args, " ")
	if strings.Contains(args, "ghcrToken") {
		t.Fatalf("args = %s", args)
	}
}

func containsValue(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}

func TestProvisionSharedCacheHit(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	fingerprint := cache.InfraFingerprint(opts.Config.Root)
	entries := map[string]cache.Entry{}
	cache.Record(entries, "shared", fingerprint, "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "cache-hit") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestShouldSkipInvalidatesAllEnvironmentCachesWhenResourceGroupMissing(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	}}
	entries := map[string]cache.Entry{}
	for _, unit := range []string{"shared", "env:foundation", "env:databases", "env:eventgrid", "env:functions"} {
		cache.Record(entries, unit, "fp", "")
	}
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if opts.shouldSkip(context.Background(), "env:foundation", "fp") {
		t.Fatal("should not skip when the environment resource group is missing")
	}
	loaded := cache.Load(opts.Config.ProvisionCachePath())
	if _, ok := loaded["shared"]; !ok {
		t.Fatal("shared cache entry must be retained")
	}
	for _, unit := range []string{"env:foundation", "env:databases", "env:eventgrid", "env:functions"} {
		if _, ok := loaded[unit]; ok {
			t.Fatalf("stale environment cache entry %s was not removed", unit)
		}
	}
}

func TestProvisionFoundationClearsStaleDependentCachesBeforeDeploy(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
			return az.Result{ExitCode: 1}
		}
		return provisioningHandler(cmd)
	}}
	opts.Sub = deploy.New(opts.Az, opts.Log)
	opts.Sub.Sleep = func(time.Duration) {}
	opts.Sub.OutputAttempts = 2
	opts.Sub.OutputDelay = 0
	opts.Sub.PollEvery = time.Millisecond
	opts.Sub.Start = func(_ context.Context, cmd az.Command) (deploy.Process, error) {
		rec.deployments = append(rec.deployments, cmd)
		result := provisioningHandler(cmd)
		return &fakeProcess{exitCode: result.ExitCode, stdout: result.Stdout, stderr: result.Stderr}, nil
	}
	entries := map[string]cache.Entry{}
	for _, unit := range []string{"env:databases", "env:eventgrid", "env:functions"} {
		cache.Record(entries, unit, "stale", "")
	}
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionFoundation(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want 1", len(rec.deployments))
	}
	loaded := cache.Load(opts.Config.ProvisionCachePath())
	for _, unit := range []string{"env:databases", "env:eventgrid", "env:functions"} {
		if _, ok := loaded[unit]; ok {
			t.Fatalf("stale dependent cache entry %s survived a real foundation deployment", unit)
		}
	}
}

func TestProvisionEnvPartialDeploymentSkipsPostDeployValidation(t *testing.T) {
	tests := []struct {
		name           string
		deploymentMode string
		only           string
	}{
		{name: "databases deployment mode", deploymentMode: "databases"},
		{name: "foundation only", only: "foundation"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf, _ := newProvisionOptions(t)
			validator := &stubValidator{}
			opts.Validator = validator
			opts.DeploymentMode = tt.deploymentMode
			opts.Only = tt.only
			if code := ProvisionEnv(context.Background(), opts); code != 0 {
				t.Fatalf("code = %d\n%s", code, buf.String())
			}
			if validator.calls != 0 {
				t.Fatalf("validator calls = %d, want 0 for partial deployment", validator.calls)
			}
			if strings.Contains(buf.String(), "Validate deployed resources") {
				t.Fatalf("partial deployment plan included validation phase:\n%s", buf.String())
			}
		})
	}
}

func TestShouldSkipDropsStaleEntry(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group show") {
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	}}
	entries := map[string]cache.Entry{}
	cache.Record(entries, "unit", "fp", "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if opts.shouldSkip(context.Background(), "unit", "fp") {
		t.Fatal("should not skip when the resource group is missing")
	}
	if _, ok := cache.Load(opts.Config.ProvisionCachePath())["unit"]; ok {
		t.Fatal("stale entry not removed")
	}
	if !strings.Contains(buf.String(), "ignoring cache") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionDatabasesPassesCosmosMode(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	opts.Config.CosmosMode = "provisioned"
	opts.Config.CosmosFreeTier = true
	opts.Config.CosmosSharedThroughput = 1000
	opts.Only = "databases"
	opts.SkipVerify = true
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d", len(rec.deployments))
	}
	args := strings.Join(rec.deployments[0].Args, " ")
	for _, want := range []string{"cosmosMode=provisioned", "enableFreeTier=true", "cosmosSharedThroughput=1000"} {
		if !strings.Contains(args, want) {
			t.Fatalf("databases deployment missing %q: %s", want, args)
		}
	}
}

func TestProvisionDatabasesRejectsInvalidCosmosMode(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.CosmosMode = "serverless"
	opts.Config.CosmosFreeTier = true
	if code := ProvisionDatabases(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments should not run: %d", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "requires COSMOS_MODE=provisioned") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionDatabasesWhatIfMissingOutputs(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Action = "what-if"
	if code := ProvisionDatabases(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Missing dependent outputs for what-if") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionEnvOnlyDatabases(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	opts.DeploymentMode = "databases"
	opts.Only = "databases"
	opts.SkipVerify = true
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 2 {
		t.Fatalf("deployments = %d, want foundation + databases", len(rec.deployments))
	}
	for _, cmd := range rec.deployments {
		if !strings.Contains(cmd.String(), "deployment sub create") {
			t.Fatalf("unexpected command: %s", cmd.String())
		}
	}
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("foundation.identityId") != "out-0" {
		t.Fatalf("foundation = %+v", outputs.Foundation)
	}
	if outputs.GetString("databases.postgresServerName") != "" {
		t.Fatalf("databases = %+v, want empty postgresServerName when disabled", outputs.Databases)
	}
	if outputs.GetString("databases.keyVaultUri") != "out-0" {
		t.Fatalf("databases = %+v", outputs.Databases)
	}
	for _, cmd := range opts.Az.(*az.Fake).Captured() {
		if strings.Contains(cmd.String(), "deployment sub show") && strings.Contains(cmd.String(), "postgresServerName") {
			t.Fatalf("disabled database output query requested postgresServerName: %s", cmd.String())
		}
	}
}

func TestProvisionEnvOnlyDatabasesWithPostgresEnabled(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.Config.EnablePostgres = true
	opts.Config.PostgresAdminPassword = "secret"
	t.Setenv("CLIENT_IP", "9.9.9.9")
	opts.DeploymentMode = "databases"
	opts.Only = "databases"
	opts.SkipVerify = true
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("databases.postgresServerName") != "out-3" {
		t.Fatalf("databases = %+v", outputs.Databases)
	}
	found := false
	for _, cmd := range opts.Az.(*az.Fake).Captured() {
		if strings.Contains(cmd.String(), "postgresServerName") && strings.Contains(cmd.String(), "deployment sub show") {
			found = true
		}
	}
	if !found {
		t.Fatalf("enabled database output query did not request postgresServerName")
	}
}

type stubPublisher struct{ calls []string }

func (s *stubPublisher) Functions(_ context.Context, ignoreCache bool) int {
	s.calls = append(s.calls, fmt.Sprintf("functions:%t", ignoreCache))
	return 0
}

func (s *stubPublisher) BFF(_ context.Context, ignoreCache bool) int {
	s.calls = append(s.calls, fmt.Sprintf("bff:%t", ignoreCache))
	return 0
}

func (s *stubPublisher) Web(context.Context) int {
	s.calls = append(s.calls, "web")
	return 0
}

type stubValidator struct{ calls int }

func (s *stubValidator) Resources(context.Context) int {
	s.calls++
	return 0
}

func TestProvisionEnvFullFlowPublishes(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	publisher := &stubPublisher{}
	validator := &stubValidator{}
	opts.Publisher = publisher
	opts.Validator = validator
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 4 {
		t.Fatalf("deployments = %d, want 4\n%s", len(rec.deployments), buf.String())
	}
	var templates []string
	for _, cmd := range rec.deployments {
		templates = append(templates, flagValue(cmd.Args, "--template-file"))
	}
	wantOrder := []string{"foundation.bicep", "databases.bicep", "eventgrid.bicep", "functions.bicep"}
	for i, wantTemplate := range wantOrder {
		if !strings.HasSuffix(templates[i], wantTemplate) {
			t.Fatalf("deployment %d = %s, want template %s (order=%v)", i, templates[i], wantTemplate, templates)
		}
	}
	want := []string{"functions:false", "bff:false", "web"}
	if strings.Join(publisher.calls, ",") != strings.Join(want, ",") {
		t.Fatalf("publisher calls = %v, want %v", publisher.calls, want)
	}
	if validator.calls != 1 {
		t.Fatalf("validator calls = %d", validator.calls)
	}
	outputs, _ := config.LoadOutputs(opts.Config.OutputsPath())
	if outputs.GetString("bff.functionAppFqdn") != "out-4" {
		t.Fatalf("bff outputs = %+v", outputs.BFF)
	}
}

func TestProvisionDatabasesPostgresDisabledByDefaultAndSkipsClientIP(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.EnablePostgres = false
	opts.Config.PostgresAdminPassword = ""
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want 1", len(rec.deployments))
	}
	args := strings.Join(rec.deployments[0].Args, " ")
	if !strings.Contains(args, "enablePostgres=false") {
		t.Fatalf("deployment args missing enablePostgres=false: %s", args)
	}
	for _, cmd := range opts.Az.(*az.Fake).Captured() {
		if cmd.Name == "curl" {
			t.Fatalf("Postgres client IP lookup ran while disabled: %s", cmd.String())
		}
	}
	out := buf.String()
	if strings.Contains(out, "Client IP") {
		t.Fatalf("disabled phase should report skipped client IP operation:\n%s", out)
	}
}

func TestProvisionDatabasesPostgresEnabledRequiresPassword(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.EnablePostgres = true
	opts.Config.PostgresAdminPassword = ""
	if code := ProvisionDatabases(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "POSTGRES_ADMIN_PASSWORD is required when ENABLE_POSTGRES=true") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionDatabasesPostgresEnabledPassesFlagAndClientIP(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.EnablePostgres = true
	opts.Config.PostgresAdminPassword = "secret"
	t.Setenv("CLIENT_IP", "9.9.9.9")
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want 1", len(rec.deployments))
	}
	args := strings.Join(rec.deployments[0].Args, " ")
	for _, want := range []string{"enablePostgres=true", "postgresClientIp=9.9.9.9"} {
		if !strings.Contains(args, want) {
			t.Errorf("deployment args missing %q: %s", want, args)
		}
	}
}

func TestProvisionDatabasesEnabledFailsWithoutClientIPForPublicServer(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.EnablePostgres = true
	opts.Config.PostgresAdminPassword = "secret"
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Name == "curl" {
			return az.Result{Stdout: "not-an-ip\n"}
		}
		return provisioningHandler(cmd)
	}}
	if code := ProvisionDatabases(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "Could not determine a public client IP for Postgres") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionDatabasesRetriesServerIsBusy(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Config.EnablePostgres = true
	opts.Config.PostgresAdminPassword = "secret"
	t.Setenv("CLIENT_IP", "9.9.9.9")
	attempts := 0
	var sleeps []time.Duration
	opts.Sleep = func(delay time.Duration) { sleeps = append(sleeps, delay) }
	opts.Sub.Start = func(_ context.Context, cmd az.Command) (deploy.Process, error) {
		attempts++
		if attempts == 1 {
			return &fakeProcess{exitCode: 1, stderr: `ERROR: {"code":"ServerIsBusy","message":"Cannot complete operation while server 'pg-mw-dev' is busy processing another operation."}`}, nil
		}
		result := provisioningHandler(cmd)
		return &fakeProcess{exitCode: result.ExitCode, stdout: result.Stdout, stderr: result.Stderr}, nil
	}
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if attempts != 2 || len(sleeps) != 1 || !strings.Contains(buf.String(), "transient PostgreSQL busy failure") {
		t.Fatalf("attempts=%d sleeps=%v output=%s", attempts, sleeps, buf.String())
	}
}

func TestProvisionFunctionsCacheHitStillPublishes(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	publisher := &stubPublisher{}
	opts.Publisher = publisher
	outputs := &config.Outputs{}
	outputs.SetUnit("eventgrid", map[string]any{"eventGridDomainEndpoint": "ep"})
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	entries := map[string]cache.Entry{}
	cache.Record(entries, "env:functions", opts.functionsFingerprint(outputs), "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want cached Bicep skipped", len(rec.deployments))
	}
	if got := strings.Join(publisher.calls, ","); got != "functions:false,bff:false,web" {
		t.Fatalf("publisher calls = %q, want functions, BFF and web publish on cache hit", got)
	}
}

func TestProvisionEnvCacheHitRefreshesOutputs(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	stale := &config.Outputs{
		Foundation: map[string]any{"identityId": "stale-id", "messagingQueueNamesCsv": strings.Join(MessagingQueues, ",")},
	}
	if err := stale.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	// Derive the fingerprints from the same provisioned outputs the phases
	// would have written, using the fake deployment responses.
	if code := opts.saveFoundationOutputs(context.Background(), "mw-d-seed-foundation", false); code != 0 {
		t.Fatalf("seed foundation outputs code = %d", code)
	}
	databasesFP := opts.databasesFingerprint(opts.loadOutputs())
	eventGridFP := opts.eventGridFingerprint(opts.loadOutputs())
	if code := opts.saveDatabasesOutputs(context.Background(), "mw-d-seed-databases", false); code != 0 {
		t.Fatalf("seed database outputs code = %d", code)
	}
	if code := opts.saveEventGridOutputs(context.Background(), "mw-d-seed-eventgrid", false); code != 0 {
		t.Fatalf("seed eventgrid outputs code = %d", code)
	}
	functionsFP := opts.functionsFingerprint(opts.loadOutputs())
	entries := map[string]cache.Entry{}
	for _, unit := range []struct {
		name string
		fp   string
	}{
		{"env:foundation", opts.foundationFingerprint(false, false, false)},
		{"env:databases", databasesFP},
		{"env:eventgrid", eventGridFP},
		{"env:functions", functionsFP},
	} {
		cache.Record(entries, unit.name, unit.fp, "")
	}
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	opts.BicepOnly = true
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("foundation.identityId") != "out-0" {
		t.Fatalf("foundation = %+v", outputs.Foundation)
	}
	if outputs.GetString("functions.functionAppFqdn") != "out-1" {
		t.Fatalf("functions = %+v", outputs.Functions)
	}
	if outputs.GetString("functions.webAppUrl") != "out-2" {
		t.Fatalf("functions = %+v", outputs.Functions)
	}
}

func TestProvisionFoundationConditionalNetworkFlags(t *testing.T) {
	tests := []struct {
		name string
		env  map[string]string
		want []string
	}{
		{
			name: "defaults disabled",
			env:  map[string]string{},
			want: []string{"enablePostgres=false", "enablePostgresPrivateEndpoint=false", "enableKeyVaultPrivateEndpoint=false"},
		},
		{
			name: "enabled",
			env: map[string]string{
				"ENABLE_POSTGRES":                  "true",
				"ENABLE_POSTGRES_PRIVATE_ENDPOINT": "true",
				"ENABLE_KEYVAULT_PRIVATE_ENDPOINT": "true",
			},
			want: []string{"enablePostgres=true", "enablePostgresPrivateEndpoint=true", "enableKeyVaultPrivateEndpoint=true"},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _, rec := newProvisionOptions(t)
			if tt.name == "enabled" {
				opts.Config.Environment = "staging"
				opts.Config.RGName = "rg-mw-staging"
			}
			opts.Lookup = func(name string) string { return tt.env[name] }
			opts.SkipVerify = true
			if code := ProvisionFoundation(context.Background(), opts); code != 0 {
				t.Fatalf("code = %d", code)
			}
			if len(rec.deployments) != 1 {
				t.Fatalf("deployments = %d, want 1", len(rec.deployments))
			}
			args := strings.Join(rec.deployments[0].Args, " ")
			for _, want := range tt.want {
				if !strings.Contains(args, want) {
					t.Errorf("foundation args missing %q: %s", want, args)
				}
			}
		})
	}
}

func TestProvisionFoundationRejectsPostgresPrivateEndpointWithoutPostgres(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Lookup = func(name string) string {
		if name == "ENABLE_POSTGRES_PRIVATE_ENDPOINT" {
			return "true"
		}
		return ""
	}
	if code := ProvisionFoundation(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "requires ENABLE_POSTGRES=true") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionFoundationCacheIncludesConditionalNetworkFlags(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	fake := opts.Az.(*az.Fake)
	fake.Handler = func(cmd az.Command) az.Result {
		result := provisioningHandler(cmd)
		if strings.Contains(strings.Join(cmd.Args, " "), "deployment sub list") {
			result.Stdout = strings.ReplaceAll(result.Stdout, `"env":"dev"`, `"env":"staging"`)
		}
		return result
	}
	opts.SkipVerify = true
	env := map[string]string{"ENABLE_POSTGRES": "false"}
	opts.Lookup = func(name string) string { return env[name] }
	if code := ProvisionFoundation(context.Background(), opts); code != 0 {
		t.Fatalf("first code = %d", code)
	}
	if code := ProvisionFoundation(context.Background(), opts); code != 0 {
		t.Fatalf("second code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments after same flags = %d, want cache hit", len(rec.deployments))
	}
	env["ENABLE_POSTGRES"] = "true"
	env["ENABLE_POSTGRES_PRIVATE_ENDPOINT"] = "true"
	if code := ProvisionFoundation(context.Background(), opts); code != 0 {
		t.Fatalf("third code = %d", code)
	}
	if len(rec.deployments) != 2 {
		t.Fatalf("deployments after flag change = %d, want redeploy", len(rec.deployments))
	}
}

func TestProvisionFunctionsCacheHitWithoutMatchingDeploymentRedeploys(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "deployment sub list") {
			return az.Result{}
		}
		return provisioningHandler(cmd)
	}}
	opts.Sub = deploy.New(opts.Az, opts.Log)
	opts.Sub.Sleep = func(time.Duration) {}
	opts.Sub.OutputAttempts = 2
	opts.Sub.OutputDelay = 0
	opts.Sub.PollEvery = time.Millisecond
	opts.Sub.Start = func(_ context.Context, cmd az.Command) (deploy.Process, error) {
		rec.deployments = append(rec.deployments, cmd)
		result := provisioningHandler(cmd)
		return &fakeProcess{exitCode: result.ExitCode, stdout: result.Stdout, stderr: result.Stderr}, nil
	}
	fp := opts.functionsFingerprint(&config.Outputs{})
	entries := map[string]cache.Entry{}
	cache.Record(entries, "env:functions", fp, "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want one fallback deployment", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "no matching deployment") {
		t.Fatalf("output = %q", buf.String())
	}
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("functions.functionAppFqdn") != "out-1" {
		t.Fatalf("functions = %+v", outputs.Functions)
	}
}

func TestProvisionEnvBicepOnlySkipsPublish(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	publisher := &stubPublisher{}
	opts.Publisher = publisher
	opts.BicepOnly = true
	opts.SkipVerify = true
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(publisher.calls) != 0 {
		t.Fatalf("publisher calls = %v", publisher.calls)
	}
}

func TestValidateEnvArgs(t *testing.T) {
	tests := []struct {
		name           string
		action         string
		deploymentMode string
		only           string
		bicepOnly      bool
		want           int
	}{
		{"valid", "create", "all", "", false, 0},
		{"invalid action", "destroy", "all", "", false, 1},
		{"invalid mode", "create", "nope", "", false, 1},
		{"invalid only", "create", "all", "nope", false, 1},
		{"what-if with bicep-only", "what-if", "all", "", true, 1},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _, _ := newProvisionOptions(t)
			opts.Action = tt.action
			opts.DeploymentMode = tt.deploymentMode
			opts.Only = tt.only
			opts.BicepOnly = tt.bicepOnly
			if code := validateEnvArgs(opts); code != tt.want {
				t.Fatalf("code = %d, want %d", code, tt.want)
			}
		})
	}
}

func TestProvisionAllAbortsWhenSharedFails(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Log.SetVerbose(true)
	opts.Sub.Start = func(_ context.Context, cmd az.Command) (deploy.Process, error) {
		rec.deployments = append(rec.deployments, cmd)
		return &fakeProcess{exitCode: 1, stderr: "failed"}, nil
	}
	if code := ProvisionAll(context.Background(), opts); code == 0 {
		t.Fatal("expected failure")
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want only shared", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "aborting before environment deployment") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionEnvRejectsBlankResourceGroupBeforeMutation(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.RGName = "\t"
	if code := ProvisionEnv(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if ran := opts.Az.(*az.Fake).Ran(); len(ran) != 0 {
		t.Fatalf("az commands = %d, want none", len(ran))
	}
	if !strings.Contains(buf.String(), "RG_NAME must not be empty or whitespace") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionAllRejectsMissingBaseNameBeforeMutation(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.BaseName = ""
	if code := ProvisionAll(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if ran := opts.Az.(*az.Fake).Ran(); len(ran) != 0 {
		t.Fatalf("az commands = %d, want none", len(ran))
	}
	if !strings.Contains(buf.String(), "BASE_NAME is not set") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionEnvRunsWithDryRun(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.Log.SetDryRun(true)
	opts.BicepOnly = true
	opts.SkipVerify = true
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
}

func TestReportFailure(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	reportFailure(opts, 7, []string{"step-a"}, "step-b")
	out := buf.String()
	for _, want := range []string{"exit code: 7", "Failed step: step-b", "step-a"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	reportFailure(opts, 1, nil, "step")
	if !strings.Contains(buf.String(), "No steps completed successfully") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionSharedWhatIf(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.Action = "what-if"
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "What-if analysis completed") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionSharedBicepOnly(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.BicepOnly = true
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Stopping due to --bicep-only") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestProvisionEnvWhatIf(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Action = "what-if"
	outputs := &config.Outputs{}
	outputs.SetUnit("foundation", map[string]any{
		"identityPrincipalId": "p", "identityId": "i", "identityClientId": "c",
		"storageAccountName": "s", "deploymentContainerName": "d",
		"bffDeploymentContainerName": "bd", "appInsightsConnectionString": "a",
		"storageAccountId": "sid", "dlqContainerName": "dlq",
		"monitorCustomerId": "mc", "monitorWorkspaceId": "mw", "monitorApiVersion": "ma",
		"privateEndpointsSubnetId": "pe-subnet", "cosmosPrivateDnsZoneId": "cosmos-dns",
		"postgresPrivateDnsZoneId": "pg-dns", "keyVaultPrivateDnsZoneId": "kv-dns",
		"coreFunctionsSubnetId": "fn-subnet", "bffFunctionsSubnetId": "bff-subnet",
		"serviceBusPrivateDnsZoneId": "sb-dns", "containerAppsSubnetId": "aca-subnet",
		"messagingQueueNamesCsv": strings.Join(MessagingQueues, ","),
	})
	outputs.SetUnit("databases", map[string]any{
		"cosmosAccountEndpoint": "e", "cosmosDatabaseName": "db",
		"keyVaultUri": "kv", "postgresServerName": "pg",
	})
	outputs.SetUnit("eventgrid", map[string]any{"eventGridDomainName": "evg", "eventGridDomainEndpoint": "ep"})
	outputs.SetUnit("functions", map[string]any{"functionAppName": "fn", "functionAppFqdn": "f"})
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d output=%s", code, buf.String())
	}
	if len(rec.deployments) != 4 {
		t.Fatalf("deployments = %d, want 4", len(rec.deployments))
	}
	for _, cmd := range rec.deployments {
		if !strings.Contains(cmd.String(), "what-if") {
			t.Fatalf("expected a what-if deployment: %s", cmd.String())
		}
	}
}

func TestProvisionAllSucceeds(t *testing.T) {
	opts, _, rec := newProvisionOptions(t)
	opts.Publisher = &stubPublisher{}
	opts.SkipVerify = true
	if code := ProvisionAll(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if len(rec.deployments) != 5 {
		t.Fatalf("deployments = %d, want shared + 4 env", len(rec.deployments))
	}
}

func TestShouldSkipHonoursIgnoreEnv(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	entries := map[string]cache.Entry{}
	cache.Record(entries, "unit", "fp", "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	t.Setenv("IGNORE_PROVISION_CACHE", "true")
	if opts.shouldSkip(context.Background(), "unit", "fp") {
		t.Fatal("IGNORE_PROVISION_CACHE should bypass the cache")
	}
}

func TestRecordSuccessDryRun(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.Log.SetDryRun(true)
	opts.recordSuccess("unit", "fp")
	if len(cache.Load(opts.Config.ProvisionCachePath())) != 0 {
		t.Fatal("dry run should not write the cache")
	}
}

func TestPostgresKeyName(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	if got := opts.postgresKeyName(); got != "postgres" {
		t.Fatalf("default = %q", got)
	}
	opts.Lookup = func(name string) string {
		if name == "POSTGRES_KEY_NAME" {
			return "custom"
		}
		return ""
	}
	if got := opts.postgresKeyName(); got != "custom" {
		t.Fatalf("override = %q", got)
	}
}

func TestGrantKVWriteAccess(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.Lookup = func(name string) string {
		if name == "DEPLOYMENT_SP_OBJECT_ID" {
			return "sp-oid"
		}
		return ""
	}
	opts.grantKVWriteAccess(context.Background(), "/subscriptions/s/resourceGroups/rg")
	creates := 0
	var sp, user bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 1 && cmd.Args[0] == "role" && cmd.Args[1] == "assignment" {
			creates++
			joined := strings.Join(cmd.Args, " ")
			sp = sp || strings.Contains(joined, "sp-oid")
			user = user || strings.Contains(joined, "user-oid")
		}
	}
	if creates != 2 || !sp || !user {
		t.Fatalf("creates=%d sp=%t user=%t", creates, sp, user)
	}
}

func TestCurlClientIP(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	t.Setenv("CLIENT_IP", "9.9.9.9")
	if got := opts.curlClientIP(context.Background()); got != "9.9.9.9" {
		t.Fatalf("got = %q", got)
	}
	t.Setenv("CLIENT_IP", "")
	if got := opts.curlClientIP(context.Background()); got != "1.2.3.4" {
		t.Fatalf("got = %q", got)
	}
}

func TestSaveFoundationOutputsAllowsEmptyOptionalNetworkOutputs(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	calls := 0
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		command := strings.Join(cmd.Args, " ")
		if !strings.Contains(command, "deployment sub show") || !strings.Contains(command, "properties.outputs") {
			return provisioningHandler(cmd)
		}
		calls++
		names := queryOutputNames(flagValue(cmd.Args, "--query"))
		values := make([]string, len(names))
		for i, name := range names {
			switch name {
			case "postgresPrivateDnsZoneId", "keyVaultPrivateDnsZoneId":
				values[i] = ""
			case "messagingQueueNamesCsv":
				values[i] = strings.Join(MessagingQueues, ",")
			default:
				values[i] = fmt.Sprintf("value-%d", i)
			}
		}
		// Azure CLI prints array query values line-by-line; trailing empty
		// optional outputs produce trailing empty lines.
		return az.Result{Stdout: strings.Join(values, "\n") + "\n"}
	}}
	opts.Az = fake
	opts.Sub = deploy.New(fake, opts.Log)
	opts.Sub.Sleep = func(time.Duration) {}
	opts.Sub.OutputAttempts = 2
	opts.Sub.OutputDelay = 0
	if code := opts.saveFoundationOutputs(context.Background(), "mw-d-test-foundation", false); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if calls != 2 {
		t.Fatalf("output queries = %d, want 2 without retries\n%s", calls, buf.String())
	}
	if strings.Contains(buf.String(), "outputs not yet available") {
		t.Fatalf("unexpected output retry:\n%s", buf.String())
	}
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("foundation.vnetId") == "" || outputs.GetString("foundation.vnetName") == "" {
		t.Fatalf("required foundation network outputs missing: %+v", outputs.Foundation)
	}
	if _, ok := outputs.Foundation["postgresPrivateDnsZoneId"]; !ok {
		t.Fatalf("optional postgres DNS output absent: %+v", outputs.Foundation)
	}
	if _, ok := outputs.Foundation["keyVaultPrivateDnsZoneId"]; !ok {
		t.Fatalf("optional Key Vault DNS output absent: %+v", outputs.Foundation)
	}
	if outputs.GetString("foundation.postgresPrivateDnsZoneId") != "" ||
		outputs.GetString("foundation.keyVaultPrivateDnsZoneId") != "" {
		t.Fatalf("optional empty DNS outputs should stay empty: %+v", outputs.Foundation)
	}
}

func TestSplitFieldsPadsMissing(t *testing.T) {
	fields := splitFields("a\tb", 4)
	if len(fields) != 4 || fields[0] != "a" || fields[1] != "b" || fields[2] != "" {
		t.Fatalf("fields = %v", fields)
	}
}

func TestCurlClientIPRejectsInvalid(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	t.Setenv("CLIENT_IP", "")
	opts.Az = &az.Fake{Handler: func(az.Command) az.Result { return az.Result{Stdout: "<html>error</html>\n"} }}
	if got := opts.curlClientIP(context.Background()); got != "" {
		t.Fatalf("got = %q", got)
	}
	if !strings.Contains(buf.String(), "valid client IP") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestLoadOutputsPreservesCorruptFile(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	path := opts.Config.OutputsPath()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("{not json"), 0o644); err != nil {
		t.Fatal(err)
	}
	outputs := opts.loadOutputs()
	if len(outputs.Foundation) != 0 {
		t.Fatalf("outputs = %+v", outputs)
	}
	if _, err := os.Stat(path); !os.IsNotExist(err) {
		t.Fatal("the corrupt file should have been moved aside")
	}
	matches, _ := filepath.Glob(path + ".corrupt-*")
	if len(matches) != 1 {
		t.Fatalf("backup files = %v", matches)
	}
}

func eventGridTestOutputs(t *testing.T, opts Options, queueCSV string) {
	t.Helper()
	outputs := &config.Outputs{}
	outputs.SetUnit("foundation", map[string]any{
		"identityPrincipalId":    "p",
		"identityId":             "i",
		"identityClientId":       "c",
		"storageAccountName":     "st",
		"storageAccountId":       "sid",
		"dlqContainerName":       "eventgrid-dlq",
		"messagingQueueNamesCsv": queueCSV,
	})
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
}

func TestProvisionEventGridUsesQueueRoutingWithoutFunctionKeys(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	eventGridTestOutputs(t, opts, strings.Join(MessagingQueues, ","))
	if code := ProvisionEventGrid(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d output=%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want 1", len(rec.deployments))
	}
	args := strings.Join(rec.deployments[0].Args, " ")
	for _, want := range []string{
		"template-file " + filepath.Join(opts.Config.Root, "infra", "eventgrid.bicep"),
		"identityPrincipalId=p", "storageAccountId=sid", "storageAccountName=st", "dlqContainerName=eventgrid-dlq",
	} {
		if !strings.Contains(args, want) {
			t.Errorf("eventgrid deployment missing %q: %s", want, args)
		}
	}
	for _, forbidden := range []string{"functionKey", "functionHandlerBaseUrl", "functionAppName", "functionapp keys"} {
		if strings.Contains(args, forbidden) {
			t.Errorf("eventgrid deployment must not contain %q: %s", forbidden, args)
		}
		for _, cmd := range opts.Az.(*az.Fake).Captured() {
			if strings.Contains(cmd.String(), forbidden) {
				t.Errorf("captured command must not contain %q: %s", forbidden, cmd.String())
			}
		}
		for _, cmd := range opts.Az.(*az.Fake).Ran() {
			if strings.Contains(cmd.String(), forbidden) {
				t.Errorf("run command must not contain %q: %s", forbidden, cmd.String())
			}
		}
	}
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := cmd.String()
		if strings.Contains(joined, "functionapp config appsettings") {
			t.Errorf("eventgrid provisioning must not patch app settings: %s", joined)
		}
	}
}

func TestProvisionEventGridRejectsMissingStorageQueue(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	missing := strings.Join(MessagingQueues[:len(MessagingQueues)-1], ",")
	eventGridTestOutputs(t, opts, missing)
	if code := ProvisionEventGrid(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), "alias-updated") {
		t.Fatalf("missing queue not reported: %s", buf.String())
	}
}

func TestProvisionEventGridRetriesTransientRbacPropagationFailure(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	eventGridTestOutputs(t, opts, strings.Join(MessagingQueues, ","))
	attempts := 0
	opts.Sub.Start = func(_ context.Context, cmd az.Command) (deploy.Process, error) {
		attempts++
		if attempts == 1 {
			return &fakeProcess{exitCode: 1, stderr: "ERROR: AuthorizationFailed: principal does not have authorization to perform action"}, nil
		}
		result := provisioningHandler(cmd)
		return &fakeProcess{exitCode: result.ExitCode, stdout: result.Stdout, stderr: result.Stderr}, nil
	}
	var sleeps []time.Duration
	opts.Sleep = func(d time.Duration) { sleeps = append(sleeps, d) }
	if code := ProvisionEventGrid(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d, want 0", code)
	}
	if attempts != 2 || len(sleeps) != 1 {
		t.Fatalf("attempts=%d sleeps=%v, want 2/1", attempts, sleeps)
	}
}

func TestProvisionEventGridDoesNotRetryPermanentFailure(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	eventGridTestOutputs(t, opts, strings.Join(MessagingQueues, ","))
	attempts := 0
	opts.Sub.Start = func(_ context.Context, _ az.Command) (deploy.Process, error) {
		attempts++
		return &fakeProcess{exitCode: 1, stderr: "ERROR: InvalidTemplate: malformed route definition"}, nil
	}
	var sleeps []time.Duration
	opts.Sleep = func(d time.Duration) { sleeps = append(sleeps, d) }
	if code := ProvisionEventGrid(context.Background(), opts); code == 0 {
		t.Fatal("permanent failure must fail")
	}
	if attempts != 1 || len(sleeps) != 0 {
		t.Fatalf("attempts=%d sleeps=%v, want 1/0", attempts, sleeps)
	}
}

func TestSignedInPrincipalObjectID(t *testing.T) {
	cases := []struct {
		name      string
		ci        string
		ghActions string
		handler   func(cmd az.Command) az.Result
		want      string
		wantCalls bool
	}{
		{
			name:      "success",
			ci:        "",
			ghActions: "",
			handler: func(cmd az.Command) az.Result {
				return az.Result{Stdout: "signed-in-oid\n"}
			},
			want:      "signed-in-oid",
			wantCalls: true,
		},
		{
			name:      "nonzero exit with stdout",
			ci:        "",
			ghActions: "",
			handler: func(cmd az.Command) az.Result {
				return az.Result{ExitCode: 1, Stdout: "ignored\n"}
			},
			want:      "",
			wantCalls: true,
		},
		{
			name:      "ci set",
			ci:        "true",
			ghActions: "",
			handler: func(cmd az.Command) az.Result {
				return az.Result{Stdout: "should-not-run\n"}
			},
			want:      "",
			wantCalls: false,
		},
		{
			name:      "github actions set",
			ci:        "",
			ghActions: "true",
			handler: func(cmd az.Command) az.Result {
				return az.Result{Stdout: "should-not-run\n"}
			},
			want:      "",
			wantCalls: false,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("CI", tc.ci)
			t.Setenv("GITHUB_ACTIONS", tc.ghActions)
			opts, _, _ := newProvisionOptions(t)
			fake := &az.Fake{Handler: tc.handler}
			opts.Az = fake
			if got := opts.signedInPrincipalObjectID(); got != tc.want {
				t.Fatalf("got %q, want %q", got, tc.want)
			}
			if tc.wantCalls != (len(fake.Captured()) > 0) {
				t.Fatalf("cli calls = %d, wantCalls=%v", len(fake.Captured()), tc.wantCalls)
			}
		})
	}
}

func TestDatabasesDeploymentArgsIncludesSignedInPrincipal(t *testing.T) {
	t.Setenv("CI", "")
	t.Setenv("GITHUB_ACTIONS", "")
	opts, _, _ := newProvisionOptions(t)
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "ad signed-in-user") {
			return az.Result{Stdout: "signed-in-oid\n"}
		}
		return az.Result{}
	}}
	outputs := &config.Outputs{}
	saveTestOutputs(t, opts, nil, map[string]any{"identityPrincipalId": "principal"}, nil)
	args := opts.databasesDeploymentArgs("dep", outputs, "principal", "1.2.3.4")
	if got := paramFromArgs(args, "signedInPrincipalObjectId"); got != "signed-in-oid" {
		t.Fatalf("got %q", got)
	}
}
