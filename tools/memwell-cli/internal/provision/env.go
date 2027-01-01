package provision

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/publish"
)

const (
	paramPrivateEndpointsSubnetID = "foundation.privateEndpointsSubnetId"
	paramBffFunctionsSubnetID     = "foundation.bffFunctionsSubnetId"
	paramCosmosPrivateDnsZoneID   = "foundation.cosmosPrivateDnsZoneId"
	paramKeyVaultPrivateDnsZoneID = "foundation.keyVaultPrivateDnsZoneId"
	outputFoundationStorageID     = "foundation.storageAccountId"
)

const (
	cacheHitReason             = "cache-hit"
	whatIfCompleteDetail       = "What-if analysis completed"
	missingDepsReason          = "missing dependent outputs"
	invalidProfileConfigReason = "invalid deployment profile configuration"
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
		args := []string{"group", "create", flagName, cfg.RGName, flagLocation, cfg.Location, "--tags"}
		args = append(args, o.resourceGroupTags()...)
		o.Az.Run(ctx, az.AZ(args...))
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

// resourceGroupTags classify the environment for fail-closed teardown. The
// central deployment profile owns lifecycle/data-class tags; staging is
// protected/synthetic, dev is disposable/synthetic.
func (o *Options) resourceGroupTags() []string {
	tags := o.Config.ClassificationTags()
	return []string{
		"Environment=" + tags["Environment"],
		"BaseName=" + tags["BaseName"],
		"Lifecycle=" + tags["Lifecycle"],
		"DataClass=" + tags["DataClass"],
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

func (o *Options) infraFingerprint(inputs ...string) string {
	return cache.InfraFingerprint(o.Config.Root, inputs...)
}

func (o *Options) envBool(name string, fallback bool) bool {
	value, explicit, err := o.lookupBool(name)
	if err != nil || !explicit {
		return fallback
	}
	return value
}

// deploymentPrincipalObjectID resolves the explicit scoped deployment identity
// used for staging/prod role assignments. Dev keeps interactive operator grants.
func (o *Options) deploymentPrincipalObjectID() string {
	if o.Lookup == nil {
		return ""
	}
	return strings.TrimSpace(o.Lookup("DEPLOYMENT_SP_OBJECT_ID"))
}

// signedInPrincipalObjectID resolves the interactive signed-in user OID for
// local (non-CI) provisioning runs. In CI/workflow runs it returns "" so the
// Cosmos data-plane grant is left to DEPLOYMENT_SP_OBJECT_ID.
func (o *Options) signedInPrincipalObjectID() string {
	if os.Getenv("CI") != "" || os.Getenv("GITHUB_ACTIONS") != "" {
		return ""
	}
	result := o.Az.Capture(context.Background(), az.AZ("ad", "signed-in-user", "show", flagQuery, "id", "-o", "tsv"), true)
	if result.ExitCode != 0 {
		return ""
	}
	return strings.TrimSpace(result.Stdout)
}

func (o *Options) foundationFingerprint(enableKeyVaultPrivateEndpoint bool) string {
	inputs := append([]string{
		fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", enableKeyVaultPrivateEndpoint),
	}, o.profileFingerprintInputs()...)
	return o.infraFingerprint(inputs...)
}

func (o *Options) databasesFingerprint(outputs *config.Outputs) string {
	inputs := append([]string{}, o.profileFingerprintInputs()...)
	inputs = append(inputs,
		outputs.GetString(outputFoundationIdentityPrincipalID),
		o.networkOutput(outputs, paramPrivateEndpointsSubnetID),
		o.networkOutput(outputs, paramCosmosPrivateDnsZoneID),
		o.networkOutput(outputs, paramKeyVaultPrivateDnsZoneID),
	)
	return o.infraFingerprint(inputs...)
}

func (o *Options) lookup(name string) string {
	if o.Lookup == nil {
		return ""
	}
	return o.Lookup(name)
}

func identityOutputKey(name string) string {
	switch name {
	case "ENTRA_EXTERNAL_ID_ISSUER":
		return "identity.issuer"
	case "ENTRA_API_CLIENT_ID":
		return "identity.apiClientId"
	case "ENTRA_TENANT_ID":
		return "identity.tenantId"
	case "ENTRA_JWKS_URI":
		return "identity.jwksUri"
	case "ENTRA_DISCOVERY_URL":
		return "identity.discoveryUrl"
	case "MCP_RESOURCE_URL":
		return "identity.mcpResourceUrl"
	case "MCP_AUTHORIZATION_SERVERS":
		return "identity.mcpAuthorizationServers"
	default:
		return ""
	}
}

// lookupSetting resolves an explicit environment override first, then the
// non-secret identity configuration written by `memwell identity`.
func (o *Options) lookupSetting(outputs *config.Outputs, name string) string {
	if value := strings.TrimSpace(o.lookup(name)); value != "" {
		return value
	}
	key := identityOutputKey(name)
	if key == "" || outputs == nil {
		return ""
	}
	return strings.TrimSpace(outputs.GetString(key))
}

func (o *Options) functionsFingerprint(outputs *config.Outputs) string {
	inputs := append([]string{}, o.profileFingerprintInputs()...)
	for _, path := range []string{
		outputFoundationIdentityID,
		outputFoundationIdentityClientID,
		"foundation.storageAccountName",
		"foundation.bffDeploymentContainerName",
		outputFoundationAppInsightsConnectionString,
		outputDatabasesCosmosAccountEndpoint,
		outputDatabasesCosmosDatabaseName,
		paramBffFunctionsSubnetID,
	} {
		inputs = append(inputs, o.networkOutput(outputs, path))
	}
	swaSku, err := o.resolveSWASku()
	if err != nil {
		swaSku = defaultSWASku
	}
	inputs = append(inputs, "swaSku="+swaSku)
	inputs = append(inputs, "functions.webAppUrl="+outputs.GetString("functions.webAppUrl"))
	corsValue := strings.TrimSpace(o.lookup("CORS_ALLOWED_ORIGINS"))
	if corsOrigins, corsErr := o.desiredCORSOrigins(outputs, ""); corsErr == nil {
		corsValue = strings.Join(corsOrigins, ",")
	}
	inputs = append(inputs, "CORS_ALLOWED_ORIGINS="+corsValue)
	for _, name := range []string{
		"ENTRA_EXTERNAL_ID_ISSUER",
		"ENTRA_API_CLIENT_ID",
		"ENTRA_TENANT_ID",
		"ENTRA_JWKS_URI",
		"ENTRA_DISCOVERY_URL",
		"MCP_RESOURCE_URL",
		"MCP_AUTHORIZATION_SERVERS",
		"INTEGRATION_ALLOWED_SCOPES",
		"INTEGRATION_ALLOWED_CLIENT_IDS",
	} {
		inputs = append(inputs, name+"="+o.lookupSetting(outputs, name))
	}
	return o.infraFingerprint(inputs...)
}

const webIdentityPrerequisiteGuidance = "Run ./tools/shims/memwell provision all --action create --bootstrap-identity --admin-consent --reconcile-identity --yes (or ./tools/shims/memwell identity bootstrap --authorize --admin-consent), then retry provisioning; you can also set ENTRA_EXTERNAL_ID_ISSUER, ENTRA_API_CLIENT_ID and ENTRA_SPA_CLIENT_ID explicitly."

// webPublishRequested reports whether this create run will publish the web
// shell, which requires generated OIDC runtime configuration.
func (o *Options) webPublishRequested() bool {
	return o.Action == "create" && !o.BicepOnly && o.DeploymentMode == "all" &&
		(o.Only == "" || o.Only == "functions")
}

// validateWebPublishPrerequisites fails before any Azure mutation when a run
// that publishes web cannot generate the required browser runtime config.
func (o *Options) validateWebPublishPrerequisites() error {
	if !o.webPublishRequested() {
		return nil
	}
	return publish.ValidateWebRuntimeAuth(o.Lookup, o.loadOutputs())
}

func (o *Options) reportWebPublishPrerequisiteFailure(err error) {
	o.Log.Error(err.Error())
	o.Log.Error(webIdentityPrerequisiteGuidance)
	o.setUnattachedFailureWithNextStep(
		"Provisioning environment",
		1,
		"missing Entra External ID web configuration: "+err.Error(),
		webIdentityPrerequisiteGuidance,
	)
}

// ProvisionFoundation deploys the environment foundation.
func ProvisionFoundation(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-foundation")
	enableKeyVaultPrivateEndpoint := opts.envBool("ENABLE_KEYVAULT_PRIVATE_ENDPOINT", false)
	if err := opts.validateProfileOverrides(); err != nil {
		opts.Log.Error(err.Error())
		opts.failPhase(phaseFoundation, 1, invalidProfileConfigReason)
		return 1
	}
	fingerprint := opts.foundationFingerprint(enableKeyVaultPrivateEndpoint)
	opts.beginPhase(phaseFoundation, "")
	opts.declareOperation(phaseFoundation, "", opCheckResourceGroup, "Check foundation resource group")
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:foundation", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "foundation", opts.saveFoundationOutputs) {
		opts.skipOperation(phaseFoundation, "", opCheckResourceGroup, cacheHitReason)
		opts.skipPhase(phaseFoundation, cacheHitReason)
		return 0
	}
	opts.startOperation(phaseFoundation, "", opCheckResourceGroup, "Check foundation resource group")
	rc := provisionFoundationWork(ctx, opts, fingerprint, enableKeyVaultPrivateEndpoint)
	if rc != 0 {
		opts.failPhase(phaseFoundation, rc, "foundation deployment failed")
		return rc
	}
	detail := ""
	if opts.Action == actionWhatIf {
		detail = whatIfCompleteDetail
	}
	opts.completePhase(phaseFoundation, detail)
	return 0
}

func provisionFoundationWork(
	ctx context.Context,
	opts Options,
	fingerprint string,
	enableKeyVaultPrivateEndpoint bool,
) int {
	cfg := opts.Config
	depName := opts.deploymentName(ctx) + "-foundation"

	opts.runAzAccountSet(ctx)
	groupState, rc := opts.ensureResourceGroup(ctx)
	if rc != 0 {
		opts.failOperation(phaseFoundation, "", opCheckResourceGroup, "could not ensure resource group")
		return rc
	}
	opts.succeedOperation(phaseFoundation, "", opCheckResourceGroup, "existing state: "+groupState)
	if opts.Action == "create" && groupState == "absent" {
		opts.clearEnvironmentCache()
	}
	if cfg.Profile().Name == config.EnvironmentDev {
		opts.startOperation(phaseFoundation, "", opGrantKeyVault, "Granting Key Vault write access")
		opts.Log.Info("Granting Key Vault write access in " + cfg.RGName + "...")
		opts.grantKVWriteAccess(ctx, "/subscriptions/"+cfg.SubscriptionID+"/resourceGroups/"+cfg.RGName)
		opts.succeedOperation(phaseFoundation, "", opGrantKeyVault, "")
	} else {
		opts.declareOperation(phaseFoundation, "", opGrantKeyVault, "Granting Key Vault write access")
		opts.skipOperation(phaseFoundation, "", opGrantKeyVault, "non-dev environment")
		opts.Log.Info("Skipping interactive developer Key Vault grant (non-dev environment).")
	}

	opts.startOperation(phaseFoundation, "", opDeploy, "Deploy foundation.bicep")
	rc = opts.withDeploymentProgress(phaseFoundation, opDeploy, func() int {
		return opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "foundation.bicep",
			"developerPrincipalObjectId="+cfg.DeveloperObjectID,
			"deploymentPrincipalObjectId="+opts.deploymentPrincipalObjectID(),
			fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", enableKeyVaultPrivateEndpoint),
			fmt.Sprintf("enableDevSyntheticUsers=%t", cfg.DevSyntheticUsersEnabled()),
		)...)
	})
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Detail("Foundation what-if completed.")
		return 0
	}

	opts.startOperation(phaseFoundation, "", opSaveOutputs, "Save foundation outputs")
	if opts.saveFoundationOutputs(ctx, depName, false) != 0 {
		opts.failOperation(phaseFoundation, "", opSaveOutputs, "saving foundation outputs failed")
		return 1
	}
	opts.succeedOperation(phaseFoundation, "", opSaveOutputs, "")
	opts.Log.Detail("Foundation provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:foundation", fingerprint)
	}
	return 0
}

// ProvisionDatabases deploys Cosmos DB and Key Vault content.
func ProvisionDatabases(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-databases")
	if err := opts.validateProfileOverrides(); err != nil {
		opts.Log.Error(err.Error())
		opts.failPhase(phaseDatabases, 1, invalidProfileConfigReason)
		return 1
	}
	outputs := opts.loadOutputs()
	fingerprint := opts.databasesFingerprint(outputs)
	opts.beginPhase(phaseDatabases, "")
	opts.declareOperation(phaseDatabases, "", opPrepare, "Validate database prerequisites")
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:databases", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "databases", opts.saveDatabasesOutputs) {
		opts.skipOperation(phaseDatabases, "", opPrepare, cacheHitReason)
		opts.skipPhase(phaseDatabases, cacheHitReason)
		return 0
	}
	opts.startOperation(phaseDatabases, "", opPrepare, "Validate database prerequisites")
	rc := provisionDatabasesWork(ctx, opts, fingerprint)
	if rc != 0 {
		opts.failPhase(phaseDatabases, rc, "database deployment failed")
		return rc
	}
	detail := ""
	if opts.Action == actionWhatIf {
		detail = whatIfCompleteDetail
	}
	opts.completePhase(phaseDatabases, detail)
	return 0
}

func provisionDatabasesWork(ctx context.Context, opts Options, fingerprint string) int {
	cfg := opts.Config
	opts.Log.Step("Provisioning databases...")
	depName := opts.deploymentName(ctx) + "-databases"
	outputs := opts.loadOutputs()
	if rc := opts.validateDatabasesConfig(cfg); rc != 0 {
		return rc
	}
	if rc := opts.validateDatabasesPrerequisites(outputs); rc != 0 {
		return rc
	}
	opts.runAzAccountSet(ctx)
	opts.succeedOperation(phaseDatabases, "", opPrepare, "configuration valid")

	if rc := opts.deployDatabases(ctx, depName, outputs); rc != 0 {
		return rc
	}
	return opts.finishDatabasesWork(ctx, depName, fingerprint)
}

func (o *Options) validateDatabasesPrerequisites(outputs *config.Outputs) int {
	if o.Action != actionWhatIf && !o.Config.PrivateNetworkingRequired() {
		return 0
	}
	missing := o.missingWhatIfOutputs(outputs, o.requiredDatabaseOutputPaths())
	if len(missing) == 0 {
		return 0
	}
	if o.Action == actionWhatIf {
		o.failOperation(phaseDatabases, "", opPrepare, missingDepsReason)
		return o.reportMissingDependencies(missing)
	}
	o.Log.Error("Missing required foundation outputs for databases: " + strings.Join(missing, ", "))
	o.failOperation(phaseDatabases, "", opPrepare, missingDepsReason)
	return 1
}

func (o *Options) validateDatabasesConfig(cfg config.Config) int {
	if err := cfg.ValidateCosmos(); err != nil {
		o.Log.Error(err.Error())
		o.failOperation(phaseDatabases, "", opPrepare, "invalid Cosmos configuration")
		return 1
	}
	return 0
}

func (o *Options) deployDatabases(ctx context.Context, depName string, outputs *config.Outputs) int {
	cfg := o.Config
	fid := outputs.GetString(outputFoundationIdentityPrincipalID)
	o.startOperation(phaseDatabases, "", opDeploy, "Deploy databases.bicep")
	return o.withDeploymentProgress(phaseDatabases, opDeploy, func() int {
		return o.runDatabasesDeployment(ctx, cfg.RGName, depName, o.databasesDeploymentArgs(depName, outputs, fid)...)
	})
}

func (o *Options) databasesDeploymentArgs(depName string, outputs *config.Outputs, fid string) []string {
	cfg := o.Config
	privateProfile := cfg.PrivateNetworkingRequired()
	args := []string{
		"keyVaultName=" + cfg.VaultName,
		"cosmosAccountName=" + cfg.CosmosAccountName,
		paramCosmosDatabase + cfg.CosmosDatabase,
		"cosmosMode=" + cfg.CosmosMode,
		fmt.Sprintf("enableFreeTier=%t", cfg.CosmosFreeTier),
		fmt.Sprintf("cosmosSharedThroughput=%d", cfg.CosmosSharedThroughput),
		"developerPrincipalObjectId=" + cfg.DeveloperObjectID,
		"deploymentPrincipalObjectId=" + o.deploymentPrincipalObjectID(),
		"signedInPrincipalObjectId=" + o.signedInPrincipalObjectID(),
		fmt.Sprintf("identityPrincipalIds=['%s']", fid),
		"privateEndpointsSubnetId=" + o.networkOutput(outputs, paramPrivateEndpointsSubnetID),
		"cosmosPrivateDnsZoneId=" + o.networkOutput(outputs, paramCosmosPrivateDnsZoneID),
		"keyVaultPrivateDnsZoneId=" + o.networkOutput(outputs, paramKeyVaultPrivateDnsZoneID),
		fmt.Sprintf("disableCosmosPublicNetworkAccess=%t", o.disableCosmosPublicNetworkAccess()),
		fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", privateProfile && o.envBool("ENABLE_KEYVAULT_PRIVATE_ENDPOINT", false)),
		fmt.Sprintf("enableDevSyntheticUsers=%t", cfg.DevSyntheticUsersEnabled()),
	}
	return o.deploymentArgs(depName, "databases.bicep", args...)
}

func (o *Options) finishDatabasesWork(ctx context.Context, depName, fingerprint string) int {
	if o.Action == actionWhatIf {
		if !o.promptWhatIf() {
			return 1
		}
		o.Log.Detail("Databases what-if completed.")
		return 0
	}
	o.startOperation(phaseDatabases, "", opSaveOutputs, "Save database outputs")
	if o.saveDatabasesOutputs(ctx, depName, false) != 0 {
		o.failOperation(phaseDatabases, "", opSaveOutputs, "saving database outputs failed")
		return 1
	}
	o.succeedOperation(phaseDatabases, "", opSaveOutputs, "")
	o.Log.Detail("Databases provisioned.")
	if o.Action == "create" {
		o.recordSuccess("env:databases", fingerprint)
	}
	return 0
}

const (
	defaultSWASku = "Free"
	swaSkuEnv     = "SWA_SKU"
)

// resolveSWASku returns the target Static Web App SKU. Free is the default;
// Standard is allowed only as an explicit owner fallback.
func (o *Options) resolveSWASku() (string, error) {
	raw := strings.TrimSpace(o.Lookup(swaSkuEnv))
	if raw == "" {
		return defaultSWASku, nil
	}
	switch strings.ToLower(raw) {
	case "free":
		return "Free", nil
	case "standard":
		return "Standard", nil
	default:
		return "", fmt.Errorf("invalid %s %q (expected Free or Standard)", swaSkuEnv, raw)
	}
}

// ProvisionFunctions deploys the Functions and BFF hosting infrastructure and
// publishes the Functions, BFF and web artifacts on create runs.
func ProvisionFunctions(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-functions")
	if err := opts.validateProfileOverrides(); err != nil {
		opts.Log.Error(err.Error())
		opts.failPhase(phaseFunctions, 1, invalidProfileConfigReason)
		return 1
	}
	if _, err := opts.resolveSWASku(); err != nil {
		opts.Log.Error(err.Error())
		opts.failPhase(phaseFunctions, 1, invalidProfileConfigReason)
		return 1
	}
	outputs := opts.loadOutputs()
	fingerprint := opts.functionsFingerprint(outputs)
	opts.beginPhase(phaseFunctions, "")
	opts.declareOperation(phaseFunctions, "", opPrepare, "Prepare functions deployment")
	bicepCacheHit, finished := opts.handleFunctionsCache(ctx, fingerprint)
	if finished {
		return 0
	}
	if !bicepCacheHit {
		if rc := opts.runFunctionsBicep(ctx, outputs, fingerprint); rc != 0 {
			return rc
		}
	}
	if opts.Action == "create" && !opts.BicepOnly {
		if rc := opts.reconcileRuntimeAfterInfrastructure(ctx); rc != 0 {
			return rc
		}
		if rc := opts.publishFunctionsArtifacts(ctx); rc != 0 {
			return rc
		}
	}
	if opts.Action == "create" {
		opts.recordSuccess("env:functions", opts.functionsFingerprint(opts.loadOutputs()))
	}
	detail := ""
	if opts.Action == actionWhatIf {
		detail = whatIfCompleteDetail
	}
	opts.completePhase(phaseFunctions, detail)
	return 0
}

func (o *Options) handleFunctionsCache(ctx context.Context, fingerprint string) (cacheHit, finished bool) {
	if o.Action != "create" || !o.shouldSkip(ctx, "env:functions", fingerprint) {
		return false, false
	}
	if !o.refreshCachedOutputs(ctx, "functions", o.saveFunctionsOutputs) {
		return false, false
	}
	o.skipOperation(phaseFunctions, "", opPrepare, cacheHitReason)
	if !o.BicepOnly {
		return true, false
	}
	o.skipPhase(phaseFunctions, cacheHitReason)
	return true, true
}

func (o *Options) runFunctionsBicep(ctx context.Context, outputs *config.Outputs, fingerprint string) int {
	o.startOperation(phaseFunctions, "", opPrepare, "Prepare functions deployment")
	if rc := provisionFunctionsWork(ctx, *o, outputs, fingerprint); rc != 0 {
		o.failPhase(phaseFunctions, rc, "functions deployment failed")
		return rc
	}
	return 0
}

func (o *Options) publishFunctionsArtifacts(ctx context.Context) int {
	if o.Publisher == nil {
		if !o.requirePublisher {
			return 0
		}
		o.Log.Error("Publisher is not configured.")
		o.declareOperation(phaseFunctions, "", opPublishBFF, "Publish BFF")
		o.failOperation(phaseFunctions, "", opPublishBFF, "publisher is not configured")
		o.failPhase(phaseFunctions, 1, "publisher is not configured")
		return 1
	}
	if rc := o.publishFunctionsTarget(opPublishBFF, "Publish BFF", "publishing BFF failed", func() int {
		return o.Publisher.BFF(ctx, o.IgnoreCache)
	}); rc != 0 {
		return rc
	}
	return o.publishFunctionsTarget(opPublishWeb, "Publish web", "publishing web failed", func() int {
		return o.Publisher.Web(ctx)
	})
}

func (o *Options) publishFunctionsTarget(operationID, description, failureReason string, publish func() int) int {
	o.startOperation(phaseFunctions, "", operationID, description)
	if rc := publish(); rc != 0 {
		o.failOperation(phaseFunctions, "", operationID, failureReason)
		o.failPhase(phaseFunctions, rc, failureReason)
		return rc
	}
	o.succeedOperation(phaseFunctions, "", operationID, "")
	return 0
}

func provisionFunctionsWork(ctx context.Context, opts Options, outputs *config.Outputs, fingerprint string) int {
	cfg := opts.Config
	opts.Log.Step("Provisioning functions...")
	depName := opts.deploymentName(ctx) + "-functions"
	if opts.Action == actionWhatIf || cfg.PrivateNetworkingRequired() {
		missing := opts.missingWhatIfOutputs(outputs, opts.requiredFunctionOutputPaths())
		if len(missing) > 0 {
			opts.failOperation(phaseFunctions, "", opPrepare, missingDepsReason)
			if opts.Action == actionWhatIf {
				return opts.reportMissingDependencies(missing)
			}
			opts.Log.Error("Missing required outputs for functions: " + strings.Join(missing, ", "))
			return 1
		}
	}

	opts.runAzAccountSet(ctx)
	opts.succeedOperation(phaseFunctions, "", opPrepare, "configuration valid")
	opts.startOperation(phaseFunctions, "", opDeploy, "Deploy functions.bicep")
	swaSku, err := opts.resolveSWASku()
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	corsOrigins, err := opts.explicitCORSOrigins()
	if err != nil {
		opts.Log.Error("Invalid CORS configuration: " + err.Error())
		return 1
	}
	rc := opts.withDeploymentProgress(phaseFunctions, opDeploy, func() int {
		return opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "functions.bicep",
			"swaSku="+swaSku,
			"storageAccountName="+outputs.GetString("foundation.storageAccountName"),
			"bffDeploymentContainerName="+outputs.GetString("foundation.bffDeploymentContainerName"),
			"cosmosAccountEndpoint="+outputs.GetString(outputDatabasesCosmosAccountEndpoint),
			paramCosmosDatabase+outputs.GetString(outputDatabasesCosmosDatabaseName),
			"identityId="+outputs.GetString(outputFoundationIdentityID),
			"identityClientId="+outputs.GetString(outputFoundationIdentityClientID),
			"appInsightsConnectionString="+outputs.GetString(outputFoundationAppInsightsConnectionString),
			"corsAllowedOrigins="+strings.Join(corsOrigins, ","),
			"bffFunctionsSubnetId="+opts.networkOutput(outputs, paramBffFunctionsSubnetID),
			"entraIssuer="+opts.lookupSetting(outputs, "ENTRA_EXTERNAL_ID_ISSUER"),
			"entraApiClientId="+opts.lookupSetting(outputs, "ENTRA_API_CLIENT_ID"),
			"entraTenantId="+opts.lookupSetting(outputs, "ENTRA_TENANT_ID"),
			"entraJwksUri="+opts.lookupSetting(outputs, "ENTRA_JWKS_URI"),
			"entraDiscoveryUrl="+opts.lookupSetting(outputs, "ENTRA_DISCOVERY_URL"),
			"mcpResourceUrl="+opts.lookupSetting(outputs, "MCP_RESOURCE_URL"),
			"mcpAuthorizationServers="+opts.lookupSetting(outputs, "MCP_AUTHORIZATION_SERVERS"),
			"integrationAllowedScopes="+opts.lookup("INTEGRATION_ALLOWED_SCOPES"),
			"integrationAllowedClientIds="+opts.lookup("INTEGRATION_ALLOWED_CLIENT_IDS"),
			fmt.Sprintf("enableDevSyntheticUsers=%t", cfg.DevSyntheticUsersEnabled()),
		)...)
	})
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Detail("Functions what-if completed.")
		return 0
	}

	opts.startOperation(phaseFunctions, "", opSaveOutputs, "Save functions outputs")
	if opts.saveFunctionsOutputs(ctx, depName, false) != 0 {
		opts.failOperation(phaseFunctions, "", opSaveOutputs, "saving functions outputs failed")
		return 1
	}
	opts.succeedOperation(phaseFunctions, "", opSaveOutputs, "")
	opts.Log.Detail("Functions provisioned.")
	return 0
}

func (o *Options) runDatabasesDeployment(ctx context.Context, rgName, depName string, args ...string) int {
	const maxAttempts = 3
	reporter, hasReporter := o.Sub.Progress.(*viewDeploymentReporter)
	if hasReporter {
		reporter.deferFailure = true
		defer func() { reporter.deferFailure = false }()
	}
	for attempt := 1; ; attempt++ {
		rc := o.Sub.Run(ctx, rgName, depName, args...)
		if rc == 0 {
			if hasReporter {
				reporter.pendingFailure = nil
			}
			return 0
		}
		if attempt >= maxAttempts || !isBusyDatabaseFailure(o.Sub.LastOutput) {
			if hasReporter {
				reporter.flushDeferredFailure()
			}
			return rc
		}
		delay := time.Duration(attempt) * 10 * time.Second
		o.Log.Warn(fmt.Sprintf(
			"Databases deployment hit a transient Azure busy failure (attempt %d/%d); retrying in %s...",
			attempt, maxAttempts, delay,
		))
		if o.Sleep != nil {
			o.Sleep(delay)
		}
	}
}

func isBusyDatabaseFailure(output string) bool {
	lower := strings.ToLower(output)
	return strings.Contains(lower, "serverisbusy") ||
		strings.Contains(lower, "busy processing another operation")
}
