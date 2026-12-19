package provision

import (
	"context"
	"fmt"
	"path/filepath"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
)

// ensureResourceGroup reports the group state and creates it when absent.
func (o *Options) ensureResourceGroup(ctx context.Context) (string, int) {
	cfg := o.Config
	o.Log.Info("Checking resource group " + cfg.RGName + " state...")
	result := o.Az.Capture(ctx, az.AZ(
		"group", "show", "--name", cfg.RGName,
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
		o.Az.Run(ctx, az.AZ("group", "create", "--name", cfg.RGName, "--location", cfg.Location))
	}
	return state, 0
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
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:foundation", fingerprint) {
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

	rc := opts.Sub.Run(ctx, cfg.RGName, depName,
		opts.Action,
		"--location", cfg.Location,
		"--name", depName,
		"--template-file", filepath.Join(cfg.Root, "infra", "foundation.bicep"),
		"--parameters",
		"location="+cfg.Location,
		"baseName="+cfg.BaseName,
		"environment="+cfg.Environment,
		"resourceGroupName="+cfg.RGName,
		"sharedResourceGroupName="+cfg.SharedRGName,
		"acrName="+cfg.SharedACRName,
		"developerPrincipalObjectId="+cfg.DeveloperObjectID,
	)
	if rc != 0 {
		return rc
	}
	if opts.Action == "what-if" {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Foundation what-if completed.")
		return 0
	}

	query := "[properties.outputs.identityId.value, " +
		"properties.outputs.identityClientId.value, " +
		"properties.outputs.identityPrincipalId.value, " +
		"properties.outputs.storageAccountName.value, " +
		"properties.outputs.storageAccountId.value, " +
		"properties.outputs.deploymentContainerName.value, " +
		"properties.outputs.bffDeploymentContainerName.value, " +
		"properties.outputs.dlqContainerName.value, " +
		"properties.outputs.monitorCustomerId.value, " +
		"properties.outputs.monitorWorkspaceId.value, " +
		"properties.outputs.monitorApiVersion.value, " +
		"properties.outputs.appInsightsConnectionString.value]"
	out, err := opts.Sub.FetchOutputs(ctx, depName, query, 12)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 12)
	outputs := opts.loadOutputs()
	outputs.SetUnit("foundation", map[string]any{
		"identityId":                  parts[0],
		"identityClientId":            parts[1],
		"identityPrincipalId":         parts[2],
		"storageAccountName":          parts[3],
		"storageAccountId":            parts[4],
		"deploymentContainerName":     parts[5],
		"bffDeploymentContainerName":  parts[6],
		"dlqContainerName":            parts[7],
		"monitorCustomerId":           parts[8],
		"monitorWorkspaceId":          parts[9],
		"monitorApiVersion":           parts[10],
		"appInsightsConnectionString": parts[11],
	})
	opts.saveOutputs(outputs)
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
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:databases", fingerprint) {
		return 0
	}
	opts.Log.Step("Provisioning databases...")
	depName := opts.deploymentName(ctx) + "-databases"
	outputs := opts.loadOutputs()
	if opts.Action == "what-if" {
		if missing := opts.missingWhatIfOutputs(outputs, []string{"foundation.identityPrincipalId"}); len(missing) > 0 {
			return opts.reportMissingDependencies(missing)
		}
	}
	fid := outputs.GetString("foundation.identityPrincipalId")

	opts.runAzAccountSet(ctx)
	clientIP := opts.curlClientIP(ctx)

	rc := opts.Sub.Run(ctx, cfg.RGName, depName,
		opts.Action,
		"--location", cfg.Location,
		"--name", depName,
		"--template-file", filepath.Join(cfg.Root, "infra", "databases.bicep"),
		"--parameters",
		"location="+cfg.Location,
		"baseName="+cfg.BaseName,
		"environment="+cfg.Environment,
		"resourceGroupName="+cfg.RGName,
		"keyVaultName="+cfg.VaultName,
		"cosmosAccountName="+cfg.CosmosAccountName,
		"cosmosDatabase="+cfg.CosmosDatabase,
		"postgresKeyName="+opts.postgresKeyName(),
		"postgresClientIp="+clientIP,
		"postgresAdministratorPassword="+cfg.PostgresAdminPassword,
		"developerPrincipalObjectId="+cfg.DeveloperObjectID,
		fmt.Sprintf("identityPrincipalIds=['%s']", fid),
	)
	if rc != 0 {
		return rc
	}
	if opts.Action == "what-if" {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Databases what-if completed.")
		return 0
	}

	query := "[properties.outputs.keyVaultUri.value, " +
		"properties.outputs.cosmosAccountEndpoint.value, " +
		"properties.outputs.cosmosDatabaseName.value, " +
		"properties.outputs.postgresServerName.value]"
	out, err := opts.Sub.FetchOutputs(ctx, depName, query, 4)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 4)
	outputs = opts.loadOutputs()
	outputs.SetUnit("databases", map[string]any{
		"keyVaultUri":           parts[0],
		"cosmosAccountEndpoint": parts[1],
		"cosmosDatabaseName":    parts[2],
		"postgresServerName":    parts[3],
	})
	opts.saveOutputs(outputs)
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
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:functions", fingerprint) {
		return 0
	}
	opts.Log.Step("Provisioning functions...")
	depName := opts.deploymentName(ctx) + "-functions"
	outputs := opts.loadOutputs()
	if opts.Action == "what-if" {
		missing := opts.missingWhatIfOutputs(outputs, []string{
			"foundation.identityId",
			"foundation.identityClientId",
			"foundation.storageAccountName",
			"foundation.deploymentContainerName",
			"foundation.bffDeploymentContainerName",
			"foundation.appInsightsConnectionString",
			"databases.cosmosAccountEndpoint",
			"databases.cosmosDatabaseName",
		})
		if len(missing) > 0 {
			return opts.reportMissingDependencies(missing)
		}
	}

	opts.runAzAccountSet(ctx)
	rc := opts.Sub.Run(ctx, cfg.RGName, depName,
		opts.Action,
		"--location", cfg.Location,
		"--name", depName,
		"--template-file", filepath.Join(cfg.Root, "infra", "functions.bicep"),
		"--parameters",
		"location="+cfg.Location,
		"baseName="+cfg.BaseName,
		"environment="+cfg.Environment,
		"resourceGroupName="+cfg.RGName,
		"storageAccountName="+outputs.GetString("foundation.storageAccountName"),
		"deploymentContainerName="+outputs.GetString("foundation.deploymentContainerName"),
		"bffDeploymentContainerName="+outputs.GetString("foundation.bffDeploymentContainerName"),
		"cosmosAccountEndpoint="+outputs.GetString("databases.cosmosAccountEndpoint"),
		"cosmosDatabase="+outputs.GetString("databases.cosmosDatabaseName"),
		"identityId="+outputs.GetString("foundation.identityId"),
		"identityClientId="+outputs.GetString("foundation.identityClientId"),
		"appInsightsConnectionString="+outputs.GetString("foundation.appInsightsConnectionString"),
	)
	if rc != 0 {
		return rc
	}
	if opts.Action == "what-if" {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Functions what-if completed.")
		return 0
	}

	query := "[properties.outputs.functionAppName.value, " +
		"properties.outputs.functionAppFqdn.value, " +
		"properties.outputs.functionLogUrl.value, " +
		"properties.outputs.serviceBusNamespaceName.value, " +
		"properties.outputs.bffFunctionAppName.value, " +
		"properties.outputs.bffFunctionAppFqdn.value]"
	out, err := opts.Sub.FetchOutputs(ctx, depName, query, 6)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 6)
	outputs = opts.loadOutputs()
	outputs.SetUnit("functions", map[string]any{
		"functionAppName":         parts[0],
		"functionAppFqdn":         parts[1],
		"functionLogUrl":          parts[2],
		"serviceBusNamespaceName": parts[3],
	})
	outputs.SetUnit("bff", map[string]any{
		"functionAppName": parts[4],
		"functionAppFqdn": parts[5],
	})
	opts.saveOutputs(outputs)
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
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:eventgrid", fingerprint) {
		return 0
	}
	opts.Log.Step("Provisioning eventgrid...")
	depName := opts.deploymentName(ctx) + "-eventgrid"
	outputs := opts.loadOutputs()
	if opts.Action == "what-if" {
		missing := opts.missingWhatIfOutputs(outputs, []string{
			"foundation.storageAccountId",
			"foundation.dlqContainerName",
			"functions.functionLogUrl",
		})
		if len(missing) > 0 {
			return opts.reportMissingDependencies(missing)
		}
	}

	opts.runAzAccountSet(ctx)
	rc := opts.Sub.Run(ctx, cfg.RGName, depName,
		opts.Action,
		"--location", cfg.Location,
		"--name", depName,
		"--template-file", filepath.Join(cfg.Root, "infra", "eventgrid.bicep"),
		"--parameters",
		"location="+cfg.Location,
		"baseName="+cfg.BaseName,
		"environment="+cfg.Environment,
		"resourceGroupName="+cfg.RGName,
		"storageAccountId="+outputs.GetString("foundation.storageAccountId"),
		"dlqContainerName="+outputs.GetString("foundation.dlqContainerName"),
		"functionLogUrl="+outputs.GetString("functions.functionLogUrl"),
		"deployEventSubscriptions=true",
	)
	if rc != 0 {
		return rc
	}
	if opts.Action == "what-if" {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Event Grid what-if completed.")
		return 0
	}
	opts.Log.Success("Event Grid provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:eventgrid", fingerprint)
	}
	return 0
}

// ProvisionContainerApp deploys the API Container App.
func ProvisionContainerApp(ctx context.Context, opts Options) int {
	opts.setDefaults()
	cfg := opts.Config
	opts.Log.InitCommandLog("provision-containerapp")
	fingerprint := cache.FileFingerprint(filepath.Join(cfg.Root, "infra", "containerapp.bicep"))
	if opts.Action == "create" && opts.shouldSkip(ctx, "env:containerapp", fingerprint) {
		return 0
	}
	opts.Log.Step("Provisioning containerapp...")
	depName := opts.deploymentName(ctx) + "-containerapp"
	outputs := opts.loadOutputs()
	if opts.Action == "what-if" {
		missing := opts.missingWhatIfOutputs(outputs, []string{
			"foundation.identityId",
			"foundation.monitorCustomerId",
			"foundation.monitorWorkspaceId",
			"foundation.monitorApiVersion",
			"foundation.appInsightsConnectionString",
			"databases.keyVaultUri",
			"databases.cosmosAccountEndpoint",
			"databases.cosmosDatabaseName",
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
	rc := opts.Sub.Run(ctx, cfg.RGName, depName,
		opts.Action,
		"--location", cfg.Location,
		"--name", depName,
		"--template-file", filepath.Join(cfg.Root, "infra", "containerapp.bicep"),
		"--parameters",
		"location="+cfg.Location,
		"baseName="+cfg.BaseName,
		"environment="+cfg.Environment,
		"resourceGroupName="+cfg.RGName,
		"acrLoginServer="+cfg.SharedACRName+".azurecr.io",
		"identityId="+outputs.GetString("foundation.identityId"),
		"monitorCustomerId="+outputs.GetString("foundation.monitorCustomerId"),
		"monitorWorkspaceId="+outputs.GetString("foundation.monitorWorkspaceId"),
		"monitorApiVersion="+outputs.GetString("foundation.monitorApiVersion"),
		"appInsightsConnectionString="+outputs.GetString("foundation.appInsightsConnectionString"),
		"cosmosDatabase="+outputs.GetString("databases.cosmosDatabaseName"),
		"cosmosEndpoint="+outputs.GetString("databases.cosmosAccountEndpoint"),
		"keyVaultUri="+outputs.GetString("databases.keyVaultUri"),
		"postgresConnKey="+opts.postgresKeyName(),
		"containerImage="+image,
	)
	if rc != 0 {
		return rc
	}
	if opts.Action == "what-if" {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Info("Container app what-if completed.")
		return 0
	}

	query := "[properties.outputs.appName.value, " +
		"properties.outputs.fqdn.value, " +
		"properties.outputs.webAppUrl.value, " +
		"properties.outputs.managedEnvironmentId.value]"
	out, err := opts.Sub.FetchOutputs(ctx, depName, query, 4)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 4)
	outputs = opts.loadOutputs()
	outputs.SetUnit("containerapp", map[string]any{
		"appName":              parts[0],
		"fqdn":                 parts[1],
		"webAppUrl":            parts[2],
		"managedEnvironmentId": parts[3],
	})
	opts.saveOutputs(outputs)
	opts.Log.Success("Container app provisioned.")
	if opts.Action == "create" {
		opts.recordSuccess("env:containerapp", fingerprint)
	}
	return 0
}
