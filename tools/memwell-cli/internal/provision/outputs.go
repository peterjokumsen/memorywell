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

type outputField struct {
	key      string
	source   string
	optional bool
}

type outputUnit struct {
	name   string
	fields []outputField
}

func (o *Options) loadLatestDeployments(ctx context.Context) map[string]string {
	state := o.deployment
	if state == nil {
		return map[string]string{}
	}
	if state.latestLoaded {
		return state.latestDeployments
	}
	latest := map[string]string{}
	if entries, ok := o.fetchDeploymentSummaries(ctx); ok {
		latest = o.matchLatestDeployments(entries)
	}
	state.latestDeployments = latest
	state.latestLoaded = true
	return latest
}

func (o *Options) fetchDeploymentSummaries(ctx context.Context) ([]deploymentSummary, bool) {
	query := "[?properties.provisioningState=='Succeeded'] | sort_by(@, &properties.timestamp) | " +
		"[].{name:name, base:properties.parameters.baseName.value, env:properties.parameters.environment.value}"
	result := o.Az.Capture(ctx, az.AZ("deployment", "sub", "list", "--query", query, "-o", "json"), false)
	if result.ExitCode != 0 {
		return nil, false
	}
	var entries []deploymentSummary
	if err := json.Unmarshal([]byte(result.Stdout), &entries); err != nil {
		return nil, false
	}
	return entries, true
}

func (o *Options) matchLatestDeployments(entries []deploymentSummary) map[string]string {
	latest := map[string]string{}
	for _, entry := range entries {
		o.matchLatestDeployment(latest, entry)
	}
	return latest
}

func (o *Options) matchLatestDeployment(latest map[string]string, entry deploymentSummary) {
	if entry.Base != o.Config.BaseName {
		return
	}
	if strings.HasPrefix(entry.Name, o.Config.BaseName+"-shared-") {
		latest["shared"] = entry.Name
	}
	if entry.Env != o.Config.Environment {
		return
	}
	for _, unit := range []string{"foundation", "databases", "functions", "eventgrid"} {
		if strings.HasSuffix(entry.Name, "-"+unit) {
			latest[unit] = entry.Name
		}
	}
}

func (o *Options) latestDeploymentName(ctx context.Context, unit string) string {
	return o.loadLatestDeployments(ctx)[unit]
}

func (o *Options) cacheWarning(msg string) {
	if o.Log.DryRun() {
		o.Log.Detail(msg)
		return
	}
	o.Log.Warn(msg)
}

func (o *Options) refreshCachedOutputs(
	ctx context.Context,
	unit string,
	save func(context.Context, string, bool) int,
) bool {
	deployment := o.latestDeploymentName(ctx, unit)
	if deployment == "" {
		o.cacheWarning("Cache hit has no matching deployment to refresh " + unit + " outputs; redeploying.")
		return false
	}
	if save(ctx, deployment, true) == 0 {
		o.Log.Detail("Refreshed " + unit + " outputs from cached deployment.")
		return true
	}
	o.cacheWarning("Cache hit could not refresh " + unit + " outputs; redeploying.")
	return false
}

func (o *Options) fetchOutputs(
	ctx context.Context,
	depName, query string,
	expected int,
	existingOnly bool,
	optionalFields ...int,
) (string, error) {
	if existingOnly {
		return o.Sub.FetchExistingOutputs(ctx, depName, query, expected, optionalFields...)
	}
	return o.Sub.FetchOutputs(ctx, depName, query, expected, optionalFields...)
}

func sameFields(names ...string) []outputField {
	fields := make([]outputField, len(names))
	for i, name := range names {
		fields[i] = outputField{key: name, source: name}
	}
	return fields
}

func optionalFields(names ...string) []outputField {
	fields := sameFields(names...)
	for i := range fields {
		fields[i].optional = true
	}
	return fields
}

func optionalFieldIndices(fields []outputField) []int {
	var indices []int
	for i, field := range fields {
		if field.optional {
			indices = append(indices, i)
		}
	}
	return indices
}

func outputQuery(fields []outputField) string {
	paths := make([]string, len(fields))
	for i, field := range fields {
		paths[i] = "properties.outputs." + field.source + ".value"
	}
	return "[" + strings.Join(paths, ", ") + "]"
}

func outputMap(fields []outputField, values []string) map[string]any {
	result := make(map[string]any, len(fields))
	for i, field := range fields {
		result[field.key] = values[i]
	}
	return result
}

func (o *Options) fetchOutputFields(
	ctx context.Context,
	depName string,
	existingOnly bool,
	fields []outputField,
) ([]string, error) {
	out, err := o.fetchOutputs(ctx, depName, outputQuery(fields), len(fields), existingOnly, optionalFieldIndices(fields)...)
	if err != nil {
		return nil, err
	}
	return splitFields(out, len(fields)), nil
}

func (o *Options) saveOutputUnits(
	ctx context.Context,
	depName string,
	existingOnly bool,
	units ...outputUnit,
) int {
	var fields []outputField
	for _, unit := range units {
		fields = append(fields, unit.fields...)
	}
	values, err := o.fetchOutputFields(ctx, depName, existingOnly, fields)
	if err != nil {
		return 1
	}
	outputs := o.loadOutputs()
	offset := 0
	for _, unit := range units {
		unitValues := values[offset : offset+len(unit.fields)]
		outputs.SetUnit(unit.name, outputMap(unit.fields, unitValues))
		offset += len(unit.fields)
	}
	if err := o.saveOutputs(outputs); err != nil {
		return 1
	}
	return 0
}

func (o *Options) saveSingleUnit(
	ctx context.Context,
	depName, unit string,
	existingOnly bool,
	names ...string,
) int {
	return o.saveOutputUnits(ctx, depName, existingOnly, outputUnit{
		name:   unit,
		fields: sameFields(names...),
	})
}

func (o *Options) saveFoundationOutputs(ctx context.Context, depName string, existingOnly bool) int {
	if code := o.saveSingleUnit(ctx, depName, "foundation", existingOnly,
		"identityId",
		"identityClientId",
		"identityPrincipalId",
		"storageAccountName",
		"storageAccountId",
		"deploymentContainerName",
		"bffDeploymentContainerName",
		"dlqContainerName",
		"messagingQueueNamesCsv",
		"monitorCustomerId",
		"monitorWorkspaceId",
		"monitorApiVersion",
		"appInsightsConnectionString",
	); code != 0 {
		return code
	}
	networkNames := []string{
		"vnetId",
		"vnetName",
		"privateEndpointsSubnetId",
		"coreFunctionsSubnetId",
		"bffFunctionsSubnetId",
		"cosmosPrivateDnsZoneId",
		"postgresPrivateDnsZoneId",
		"keyVaultPrivateDnsZoneId",
	}
	// Network outputs are empty by design in dev; private profiles require them
	// non-empty so stale/missing foundation networking fails closed.
	networkFields := make([]outputField, len(networkNames))
	for i, name := range networkNames {
		networkFields[i] = outputField{key: name, source: name, optional: !o.Config.NetworkEnabled()}
	}
	values, err := o.fetchOutputFields(ctx, depName, existingOnly, networkFields)
	if err != nil {
		return 1
	}
	outputs := o.loadOutputs()
	if outputs.Foundation == nil {
		outputs.Foundation = map[string]any{}
	}
	for i, field := range networkFields {
		outputs.Foundation[field.key] = values[i]
	}
	if err := o.saveOutputs(outputs); err != nil {
		return 1
	}
	return 0
}

func (o *Options) saveDatabasesOutputs(ctx context.Context, depName string, existingOnly bool) int {
	// postgresServerName is intentionally empty when PostgreSQL is disabled.
	// Omit it from the strict TSV readiness query in that mode, then persist the
	// empty value so outputs remain stable if the feature is toggled back off.
	names := []string{"keyVaultUri", "cosmosAccountEndpoint", "cosmosDatabaseName"}
	if o.Config.EnablePostgres {
		names = append(names, "postgresServerName")
	}
	names = append(names, "cosmosMode", "cosmosFreeTierEnabled", "cosmosSharedThroughput")
	fields := sameFields(names...)
	values, err := o.fetchOutputFields(ctx, depName, existingOnly, fields)
	if err != nil {
		return 1
	}
	saved := outputMap(fields, values)
	if !o.Config.EnablePostgres {
		saved["postgresServerName"] = ""
	}
	outputs := o.loadOutputs()
	outputs.SetUnit("databases", saved)
	if err := o.saveOutputs(outputs); err != nil {
		return 1
	}
	return 0
}

func (o *Options) saveFunctionsOutputs(ctx context.Context, depName string, existingOnly bool) int {
	return o.saveOutputUnits(ctx, depName, existingOnly,
		outputUnit{
			name: "functions",
			fields: sameFields(
				"functionAppName",
				"functionAppFqdn",
				"webAppUrl",
			),
		},
		outputUnit{
			name: "bff",
			fields: []outputField{
				{key: "functionAppName", source: "bffFunctionAppName"},
				{key: "functionAppFqdn", source: "bffFunctionAppFqdn"},
			},
		},
	)
}

func (o *Options) saveEventGridOutputs(ctx context.Context, depName string, existingOnly bool) int {
	return o.saveSingleUnit(ctx, depName, "eventgrid", existingOnly,
		"eventGridDomainName",
		"eventGridDomainEndpoint",
	)
}

func (o *Options) saveSharedOutputs(_ context.Context, _ string, _ bool) int {
	outputs := o.loadOutputs()
	outputs.SetUnit("shared", map[string]any{})
	if err := o.saveOutputs(outputs); err != nil {
		return 1
	}
	return 0
}
