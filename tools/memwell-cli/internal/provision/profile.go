package provision

import (
	"fmt"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

const (
	envEnablePostgresPrivateEndpoint = "ENABLE_POSTGRES_PRIVATE_ENDPOINT"
	envEnableKeyVaultPrivateEndpoint = "ENABLE_KEYVAULT_PRIVATE_ENDPOINT"
	envDisableCosmosPublicNetwork    = "DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS"
	envEnablePostgres                = "ENABLE_POSTGRES"
)

func parseOptionBool(raw string) (bool, error) {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "", "0", "false", "no", "off":
		return false, nil
	case "1", "true", "yes", "on":
		return true, nil
	default:
		return false, fmt.Errorf("invalid boolean %q (expected true/false)", raw)
	}
}

func (o *Options) lookupBool(name string) (value, explicit bool, err error) {
	if o.Lookup == nil {
		return false, false, nil
	}
	raw := strings.TrimSpace(o.Lookup(name))
	if raw == "" {
		return false, false, nil
	}
	parsed, err := parseOptionBool(raw)
	return parsed, true, err
}

// validateProfileOverrides enforces profile invariants before any Azure
// mutation: dev rejects private-network flags, while private profiles reject
// public fallbacks.
func (o *Options) validateProfileOverrides() error {
	cfg := o.Config
	if err := cfg.ValidateProfile(); err != nil {
		return err
	}
	if err := cfg.ValidateDevSyntheticUsers(); err != nil {
		return err
	}
	enablePostgres := o.envBool(envEnablePostgres, false)
	postgresPrivate, _, err := o.lookupBool(envEnablePostgresPrivateEndpoint)
	if err != nil {
		return fmt.Errorf("%s: %w", envEnablePostgresPrivateEndpoint, err)
	}
	keyVaultPrivate, _, err := o.lookupBool(envEnableKeyVaultPrivateEndpoint)
	if err != nil {
		return fmt.Errorf("%s: %w", envEnableKeyVaultPrivateEndpoint, err)
	}
	disableCosmos, disableCosmosExplicit, err := o.lookupBool(envDisableCosmosPublicNetwork)
	if err != nil {
		return fmt.Errorf("%s: %w", envDisableCosmosPublicNetwork, err)
	}
	if postgresPrivate && !enablePostgres {
		return fmt.Errorf("%s=true requires ENABLE_POSTGRES=true so the PostgreSQL private DNS zone is provisioned", envEnablePostgresPrivateEndpoint)
	}
	profile := cfg.Profile()
	if !profile.PrivateNetworkingRequired {
		if postgresPrivate || keyVaultPrivate {
			return fmt.Errorf("private endpoint overrides (%s/%s) are incompatible with the %s profile", envEnablePostgresPrivateEndpoint, envEnableKeyVaultPrivateEndpoint, profile.Name)
		}
		if disableCosmosExplicit && disableCosmos {
			return fmt.Errorf("%s=true is incompatible with the %s profile; Cosmos public network access stays enabled in dev", envDisableCosmosPublicNetwork, profile.Name)
		}
		return nil
	}
	if disableCosmosExplicit && !disableCosmos {
		return fmt.Errorf("%s=false would fall back to public network access; the %s profile requires private networking and disabled Cosmos public access", envDisableCosmosPublicNetwork, profile.Name)
	}
	return nil
}

// disableCosmosPublicNetworkAccess resolves the profile default unless an
// explicit compatible override is supplied.
func (o *Options) disableCosmosPublicNetworkAccess() bool {
	parsed, explicit, err := o.lookupBool(envDisableCosmosPublicNetwork)
	if err != nil {
		return o.Config.PrivateNetworkingRequired()
	}
	if explicit {
		return parsed
	}
	return o.Config.PrivateNetworkingRequired()
}

func (o *Options) profileFingerprintInputs() []string {
	cfg := o.Config
	profile := cfg.Profile()
	return []string{
		"subscription=" + cfg.SubscriptionID,
		"baseName=" + cfg.BaseName,
		"environment=" + cfg.Environment,
		"profile=" + profile.Name,
		fmt.Sprintf("network=%t", profile.NetworkEnabled),
		fmt.Sprintf("privateNetworkingRequired=%t", profile.PrivateNetworkingRequired),
		fmt.Sprintf("lifecycle=%s", profile.Lifecycle),
		fmt.Sprintf("dataClass=%s", profile.DataClass),
		fmt.Sprintf("%s=%t", envEnablePostgres, o.envBool(envEnablePostgres, false)),
		fmt.Sprintf("%s=%t", envEnablePostgresPrivateEndpoint, o.envBool(envEnablePostgresPrivateEndpoint, false)),
		fmt.Sprintf("%s=%t", envEnableKeyVaultPrivateEndpoint, o.envBool(envEnableKeyVaultPrivateEndpoint, false)),
		fmt.Sprintf("%s=%t", envDisableCosmosPublicNetwork, o.disableCosmosPublicNetworkAccess()),
		fmt.Sprintf("enableDevSyntheticUsers=%t", cfg.DevSyntheticUsersEnabled()),
	}
}

func (o *Options) requiredDatabaseOutputPaths() []string {
	fields := []string{outputFoundationIdentityPrincipalID}
	if o.Config.PrivateNetworkingRequired() {
		fields = append(fields, paramPrivateEndpointsSubnetID, paramCosmosPrivateDnsZoneID)
	}
	if o.envBool(envEnablePostgres, false) && o.envBool(envEnablePostgresPrivateEndpoint, false) {
		fields = append(fields, paramPostgresPrivateDnsZoneID)
	}
	if o.envBool(envEnableKeyVaultPrivateEndpoint, false) {
		fields = append(fields, paramKeyVaultPrivateDnsZoneID)
	}
	return fields
}

func (o *Options) requiredFunctionOutputPaths() []string {
	fields := []string{
		outputFoundationIdentityID,
		outputFoundationIdentityClientID,
		"foundation.storageAccountName",
		"foundation.deploymentContainerName",
		"foundation.bffDeploymentContainerName",
		outputFoundationAppInsightsConnectionString,
		outputDatabasesCosmosAccountEndpoint,
		outputDatabasesCosmosDatabaseName,
		outputDatabasesKeyVaultUri,
		outputEventGridDomainEndpoint,
	}
	if o.Config.PrivateNetworkingRequired() {
		fields = append(fields, paramCoreFunctionsSubnetID, paramBffFunctionsSubnetID)
	}
	return fields
}

// networkOutput reads a foundation network output only for private profiles;
// dev ignores stale network values so an old private deployment cannot leak
// endpoints into a networkless profile.
func (o *Options) networkOutput(outputs *config.Outputs, path string) string {
	if !o.Config.PrivateNetworkingRequired() {
		return ""
	}
	return outputs.GetString(path)
}

func (o *Options) validateRequiredOutputs(outputs *config.Outputs, required []string, whatIf bool) []string {
	if !whatIf && o.Action == actionWhatIf {
		return nil
	}
	return o.missingWhatIfOutputs(outputs, required)
}
