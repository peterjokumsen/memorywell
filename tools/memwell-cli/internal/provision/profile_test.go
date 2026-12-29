package provision

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func TestDevProfileIgnoresStaleNetworkOutputsAndDisablesPrivateFeatures(t *testing.T) {
	opts, _, _ := newProvisionOptions(t)
	opts.Lookup = func(string) string { return "" }
	outputs := &config.Outputs{Foundation: map[string]any{
		"privateEndpointsSubnetId": "/stale/subnet",
		"cosmosPrivateDnsZoneId":   "/stale/cosmos-dns",
		"keyVaultPrivateDnsZoneId": "/stale/kv-dns",
	}}
	for _, path := range []string{
		paramPrivateEndpointsSubnetID, paramCosmosPrivateDnsZoneID,
		paramKeyVaultPrivateDnsZoneID, paramBffFunctionsSubnetID,
	} {
		if got := opts.networkOutput(outputs, path); got != "" {
			t.Fatalf("dev networkOutput(%s) = %q, want empty", path, got)
		}
	}
	args := opts.databasesDeploymentArgs("dep", outputs, "principal")
	for key, want := range map[string]string{
		"privateEndpointsSubnetId":         "",
		"cosmosPrivateDnsZoneId":           "",
		"keyVaultPrivateDnsZoneId":         "",
		"disableCosmosPublicNetworkAccess": "false",
		"enableKeyVaultPrivateEndpoint":    "false",
	} {
		if got := paramFromArgs(args, key); got != want {
			t.Errorf("databases arg %s = %q, want %q", key, got, want)
		}
	}
	for _, banned := range []string{"enablePostgres", "postgresKeyName", "eventGridDomainEndpoint"} {
		if strings.Contains(strings.Join(args, " "), banned) {
			t.Errorf("databases args still contain %s", banned)
		}
	}
}

func TestProfileOverridesFailClosedBeforeMutation(t *testing.T) {
	tests := []struct {
		name  string
		env   string
		flags map[string]string
	}{
		{"dev rejects keyvault private endpoint", "dev", map[string]string{"ENABLE_KEYVAULT_PRIVATE_ENDPOINT": "true"}},
		{"dev rejects disabled cosmos public access", "dev", map[string]string{"DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS": "true"}},
		{"staging rejects public cosmos fallback", "staging", map[string]string{"DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS": "false"}},
		{"unsupported environment rejected", "qa", map[string]string{}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _, rec := newProvisionOptions(t)
			opts.Config.Environment = tt.env
			opts.Lookup = func(name string) string { return tt.flags[name] }
			if err := opts.validateProfileOverrides(); err == nil {
				t.Fatal("expected validation error")
			}
			if len(rec.deployments) != 0 {
				t.Fatal("validation must fail before mutations")
			}
		})
	}
}

func TestStagingPassesPrivateNetworkArgsWithoutPostgres(t *testing.T) {
	opts, buf, rec := newProvisionOptions(t)
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	opts.Config.VaultName = "kv-mw-staging"
	opts.Lookup = func(string) string { return "" }
	saveTestOutputs(t, opts,
		map[string]any{
			"identityPrincipalId": "principal", "privateEndpointsSubnetId": "/subnet/private",
			"cosmosPrivateDnsZoneId": "/dns/cosmos", "keyVaultPrivateDnsZoneId": "/dns/keyvault",
		}, nil)
	if code := ProvisionDatabases(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	args := rec.deployments[0].Args
	for key, want := range map[string]string{
		"environment": "staging", "privateEndpointsSubnetId": "/subnet/private",
		"cosmosPrivateDnsZoneId": "/dns/cosmos", "keyVaultPrivateDnsZoneId": "/dns/keyvault",
		"disableCosmosPublicNetworkAccess": "true", "enableKeyVaultPrivateEndpoint": "false",
		"enableDevSyntheticUsers": "false",
	} {
		if got := paramFromArgs(args, key); got != want {
			t.Errorf("databases arg %s = %q, want %q", key, got, want)
		}
	}
}

func TestProvisionProfileTitleFlowsAndShared(t *testing.T) {
	_ = bytes.MinRead
	opts, buf, _ := newProvisionOptions(t)
	if code := ProvisionShared(context.Background(), opts); code != 0 {
		t.Fatalf("shared code = %d\n%s", code, buf.String())
	}
	if !strings.Contains(buf.String(), "MemoryWell provisioning - shared") {
		t.Fatalf("output = %q", buf.String())
	}
}
