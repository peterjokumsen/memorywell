package provision

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func readInfraFile(t *testing.T, name string) string {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "..", "infra", name))
	if err != nil {
		t.Fatalf("read infra/%s: %v", name, err)
	}
	return string(data)
}

func TestRetiredInfrastructureIsAbsentFromTargetTemplates(t *testing.T) {
	for _, retired := range []string{
		"eventgrid.bicep",
		"modules/eventgrid.bicep",
		"modules/dlqalert.bicep",
		"modules/functions.bicep",
		"modules/postgres.bicep",
		"modules/postgres-stack.bicep",
		"modules/secret.bicep",
	} {
		if _, err := os.Stat(filepath.Join("..", "..", "..", "..", "infra", retired)); !os.IsNotExist(err) {
			t.Errorf("retired template still present: infra/%s", retired)
		}
	}

	functions := readInfraFile(t, "functions.bicep")
	if strings.Count(functions, "module ") != 2 || !strings.Contains(functions, "./modules/bff-function.bicep") || !strings.Contains(functions, "./modules/swa.bicep") {
		t.Errorf("functions.bicep should deploy only the BFF and SWA modules")
	}
	storage := readInfraFile(t, "modules/storage.bicep")
	for _, forbidden := range []string{"Microsoft.Storage/storageAccounts/queueServices", "eventgrid-dlq", "queue"} {
		if strings.Contains(strings.ToLower(storage), strings.ToLower(forbidden)) {
			t.Errorf("storage.bicep still contains retired queue/DLQ wiring %q", forbidden)
		}
	}
	cosmos := readInfraFile(t, "modules/cosmos.bicep")
	for _, expected := range []string{
		"name: 'integrationGrants'", "name: 'auditEvents'", "name: 'idempotencyKeys'", "name: 'rateLimits'",
	} {
		if !strings.Contains(cosmos, expected) {
			t.Errorf("cosmos.bicep missing target container %s", expected)
		}
	}
	for _, forbidden := range []string{"name: 'prompts'", "name: 'digests'", "name: 'leases'", "name: 'consumerEvents'", "vectorEmbeddingPolicy", "vectorIndexes"} {
		if strings.Contains(cosmos, forbidden) {
			t.Errorf("cosmos.bicep still defines retired container/vector %s", forbidden)
		}
	}
	swa := readInfraFile(t, "modules/swa.bicep")
	if !strings.Contains(swa, "param sku string = 'Free'") || !strings.Contains(swa, "@allowed(['Free', 'Standard'])") {
		t.Errorf("swa.bicep must default to Free with an explicit Standard fallback")
	}
	if strings.Contains(swa, "staticSites/config") || strings.Contains(swa, "backends") {
		t.Errorf("swa.bicep should not configure linked backend/app settings")
	}
	if strings.Contains(swa, "'None'") {
		t.Errorf("swa.bicep must not set identity type None on SWA Free; Azure rejects the identity block even when type is None")
	}
	freeStart := strings.Index(swa, "resource swaFree 'Microsoft.Web/staticSites")
	standardStart := strings.Index(swa, "resource swaStandard 'Microsoft.Web/staticSites")
	if freeStart < 0 || standardStart <= freeStart {
		t.Fatalf("swa.bicep must declare separate Free and Standard SWA resources")
	}
	if strings.Contains(swa[freeStart:standardStart], "identity") {
		t.Errorf("SWA Free resource must omit the identity block entirely")
	}
	if !strings.Contains(swa[standardStart:], "type: 'SystemAssigned'") {
		t.Errorf("Standard SWA resource must preserve SystemAssigned identity")
	}
	for _, expected := range []string{"param swaSku string = 'Free'", "sku: swaSku", "output webAppSku string = swa.outputs.sku"} {
		if !strings.Contains(functions, expected) {
			t.Errorf("functions.bicep missing SWA Free wiring %q", expected)
		}
	}
	bff := readInfraFile(t, "modules/bff-function.bicep")
	for _, expected := range []string{
		"ENTRA_EXTERNAL_ID_ISSUER",
		"ENTRA_DISCOVERY_URL",
		"MCP_RESOURCE_URL",
		"MCP_AUTHORIZATION_SERVERS",
		"INTEGRATION_ALLOWED_SCOPES",
		"INTEGRATION_ALLOWED_CLIENT_IDS",
		"DEV_SYNTHETIC_USERS_ENABLED",
	} {
		if !strings.Contains(bff, expected) {
			t.Errorf("bff-function.bicep missing setting %s", expected)
		}
	}
	for _, expected := range []string{
		"entraDiscoveryUrl",
		"mcpAuthorizationServers",
		"integrationAllowedClientIds",
	} {
		if !strings.Contains(functions, expected) {
			t.Errorf("functions.bicep missing module parameter %s", expected)
		}
	}
	for _, forbidden := range []string{"authsettings", "EVENT_GRID", "POSTGRES", "AZURE_OPENAI"} {
		if strings.Contains(bff, forbidden) {
			t.Errorf("bff-function.bicep still contains retired setting %s", forbidden)
		}
	}
}
