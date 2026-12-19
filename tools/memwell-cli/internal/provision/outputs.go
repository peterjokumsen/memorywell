package provision

import (
	"context"
	"encoding/json"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
)

type deploymentSummary struct {
	Name string `json:"name"`
	Base string `json:"base"`
	Env  string `json:"env"`
}

func (o *Options) loadLatestDeployments(ctx context.Context) map[string]string {
	state := o.deployment
	if state == nil || state.latestLoaded {
		if state == nil {
			return map[string]string{}
		}
		return state.latestDeployments
	}
	query := "[?properties.provisioningState=='Succeeded'] | sort_by(@, &properties.timestamp) | " +
		"[].{name:name, base:properties.parameters.baseName.value, env:properties.parameters.environment.value}"
	result := o.Az.Capture(ctx, az.AZ("deployment", "sub", "list", "--query", query, "-o", "json"), false)
	latest := map[string]string{}
	if result.ExitCode == 0 {
		var entries []deploymentSummary
		if err := json.Unmarshal([]byte(result.Stdout), &entries); err == nil {
			for _, entry := range entries {
				if entry.Base != o.Config.BaseName {
					continue
				}
				if strings.HasPrefix(entry.Name, o.Config.BaseName+"-shared-") {
					latest["shared"] = entry.Name
				}
				if entry.Env == o.Config.Environment {
					for _, unit := range []string{"foundation", "databases", "functions", "containerapp"} {
						if strings.HasSuffix(entry.Name, "-"+unit) {
							latest[unit] = entry.Name
						}
					}
				}
			}
		}
	}
	state.latestDeployments = latest
	state.latestLoaded = true
	return latest
}

func (o *Options) latestDeploymentName(ctx context.Context, unit string) string {
	return o.loadLatestDeployments(ctx)[unit]
}

func (o *Options) refreshCachedOutputs(
	ctx context.Context,
	unit string,
	save func(context.Context, string, bool) int,
) bool {
	deployment := o.latestDeploymentName(ctx, unit)
	if deployment == "" {
		o.Log.Warn("Cache hit has no matching deployment to refresh " + unit + " outputs; redeploying.")
		return false
	}
	if rc := save(ctx, deployment, true); rc == 0 {
		o.Log.Success("Refreshed " + unit + " outputs from cached deployment.")
		return true
	}
	o.Log.Warn("Cache hit could not refresh " + unit + " outputs; redeploying.")
	return false
}

func (o *Options) fetchOutputs(
	ctx context.Context,
	depName, query string,
	expected int,
	existingOnly bool,
) (string, error) {
	if existingOnly {
		return o.Sub.FetchExistingOutputs(ctx, depName, query, expected)
	}
	return o.Sub.FetchOutputs(ctx, depName, query, expected)
}

func (o *Options) saveFoundationOutputs(ctx context.Context, depName string, existingOnly bool) int {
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
	out, err := o.fetchOutputs(ctx, depName, query, 12, existingOnly)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 12)
	outputs := o.loadOutputs()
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
	o.saveOutputs(outputs)
	return 0
}

func (o *Options) saveDatabasesOutputs(ctx context.Context, depName string, existingOnly bool) int {
	query := "[properties.outputs.keyVaultUri.value, " +
		"properties.outputs.cosmosAccountEndpoint.value, " +
		"properties.outputs.cosmosDatabaseName.value, " +
		"properties.outputs.postgresServerName.value]"
	out, err := o.fetchOutputs(ctx, depName, query, 4, existingOnly)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 4)
	outputs := o.loadOutputs()
	outputs.SetUnit("databases", map[string]any{
		"keyVaultUri":           parts[0],
		"cosmosAccountEndpoint": parts[1],
		"cosmosDatabaseName":    parts[2],
		"postgresServerName":    parts[3],
	})
	o.saveOutputs(outputs)
	return 0
}

func (o *Options) saveFunctionsOutputs(ctx context.Context, depName string, existingOnly bool) int {
	query := "[properties.outputs.functionAppName.value, " +
		"properties.outputs.functionAppFqdn.value, " +
		"properties.outputs.functionLogUrl.value, " +
		"properties.outputs.serviceBusNamespaceName.value, " +
		"properties.outputs.bffFunctionAppName.value, " +
		"properties.outputs.bffFunctionAppFqdn.value]"
	out, err := o.fetchOutputs(ctx, depName, query, 6, existingOnly)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 6)
	outputs := o.loadOutputs()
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
	o.saveOutputs(outputs)
	return 0
}

func (o *Options) saveContainerAppOutputs(ctx context.Context, depName string, existingOnly bool) int {
	query := "[properties.outputs.appName.value, " +
		"properties.outputs.fqdn.value, " +
		"properties.outputs.webAppUrl.value, " +
		"properties.outputs.managedEnvironmentId.value]"
	out, err := o.fetchOutputs(ctx, depName, query, 4, existingOnly)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 4)
	outputs := o.loadOutputs()
	outputs.SetUnit("containerapp", map[string]any{
		"appName":              parts[0],
		"fqdn":                 parts[1],
		"webAppUrl":            parts[2],
		"managedEnvironmentId": parts[3],
	})
	o.saveOutputs(outputs)
	return 0
}

func (o *Options) saveSharedOutputs(ctx context.Context, depName string, existingOnly bool) int {
	out, err := o.fetchOutputs(ctx, depName,
		"[properties.outputs.registryName.value, properties.outputs.loginServer.value]", 2, existingOnly)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 2)
	expectedLogin := o.Config.SharedACRName + ".azurecr.io"
	if parts[1] != expectedLogin {
		o.Log.Error("Login server mismatch (expected " + expectedLogin + ")")
		return 1
	}
	outputs := o.loadOutputs()
	outputs.SetUnit("shared", map[string]any{"registryName": parts[0], "loginServer": parts[1]})
	o.saveOutputs(outputs)
	return 0
}
