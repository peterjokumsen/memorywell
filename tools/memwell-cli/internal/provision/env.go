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
)

const (
	paramPrivateEndpointsSubnetID = "foundation.privateEndpointsSubnetId"
	paramCoreFunctionsSubnetID    = "foundation.coreFunctionsSubnetId"
	paramBffFunctionsSubnetID     = "foundation.bffFunctionsSubnetId"
	paramCosmosPrivateDnsZoneID   = "foundation.cosmosPrivateDnsZoneId"
	paramPostgresPrivateDnsZoneID = "foundation.postgresPrivateDnsZoneId"
	paramKeyVaultPrivateDnsZoneID = "foundation.keyVaultPrivateDnsZoneId"
	outputFoundationStorageID     = "foundation.storageAccountId"
	outputFoundationDLQContainer  = "foundation.dlqContainerName"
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

func (o *Options) postgresKeyName() string {
	if value := o.Lookup("POSTGRES_KEY_NAME"); value != "" {
		return value
	}
	return "postgres"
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

func (o *Options) foundationFingerprint(enablePostgres, enablePostgresPrivateEndpoint, enableKeyVaultPrivateEndpoint bool) string {
	inputs := append([]string{
		strings.Join(MessagingQueues, ","),
		fmt.Sprintf("enablePostgres=%t", enablePostgres),
		fmt.Sprintf("enablePostgresPrivateEndpoint=%t", enablePostgresPrivateEndpoint),
		fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", enableKeyVaultPrivateEndpoint),
	}, o.profileFingerprintInputs()...)
	return o.infraFingerprint(inputs...)
}

func (o *Options) databasesFingerprint(outputs *config.Outputs) string {
	inputs := append([]string{strings.Join(MessagingQueues, ",")}, o.profileFingerprintInputs()...)
	inputs = append(inputs,
		outputs.GetString(outputFoundationIdentityPrincipalID),
		o.networkOutput(outputs, paramPrivateEndpointsSubnetID),
		o.networkOutput(outputs, paramCosmosPrivateDnsZoneID),
		o.networkOutput(outputs, paramPostgresPrivateDnsZoneID),
		o.networkOutput(outputs, paramKeyVaultPrivateDnsZoneID),
	)
	return o.infraFingerprint(inputs...)
}

func (o *Options) functionsFingerprint(outputs *config.Outputs) string {
	inputs := append([]string{strings.Join(MessagingQueues, ",")}, o.profileFingerprintInputs()...)
	for _, path := range []string{
		outputEventGridDomainEndpoint,
		outputFoundationIdentityID,
		outputFoundationIdentityClientID,
		"foundation.storageAccountName",
		"foundation.deploymentContainerName",
		"foundation.bffDeploymentContainerName",
		outputFoundationAppInsightsConnectionString,
		outputDatabasesCosmosAccountEndpoint,
		outputDatabasesCosmosDatabaseName,
		outputDatabasesKeyVaultUri,
		paramCoreFunctionsSubnetID,
		paramBffFunctionsSubnetID,
	} {
		inputs = append(inputs, o.networkOutput(outputs, path))
	}
	return o.infraFingerprint(inputs...)
}

func (o *Options) eventGridFingerprint(outputs *config.Outputs) string {
	inputs := append([]string{
		strings.Join(MessagingQueues, ","),
		outputs.GetString(outputFoundationMessagingQueueNamesCsv),
		outputs.GetString(outputFoundationIdentityPrincipalID),
		outputs.GetString(outputFoundationStorageID),
		outputs.GetString(outputFoundationStorageAccountName),
		outputs.GetString(outputFoundationDLQContainer),
	}, o.profileFingerprintInputs()...)
	return o.infraFingerprint(inputs...)
}

// ProvisionFoundation deploys the environment foundation.
func ProvisionFoundation(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-foundation")
	enablePostgres := opts.envBool("ENABLE_POSTGRES", false)
	enablePostgresPrivateEndpoint := opts.envBool("ENABLE_POSTGRES_PRIVATE_ENDPOINT", false)
	enableKeyVaultPrivateEndpoint := opts.envBool("ENABLE_KEYVAULT_PRIVATE_ENDPOINT", false)
	if err := opts.validateProfileOverrides(); err != nil {
		opts.Log.Error(err.Error())
		opts.failPhase(phaseFoundation, 1, invalidProfileConfigReason)
		return 1
	}
	fingerprint := opts.foundationFingerprint(enablePostgres, enablePostgresPrivateEndpoint, enableKeyVaultPrivateEndpoint)
	opts.beginPhase(phaseFoundation, "")
	opts.declareOperation(phaseFoundation, "", opCheckResourceGroup, "Check foundation resource group")
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:foundation", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "foundation", opts.saveFoundationOutputs) {
		opts.skipOperation(phaseFoundation, "", opCheckResourceGroup, cacheHitReason)
		opts.skipPhase(phaseFoundation, cacheHitReason)
		return 0
	}
	opts.startOperation(phaseFoundation, "", opCheckResourceGroup, "Check foundation resource group")
	rc := provisionFoundationWork(ctx, opts, fingerprint, enablePostgres, enablePostgresPrivateEndpoint, enableKeyVaultPrivateEndpoint)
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
	enablePostgres, enablePostgresPrivateEndpoint, enableKeyVaultPrivateEndpoint bool,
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
			fmt.Sprintf("enablePostgres=%t", enablePostgres),
			fmt.Sprintf("enablePostgresPrivateEndpoint=%t", enablePostgresPrivateEndpoint),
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

// ProvisionDatabases deploys Cosmos DB, PostgreSQL and Key Vault content.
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

	clientIP, rc := opts.resolveDatabaseClientIP(ctx, cfg, outputs)
	if rc != 0 {
		return rc
	}
	if rc := opts.deployDatabases(ctx, depName, outputs, clientIP); rc != 0 {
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
	if !cfg.EnablePostgres || strings.TrimSpace(cfg.PostgresAdminPassword) != "" {
		return 0
	}
	o.Log.Error("POSTGRES_ADMIN_PASSWORD is required when ENABLE_POSTGRES=true.")
	o.failOperation(phaseDatabases, "", opPrepare, "missing Postgres admin password")
	return 1
}

func (o *Options) resolveDatabaseClientIP(ctx context.Context, cfg config.Config, outputs *config.Outputs) (string, int) {
	const operationDescription = "Resolve client IP"
	o.declareOperation(phaseDatabases, "", opResolveClientIP, operationDescription)
	if !cfg.EnablePostgres {
		o.skipOperation(phaseDatabases, "", opResolveClientIP, "Postgres disabled")
		return "", 0
	}
	o.startOperation(phaseDatabases, "", opResolveClientIP, operationDescription)
	clientIP := o.curlClientIP(ctx)
	if clientIP != "" {
		o.succeedOperation(phaseDatabases, "", opResolveClientIP, "client IP resolved")
		return clientIP, 0
	}
	if postgresUsesPrivateNetworking(o, outputs) {
		o.warnOperation(phaseDatabases, "", opResolveClientIP, "client IP unavailable; private endpoint does not need a firewall rule")
		return "", 0
	}
	o.failOperation(phaseDatabases, "", opResolveClientIP, "client IP unavailable for Postgres firewall rule")
	o.Log.Error("Could not determine a public client IP for Postgres; set CLIENT_IP, enable the Postgres private endpoint, or leave ENABLE_POSTGRES=false.")
	return "", 1
}

func postgresUsesPrivateNetworking(opts *Options, outputs *config.Outputs) bool {
	if !opts.Config.PrivateNetworkingRequired() {
		return false
	}
	return opts.envBool("ENABLE_POSTGRES_PRIVATE_ENDPOINT", false) &&
		strings.TrimSpace(outputs.GetString(paramPrivateEndpointsSubnetID)) != "" &&
		strings.TrimSpace(outputs.GetString(paramPostgresPrivateDnsZoneID)) != ""
}

func (o *Options) deployDatabases(ctx context.Context, depName string, outputs *config.Outputs, clientIP string) int {
	cfg := o.Config
	fid := outputs.GetString(outputFoundationIdentityPrincipalID)
	o.startOperation(phaseDatabases, "", opDeploy, "Deploy databases.bicep")
	return o.withDeploymentProgress(phaseDatabases, opDeploy, func() int {
		return o.runDatabasesDeployment(ctx, cfg.RGName, depName, o.databasesDeploymentArgs(depName, outputs, fid, clientIP)...)
	})
}

func (o *Options) databasesDeploymentArgs(depName string, outputs *config.Outputs, fid, clientIP string) []string {
	cfg := o.Config
	privateProfile := cfg.PrivateNetworkingRequired()
	args := []string{
		"keyVaultName=" + cfg.VaultName,
		"cosmosAccountName=" + cfg.CosmosAccountName,
		paramCosmosDatabase + cfg.CosmosDatabase,
		"cosmosMode=" + cfg.CosmosMode,
		fmt.Sprintf("enableFreeTier=%t", cfg.CosmosFreeTier),
		fmt.Sprintf("cosmosSharedThroughput=%d", cfg.CosmosSharedThroughput),
		fmt.Sprintf("enablePostgres=%t", cfg.EnablePostgres),
		"postgresKeyName=" + o.postgresKeyName(),
		"postgresClientIp=" + clientIP,
		"postgresAdministratorPassword=" + cfg.PostgresAdminPassword,
		"developerPrincipalObjectId=" + cfg.DeveloperObjectID,
		"deploymentPrincipalObjectId=" + o.deploymentPrincipalObjectID(),
		"signedInPrincipalObjectId=" + o.signedInPrincipalObjectID(),
		fmt.Sprintf("identityPrincipalIds=['%s']", fid),
		"privateEndpointsSubnetId=" + o.networkOutput(outputs, paramPrivateEndpointsSubnetID),
		"cosmosPrivateDnsZoneId=" + o.networkOutput(outputs, paramCosmosPrivateDnsZoneID),
		"postgresPrivateDnsZoneId=" + o.networkOutput(outputs, paramPostgresPrivateDnsZoneID),
		"keyVaultPrivateDnsZoneId=" + o.networkOutput(outputs, paramKeyVaultPrivateDnsZoneID),
		fmt.Sprintf("disableCosmosPublicNetworkAccess=%t", o.disableCosmosPublicNetworkAccess()),
		fmt.Sprintf("enablePostgresPrivateEndpoint=%t", privateProfile && o.envBool("ENABLE_POSTGRES_PRIVATE_ENDPOINT", false)),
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
		if rc := opts.publishFunctionsArtifacts(ctx); rc != 0 {
			return rc
		}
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
		o.declareOperation(phaseFunctions, "", opPublishFunctions, "Publish Functions code")
		o.failOperation(phaseFunctions, "", opPublishFunctions, "publisher is not configured")
		o.failPhase(phaseFunctions, 1, "publisher is not configured")
		return 1
	}
	if rc := o.publishFunctionsTarget(opPublishFunctions, "Publish Functions code", "publishing functions failed", func() int {
		return o.Publisher.Functions(ctx, o.IgnoreCache)
	}); rc != 0 {
		return rc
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
	rc := opts.withDeploymentProgress(phaseFunctions, opDeploy, func() int {
		return opts.Sub.Run(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "functions.bicep",
			"storageAccountName="+outputs.GetString("foundation.storageAccountName"),
			"deploymentContainerName="+outputs.GetString("foundation.deploymentContainerName"),
			"bffDeploymentContainerName="+outputs.GetString("foundation.bffDeploymentContainerName"),
			"cosmosAccountEndpoint="+outputs.GetString(outputDatabasesCosmosAccountEndpoint),
			paramCosmosDatabase+outputs.GetString(outputDatabasesCosmosDatabaseName),
			"identityId="+outputs.GetString(outputFoundationIdentityID),
			"identityClientId="+outputs.GetString(outputFoundationIdentityClientID),
			"appInsightsConnectionString="+outputs.GetString(outputFoundationAppInsightsConnectionString),
			"corsAllowedOrigins="+opts.Lookup("CORS_ALLOWED_ORIGINS"),
			"keyVaultUri="+outputs.GetString(outputDatabasesKeyVaultUri),
			fmt.Sprintf("enablePostgres=%t", cfg.EnablePostgres),
			"postgresConnKey="+opts.postgresKeyName(),
			"eventGridDomainEndpoint="+outputs.GetString(outputEventGridDomainEndpoint),
			"coreFunctionsSubnetId="+opts.networkOutput(outputs, paramCoreFunctionsSubnetID),
			"bffFunctionsSubnetId="+opts.networkOutput(outputs, paramBffFunctionsSubnetID),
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
	if opts.Action == "create" {
		opts.recordSuccess("env:functions", fingerprint)
	}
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
			"Databases deployment hit a transient PostgreSQL busy failure (attempt %d/%d); retrying in %s...",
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

func validateMessagingQueueRouting(queueCSV string) []string {
	available := map[string]bool{}
	for _, entry := range strings.Split(queueCSV, ",") {
		if name := strings.TrimSpace(entry); name != "" {
			available[name] = true
		}
	}
	var missing []string
	for _, required := range MessagingQueues {
		if !available[required] {
			missing = append(missing, required)
		}
	}
	return missing
}

// validateMessagingQueueOutputs prevents Event Grid subscriptions from being
// deployed when the foundation storage queues are missing or stale.
func (o *Options) validateMessagingQueueOutputs(outputs *config.Outputs) int {
	queueCSV := outputs.GetString(outputFoundationMessagingQueueNamesCsv)
	missing := validateMessagingQueueRouting(queueCSV)
	if len(missing) > 0 {
		o.Log.Error("Storage queue routing is incomplete or missing: " + strings.Join(missing, ", "))
		o.Log.Error("Provision/refresh the foundation storage queues before Event Grid subscriptions.")
		return 1
	}
	return 0
}

// ProvisionEventGrid deploys the Event Grid domain, direct Storage Queue
// subscriptions and messaging alerts independently of Function app startup.
func ProvisionEventGrid(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-eventgrid")
	if err := opts.Config.ValidateProfile(); err != nil {
		opts.Log.Error(err.Error())
		opts.failPhase(phaseEventGrid, 1, invalidProfileConfigReason)
		return 1
	}
	outputs := opts.loadOutputs()
	fingerprint := opts.eventGridFingerprint(outputs)
	opts.beginPhase(phaseEventGrid, "")
	opts.declareOperation(phaseEventGrid, "", opPrepare, "Prepare Event Grid deployment")
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:eventgrid", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "eventgrid", opts.saveEventGridOutputs) {
		opts.skipOperation(phaseEventGrid, "", opPrepare, cacheHitReason)
		opts.skipPhase(phaseEventGrid, cacheHitReason)
		return 0
	}
	opts.startOperation(phaseEventGrid, "", opPrepare, "Prepare Event Grid deployment")
	rc := provisionEventGridWork(ctx, opts, outputs, fingerprint)
	if rc != 0 {
		opts.failPhase(phaseEventGrid, rc, "eventgrid deployment failed")
		return rc
	}
	detail := ""
	if opts.Action == actionWhatIf {
		detail = whatIfCompleteDetail
	}
	opts.completePhase(phaseEventGrid, detail)
	return 0
}

func provisionEventGridWork(ctx context.Context, opts Options, outputs *config.Outputs, fingerprint string) int {
	cfg := opts.Config
	opts.Log.Step("Provisioning eventgrid...")
	depName := opts.deploymentName(ctx) + "-eventgrid"
	if opts.Action == actionWhatIf {
		missing := opts.missingWhatIfOutputs(outputs, []string{
			outputFoundationIdentityPrincipalID,
			outputFoundationStorageID,
			outputFoundationStorageAccountName,
			outputFoundationDLQContainer,
			outputFoundationMessagingQueueNamesCsv,
		})
		if len(missing) > 0 {
			opts.failOperation(phaseEventGrid, "", opPrepare, missingDepsReason)
			return opts.reportMissingDependencies(missing)
		}
	}
	opts.runAzAccountSet(ctx)
	if rc := opts.validateMessagingQueueOutputs(outputs); rc != 0 {
		if opts.Log.DryRun() {
			opts.Log.Warn("Dry-run continuing with incomplete storage queue routing output.")
			opts.warnOperation(phaseEventGrid, "", opPrepare, "dry-run: queue routing incomplete")
		} else {
			opts.failOperation(phaseEventGrid, "", opPrepare, "storage queue routing incomplete or missing")
			return rc
		}
	} else {
		opts.succeedOperation(phaseEventGrid, "", opPrepare, "storage queue routing verified")
	}

	args := opts.deploymentArgs(depName, "eventgrid.bicep",
		"identityPrincipalId="+outputs.GetString(outputFoundationIdentityPrincipalID),
		"storageAccountId="+outputs.GetString(outputFoundationStorageID),
		"storageAccountName="+outputs.GetString(outputFoundationStorageAccountName),
		"dlqContainerName="+outputs.GetString(outputFoundationDLQContainer),
	)
	opts.startOperation(phaseEventGrid, "", opDeploy, "Deploy eventgrid.bicep")
	rc := opts.withDeploymentProgress(phaseEventGrid, opDeploy, func() int {
		return opts.runEventGridDeployment(ctx, cfg.RGName, depName, args)
	})
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Detail("Event Grid what-if completed.")
		return 0
	}
	opts.startOperation(phaseEventGrid, "", opSaveOutputs, "Save Event Grid outputs")
	if opts.saveEventGridOutputs(ctx, depName, false) != 0 {
		opts.failOperation(phaseEventGrid, "", opSaveOutputs, "saving Event Grid outputs failed")
		return 1
	}
	opts.succeedOperation(phaseEventGrid, "", opSaveOutputs, "")
	opts.Log.Detail("Event Grid provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:eventgrid", fingerprint)
	}
	return 0
}

func (o *Options) runEventGridDeployment(ctx context.Context, rgName, depName string, args []string) int {
	const maxAttempts = 5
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
		if attempt >= maxAttempts || !isRbacPropagationFailure(o.Sub.LastOutput) {
			if hasReporter {
				reporter.flushDeferredFailure()
			}
			return rc
		}
		delay := time.Duration(attempt) * 5 * time.Second
		o.Log.Warn(fmt.Sprintf(
			"Event Grid deployment hit a transient RBAC propagation failure (attempt %d/%d); retrying in %s...",
			attempt, maxAttempts, delay,
		))
		if o.Sleep != nil {
			o.Sleep(delay)
		}
	}
}

func isRbacPropagationFailure(output string) bool {
	lower := strings.ToLower(output)
	for _, marker := range []string{
		"authorizationfailed",
		"does not have authorization",
		"is not authorized to perform",
		"linkedauthorizationfailed",
		"role assignment",
		"principal does not exist",
	} {
		if strings.Contains(lower, marker) {
			return true
		}
	}
	return false
}
