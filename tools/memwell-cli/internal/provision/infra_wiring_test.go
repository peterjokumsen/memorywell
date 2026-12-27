package provision

import (
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func repoRoot(t *testing.T) string {
	t.Helper()
	_, file, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("runtime.Caller failed")
	}
	return filepath.Join(filepath.Dir(file), "..", "..", "..", "..")
}

func readRepoFile(t *testing.T, relative string) string {
	t.Helper()
	data, err := os.ReadFile(filepath.Join(repoRoot(t), relative))
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func TestStorageQueueWiringCoversEveryConsumedRoute(t *testing.T) {
	storage := readRepoFile(t, "infra/modules/storage.bicep")
	for _, want := range []string{
		"queueServices/queues@2023-01-01",
		"messagingQueues",
		"${queueName}-poison",
		"messagingQueueNamesCsv",
		"eventgrid-dlq",
	} {
		if !strings.Contains(storage, want) {
			t.Errorf("storage.bicep missing %s", want)
		}
	}
	for _, queue := range MessagingQueues {
		if !strings.Contains(storage, "'"+queue+"'") {
			t.Errorf("storage.bicep missing queue %s", queue)
		}
	}
	foundation := readRepoFile(t, "infra/foundation.bicep")
	if !strings.Contains(foundation, "messagingQueueNamesCsv") {
		t.Error("foundation.bicep must output messagingQueueNamesCsv")
	}
}

func TestEventGridUsesDirectManagedIdentityStorageQueues(t *testing.T) {
	eventGrid := readRepoFile(t, "infra/modules/eventgrid.bicep")
	for _, forbidden := range []string{"WebHook", "endpointType: 'WebHook'", "functionKey", "functionHandlerBaseUrl", "functionEndpoints"} {
		if strings.Contains(eventGrid, forbidden) {
			t.Errorf("eventgrid.bicep must not contain webhook/function-key plumbing %q", forbidden)
		}
	}
	for _, want := range []string{
		"identity: {",
		"type: 'SystemAssigned'",
		"deliveryWithResourceIdentity",
		"endpointType: 'StorageQueue'",
		"queueName: route.queue",
		"deadLetterWithResourceIdentity",
		"endpointType: 'StorageBlob'",
		"blobContainerName: deadLetterStorage.containerName",
		"c6a89b2d-59bc-44d0-9896-0f6e12d7b80a",
		"ba92f5b4-2d11-453d-a403-e96b0029c9fe",
		"d5a91429-5739-47e2-a06b-3470a27159e7",
		"maxDeliveryAttempts: 30",
		"eventTimeToLiveInMinutes: 1440",
		"invite-claimed",
	} {
		if !strings.Contains(eventGrid, want) {
			t.Errorf("eventgrid.bicep missing %s", want)
		}
	}
	for _, topic := range []string{
		"checkin.due",
		"voice.received",
		"memory.recorded",
		"memory.flagged",
		"alias.requested",
		"alias.updated",
	} {
		if !strings.Contains(eventGrid, topic) {
			t.Errorf("eventgrid.bicep missing consumed event type %s", topic)
		}
	}
	if strings.Contains(eventGrid, "memory.archived") {
		t.Error("memory.archived should not be provisioned")
	}
	// Every logical queue in the storage module must have its Event Grid route.
	for _, queue := range MessagingQueues {
		if !strings.Contains(eventGrid, "queue: '"+queue+"'") {
			t.Errorf("eventgrid.bicep missing StorageQueue route for %s", queue)
		}
	}
	// Three independent memory.recorded subscriptions/queues (no shared competing queue).
	for _, queue := range []string{"memory-writer", "memory-digest", "guardian-review"} {
		if !strings.Contains(eventGrid, "eventType: 'memory.recorded'") || !strings.Contains(eventGrid, "queue: '"+queue+"'") {
			t.Errorf("eventgrid.bicep missing independent memory.recorded route to %s", queue)
		}
	}
	if strings.Count(eventGrid, "eventType: 'memory.recorded'") != 3 {
		t.Error("memory.recorded must have three independent consumer subscriptions")
	}
	if strings.Contains(eventGrid, "queue: 'invite-claimed'") || strings.Contains(eventGrid, "eventType: 'invite.claimed'") {
		t.Error("invite.claimed should remain a publication-only topic with no invented consumer")
	}
	if strings.Contains(eventGrid, "scope: queues[") {
		t.Error("Event Grid sender role must be scoped to the storage account, not individual queues")
	}
	if got := strings.Count(eventGrid, "scope: storage"); got != 2 {
		t.Errorf("eventgrid.bicep storage-account role assignments = %d, want 2", got)
	}
}

func TestOptionalPostgresWiringDefaultsOff(t *testing.T) {
	databases := readRepoFile(t, "infra/databases.bicep")
	for _, want := range []string{
		"param enablePostgres bool = false",
		"param postgresKeyName string = 'postgres'",
		"param postgresClientIp string = ''",
		"param postgresAdministratorPassword string = ''",
		"module postgresStack './modules/postgres-stack.bicep' = if (enablePostgres)",
		"enablePostgres ? postgresStack!.outputs.serverName : ''",
		"enablePostgres ? postgresStack!.outputs.publicNetworkAccess : 'Disabled'",
	} {
		if !strings.Contains(databases, want) {
			t.Errorf("databases.bicep missing %s", want)
		}
	}
	stack := readRepoFile(t, "infra/modules/postgres-stack.bicep")
	for _, want := range []string{
		"module server './postgres.bicep'",
		"module dsn './secret.bicep'",
		"secretValue: server.outputs.connectionString",
	} {
		if !strings.Contains(stack, want) {
			t.Errorf("postgres-stack.bicep missing %s", want)
		}
	}
	postgres := readRepoFile(t, "infra/modules/postgres.bicep")
	for _, want := range []string{
		"if (!usePrivateEndpoint && !empty(inputs.global.postgresClientIp))",
		"dependsOn: [azureExtensions]",
	} {
		if !strings.Contains(postgres, want) {
			t.Errorf("postgres.bicep missing %s", want)
		}
	}
	for _, file := range []string{
		"infra/functions.bicep",
		"infra/modules/functions.bicep",
		"infra/modules/bff-function.bicep",
	} {
		if !strings.Contains(readRepoFile(t, file), "enablePostgres bool = false") {
			t.Errorf("%s must accept enablePostgres with default false", file)
		}
	}
	for _, file := range []string{"infra/modules/functions.bicep", "infra/modules/bff-function.bicep"} {
		text := readRepoFile(t, file)
		if !strings.Contains(text, "postgresAppSettings") || !strings.Contains(text, "concat(baseAppSettings, postgresAppSettings, appInsightsAppSettings)") {
			t.Errorf("%s must make POSTGRES_CONNECTION_STRING conditional on enablePostgres", file)
		}
	}
}

func TestFunctionsAndProvisioningHaveNoWebhookOrServiceBusDefault(t *testing.T) {
	for _, relative := range []string{"infra/functions.bicep", "infra/eventgrid.bicep", "infra/modules/functions.bicep"} {
		content := readRepoFile(t, relative)
		for _, forbidden := range []string{"functionKey", "functionHandlerBaseUrl", "ServiceBusConnection", "servicebus.bicep", "Microsoft.ServiceBus/namespaces"} {
			if strings.Contains(content, forbidden) {
				t.Errorf("%s must not contain legacy messaging plumbing %q", relative, forbidden)
			}
		}
	}
	functions := readRepoFile(t, "infra/modules/functions.bicep")
	for _, want := range []string{
		"8a0f0c08-91a1-4084-bc3d-661d67233fed",
		"storageQueueDataMessageProcessorId",
		"queueResources[i]",
		"consumedQueues",
	} {
		if !strings.Contains(functions, want) {
			t.Errorf("functions.bicep missing queue processor wiring %s", want)
		}
	}
	dlq := readRepoFile(t, "infra/modules/dlqalert.bicep")
	if strings.Contains(dlq, "Microsoft.ServiceBus") {
		t.Error("dlqalert.bicep must not alert on Service Bus")
	}
	for _, want := range []string{
		"storageAccountId", "queueServices/default", "Microsoft.Storage/storageAccounts/queueServices",
		"QueueMessageCount", "Microsoft.EventGrid/domains", "DeadLetteredCount", "DeliveryAttemptFailCount",
	} {
		if !strings.Contains(dlq, want) {
			t.Errorf("dlqalert.bicep missing %s", want)
		}
	}
	// Service Bus modules are removed from default infrastructure.
	for _, relative := range []string{
		"infra/modules/servicebus.bicep",
		"infra/modules/servicebus-roles.bicep",
		"infra/modules/servicebus-subs.bicep",
	} {
		if _, err := os.Stat(filepath.Join(repoRoot(t), relative)); err == nil {
			t.Errorf("obsolete Service Bus module %s still present", relative)
		}
	}
}

func TestPrivateNetworkingWiring(t *testing.T) {
	foundation := readRepoFile(t, "infra/foundation.bicep")
	for _, want := range []string{
		"./modules/network.bicep",
		"privateEndpointsSubnetId",
		"cosmosPrivateDnsZoneId",
	} {
		if !strings.Contains(foundation, want) {
			t.Errorf("foundation.bicep missing private networking output/module %s", want)
		}
	}
	network := readRepoFile(t, "infra/modules/network.bicep")
	for _, want := range []string{
		"Microsoft.Network/virtualNetworks",
		"snet-private-endpoints",
		"privatelink.documents.azure.com",
		"privatelink.postgres.database.azure.com",
		"privatelink.vaultcore.azure.net",
		"enablePostgres",
		"enablePostgresPrivateEndpoint",
		"enableKeyVaultPrivateEndpoint",
	} {
		if !strings.Contains(network, want) {
			t.Errorf("network.bicep missing %s", want)
		}
	}
	for _, unwanted := range []string{
		"privatelink.servicebus.windows.net",
		"privatelink.blob.core.windows.net",
		"serviceBusDnsZone",
		"blobDnsZone",
	} {
		if strings.Contains(network, unwanted) {
			t.Errorf("network.bicep must not provision unused default DNS resources %q", unwanted)
		}
	}
	foundationWiring := readRepoFile(t, "infra/foundation.bicep")
	for _, want := range []string{
		"enablePostgres: enablePostgres",
		"enablePostgresPrivateEndpoint: enablePostgresPrivateEndpoint",
		"enableKeyVaultPrivateEndpoint: enableKeyVaultPrivateEndpoint",
	} {
		if !strings.Contains(foundationWiring, want) {
			t.Errorf("foundation.bicep missing conditional DNS param %s", want)
		}
	}
	for _, unwanted := range []string{"serviceBusPrivateDnsZoneId", "blobPrivateDnsZoneId"} {
		if strings.Contains(foundationWiring, unwanted) {
			t.Errorf("foundation.bicep must not expose unused output %s", unwanted)
		}
	}
	cosmos := readRepoFile(t, "infra/modules/cosmos.bicep")
	for _, want := range []string{
		"./private-endpoint.bicep",
		"groupId: 'Sql'",
		"publicNetworkAccess: usePrivateEndpoint && disablePublicNetworkAccessEffective ? 'Disabled' : 'Enabled'",
		"name: 'consumerEvents'",
		"pk: '/consumer'",
		"ttl: 2592000",
		"defaultTtl: c.?ttl",
	} {
		if !strings.Contains(cosmos, want) {
			t.Errorf("cosmos.bicep missing private networking wiring %s", want)
		}
	}
	for _, removed := range []string{
		"infra/containerapp.bicep",
		"infra/modules/containerapp.bicep",
		"infra/modules/managed-environment.bicep",
		"infra/modules/acr.bicep",
		"infra/modules/acr-pull.bicep",
	} {
		if _, err := os.Stat(filepath.Join(repoRoot(t), removed)); err == nil {
			t.Errorf("obsolete API container/registry template %s still present", removed)
		}
	}
	networkText := readRepoFile(t, "infra/modules/network.bicep")
	if strings.Contains(networkText, "containerAppsSubnet") {
		t.Error("network.bicep must not provision the retired Container Apps subnet")
	}
	bffModule := readRepoFile(t, "infra/modules/bff-function.bicep")
	if !strings.Contains(bffModule, "authsettingsV2") || !strings.Contains(bffModule, "requireAuthentication: true") {
		t.Error("bff-function.bicep must keep Easy Auth authentication in front of the BFF")
	}
	functionsTemplate := readRepoFile(t, "infra/functions.bicep")
	if !strings.Contains(functionsTemplate, "./modules/swa.bicep") || !strings.Contains(functionsTemplate, "output webAppUrl") {
		t.Error("functions.bicep must own the Static Web App deployment")
	}
	for _, file := range []string{"infra/modules/functions.bicep", "infra/modules/bff-function.bicep"} {
		if !strings.Contains(readRepoFile(t, file), "virtualNetworkSubnetId") {
			t.Errorf("%s must integrate the Function App with the VNet", file)
		}
	}
}

func TestPrivateSubnetDelegationAndClassificationWiring(t *testing.T) {
	network := readRepoFile(t, "infra/modules/network.bicep")
	if strings.Contains(network, "Microsoft.Web/serverFarms") {
		t.Error("Flex Consumption subnets must be delegated to Microsoft.App/environments, not Microsoft.Web/serverFarms")
	}
	if got := strings.Count(network, "serviceName: 'Microsoft.App/environments'"); got != 2 {
		t.Errorf("network.bicep should delegate both function subnets to Microsoft.App/environments; found %d", got)
	}
	swa := readRepoFile(t, "infra/modules/swa.bicep")
	if !strings.Contains(swa, "param tags object") || !strings.Contains(swa, "tags: tags") {
		t.Error("swa.bicep must accept and apply classification tags")
	}
	functions := readRepoFile(t, "infra/functions.bicep")
	if !strings.Contains(functions, "tags: tags") {
		t.Error("functions.bicep must pass classification tags to the SWA module")
	}
	for _, file := range []string{"infra/modules/functions.bicep", "infra/modules/bff-function.bicep"} {
		text := readRepoFile(t, file)
		if !strings.Contains(text, "keyVaultReferenceIdentity: identityId") {
			t.Errorf("%s must bind Key Vault references to its user-assigned identity", file)
		}
	}
}

func TestDeploymentProfileContractWiring(t *testing.T) {
	types := readRepoFile(t, "infra/_types.bicep")
	for _, want := range []string{
		"type EnvironmentType = 'dev' | 'staging' | 'test' | 'prod'",
		"type EnvironmentProfile = {",
		"func resolveProfile(environment EnvironmentType) EnvironmentProfile",
		"func classificationTags(baseName string, environment EnvironmentType) object",
		"lifecycle: 'protected'",
		"dataClass: 'synthetic'",
		"lifecycle: 'persistent'",
		"dataClass: 'family'",
	} {
		if !strings.Contains(types, want) {
			t.Errorf("_types.bicep missing profile contract %q", want)
		}
	}
	foundation := readRepoFile(t, "infra/foundation.bicep")
	for _, want := range []string{
		"var profile = resolveProfile(environment)",
		"module network './modules/network.bicep' = if (profile.networkEnabled)",
		"profile.networkEnabled ? network!.outputs.vnetId : ''",
		"profile.networkEnabled ? network!.outputs.privateEndpointsSubnetId : ''",
		"profile.networkEnabled ? network!.outputs.cosmosPrivateDnsZoneId : ''",
		"classificationTags(baseName, environment)",
		"fail('The dev profile disables VNet/private endpoints",
		"enableDevSyntheticUsers is only allowed for the dev disposable/synthetic profile",
	} {
		if !strings.Contains(foundation, want) {
			t.Errorf("foundation.bicep missing %q", want)
		}
	}
	databases := readRepoFile(t, "infra/databases.bicep")
	for _, want := range []string{
		"var privateProfile = profile.privateNetworkingRequired",
		"refusing public fallback",
		"disablePublicNetworkAccess: privateProfile && effectiveDisableCosmosPublicNetwork",
		"privateEndpointsSubnetId: privateProfile ? privateEndpointsSubnetId : ''",
		"enablePrivateEndpoint: privateProfile && enableKeyVaultPrivateEndpoint",
		"enableDevSyntheticUsers is only allowed for the dev disposable/synthetic profile",
	} {
		if !strings.Contains(databases, want) {
			t.Errorf("databases.bicep missing %q", want)
		}
	}
	cosmos := readRepoFile(t, "infra/modules/cosmos.bicep")
	for _, want := range []string{
		"var disablePublicNetworkAccessEffective = disablePublicNetworkAccess ?? profile.disableCosmosPublicNetwork",
		"refusing public fallback",
		"Private profiles must disable Cosmos public network access",
		"usePrivateEndpoint && disablePublicNetworkAccessEffective ? 'Disabled' : 'Enabled'",
		"disableLocalAuth: true",
		"var dataRolePrincipalIds = empty(dataRoleExtraPrincipals)",
		"union(identityPrincipalIds, dataRoleExtraPrincipals)",
		"var nonProdProfile = profile.environment == 'dev' || profile.environment == 'staging'",
		"(nonProdProfile && !empty(deploymentPrincipalObjectId))",
		"(nonProdProfile && !empty(signedInPrincipalObjectId))",
		"for principal in dataRolePrincipalIds: {",
	} {
		if !strings.Contains(cosmos, want) {
			t.Errorf("cosmos.bicep missing %q", want)
		}
	}
	functions := readRepoFile(t, "infra/functions.bicep")
	if !strings.Contains(functions, "name: 'web-${baseName}-${environment}'") {
		t.Error("functions.bicep must create the environment-scoped SWA name")
	}
	for _, want := range []string{
		"functionsSubnetId: privateProfile ? coreFunctionsSubnetId : ''",
		"functionsSubnetId: privateProfile ? bffFunctionsSubnetId : ''",
		"Dev profile must not integrate Function Apps with a VNet subnet",
		"Private profiles require core and BFF Function subnet IDs for VNet integration",
	} {
		if !strings.Contains(functions, want) {
			t.Errorf("functions.bicep missing %q", want)
		}
	}
	for _, file := range []string{"infra/modules/functions.bicep", "infra/modules/bff-function.bicep"} {
		text := readRepoFile(t, file)
		if !strings.Contains(text, "DEV_SYNTHETIC_USERS_ENABLED") ||
			!strings.Contains(text, "enableDevSyntheticUsers is only allowed for the dev disposable/synthetic profile") {
			t.Errorf("%s missing dev-only synthetic-user contract", file)
		}
	}
	eventGrid := readRepoFile(t, "infra/eventgrid.bicep")
	if !strings.Contains(eventGrid, "classificationTags(baseName, environment)") {
		t.Error("eventgrid.bicep must use the shared classification tags")
	}
}

func TestFunctionAppsUsePythonRuntimeOnFlexConsumptionWithoutSecurityNarrowing(t *testing.T) {
	for _, relative := range []string{"infra/modules/functions.bicep", "infra/modules/bff-function.bicep"} {
		text := readRepoFile(t, relative)
		for _, want := range []string{
			"name: 'python'",
			"version: '3.11'",
			"name: 'FC1'",
			"tier: 'FlexConsumption'",
			"instanceMemoryMB: 2048",
			"maximumInstanceCount: 5",
			"type: 'UserAssignedIdentity'",
			"name: 'AzureWebJobsStorage__credential'",
			"value: 'managedidentity'",
			"name: 'CosmosDBConnection__credential'",
			"value: 'managedidentity'",
			"httpsOnly: true",
			"requireAuthentication: true",
			"virtualNetworkSubnetId",
		} {
			if !strings.Contains(text, want) {
				t.Errorf("%s missing Python Flex/security contract %q", relative, want)
			}
		}
		if strings.Contains(text, "name: 'FUNCTIONS_WORKER_RUNTIME'") {
			t.Errorf("%s must not declare invalid FUNCTIONS_WORKER_RUNTIME app setting", relative)
		}
	}
	for _, relative := range []string{
		"backends/bff/local.settings.json.template",
		"backends/workers/local.settings.json.template",
	} {
		text := readRepoFile(t, relative)
		if !strings.Contains(text, `"FUNCTIONS_WORKER_RUNTIME": "python"`) {
			t.Errorf("%s must declare Python local worker runtime", relative)
		}
	}
	playwright := readRepoFile(t, "backends/bff/playwright.config.mts")
	for _, want := range []string{"uv run --project .. --frozen --all-packages --group dev --no-build func start --port 7071", "FUNCTIONS_WORKER_RUNTIME: 'python'"} {
		if !strings.Contains(playwright, want) {
			t.Errorf("playwright.config.mts missing Python host default %q", want)
		}
	}
}
