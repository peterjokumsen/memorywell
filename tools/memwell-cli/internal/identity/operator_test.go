package identity

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func TestBootstrapAutoProvisionsOperatorApplicationWhenTokenLacksScopes(t *testing.T) {
	h := newHarness(t)
	h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.az.tokenScopes = []string{
		"Application.ReadWrite.All",
		"AppRoleAssignment.ReadWrite.All",
		"DelegatedPermissionGrant.ReadWrite.All",
	}
	h.entra.addGraphServicePrincipal()
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web-memwell-dev.azurestaticapps.net/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("bootstrap code = %d\n%s", code, h.out.String())
	}
	operatorApps := h.entra.appByDisplayName("memorywell-dev-operator")
	if len(operatorApps) != 1 {
		t.Fatalf("operator apps = %d, want 1", len(operatorApps))
	}
	operatorApp := operatorApps[0]
	operatorSP := h.entra.spByAppID(operatorApp["appId"].(string))
	if operatorSP == nil {
		t.Fatal("operator service principal missing")
	}
	assignments := h.entra.roleAssignmentsList()
	wantRoles := requiredOperatorAppRoleValues(opts)
	if len(assignments) != len(wantRoles) {
		t.Fatalf("role assignments = %d, want %d: %#v", len(assignments), len(wantRoles), assignments)
	}
	assignedRoleIDs := map[string]bool{}
	for _, assignment := range assignments {
		if assignment["principalId"] != operatorSP["id"] {
			t.Errorf("assignment principal = %#v", assignment["principalId"])
		}
		assignedRoleIDs[assignment["appRoleId"].(string)] = true
	}
	if len(assignedRoleIDs) != len(wantRoles) {
		t.Fatalf("assigned roles = %v", assignedRoleIDs)
	}
	credentials, ok := operatorApp["keyCredentials"].([]any)
	if !ok || len(credentials) != 1 {
		t.Fatalf("operator keyCredentials = %#v", operatorApp["keyCredentials"])
	}
	certificatePath := filepath.Join(filepath.Dir(h.cfg.OutputsPath()), operatorCertificateName)
	info, err := os.Stat(certificatePath)
	if err != nil {
		t.Fatalf("operator certificate: %v", err)
	}
	if info.Mode().Perm() != 0o600 {
		t.Fatalf("operator certificate mode = %o, want 600", info.Mode().Perm())
	}
	if h.entra.tokenRequests != 1 {
		t.Fatalf("operator token requests = %d, want 1", h.entra.tokenRequests)
	}
	if h.entra.lastTokenForm.Get("client_id") != operatorApp["appId"] ||
		h.entra.lastTokenForm.Get("client_assertion") == "" ||
		h.entra.lastTokenForm.Get("scope") != "https://graph.microsoft.com/.default" {
		t.Fatalf("operator token form = %#v", h.entra.lastTokenForm)
	}
	outputs, err := config.LoadOutputsFor(h.cfg.OutputsPath(), h.cfg)
	if err != nil {
		t.Fatal(err)
	}
	if outputs.Identity["operatorClientId"] != operatorApp["appId"] {
		t.Fatalf("saved operator client id = %#v", outputs.Identity["operatorClientId"])
	}

	// Subsequent runs reuse the saved operator credential even if the Azure CLI
	// token no longer has scope details.
	h.entra.resetMutations()
	h.az.tokenScopes = []string{"User.Read"}
	h.out.Reset()
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("second bootstrap code = %d\n%s", code, h.out.String())
	}
	if h.entra.tokenRequests != 2 {
		t.Fatalf("operator token requests = %d, want 2", h.entra.tokenRequests)
	}
	if len(h.entra.appByDisplayName("memorywell-dev-operator")) != 1 {
		t.Fatal("second bootstrap created duplicate operator app")
	}
	if len(h.entra.roleAssignmentsList()) != len(wantRoles) {
		t.Fatal("second bootstrap duplicated role assignments")
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("second bootstrap mutated Graph %d time(s): %#v", h.entra.mutationCount(), h.entra.mutations)
	}
}

func TestBootstrapDryRunReportsMissingPermissionsWithoutOperatorMutation(t *testing.T) {
	h := newHarness(t)
	h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.az.tokenScopes = []string{
		"Application.ReadWrite.All",
		"AppRoleAssignment.ReadWrite.All",
		"DelegatedPermissionGrant.ReadWrite.All",
	}
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.DryRun = true
		o.WebOrigin = "https://web-memwell-dev.azurestaticapps.net/"
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("dry-run code = %d, want 1\n%s", code, h.out.String())
	}
	if !strings.Contains(h.out.String(), "lacks required permissions") ||
		!strings.Contains(h.out.String(), "Dry-run is read-only") {
		t.Fatalf("dry-run output = %s", h.out.String())
	}
	if len(h.entra.appByDisplayName("memorywell-dev-operator")) != 0 {
		t.Fatal("dry-run created operator app")
	}
	if h.entra.mutationCount() != 0 || h.entra.tokenRequests != 0 {
		t.Fatalf("dry-run mutated tenant: mutations=%d tokens=%d", h.entra.mutationCount(), h.entra.tokenRequests)
	}
}

func TestOperatorTokenRetriesCertificatePropagationFailure(t *testing.T) {
	h := newHarness(t)
	h.entra.tokenFailures = 2
	opts := h.options(CommandBootstrap, nil)
	opts.Sleep = func(time.Duration) {}
	certificatePath := filepath.Join(t.TempDir(), "operator.pem")
	pemBytes, _, _, err := generateOperatorCertificate(opts.Now())
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(certificatePath, pemBytes, 0o600); err != nil {
		t.Fatal(err)
	}
	token, err := acquireOperatorGraphToken(context.Background(), opts, "operator-client", certificatePath, testTenant)
	if err != nil {
		t.Fatalf("acquireOperatorGraphToken: %v", err)
	}
	if token == "" || h.entra.tokenRequests != 3 {
		t.Fatalf("token=%q requests=%d, want non-empty token and 3 attempts", token, h.entra.tokenRequests)
	}
}

func TestBootstrapRetriesServicePrincipalCreationAfterAppPropagation(t *testing.T) {
	h := newHarness(t)
	h.entra.spFailures = 2
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web-memwell-dev.azurestaticapps.net/"
		o.Sleep = func(time.Duration) {}
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("bootstrap code = %d\n%s", code, h.out.String())
	}
	spaApps := h.entra.appByDisplayName("memorywell-dev-spa")
	if len(spaApps) != 1 {
		t.Fatalf("SPA apps = %d, want 1", len(spaApps))
	}
	if sp := h.entra.spByAppID(spaApps[0]["appId"].(string)); sp == nil {
		t.Fatal("SPA service principal missing after retry")
	}
	if h.entra.spFailures != 0 {
		t.Fatalf("SP failures remaining = %d", h.entra.spFailures)
	}
}

func TestBootstrapRetriesDelegatedGrantLookupAfterSpaPropagation(t *testing.T) {
	h := newHarness(t)
	h.entra.grantFailures = 2
	apiClientID, apiSPID := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web-memwell-dev.azurestaticapps.net/"
		o.Sleep = func(time.Duration) {}
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("bootstrap code = %d\n%s", code, h.out.String())
	}
	if h.entra.grantFailures != 0 {
		t.Fatalf("grant failures remaining = %d", h.entra.grantFailures)
	}
	spaApps := h.entra.appByDisplayName("memorywell-dev-spa")
	if len(spaApps) != 1 {
		t.Fatalf("SPA apps = %d, want 1", len(spaApps))
	}
	spaSP := h.entra.spByAppID(spaApps[0]["appId"].(string))
	if spaSP == nil {
		t.Fatal("SPA service principal missing")
	}
	found := false
	for _, grant := range h.entra.grantsList() {
		if grant["clientId"] == spaSP["id"] && grant["resourceId"] == apiSPID {
			found = true
		}
	}
	if !found {
		t.Fatalf("admin consent grant missing: %#v", h.entra.grantsList())
	}
}

func TestPreflightGraphReadsAvoidsUnsupportedAuthenticationEventsFlowQuery(t *testing.T) {
	var requested []string
	doer := roundTripFunc(func(req *http.Request) (*http.Response, error) {
		requested = append(requested, req.URL.String())
		return jsonResponse(http.StatusOK, map[string]any{"value": []any{}}), nil
	})
	graph := &graphClient{HTTP: doer, Token: "token", Tenant: testTenant}
	if err := preflightGraphReads(context.Background(), graph); err != nil {
		t.Fatalf("preflightGraphReads: %v", err)
	}
	for _, url := range requested {
		if strings.Contains(url, "/identity/authenticationEventsFlows?") {
			t.Fatalf("authenticationEventsFlows preflight included unsupported query: %s", url)
		}
	}
}

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) Do(req *http.Request) (*http.Response, error) { return f(req) }

func TestDefaultIdentityHTTPTimeoutSupportsUserFlowCreation(t *testing.T) {
	opts := Options{}
	opts.setDefaults()
	client, ok := opts.HTTP.(*httpClient)
	if !ok {
		t.Fatalf("default HTTP client = %T", opts.HTTP)
	}
	if client.timeout < 60*time.Second {
		t.Fatalf("default HTTP timeout = %s, want at least 60s for External ID user-flow operations", client.timeout)
	}
}

func TestOperatorCertificateRoundTrip(t *testing.T) {
	h := newHarness(t)
	pemBytes, certificate, _, err := generateOperatorCertificate(h.options(CommandBootstrap, nil).Now())
	if err != nil {
		t.Fatalf("generateOperatorCertificate: %v", err)
	}
	parsed, key, err := parseOperatorCertificate(pemBytes)
	if err != nil {
		t.Fatalf("parseOperatorCertificate: %v", err)
	}
	if key == nil || !parsed.Equal(certificate) {
		t.Fatal("certificate round-trip mismatch")
	}
	assertion, err := signOperatorAssertion(parsed, key, "client-id", "https://login.microsoftonline.com/tenant/oauth2/v2.0/token", h.options(CommandBootstrap, nil).Now())
	if err != nil {
		t.Fatalf("signOperatorAssertion: %v", err)
	}
	pieces := strings.Split(assertion, ".")
	if len(pieces) != 3 {
		t.Fatalf("assertion parts = %d", len(pieces))
	}
	rawHeader, err := base64.RawURLEncoding.DecodeString(pieces[0])
	if err != nil {
		t.Fatalf("decode assertion header: %v", err)
	}
	var header map[string]string
	if err := json.Unmarshal(rawHeader, &header); err != nil {
		t.Fatalf("unmarshal assertion header: %v", err)
	}
	if header["alg"] != "PS256" || header["typ"] != "JWT" {
		t.Fatalf("assertion header = %#v", header)
	}
	if header["x5t"] != base64.RawURLEncoding.EncodeToString(certificateThumbprint(parsed)) {
		t.Fatalf("x5t header = %q, want SHA-1 thumbprint", header["x5t"])
	}
	sha256Thumbprint := sha256.Sum256(parsed.Raw)
	if header["x5t#S256"] != base64.RawURLEncoding.EncodeToString(sha256Thumbprint[:]) {
		t.Fatalf("x5t#S256 header = %q, want SHA-256 thumbprint", header["x5t#S256"])
	}
}

func TestOperatorRequiredAccessShapeMatchesRequiresExactRoleIDs(t *testing.T) {
	required := []graphAppRole{{ID: "role-1"}, {ID: "role-2"}}
	build := func(access ...resourceAccess) *application {
		return &application{RequiredResourceAccess: []requiredResourceAccess{{
			ResourceAppID:  graphAppID,
			ResourceAccess: access,
		}}}
	}
	role := func(id string) resourceAccess { return resourceAccess{ID: id, Type: "Role"} }
	cases := []struct {
		name string
		app  *application
		want bool
	}{
		{"exact role IDs match", build(role("role-1"), role("role-2")), true},
		{"missing role", build(role("role-1")), false},
		{"wrong role", build(role("role-1"), role("unrelated")), false},
		{"extra role", build(role("role-1"), role("role-2"), role("role-3")), false},
		{"duplicate role", build(role("role-1"), role("role-1"), role("role-2")), false},
		{"non-role access", build(resourceAccess{ID: "role-1", Type: "Scope"}, role("role-2")), false},
		{"non-Graph resource ignored", &application{RequiredResourceAccess: []requiredResourceAccess{
			{ResourceAppID: "other-resource", ResourceAccess: []resourceAccess{{ID: "scope", Type: "Scope"}}},
			{ResourceAppID: graphAppID, ResourceAccess: []resourceAccess{role("role-1"), role("role-2")}},
		}}, true},
		{"no Graph resource", &application{}, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := operatorRequiredAccessShapeMatches(tc.app, required); got != tc.want {
				t.Fatalf("operatorRequiredAccessShapeMatches() = %v, want %v", got, tc.want)
			}
		})
	}
	if operatorRequiredAccessShapeMatches(build(role("role-1")), nil) {
		t.Fatal("empty required roles must not match")
	}
}
