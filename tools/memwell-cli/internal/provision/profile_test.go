package provision

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func paramFromArgs(args []string, key string) string {
	prefix := key + "="
	for _, arg := range args {
		if strings.HasPrefix(arg, prefix) {
			return strings.TrimPrefix(arg, prefix)
		}
	}
	return ""
}

func stagingProvisionOptions(t *testing.T) (Options, *bytes.Buffer, *recorder) {
	t.Helper()
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	opts.Config.VaultName = "kv-mw-staging"
	opts.Lookup = func(string) string { return "" }
	return opts, buf, rec
}

func saveTestOutputs(t *testing.T, opts Options, foundation, databases, eventgrid map[string]any) {
	t.Helper()
	outputs := &config.Outputs{Foundation: foundation, Databases: databases, EventGrid: eventgrid}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
}

func TestDevProfileIgnoresStaleNetworkOutputsAndDisablesPrivateFeatures(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.Lookup = func(string) string { return "" }
	outputs := &config.Outputs{Foundation: map[string]any{
		"privateEndpointsSubnetId": "/stale/subnet",
		"cosmosPrivateDnsZoneId":   "/stale/cosmos-dns",
		"postgresPrivateDnsZoneId": "/stale/pg-dns",
		"keyVaultPrivateDnsZoneId": "/stale/kv-dns",
	}}
	for _, path := range []string{
		paramPrivateEndpointsSubnetID,
		paramCosmosPrivateDnsZoneID,
		paramPostgresPrivateDnsZoneID,
		paramKeyVaultPrivateDnsZoneID,
		paramCoreFunctionsSubnetID,
		paramBffFunctionsSubnetID,
	} {
		if got := opts.networkOutput(outputs, path); got != "" {
			t.Fatalf("dev networkOutput(%s) = %q, want empty", path, got)
		}
	}
	args := opts.databasesDeploymentArgs("dep", outputs, "principal", "1.2.3.4")
	for key, want := range map[string]string{
		"privateEndpointsSubnetId":         "",
		"cosmosPrivateDnsZoneId":           "",
		"postgresPrivateDnsZoneId":         "",
		"keyVaultPrivateDnsZoneId":         "",
		"disableCosmosPublicNetworkAccess": "false",
		"enablePostgresPrivateEndpoint":    "false",
		"enableKeyVaultPrivateEndpoint":    "false",
	} {
		if got := paramFromArgs(args, key); got != want {
			t.Errorf("databases arg %s = %q, want %q", key, got, want)
		}
	}
}

func TestStagingFailsClosedOnMissingNetworkOutputs(t *testing.T) {
	opts, buf, rec := stagingProvisionOptions(t)
	saveTestOutputs(t, opts, map[string]any{"identityPrincipalId": "principal"}, nil, nil)
	if code := ProvisionDatabases(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	for _, want := range []string{paramPrivateEndpointsSubnetID, paramCosmosPrivateDnsZoneID} {
		if !strings.Contains(buf.String(), want) {
			t.Errorf("error missing %q:\n%s", want, buf.String())
		}
	}
}

func TestStagingPassesPrivateNetworkArgs(t *testing.T) {
	opts, buf, rec := stagingProvisionOptions(t)
	opts.Config.EnablePostgres = true
	opts.Config.PostgresAdminPassword = "secret"
	env := map[string]string{
		"ENABLE_POSTGRES":                  "true",
		"ENABLE_POSTGRES_PRIVATE_ENDPOINT": "true",
		"ENABLE_KEYVAULT_PRIVATE_ENDPOINT": "true",
	}
	opts.Lookup = func(name string) string { return env[name] }
	foundation := map[string]any{
		"identityPrincipalId":      "principal",
		"privateEndpointsSubnetId": "/subnet/private",
		"cosmosPrivateDnsZoneId":   "/dns/cosmos",
		"postgresPrivateDnsZoneId": "/dns/postgres",
		"keyVaultPrivateDnsZoneId": "/dns/keyvault",
		"messagingQueueNamesCsv":   strings.Join(MessagingQueues, ","),
	}
	saveTestOutputs(t, opts, foundation, nil, nil)
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want 1", len(rec.deployments))
	}
	args := rec.deployments[0].Args
	for key, want := range map[string]string{
		"environment":                      "staging",
		"privateEndpointsSubnetId":         "/subnet/private",
		"cosmosPrivateDnsZoneId":           "/dns/cosmos",
		"postgresPrivateDnsZoneId":         "/dns/postgres",
		"keyVaultPrivateDnsZoneId":         "/dns/keyvault",
		"disableCosmosPublicNetworkAccess": "true",
		"enablePostgresPrivateEndpoint":    "true",
		"enableKeyVaultPrivateEndpoint":    "true",
		"enableDevSyntheticUsers":          "false",
	} {
		if got := paramFromArgs(args, key); got != want {
			t.Errorf("databases arg %s = %q, want %q", key, got, want)
		}
	}
}

func TestStagingFunctionsRequireAndPassSubnetIntegration(t *testing.T) {
	opts, buf, rec := stagingProvisionOptions(t)
	opts.BicepOnly = true
	saveTestOutputs(t, opts,
		map[string]any{
			"identityId":                  "id",
			"identityClientId":            "client",
			"storageAccountName":          "st",
			"deploymentContainerName":     "deploy",
			"bffDeploymentContainerName":  "bff-deploy",
			"appInsightsConnectionString": "conn",
			"messagingQueueNamesCsv":      strings.Join(MessagingQueues, ","),
		},
		map[string]any{
			"cosmosAccountEndpoint": "https://cosmos.example/",
			"cosmosDatabaseName":    "mw",
			"keyVaultUri":           "https://kv.example/",
		},
		map[string]any{"eventGridDomainEndpoint": "https://evg.example/api/events"},
	)
	if code := ProvisionFunctions(context.Background(), opts); code != 1 {
		t.Fatalf("missing subnets code = %d, want 1\n%s", code, buf.String())
	}
	if len(rec.deployments) != 0 {
		t.Fatalf("deployments = %d, want none", len(rec.deployments))
	}
	if !strings.Contains(buf.String(), paramCoreFunctionsSubnetID) || !strings.Contains(buf.String(), paramBffFunctionsSubnetID) {
		t.Fatalf("error missing subnet paths:\n%s", buf.String())
	}
	saveTestOutputs(t, opts,
		map[string]any{
			"identityId":                  "id",
			"identityClientId":            "client",
			"storageAccountName":          "st",
			"deploymentContainerName":     "deploy",
			"bffDeploymentContainerName":  "bff-deploy",
			"appInsightsConnectionString": "conn",
			"coreFunctionsSubnetId":       "/subnet/core",
			"bffFunctionsSubnetId":        "/subnet/bff",
		},
		map[string]any{
			"cosmosAccountEndpoint": "https://cosmos.example/",
			"cosmosDatabaseName":    "mw",
			"keyVaultUri":           "https://kv.example/",
		},
		map[string]any{"eventGridDomainEndpoint": "https://evg.example/api/events"},
	)
	if code := ProvisionFunctions(context.Background(), opts); code != 0 {
		t.Fatalf("with subnets code = %d\n%s", code, buf.String())
	}
	if len(rec.deployments) != 1 {
		t.Fatalf("deployments = %d, want 1", len(rec.deployments))
	}
	args := rec.deployments[0].Args
	if got := paramFromArgs(args, "coreFunctionsSubnetId"); got != "/subnet/core" {
		t.Errorf("coreFunctionsSubnetId = %q", got)
	}
	if got := paramFromArgs(args, "bffFunctionsSubnetId"); got != "/subnet/bff" {
		t.Errorf("bffFunctionsSubnetId = %q", got)
	}
	if got := paramFromArgs(args, "enableDevSyntheticUsers"); got != "false" {
		t.Errorf("enableDevSyntheticUsers = %q", got)
	}
}

func TestProfileOverridesFailClosedBeforeMutation(t *testing.T) {
	tests := []struct {
		name  string
		env   string
		flags map[string]string
	}{
		{"dev rejects postgres private endpoint", "dev", map[string]string{"ENABLE_POSTGRES": "true", "ENABLE_POSTGRES_PRIVATE_ENDPOINT": "true"}},
		{"dev rejects keyvault private endpoint", "dev", map[string]string{"ENABLE_KEYVAULT_PRIVATE_ENDPOINT": "true"}},
		{"dev rejects disabled cosmos public access", "dev", map[string]string{"DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS": "true"}},
		{"staging rejects public cosmos fallback", "staging", map[string]string{"DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS": "false"}},
		{"staging rejects postgres endpoint without postgres", "staging", map[string]string{"ENABLE_POSTGRES_PRIVATE_ENDPOINT": "true"}},
		{"unsupported environment rejected", "qa", map[string]string{}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _, rec := newProvisionOptions(t)
			opts.Config.Environment = tt.env
			opts.Config.RGName = "rg-mw-" + tt.env
			opts.Lookup = func(name string) string { return tt.flags[name] }
			if code := ProvisionFoundation(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d, want 1", code)
			}
			if len(rec.deployments) != 0 {
				t.Fatalf("deployments = %d, want none", len(rec.deployments))
			}
		})
	}
}

func TestOutputsWriteFailureDoesNotRecordCacheSuccess(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.SkipVerify = true
	if err := os.WriteFile(filepath.Join(opts.Config.Root, ".memwell"), []byte("block"), 0o644); err != nil {
		t.Fatal(err)
	}
	if code := ProvisionFoundation(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, buf.String())
	}
	if entry, ok := cache.Load(opts.Config.ProvisionCachePath())["env:foundation"]; ok && entry.Success {
		t.Fatalf("cache success recorded despite outputs write failure: %+v", entry)
	}
}

func TestProvisionOutputsCarryProvenance(t *testing.T) {
	opts, buf, _ := newProvisionOptions(t)
	opts.SkipVerify = true
	if code := ProvisionFoundation(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	loaded, err := config.LoadOutputsFor(opts.Config.OutputsPath(), opts.Config)
	if err != nil {
		t.Fatal(err)
	}
	if loaded.Provenance == nil || !loaded.Provenance.Matches(opts.Config) {
		t.Fatalf("provenance = %+v", loaded.Provenance)
	}
	other := opts.Config
	other.Environment = "staging"
	if _, err := config.LoadOutputsFor(opts.Config.OutputsPath(), other); err == nil {
		t.Fatal("staging accepted dev outputs")
	}
}

func TestProfileFingerprintsSeparateProfilesAndNetworkOutputs(t *testing.T) {
	dev, _, _ := newProvisionOptions(t)
	dev.Lookup = func(string) string { return "" }
	dev.Config.SubscriptionID = "sub-same"
	devFP := dev.foundationFingerprint(false, false, false)

	staging := dev
	staging.Config.Environment = "staging"
	staging.Config.RGName = "rg-mw-staging"
	if staging.foundationFingerprint(false, false, false) == devFP {
		t.Fatal("dev and staging share a foundation fingerprint")
	}
	outputs := &config.Outputs{}
	if staging.functionsFingerprint(outputs) == staging.functionsFingerprint(&config.Outputs{Foundation: map[string]any{"coreFunctionsSubnetId": "/subnet"}}) {
		t.Fatal("staging functions fingerprint ignored network output changes")
	}
}
