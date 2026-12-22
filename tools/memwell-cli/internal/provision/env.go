package provision

import (
	"context"
	"fmt"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

const (
	paramPrivateEndpointsSubnetID   = "foundation.privateEndpointsSubnetId"
	paramCoreFunctionsSubnetID      = "foundation.coreFunctionsSubnetId"
	paramBffFunctionsSubnetID       = "foundation.bffFunctionsSubnetId"
	paramServiceBusPrivateDnsZoneID = "foundation.serviceBusPrivateDnsZoneId"
	paramContainerAppsSubnetID      = "foundation.containerAppsSubnetId"
	paramCosmosPrivateDnsZoneID     = "foundation.cosmosPrivateDnsZoneId"
	paramPostgresPrivateDnsZoneID   = "foundation.postgresPrivateDnsZoneId"
	paramKeyVaultPrivateDnsZoneID   = "foundation.keyVaultPrivateDnsZoneId"
)

// ensureResourceGroup reports the group state and creates it when absent.
func (o *Options) ensureResourceGroup(ctx context.Context) (string, int) {
	cfg := o.Config
	o.Log.Info("Checking resource group " + cfg.RGName + " state...")
	result := o.Az.Capture(ctx, az.AZ(
		"group", "show", flagName, cfg.RGName,
		"--query", "properties.provisioningState", "-o", "tsv",
	), false)
	state := "absent"
	if result.ExitCode == 0 {
		state = trim(result.Stdout)
		o.Log.Success(fmt.Sprintf("Resource group %s exists (provisioningState: %s).", cfg.RGName, state))
		if state == "Deleting" {
			o.Log.Error("RG " + cfg.RGName + " still deleting (managed env teardown slow).")
			o.Log.Error("Wait until it is gone, then retry.")
			return state, 1
		}
	} else {
		o.Log.Info("Resource group " + cfg.RGName + " does not exist (expected on first deploy).")
	}
	o.Log.Info("Ensuring resource group " + cfg.RGName + " exists...")
	if state == "absent" {
		o.Az.Run(ctx, az.AZ(
			"group", "create",
			flagName, cfg.RGName,
			flagLocation, cfg.Location,
			"--tags", strings.Join(o.resourceGroupTags(), " "),
		))
	} else {
		args := []string{"group", "update", flagName, cfg.RGName, "--set"}
		for _, tag := range o.resourceGroupTags() {
			key, value, _ := strings.Cut(tag, "=")
			args = append(args, "tags."+key+"="+value)
		}
		o.Az.Run(ctx, az.AZ(args...))
	}
	return state, 0
}

// resourceGroupTags classify the environment for fail-closed teardown. Only
// dev environments are disposable and contain synthetic fixtures.
func (o *Options) resourceGroupTags() []string {
	lifecycle, dataClass := "persistent", "family"
	if o.Config.Environment == "dev" {
		lifecycle, dataClass = "disposable", "synthetic"
	}
	return []string{
		"Environment=" + o.Config.Environment,
		"BaseName=" + o.Config.BaseName,
		"Lifecycle=" + lifecycle,
		"DataClass=" + dataClass,
	}
}

func (o *Options) deploymentArgs(depName, template string, extra ...string) []string {
	cfg := o.Config
	args := []string{
		o.Action,
		flagLocation, cfg.Location,
		flagName, depName,
		flagTemplateFile, filepath.Join(cfg.Root, "infra", template),
		flagParameters,
		paramLocation + cfg.Location,
		paramBaseName + cfg.BaseName,
		paramEnvironment + cfg.Environment,
		paramResourceGroupName + cfg.RGName,
	}
	return append(args, extra...)
}

func (o *Options) envBool(name string, fallback bool) bool {
	value := strings.TrimSpace(o.Lookup(name))
	if value == "" {
		return fallback
	}
	parsed, err := strconv.ParseBool(value)
	if err != nil {
		return fallback
	}
	return parsed
}

func (o *Options) postgresKeyName() string {
	if value := o.Lookup("POSTGRES_KEY_NAME"); value != "" {
		return value
	}
	return "postgres"
}

// ProvisionFoundation deploys the environment foundation.
func ProvisionFoundation(ctx context.Context, opts Options) int {
	opts.setDefaults()
	cfg := opts.Config
	opts.Log.InitCommandLog("provision-foundation")
	fingerprint := cache.FileFingerprint(filepath.Join(cfg.Root, "infra", "foundation.bicep"))
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:foundation", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "foundation", opts.saveFoundationOutputs) {
		return 0
	}
	depName := opts.deploymentName(ctx) + "-foundation"

	opts.runAzAccountSet(ctx)
	if _, rc := opts.ensureResourceGroup(ctx); rc != 0 {
		return rc
	}
	if cfg.Environment == "dev" {
		opts.Log.Info("Granting Key Vault write access in " + cfg.RGName + "...")
		opts.grantKVWriteAccess(ctx, "/subscriptions/"+cfg.SubscriptionID+"/resourceGroups/"+cfg.RGName)
	} else {
		opts.Log.Info("Skipping interactive developer Key Vault grant (non-dev environment).")
	}

	rc := opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "foundation.bicep",
		"sharedResourceGroupName="+cfg.SharedRGName,
		"acrName="+cfg.SharedACRName,
		"registryType="+cfg.RegistryMode,
		"developerPrincipalObjectId="+cfg.DeveloperObjectID,
	)...)
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Foundation what-if completed.")
		return 0
	}

	if opts.saveFoundationOutputs(ctx, depName, false) != 0 {
		return 1
	}
	opts.Log.Success("Foundation provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:foundation", fingerprint)
	}
	return 0
}

// ProvisionDatabases deploys Cosmos DB, PostgreSQL and Key Vault content.
func ProvisionDatabases(ctx context.Context, opts Options) int {
	opts.setDefaults()
	cfg := opts.Config
	opts.Log.InitCommandLog("provision-databases")
	fingerprint := cache.FileFingerprint(filepath.Join(cfg.Root, "infra", "databases.bicep"))
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:databases", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "databases", opts.saveDatabasesOutputs) {
		return 0
	}
	opts.Log.Step("Provisioning databases...")
	depName := opts.deploymentName(ctx) + "-databases"
	outputs := opts.loadOutputs()
	if opts.Action == actionWhatIf {
		if missing := opts.missingWhatIfOutputs(outputs, []string{
			outputFoundationIdentityPrincipalID,
			paramPrivateEndpointsSubnetID,
			paramCosmosPrivateDnsZoneID,
		}); len(missing) > 0 {
			return opts.reportMissingDependencies(missing)
		}
	}
	fid := outputs.GetString(outputFoundationIdentityPrincipalID)

	if err := cfg.ValidateCosmos(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if cfg.IsGHCR() && strings.TrimSpace(cfg.GHCRToken) == "" {
		opts.Log.Error("GHCR_TOKEN or GITHUB_TOKEN is required when REGISTRY=ghcr.")
		return 1
	}
	opts.runAzAccountSet(ctx)
	clientIP := opts.curlClientIP(ctx)

	rc := opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "databases.bicep",
		"keyVaultName="+cfg.VaultName,
		"cosmosAccountName="+cfg.CosmosAccountName,
		paramCosmosDatabase+cfg.CosmosDatabase,
		"cosmosMode="+cfg.CosmosMode,
		fmt.Sprintf("enableFreeTier=%t", cfg.CosmosFreeTier),
		fmt.Sprintf("cosmosSharedThroughput=%d", cfg.CosmosSharedThroughput),
		"postgresKeyName="+opts.postgresKeyName(),
		"postgresClientIp="+clientIP,
		"postgresAdministratorPassword="+cfg.PostgresAdminPassword,
		"developerPrincipalObjectId="+cfg.DeveloperObjectID,
		fmt.Sprintf("identityPrincipalIds=['%s']", fid),
		"ghcrTokenSecretName="+cfg.GHCRTokenSecretName,
		"ghcrToken="+cfg.GHCRToken,
		"privateEndpointsSubnetId="+outputs.GetString(paramPrivateEndpointsSubnetID),
		"cosmosPrivateDnsZoneId="+outputs.GetString(paramCosmosPrivateDnsZoneID),
		"postgresPrivateDnsZoneId="+outputs.GetString(paramPostgresPrivateDnsZoneID),
		"keyVaultPrivateDnsZoneId="+outputs.GetString(paramKeyVaultPrivateDnsZoneID),
		fmt.Sprintf("disableCosmosPublicNetworkAccess=%t", opts.envBool("DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS", true)),
		fmt.Sprintf("enablePostgresPrivateEndpoint=%t", opts.envBool("ENABLE_POSTGRES_PRIVATE_ENDPOINT", false)),
		fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", opts.envBool("ENABLE_KEYVAULT_PRIVATE_ENDPOINT", false)),
	)...)
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Databases what-if completed.")
		return 0
	}

	if opts.saveDatabasesOutputs(ctx, depName, false) != 0 {
		return 1
	}
	opts.Log.Success("Databases provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:databases", fingerprint)
	}
	return 0
}

// ProvisionFunctions deploys the Functions and BFF hosting infrastructure.
func ProvisionFunctions(ctx context.Context, opts Options) int {
	opts.setDefaults()
	cfg := opts.Config
	opts.Log.InitCommandLog("provision-functions")
	fingerprint := cache.FileFingerprint(filepath.Join(cfg.Root, "infra", "functions.bicep"))
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:functions", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "functions", opts.saveFunctionsOutputs) {
		return 0
	}
	opts.Log.Step("Provisioning functions...")
	depName := opts.deploymentName(ctx) + "-functions"
	outputs := opts.loadOutputs()
	if opts.Action == actionWhatIf {
		missing := opts.missingWhatIfOutputs(outputs, []string{
			outputFoundationIdentityID,
			outputFoundationIdentityClientID,
			outputFoundationIdentityPrincipalID,
			"foundation.storageAccountName",
			"foundation.deploymentContainerName",
			"foundation.bffDeploymentContainerName",
			outputFoundationAppInsightsConnectionString,
			outputDatabasesCosmosAccountEndpoint,
			outputDatabasesCosmosDatabaseName,
			paramPrivateEndpointsSubnetID,
			paramCoreFunctionsSubnetID,
			paramBffFunctionsSubnetID,
			paramServiceBusPrivateDnsZoneID,
		})
		if len(missing) > 0 {
			return opts.reportMissingDependencies(missing)
		}
	}

	opts.runAzAccountSet(ctx)
	rc := opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "functions.bicep",
		"storageAccountName="+outputs.GetString("foundation.storageAccountName"),
		"deploymentContainerName="+outputs.GetString("foundation.deploymentContainerName"),
		"bffDeploymentContainerName="+outputs.GetString("foundation.bffDeploymentContainerName"),
		"cosmosAccountEndpoint="+outputs.GetString(outputDatabasesCosmosAccountEndpoint),
		paramCosmosDatabase+outputs.GetString(outputDatabasesCosmosDatabaseName),
		"identityId="+outputs.GetString(outputFoundationIdentityID),
		"identityClientId="+outputs.GetString(outputFoundationIdentityClientID),
		"identityPrincipalId="+outputs.GetString(outputFoundationIdentityPrincipalID),
		"appInsightsConnectionString="+outputs.GetString(outputFoundationAppInsightsConnectionString),
		"corsAllowedOrigins="+opts.Lookup("CORS_ALLOWED_ORIGINS"),
		"keyVaultUri="+outputs.GetString(outputDatabasesKeyVaultUri),
		"postgresConnKey="+opts.postgresKeyName(),
		"eventGridDomainEndpoint="+outputs.GetString(outputEventGridDomainEndpoint),
		"privateEndpointsSubnetId="+outputs.GetString(paramPrivateEndpointsSubnetID),
		"coreFunctionsSubnetId="+outputs.GetString(paramCoreFunctionsSubnetID),
		"bffFunctionsSubnetId="+outputs.GetString(paramBffFunctionsSubnetID),
		"serviceBusPrivateDnsZoneId="+outputs.GetString(paramServiceBusPrivateDnsZoneID),
		fmt.Sprintf("enableServiceBusPrivateEndpoint=%t", opts.envBool("ENABLE_SERVICEBUS_PRIVATE_ENDPOINT", false)),
	)...)
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Functions what-if completed.")
		return 0
	}

	if opts.saveFunctionsOutputs(ctx, depName, false) != 0 {
		return 1
	}
	opts.Log.Success("Functions provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:functions", fingerprint)
	}
	return 0
}

// ProvisionEventGrid deploys Event Grid topics and subscriptions.
func ProvisionEventGrid(ctx context.Context, opts Options) int {
	opts.setDefaults()
	cfg := opts.Config
	opts.Log.InitCommandLog("provision-eventgrid")
	fingerprint := cache.FileFingerprint(filepath.Join(cfg.Root, "infra", "eventgrid.bicep"))
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:eventgrid", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "eventgrid", opts.saveEventGridOutputs) {
		return 0
	}
	opts.Log.Step("Provisioning eventgrid...")
	depName := opts.deploymentName(ctx) + "-eventgrid"
	outputs := opts.loadOutputs()
	if opts.Action == actionWhatIf {
		missing := opts.missingWhatIfOutputs(outputs, []string{
			outputFoundationIdentityPrincipalID,
			"foundation.storageAccountId",
			"foundation.dlqContainerName",
			outputFunctionsFunctionAppName,
			outputFunctionsEventHandlerBaseUrl,
		})
		if len(missing) > 0 {
			return opts.reportMissingDependencies(missing)
		}
	}

	opts.runAzAccountSet(ctx)
	functionKey, rc := opts.eventGridFunctionKey(ctx, outputs)
	if rc != 0 {
		return rc
	}

	rc = opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "eventgrid.bicep",
		"identityPrincipalId="+outputs.GetString(outputFoundationIdentityPrincipalID),
		"storageAccountId="+outputs.GetString("foundation.storageAccountId"),
		"dlqContainerName="+outputs.GetString("foundation.dlqContainerName"),
		"functionHandlerBaseUrl="+outputs.GetString(outputFunctionsEventHandlerBaseUrl),
		"functionKey="+functionKey,
		"deployEventSubscriptions=true",
	)...)
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Event Grid what-if completed.")
		return 0
	}
	if opts.saveEventGridOutputs(ctx, depName, false) != 0 {
		return 1
	}
	outputs = opts.loadOutputs()
	if opts.Action == "create" {
		opts.updateEventGridAppSettings(ctx, outputs)
	}
	opts.Log.Success("Event Grid provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:eventgrid", fingerprint)
	}
	return 0
}

func (o *Options) eventGridFunctionKey(ctx context.Context, outputs *config.Outputs) (string, int) {
	if o.Action == actionWhatIf {
		return "what-if", 0
	}
	keyResult := o.Az.Capture(ctx, az.AZ(
		"functionapp", "keys", "list",
		flagName, outputs.GetString(outputFunctionsFunctionAppName),
		"--resource-group", o.Config.RGName,
		"--query", "functionKeys.default",
		"-o", "tsv",
	), false)
	functionKey := trim(keyResult.Stdout)
	if functionKey == "" {
		o.Log.Error("Could not read the Function App event handler key.")
		return "", 1
	}
	return functionKey, 0
}

func (o *Options) updateEventGridAppSettings(ctx context.Context, outputs *config.Outputs) {
	domainEndpoint := outputs.GetString(outputEventGridDomainEndpoint)
	for _, appName := range []string{
		outputs.GetString(outputFunctionsFunctionAppName),
		outputs.GetString("bff.functionAppName"),
	} {
		if appName == "" {
			continue
		}
		o.Az.Run(ctx, az.AZ(
			"functionapp", "config", "appsettings", "set",
			"--name", appName,
			"--resource-group", o.Config.RGName,
			"--settings", "EVENT_GRID_DOMAIN_ENDPOINT="+domainEndpoint,
		))
	}
}

// ProvisionContainerApp deploys the API Container App.
func ProvisionContainerApp(ctx context.Context, opts Options) int {
	opts.setDefaults()
	cfg := opts.Config
	opts.Log.InitCommandLog("provision-containerapp")
	fingerprint := cache.FileFingerprint(filepath.Join(cfg.Root, "infra", "containerapp.bicep"))
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:containerapp", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "containerapp", opts.saveContainerAppOutputs) {
		return 0
	}
	opts.Log.Step("Provisioning containerapp...")
	depName := opts.deploymentName(ctx) + "-containerapp"
	outputs := opts.loadOutputs()
	if opts.Action == actionWhatIf {
		missing := opts.missingWhatIfOutputs(outputs, []string{
			outputFoundationIdentityID,
			outputFoundationIdentityClientID,
			"foundation.monitorCustomerId",
			"foundation.monitorWorkspaceId",
			"foundation.monitorApiVersion",
			outputFoundationAppInsightsConnectionString,
			outputDatabasesKeyVaultUri,
			outputDatabasesCosmosAccountEndpoint,
			outputDatabasesCosmosDatabaseName,
			paramContainerAppsSubnetID,
		})
		if len(missing) > 0 {
			return opts.reportMissingDependencies(missing)
		}
	}
	image := opts.Lookup("IMAGE")
	if image == "" {
		image = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
	}

	opts.runAzAccountSet(ctx)
	ghcrSecret := outputs.GetString("databases.ghcrTokenSecretName")
	if ghcrSecret == "" {
		ghcrSecret = cfg.GHCRTokenSecretName
	}
	rc := opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "containerapp.bicep",
		"acrLoginServer="+cfg.RegistryLoginServer(),
		"registryType="+cfg.RegistryMode,
		"ghcrUsername="+cfg.GitHubOwner,
		"ghcrTokenSecretName="+ghcrSecret,
		"identityId="+outputs.GetString(outputFoundationIdentityID),
		"identityClientId="+outputs.GetString(outputFoundationIdentityClientID),
		"monitorCustomerId="+outputs.GetString("foundation.monitorCustomerId"),
		"monitorWorkspaceId="+outputs.GetString("foundation.monitorWorkspaceId"),
		"monitorApiVersion="+outputs.GetString("foundation.monitorApiVersion"),
		"appInsightsConnectionString="+outputs.GetString(outputFoundationAppInsightsConnectionString),
		paramCosmosDatabase+outputs.GetString(outputDatabasesCosmosDatabaseName),
		"cosmosEndpoint="+outputs.GetString(outputDatabasesCosmosAccountEndpoint),
		"keyVaultUri="+outputs.GetString(outputDatabasesKeyVaultUri),
		"postgresConnKey="+opts.postgresKeyName(),
		"containerImage="+image,
		"corsAllowedOrigins="+opts.Lookup("CORS_ALLOWED_ORIGINS"),
		"eventGridDomainEndpoint="+outputs.GetString(outputEventGridDomainEndpoint),
		"containerAppsSubnetId="+outputs.GetString(paramContainerAppsSubnetID),
	)...)
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Container app what-if completed.")
		return 0
	}

	if opts.saveContainerAppOutputs(ctx, depName, false) != 0 {
		return 1
	}
	opts.Log.Success("Container app provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:containerapp", fingerprint)
	}
	return 0
}
