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
