package provision

import (
	"context"
	"fmt"
	"path/filepath"
	"strconv"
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

func (o *Options) infraFingerprint(inputs ...string) string {
	return cache.InfraFingerprint(o.Config.Root, inputs...)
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
	opts.Log.InitCommandLog("provision-foundation")
	enablePostgres := opts.envBool("ENABLE_POSTGRES", false)
	enablePostgresPrivateEndpoint := opts.envBool("ENABLE_POSTGRES_PRIVATE_ENDPOINT", false)
	enableKeyVaultPrivateEndpoint := opts.envBool("ENABLE_KEYVAULT_PRIVATE_ENDPOINT", false)
	if enablePostgresPrivateEndpoint && !enablePostgres {
		opts.Log.Error("ENABLE_POSTGRES_PRIVATE_ENDPOINT=true requires ENABLE_POSTGRES=true so the PostgreSQL private DNS zone is provisioned.")
		opts.failPhase(phaseFoundation, 1, "invalid PostgreSQL private endpoint configuration")
		return 1
	}
	fingerprint := opts.infraFingerprint(
		strings.Join(MessagingQueues, ","),
		fmt.Sprintf("enablePostgres=%t", enablePostgres),
		fmt.Sprintf("enablePostgresPrivateEndpoint=%t", enablePostgresPrivateEndpoint),
		fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", enableKeyVaultPrivateEndpoint),
	)
	opts.beginPhase(phaseFoundation, "")
	opts.declareOperation(phaseFoundation, "", opCheckResourceGroup, "Check foundation resource group")
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:foundation", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "foundation", opts.saveFoundationOutputs) {
		opts.skipOperation(phaseFoundation, "", opCheckResourceGroup, "cache-hit")
		opts.skipPhase(phaseFoundation, "cache-hit")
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
		detail = "What-if analysis completed"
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
	if cfg.Environment == "dev" {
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
			fmt.Sprintf("enablePostgres=%t", enablePostgres),
			fmt.Sprintf("enablePostgresPrivateEndpoint=%t", enablePostgresPrivateEndpoint),
			fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", enableKeyVaultPrivateEndpoint),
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
	fingerprint := opts.infraFingerprint(strings.Join(MessagingQueues, ","), fmt.Sprintf("enablePostgres=%t", opts.Config.EnablePostgres))
	opts.beginPhase(phaseDatabases, "")
	opts.declareOperation(phaseDatabases, "", opPrepare, "Validate database prerequisites")
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:databases", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "databases", opts.saveDatabasesOutputs) {
		opts.skipOperation(phaseDatabases, "", opPrepare, "cache-hit")
		opts.skipPhase(phaseDatabases, "cache-hit")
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
		detail = "What-if analysis completed"
	}
	opts.completePhase(phaseDatabases, detail)
	return 0
}

func provisionDatabasesWork(ctx context.Context, opts Options, fingerprint string) int {
	cfg := opts.Config
	opts.Log.Step("Provisioning databases...")
	depName := opts.deploymentName(ctx) + "-databases"
	outputs := opts.loadOutputs()
	if opts.Action == actionWhatIf {
		if missing := opts.missingWhatIfOutputs(outputs, []string{
			outputFoundationIdentityPrincipalID,
			paramPrivateEndpointsSubnetID,
			paramCosmosPrivateDnsZoneID,
		}); len(missing) > 0 {
			opts.failOperation(phaseDatabases, "", opPrepare, "missing dependent outputs")
			return opts.reportMissingDependencies(missing)
		}
	}
	fid := outputs.GetString(outputFoundationIdentityPrincipalID)

	if err := cfg.ValidateCosmos(); err != nil {
		opts.Log.Error(err.Error())
		opts.failOperation(phaseDatabases, "", opPrepare, "invalid Cosmos configuration")
		return 1
	}
	if cfg.EnablePostgres && strings.TrimSpace(cfg.PostgresAdminPassword) == "" {
		opts.Log.Error("POSTGRES_ADMIN_PASSWORD is required when ENABLE_POSTGRES=true.")
		opts.failOperation(phaseDatabases, "", opPrepare, "missing Postgres admin password")
		return 1
	}
	opts.runAzAccountSet(ctx)
	opts.succeedOperation(phaseDatabases, "", opPrepare, "configuration valid")

	opts.declareOperation(phaseDatabases, "", opResolveClientIP, "Resolve client IP")
	clientIP := ""
	postgresPrivate := opts.envBool("ENABLE_POSTGRES_PRIVATE_ENDPOINT", false) &&
		strings.TrimSpace(outputs.GetString(paramPrivateEndpointsSubnetID)) != "" &&
		strings.TrimSpace(outputs.GetString(paramPostgresPrivateDnsZoneID)) != ""
	if !cfg.EnablePostgres {
		opts.skipOperation(phaseDatabases, "", opResolveClientIP, "Postgres disabled")
	} else {
		opts.startOperation(phaseDatabases, "", opResolveClientIP, "Resolve client IP")
		clientIP = opts.curlClientIP(ctx)
		if clientIP == "" {
			if postgresPrivate {
				opts.warnOperation(phaseDatabases, "", opResolveClientIP, "client IP unavailable; private endpoint does not need a firewall rule")
			} else {
				opts.failOperation(phaseDatabases, "", opResolveClientIP, "client IP unavailable for Postgres firewall rule")
				opts.Log.Error("Could not determine a public client IP for Postgres; set CLIENT_IP, enable the Postgres private endpoint, or leave ENABLE_POSTGRES=false.")
				return 1
			}
		} else {
			opts.succeedOperation(phaseDatabases, "", opResolveClientIP, "client IP resolved")
		}
	}

	opts.startOperation(phaseDatabases, "", opDeploy, "Deploy databases.bicep")
	rc := opts.withDeploymentProgress(phaseDatabases, opDeploy, func() int {
		return opts.runDatabasesDeployment(ctx, cfg.RGName, depName, opts.deploymentArgs(depName, "databases.bicep",
			"keyVaultName="+cfg.VaultName,
			"cosmosAccountName="+cfg.CosmosAccountName,
			paramCosmosDatabase+cfg.CosmosDatabase,
			"cosmosMode="+cfg.CosmosMode,
			fmt.Sprintf("enableFreeTier=%t", cfg.CosmosFreeTier),
			fmt.Sprintf("cosmosSharedThroughput=%d", cfg.CosmosSharedThroughput),
			fmt.Sprintf("enablePostgres=%t", cfg.EnablePostgres),
			"postgresKeyName="+opts.postgresKeyName(),
			"postgresClientIp="+clientIP,
			"postgresAdministratorPassword="+cfg.PostgresAdminPassword,
			"developerPrincipalObjectId="+cfg.DeveloperObjectID,
			fmt.Sprintf("identityPrincipalIds=['%s']", fid),
			"privateEndpointsSubnetId="+outputs.GetString(paramPrivateEndpointsSubnetID),
			"cosmosPrivateDnsZoneId="+outputs.GetString(paramCosmosPrivateDnsZoneID),
			"postgresPrivateDnsZoneId="+outputs.GetString(paramPostgresPrivateDnsZoneID),
			"keyVaultPrivateDnsZoneId="+outputs.GetString(paramKeyVaultPrivateDnsZoneID),
			fmt.Sprintf("disableCosmosPublicNetworkAccess=%t", opts.envBool("DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS", true)),
			fmt.Sprintf("enablePostgresPrivateEndpoint=%t", opts.envBool("ENABLE_POSTGRES_PRIVATE_ENDPOINT", false)),
			fmt.Sprintf("enableKeyVaultPrivateEndpoint=%t", opts.envBool("ENABLE_KEYVAULT_PRIVATE_ENDPOINT", false)),
		)...)
	})
	if rc != 0 {
		return rc
	}
	if opts.Action == actionWhatIf {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Detail("Databases what-if completed.")
		return 0
	}

	opts.startOperation(phaseDatabases, "", opSaveOutputs, "Save database outputs")
	if opts.saveDatabasesOutputs(ctx, depName, false) != 0 {
		opts.failOperation(phaseDatabases, "", opSaveOutputs, "saving database outputs failed")
		return 1
	}
	opts.succeedOperation(phaseDatabases, "", opSaveOutputs, "")
	opts.Log.Detail("Databases provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:databases", fingerprint)
	}
	return 0
}

// ProvisionFunctions deploys the Functions and BFF hosting infrastructure and
// publishes the Functions, BFF and web artifacts on create runs.
func ProvisionFunctions(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-functions")
	outputs := opts.loadOutputs()
	fingerprint := opts.infraFingerprint(
		strings.Join(MessagingQueues, ","),
		outputs.GetString(outputEventGridDomainEndpoint),
		fmt.Sprintf("enablePostgres=%t", opts.Config.EnablePostgres),
	)
	opts.beginPhase(phaseFunctions, "")
	opts.declareOperation(phaseFunctions, "", opPrepare, "Prepare functions deployment")
	bicepCacheHit := false
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:functions", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "functions", opts.saveFunctionsOutputs) {
		opts.skipOperation(phaseFunctions, "", opPrepare, "cache-hit")
		bicepCacheHit = true
		if opts.BicepOnly {
			opts.skipPhase(phaseFunctions, "cache-hit")
			return 0
		}
	}
	if !bicepCacheHit {
		opts.startOperation(phaseFunctions, "", opPrepare, "Prepare functions deployment")
		rc := provisionFunctionsWork(ctx, opts, outputs, fingerprint)
		if rc != 0 {
			opts.failPhase(phaseFunctions, rc, "functions deployment failed")
			return rc
		}
	}
	if opts.Action == "create" && !opts.BicepOnly {
		if opts.Publisher == nil {
			if opts.requirePublisher {
				opts.Log.Error("Publisher is not configured.")
				opts.declareOperation(phaseFunctions, "", opPublishFunctions, "Publish Functions code")
				opts.failOperation(phaseFunctions, "", opPublishFunctions, "publisher is not configured")
				opts.failPhase(phaseFunctions, 1, "publisher is not configured")
				return 1
			}
		} else {
			opts.startOperation(phaseFunctions, "", opPublishFunctions, "Publish Functions code")
			if pubRC := opts.Publisher.Functions(ctx, opts.IgnoreCache); pubRC != 0 {
				opts.failOperation(phaseFunctions, "", opPublishFunctions, "publishing functions failed")
				opts.failPhase(phaseFunctions, pubRC, "publishing functions failed")
				return pubRC
			}
			opts.succeedOperation(phaseFunctions, "", opPublishFunctions, "")
			opts.startOperation(phaseFunctions, "", opPublishBFF, "Publish BFF")
			if pubRC := opts.Publisher.BFF(ctx, opts.IgnoreCache); pubRC != 0 {
				opts.failOperation(phaseFunctions, "", opPublishBFF, "publishing BFF failed")
				opts.failPhase(phaseFunctions, pubRC, "publishing BFF failed")
				return pubRC
			}
			opts.succeedOperation(phaseFunctions, "", opPublishBFF, "")
			opts.startOperation(phaseFunctions, "", opPublishWeb, "Publish web")
			if pubRC := opts.Publisher.Web(ctx); pubRC != 0 {
				opts.failOperation(phaseFunctions, "", opPublishWeb, "publishing web failed")
				opts.failPhase(phaseFunctions, pubRC, "publishing web failed")
				return pubRC
			}
			opts.succeedOperation(phaseFunctions, "", opPublishWeb, "")
		}
	}
	detail := ""
	if opts.Action == actionWhatIf {
		detail = "What-if analysis completed"
	}
	opts.completePhase(phaseFunctions, detail)
	return 0
}

func provisionFunctionsWork(ctx context.Context, opts Options, outputs *config.Outputs, fingerprint string) int {
	cfg := opts.Config
	opts.Log.Step("Provisioning functions...")
	depName := opts.deploymentName(ctx) + "-functions"
	if opts.Action == actionWhatIf {
		missing := opts.missingWhatIfOutputs(outputs, []string{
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
			paramCoreFunctionsSubnetID,
			paramBffFunctionsSubnetID,
		})
		if len(missing) > 0 {
			opts.failOperation(phaseFunctions, "", opPrepare, "missing dependent outputs")
			return opts.reportMissingDependencies(missing)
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
			"coreFunctionsSubnetId="+outputs.GetString(paramCoreFunctionsSubnetID),
			"bffFunctionsSubnetId="+outputs.GetString(paramBffFunctionsSubnetID),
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
	outputs := opts.loadOutputs()
	fingerprint := opts.infraFingerprint(
		strings.Join(MessagingQueues, ","),
		outputs.GetString(outputFoundationMessagingQueueNamesCsv),
	)
	opts.beginPhase(phaseEventGrid, "")
	opts.declareOperation(phaseEventGrid, "", opPrepare, "Prepare Event Grid deployment")
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:eventgrid", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "eventgrid", opts.saveEventGridOutputs) {
		opts.skipOperation(phaseEventGrid, "", opPrepare, "cache-hit")
		opts.skipPhase(phaseEventGrid, "cache-hit")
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
		detail = "What-if analysis completed"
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
			"foundation.storageAccountId",
			outputFoundationStorageAccountName,
			"foundation.dlqContainerName",
			outputFoundationMessagingQueueNamesCsv,
		})
		if len(missing) > 0 {
			opts.failOperation(phaseEventGrid, "", opPrepare, "missing dependent outputs")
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
		"storageAccountId="+outputs.GetString("foundation.storageAccountId"),
		"storageAccountName="+outputs.GetString(outputFoundationStorageAccountName),
		"dlqContainerName="+outputs.GetString("foundation.dlqContainerName"),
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
