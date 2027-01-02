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
	case cmd.Name == "curl":
		return az.Result{Stdout: "1.2.3.4\n"}
	case strings.Contains(joined, "account show"):
		return az.Result{Stdout: "sub-id\n"}
	case strings.Contains(joined, "account set"):
		return az.Result{}
	case strings.Contains(joined, "group show"):
		return az.Result{Stdout: "Succeeded\n"}
	case strings.Contains(joined, "group create"), strings.Contains(joined, "group update"):
		return az.Result{}
	case strings.Contains(joined, "ad signed-in-user"):
		return az.Result{Stdout: "user-oid\n"}
	case strings.Contains(joined, "functionapp cors show"):
		return az.Result{Stdout: `{"allowedOrigins":[],"supportCredentials":false}`}
	case strings.Contains(joined, "functionapp cors"):
		return az.Result{}
	case strings.Contains(joined, "blob-service-properties cors-rule list"):
		return az.Result{Stdout: "[]"}
	case strings.Contains(joined, "blob-service-properties cors-rule"):
		return az.Result{}
	case strings.Contains(joined, "role assignment"):
		return az.Result{}
	case strings.Contains(joined, "deployment sub list"):
		return az.Result{Stdout: `[
			{"name":"mw-shared-20261219-103000","base":"mw","env":""},
			{"name":"mw-d-latest-foundation","base":"mw","env":"dev"},
			{"name":"mw-d-latest-databases","base":"mw","env":"dev"},
			{"name":"mw-d-latest-functions","base":"mw","env":"dev"}
		]`}
	case strings.Contains(joined, "deployment sub show") && strings.Contains(joined, "properties.provisioningState"):
		return az.Result{Stdout: "Succeeded\n"}
	case strings.Contains(joined, "deployment sub show") && strings.Contains(joined, "--query"):
		names := queryOutputNames(flagValue(cmd.Args, "--query"))
		fields := make([]string, len(names))
		for i, name := range names {
			switch name {
			case "webAppUrl":
				fields[i] = "https://web-mw-dev.azurestaticapps.net/"
			case "bffFunctionAppFqdn":
				fields[i] = "bff-mw-dev.azurewebsites.net"
			case "bffFunctionAppName":
				fields[i] = "bff-mw-dev"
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
	t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "https://tenant.ciamlogin.com/tenant/v2.0")
	t.Setenv("ENTRA_API_CLIENT_ID", "api-client")
	t.Setenv("ENTRA_SPA_CLIENT_ID", "spa-client")
	t.Setenv("MEMORYWELL_OIDC_SCOPES", "")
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
		Config: cfg, Log: logger, Az: fake, Sub: sub,
		Sleep: func(time.Duration) {}, Now: fixedNow, Lookup: os.Getenv,
	}
	opts.SkipPreflight = true
	return opts, buf, rec
}

func saveTestOutputs(t *testing.T, opts Options, foundation, databases map[string]any) {
	t.Helper()
	outputs := &config.Outputs{Foundation: foundation, Databases: databases}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
}

func paramFromArgs(args []string, key string) string {
	prefix := key + "="
	for _, arg := range args {
		if strings.HasPrefix(arg, prefix) {
			return strings.TrimPrefix(arg, prefix)
		}
	}
	return ""
}

type stubPublisher struct{ calls []string }

func (s *stubPublisher) Functions(_ context.Context, _ bool) int {
	s.calls = append(s.calls, "functions")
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

func TestPreflight(t *testing.T) {
	tests := []struct {
		name    string
		mutate  func(*Options)
		want    int
		wantMsg string
	}{
		{name: "missing base", mutate: func(o *Options) { o.Config.BaseName = "" }, want: 1, wantMsg: "BASE_NAME is not set"},
		{name: "missing subscription", mutate: func(o *Options) { o.Config.SubscriptionID = "" }, want: 1, wantMsg: "SUBSCRIPTION_ID is not set"},
		{name: "missing az", mutate: func(o *Options) { o.LookPath = func(string) bool { return false } }, want: 1, wantMsg: "Required tool not found"},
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

func TestProvisionEnvFullFlowUsesSingleBFFAndNoWorkersOrMessaging(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	publisher := &stubPublisher{}
	validator := &stubValidator{}
	opts.Publisher = publisher
	opts.Validator = validator
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 3 {
		t.Fatalf("deployments = %d, want 3 (foundation, databases, functions/BFF)\n%s", len(rec.deployments), buf.String())
	}
	var templates []string
	for _, cmd := range rec.deployments {
		templates = append(templates, filepath.Base(flagValue(cmd.Args, "--template-file")))
	}
	wantOrder := []string{"foundation.bicep", "databases.bicep", "functions.bicep"}
	for i, want := range wantOrder {
		if templates[i] != want {
			t.Fatalf("deployment %d = %s, want %s (order=%v)", i, templates[i], want, templates)
		}
	}
	if strings.Join(publisher.calls, ",") != "bff:false,web" {
		t.Fatalf("publisher calls = %v", publisher.calls)
	}
	if validator.calls != 1 {
		t.Fatalf("validator calls = %d", validator.calls)
	}
	outputs, _ := config.LoadOutputs(opts.Config.OutputsPath())
	if outputs.GetString("bff.functionAppName") == "" || outputs.GetString("functions.webAppUrl") == "" {
		t.Fatalf("outputs = %+v", outputs)
	}
}

func TestProvisionDatabasesPassesCosmosConfigWithoutPostgresArgs(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d", len(rec.deployments))
	}
	args := strings.Join(rec.deployments[0].Args, " ")
	for _, forbidden := range []string{"enablePostgres", "postgresKeyName", "postgresClientIp", "postgresAdministratorPassword", "postgresPrivateDnsZoneId"} {
		if strings.Contains(args, forbidden) {
			t.Errorf("databases args still contain %q: %s", forbidden, args)
		}
	}
	if !strings.Contains(args, "cosmosMode=serverless") {
		t.Errorf("databases args missing cosmosMode: %s", args)
	}
	for _, cmd := range opts.Az.(*az.Fake).Captured() {
		if cmd.Name == "curl" {
			t.Fatalf("unexpected client IP lookup: %s", cmd.String())
		}
	}
}

func TestProvisionFunctionsPassesEntraSettingsAndSingleSubnet(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	opts.Config.VaultName = "kv-mw-staging"
	opts.BicepOnly = true
	env := map[string]string{
		"ENTRA_EXTERNAL_ID_ISSUER":       "https://tenant.ciamlogin.com/t/v2.0",
		"ENTRA_API_CLIENT_ID":            "api-client",
		"ENTRA_DISCOVERY_URL":            "https://tenant.ciamlogin.com/t/v2.0/.well-known/openid-configuration",
		"MCP_RESOURCE_URL":               "https://bff.example/api/mcp",
		"MCP_AUTHORIZATION_SERVERS":      "https://tenant.ciamlogin.com/t/v2.0",
		"INTEGRATION_ALLOWED_SCOPES":     "memory.read,media.read",
		"INTEGRATION_ALLOWED_CLIENT_IDS": "mcp-client-a,mcp-client-b",
		"CORS_ALLOWED_ORIGINS":           "https://web.example",
	}
	opts.Lookup = func(name string) string { return env[name] }
	saveTestOutputs(t, opts,
		map[string]any{
			"identityId": "id", "identityClientId": "client",
			"storageAccountName": "st", "bffDeploymentContainerName": "bff-deploy",
			"appInsightsConnectionString": "conn", "bffFunctionsSubnetId": "/subnet/bff",
		},
		map[string]any{"cosmosAccountEndpoint": "https://cosmos/", "cosmosDatabaseName": "mw"},
	)
	if code := ProvisionFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d", len(rec.deployments))
	}
	args := rec.deployments[0].Args
	if paramFromArgs(args, "bffFunctionsSubnetId") != "/subnet/bff" {
		t.Fatalf("bffFunctionsSubnetId = %q", paramFromArgs(args, "bffFunctionsSubnetId"))
	}
	if strings.Contains(strings.Join(args, " "), "coreFunctionsSubnetId") || strings.Contains(strings.Join(args, " "), "eventGridDomainEndpoint") {
		t.Fatalf("obsolete parameters passed: %v", args)
	}
	if paramFromArgs(args, "swaSku") != "Free" {
		t.Fatalf("swaSku = %q, want Free", paramFromArgs(args, "swaSku"))
	}
	if paramFromArgs(args, "entraIssuer") != env["ENTRA_EXTERNAL_ID_ISSUER"] ||
		paramFromArgs(args, "entraApiClientId") != env["ENTRA_API_CLIENT_ID"] ||
		paramFromArgs(args, "entraDiscoveryUrl") != env["ENTRA_DISCOVERY_URL"] ||
		paramFromArgs(args, "mcpResourceUrl") != env["MCP_RESOURCE_URL"] ||
		paramFromArgs(args, "mcpAuthorizationServers") != env["MCP_AUTHORIZATION_SERVERS"] ||
		paramFromArgs(args, "integrationAllowedScopes") != env["INTEGRATION_ALLOWED_SCOPES"] ||
		paramFromArgs(args, "integrationAllowedClientIds") != env["INTEGRATION_ALLOWED_CLIENT_IDS"] ||
		paramFromArgs(args, "corsAllowedOrigins") != env["CORS_ALLOWED_ORIGINS"] {
		t.Fatalf("entra/integration settings not passed: %v", args)
	}
}

func TestFunctionsFingerprintTracksDeploymentConfiguration(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	env := map[string]string{}
	opts.Lookup = func(name string) string { return env[name] }
	saveTestOutputs(t, opts, map[string]any{
		"identityId": "id", "identityClientId": "client",
		"storageAccountName": "st", "bffDeploymentContainerName": "bff-deploy",
		"appInsightsConnectionString": "conn", "bffFunctionsSubnetId": "",
	}, map[string]any{"cosmosAccountEndpoint": "https://cosmos/", "cosmosDatabaseName": "mw"})
	base := opts.functionsFingerprint(opts.loadOutputs())
	for _, input := range []struct {
		name  string
		value string
	}{
		{"SWA_SKU", "Standard"},
		{"CORS_ALLOWED_ORIGINS", "https://web.example"},
		{"ENTRA_EXTERNAL_ID_ISSUER", "https://tenant.ciamlogin.com/t/v2.0"},
		{"ENTRA_API_CLIENT_ID", "api-client"},
		{"ENTRA_TENANT_ID", "tenant"},
		{"ENTRA_JWKS_URI", "https://tenant.ciamlogin.com/t/keys"},
		{"ENTRA_DISCOVERY_URL", "https://tenant.ciamlogin.com/t/.well-known/openid-configuration"},
		{"MCP_RESOURCE_URL", "https://bff.example/api/mcp"},
		{"MCP_AUTHORIZATION_SERVERS", "https://tenant.ciamlogin.com/t/v2.0"},
		{"INTEGRATION_ALLOWED_SCOPES", "memory.read"},
		{"INTEGRATION_ALLOWED_CLIENT_IDS", "client-a"},
	} {
		env = map[string]string{input.name: input.value}
		if got := opts.functionsFingerprint(opts.loadOutputs()); got == base {
			t.Errorf("functions fingerprint did not change for %s", input.name)
		}
	}
}

func TestProvisionStagingFailsClosedOnMissingNetworkOutputs(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	opts.Config.VaultName = "kv-mw-staging"
	opts.Lookup = func(string) string { return "" }
	saveTestOutputs(t, opts, map[string]any{"identityPrincipalId": "principal"}, nil)
	if code := ProvisionDatabases(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), paramPrivateEndpointsSubnetID) {
		t.Fatalf("error missing subnet path: %s", buf.String())
	}
}

func TestProvisionCacheHitRefreshesOutputsWithoutEventGrid(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	if code := opts.saveFoundationOutputs(context.Background(), "mw-d-seed-foundation", false); code != 0 {
		t.Fatalf("seed foundation outputs code = %d", code)
	}
	databasesFP := opts.databasesFingerprint(opts.loadOutputs())
	if code := opts.saveDatabasesOutputs(context.Background(), "mw-d-seed-databases", false); code != 0 {
		t.Fatalf("seed database outputs code = %d", code)
	}
	functionsFP := opts.functionsFingerprint(opts.loadOutputs())
	entries := map[string]cache.Entry{}
	cache.Record(entries, "env:foundation", opts.foundationFingerprint(false), "")
	cache.Record(entries, "env:databases", databasesFP, "")
	cache.Record(entries, "env:functions", functionsFP, "")
	if err := cache.Save(opts.Config.ProvisionCachePath(), entries); err != nil {
		t.Fatal(err)
	}
	opts.BicepOnly = true
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("foundation.identityId") != "out-0" || outputs.GetString("functions.webAppUrl") == "" {
		t.Fatalf("outputs = %+v", outputs)
	}
}

func TestProvisionEnvOnlyDatabasesAndDryRunDoNotPublish(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.DeploymentMode = "databases"
	opts.Only = "databases"
	opts.SkipVerify = true
	opts.Publisher = &stubPublisher{}
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 2 {
		t.Fatalf("deployments = %d, want foundation + databases", len(rec.deployments))
	}
	if strings.Contains(buf.String(), "Publishing BFF") {
		t.Fatalf("databases-only run published artifacts: %s", buf.String())
	}
}

func TestValidateEnvArgsRejectsRetiredPhases(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	for _, only := range []string{"eventgrid", "workers"} {
		opts.Only = only
		if code := validateEnvArgs(opts); code != 1 {
			t.Fatalf("--only %s code = %d, want 1", only, code)
		}
	}
}

func TestProvisionEnvFailsBeforeAzureMutationWhenWebIdentityConfigMissing(t *testing.T) {
	for _, tc := range []struct {
		name string
		run  func(Options) int
	}{
		{name: "env", run: func(opts Options) int { return ProvisionEnv(context.Background(), opts) }},
		{name: "all", run: func(opts Options) int { return ProvisionAll(context.Background(), opts) }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			opts, buf, rec := newProvisionOptions(t)
			t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "")
			t.Setenv("ENTRA_API_CLIENT_ID", "")
			t.Setenv("ENTRA_SPA_CLIENT_ID", "")
			publisher := &stubPublisher{}
			validator := &stubValidator{}
			opts.Publisher = publisher
			opts.Validator = validator
			if code := tc.run(opts); code != 1 {
				t.Fatalf("code = %d, want 1\n%s", code, buf.String())
			}
			if len(rec.deployments) != 0 {
				t.Fatalf("deployments = %d, want none before identity preflight failure", len(rec.deployments))
			}
			if len(publisher.calls) != 0 || validator.calls != 0 {
				t.Fatalf("publisher=%v validator=%d, want no publish/validate", publisher.calls, validator.calls)
			}
			out := buf.String()
			for _, want := range []string{
				"ENTRA_EXTERNAL_ID_ISSUER is required",
				"identity bootstrap --authorize --admin-consent",
			} {
				if !strings.Contains(out, want) {
					t.Errorf("output missing %q:\n%s", want, out)
				}
			}
			if tc.name == "all" && !strings.Contains(out, "[not-run] Provision shared infrastructure") {
				t.Errorf("all run did not mark shared provisioning not-run:\n%s", out)
			}
		})
	}
}

func TestProvisionEnvAcceptsIdentityOutputsForWebPrerequisite(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "")
	t.Setenv("ENTRA_API_CLIENT_ID", "")
	t.Setenv("ENTRA_SPA_CLIENT_ID", "")
	outputs := &config.Outputs{Identity: map[string]any{
		"issuer":      "https://tenant-id.ciamlogin.com/tenant-id/v2.0",
		"apiClientId": "api-from-outputs",
		"spaClientId": "spa-from-outputs",
	}}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	publisher := &stubPublisher{}
	validator := &stubValidator{}
	opts.Publisher = publisher
	opts.Validator = validator
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if strings.Join(publisher.calls, ",") != "bff:false,web" {
		t.Fatalf("publisher calls = %v", publisher.calls)
	}
	saved, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if saved.GetString("identity.issuer") != "https://tenant-id.ciamlogin.com/tenant-id/v2.0" {
		t.Fatalf("identity outputs were not preserved: %+v", saved.Identity)
	}
}

func TestProvisionEnvSkipsWebIdentityValidationWhenNotPublishingWeb(t *testing.T) {
	tests := []struct {
		name   string
		mutate func(*Options)
	}{
		{name: "databases only", mutate: func(o *Options) { o.DeploymentMode = "databases"; o.Only = "databases"; o.SkipVerify = true }},
		{name: "bicep only", mutate: func(o *Options) { o.BicepOnly = true }},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf, _ := newProvisionOptions(t)
			t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "")
			t.Setenv("ENTRA_API_CLIENT_ID", "")
			t.Setenv("ENTRA_SPA_CLIENT_ID", "")
			tt.mutate(&opts)
			opts.Publisher = &stubPublisher{}
			opts.Validator = &stubValidator{}
			if code := ProvisionEnv(context.Background(), opts); code != 0 {
				t.Fatalf("code = %d\n%s", code, buf.String())
			}
		})
	}
}

func TestProvisionEnvReconcilesIdentityOnlyWhenExplicitlyRequested(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	calls := 0
	opts.IdentityReconciler = func(_ context.Context, _ config.Config, _ *log.Logger, action IdentityAction) int {
		calls++
		if !strings.Contains(action.WebOrigin, "azurestaticapps.net") {
			t.Errorf("webOrigin = %q", action.WebOrigin)
		}
		return 0
	}
	opts.Publisher = &stubPublisher{}
	opts.Validator = &stubValidator{}
	if code := ProvisionEnv(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if calls != 0 {
		t.Fatalf("identity reconciler called %d times without opt-in", calls)
	}
	opts2, buf2, _ := newProvisionOptions(t)
	opts2.ReconcileIdentity = true
	opts2.Publisher = &stubPublisher{}
	opts2.Validator = &stubValidator{}
	opts2.IdentityReconciler = func(_ context.Context, _ config.Config, _ *log.Logger, _ IdentityAction) int {
		calls++
		return 0
	}
	if code := ProvisionEnv(context.Background(), opts2); code != 0 {
		t.Fatalf("reconcile code = %d\n%s", code, buf2.String())
	}
	if calls != 1 {
		t.Fatalf("identity reconciler calls = %d, want 1", calls)
	}
	opts3, buf3, _ := newProvisionOptions(t)
	opts3.ReconcileIdentity = true
	opts3.Publisher = &stubPublisher{}
	opts3.Validator = &stubValidator{}
	opts3.IdentityReconciler = func(context.Context, config.Config, *log.Logger, IdentityAction) int { return 3 }
	if code := ProvisionEnv(context.Background(), opts3); code != 3 {
		t.Fatalf("reconcile failure code = %d, want 3\n%s", code, buf3.String())
	}
	opts4, buf4, _ := newProvisionOptions(t)
	opts4.ReconcileIdentity = true
	opts4.Publisher = &stubPublisher{}
	opts4.Validator = &stubValidator{}
	if code := ProvisionEnv(context.Background(), opts4); code != 1 {
		t.Fatalf("missing reconciler code = %d, want 1\n%s", code, buf4.String())
	}
}

func TestProvisionFunctionsUsesIdentityOutputsAsFallback(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.BicepOnly = true
	opts.Lookup = func(string) string { return "" }
	saveTestOutputs(t, opts,
		map[string]any{
			"identityId": "id", "identityClientId": "client",
			"storageAccountName": "st", "bffDeploymentContainerName": "bff-deploy",
			"appInsightsConnectionString": "conn", "bffFunctionsSubnetId": "",
		},
		map[string]any{"cosmosAccountEndpoint": "https://cosmos/", "cosmosDatabaseName": "mw"},
	)
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	outputs.Identity = map[string]any{
		"tenantId":                "tenant-id",
		"apiClientId":             "api-id",
		"issuer":                  "https://tenant-id.ciamlogin.com/tenant-id/v2.0",
		"jwksUri":                 "https://tenant-id.ciamlogin.com/tenant-id/discovery/v2.0/keys",
		"discoveryUrl":            "https://tenant-id.ciamlogin.com/tenant-id/v2.0/.well-known/openid-configuration",
		"mcpResourceUrl":          "https://bff.example/api/mcp",
		"mcpAuthorizationServers": "https://tenant-id.ciamlogin.com/tenant-id/v2.0",
	}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d", len(rec.deployments))
	}
	args := rec.deployments[0].Args
	checks := map[string]string{
		"entraIssuer":             "https://tenant-id.ciamlogin.com/tenant-id/v2.0",
		"entraApiClientId":        "api-id",
		"entraTenantId":           "tenant-id",
		"entraJwksUri":            "https://tenant-id.ciamlogin.com/tenant-id/discovery/v2.0/keys",
		"entraDiscoveryUrl":       "https://tenant-id.ciamlogin.com/tenant-id/v2.0/.well-known/openid-configuration",
		"mcpResourceUrl":          "https://bff.example/api/mcp",
		"mcpAuthorizationServers": "https://tenant-id.ciamlogin.com/tenant-id/v2.0",
	}
	for key, want := range checks {
		if got := paramFromArgs(args, key); got != want {
			t.Errorf("%s = %q, want %q", key, got, want)
		}
	}
}

func TestProvisionFunctionsAllowsExplicitStandardSwaFallbackAndRejectsInvalidSku(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	opts.Config.VaultName = "kv-mw-staging"
	opts.BicepOnly = true
	env := map[string]string{"SWA_SKU": "Standard"}
	opts.Lookup = func(name string) string { return env[name] }
	saveTestOutputs(t, opts,
		map[string]any{
			"identityId": "id", "identityClientId": "client", "storageAccountName": "st",
			"bffDeploymentContainerName": "bff-deploy", "appInsightsConnectionString": "conn",
			"bffFunctionsSubnetId": "/subnet/bff",
		},
		map[string]any{"cosmosAccountEndpoint": "https://cosmos/", "cosmosDatabaseName": "mw"},
	)
	if code := ProvisionFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 || paramFromArgs(rec.deployments[0].Args, "swaSku") != "Standard" {
		t.Fatalf("Standard fallback not passed: %+v", rec.deployments)
	}

	opts2, buf2, rec2 := newProvisionOptions(t)
	env["SWA_SKU"] = "Premium"
	opts2.Lookup = func(name string) string { return env[name] }
	if code := ProvisionFunctions(context.Background(), opts2); code != 1 {
		t.Fatalf("invalid sku code = %d, want 1", code)
	}
	if len(rec2.deployments) != 0 || !strings.Contains(buf2.String(), "invalid SWA_SKU") {
		t.Fatalf("invalid sku should fail before deployment: %s", buf2.String())
	}
}
