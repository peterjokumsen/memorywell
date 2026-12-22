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

func TestServiceBusRoleWiringCoversEveryConsumedSubscription(t *testing.T) {
	functions := readRepoFile(t, "infra/functions.bicep")
	if !strings.Contains(functions, "param identityPrincipalId string") {
		t.Fatal("functions.bicep must accept the Function App identity principal id")
	}
	if !strings.Contains(functions, "identityPrincipalIds: [identityPrincipalId]") {
		t.Fatal("functions.bicep must pass the deployed identity principal to the Service Bus module")
	}

	serviceBus := readRepoFile(t, "infra/modules/servicebus.bicep")
	for _, pair := range []string{
		"{ topic: recordedTopic, sub: embeddingSub }",
		"{ topic: recordedTopic, sub: digestSub }",
		"{ topic: recordedTopic, sub: guardianSub }",
		"{ topic: flaggedTopic, sub: ownerReviewSub }",
		"{ topic: aliasRequestedTopic, sub: guardianSub }",
		"{ topic: aliasUpdatedTopic, sub: guardianSub }",
	} {
		if !strings.Contains(serviceBus, pair) {
			t.Errorf("servicebus.bicep receiver roles missing %s", pair)
		}
	}
	if !strings.Contains(serviceBus, "{ name: flaggedTopic, subs: [ownerReviewSub] }") {
		t.Error("memory.flagged must have an owner-review subscription")
	}
	if strings.Contains(serviceBus, "identityPrincipalIds: []") {
		t.Error("functions.bicep must not pass an empty identityPrincipalIds array")
	}
}

func TestEventGridPublisherRoleWiringAndTopics(t *testing.T) {
	eventGrid := readRepoFile(t, "infra/modules/eventgrid.bicep")
	if !strings.Contains(eventGrid, "d5a91429-5739-47e2-a06b-3470a27159e7") {
		t.Error("eventgrid.bicep must grant the Event Grid Data Sender role")
	}
	if !strings.Contains(eventGrid, "scope: domain") {
		t.Error("publisher role assignment must be scoped to the domain")
	}
	if strings.Contains(eventGrid, "memory.archived") {
		t.Error("memory.archived should not be provisioned")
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
			t.Errorf("eventgrid.bicep missing active topic %s", topic)
		}
	}
}

func TestPrivateNetworkingWiring(t *testing.T) {
	foundation := readRepoFile(t, "infra/foundation.bicep")
	for _, want := range []string{
		"./modules/network.bicep",
		"containerAppsSubnetId",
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
		"Microsoft.App/environments",
		"snet-private-endpoints",
		"privatelink.documents.azure.com",
		"privatelink.postgres.database.azure.com",
		"privatelink.servicebus.windows.net",
		"privatelink.vaultcore.azure.net",
	} {
		if !strings.Contains(network, want) {
			t.Errorf("network.bicep missing %s", want)
		}
	}
	cosmos := readRepoFile(t, "infra/modules/cosmos.bicep")
	for _, want := range []string{
		"./private-endpoint.bicep",
		"groupId: 'Sql'",
		"publicNetworkAccess: usePrivateEndpoint && disablePublicNetworkAccess ? 'Disabled' : 'Enabled'",
	} {
		if !strings.Contains(cosmos, want) {
			t.Errorf("cosmos.bicep missing private networking wiring %s", want)
		}
	}
	managedEnv := readRepoFile(t, "infra/modules/managed-environment.bicep")
	if !strings.Contains(managedEnv, "vnetConfiguration") ||
		!strings.Contains(managedEnv, "infrastructureSubnetId") {
		t.Error("managed-environment.bicep must integrate the Container Apps environment with the VNet")
	}
	for _, file := range []string{"infra/modules/functions.bicep", "infra/modules/bff-function.bicep"} {
		if !strings.Contains(readRepoFile(t, file), "virtualNetworkSubnetId") {
			t.Errorf("%s must integrate the Function App with the VNet", file)
		}
	}
}
