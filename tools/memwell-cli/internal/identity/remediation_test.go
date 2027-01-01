package identity

import (
	"context"
	"encoding/base64"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func toAnySlice(values []string) []any {
	result := make([]any, len(values))
	for i, value := range values {
		result[i] = value
	}
	return result
}

func TestOwnershipRejectsDisplayNameOnlyAdoptionAndCrossEnvironmentConflicts(t *testing.T) {
	t.Run("untagged API display name is not adopted", func(t *testing.T) {
		h := newHarness(t)
		h.entra.addApp(map[string]any{
			"displayName": "memorywell-dev-api", "appId": "unrelated-api", "identifierUris": []any{"api://unrelated-api"},
		})
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "untagged API application") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("unrelated display-name app adoption mutated %d times", h.entra.mutationCount())
		}
	})

	t.Run("untagged operator display name is not adopted", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		h.entra.addApp(map[string]any{"displayName": "memorywell-dev-operator", "appId": "unrelated-operator"})
		h.entra.addGraphServicePrincipal()
		h.az.tokenScopes = []string{"Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All"}
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "untagged identity operator application") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("unrelated operator app adoption mutated %d times", h.entra.mutationCount())
		}
	})

	t.Run("API and SPA IDs must differ", func(t *testing.T) {
		h := newHarness(t)
		h.env["ENTRA_API_CLIENT_ID"] = "same-client"
		h.env["ENTRA_SPA_CLIENT_ID"] = "same-client"
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "must be distinct") {
			t.Fatalf("output = %s", h.out.String())
		}
		if len(h.az.commands) != 0 || h.entra.mutationCount() != 0 {
			t.Fatalf("shared app ID touched Azure/Graph: az=%v mutations=%d", h.az.commandStrings(), h.entra.mutationCount())
		}
	})

	t.Run("cross environment ownership tags are rejected", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		app := h.entra.appByClientID(apiClientID)
		app["tags"] = toAnySlice(desiredAppTags(h.options(CommandBootstrap, func(o *Options) { o.Config.Environment = "staging" }), appRoleAPI))
		h.entra.apps[app["id"].(string)] = app
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "ownership tags") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("cross-environment app mutated %d times", h.entra.mutationCount())
		}
	})

	t.Run("recorded service principal mismatch rejected before writes", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		app := h.entra.appByClientID(apiClientID)
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
			"tenantId": testTenant, "apiClientId": apiClientID, "apiAppObjectId": app["id"],
			"apiServicePrincipalId": "wrong-service-principal", "spaClientId": "spa-new",
		}}
		if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "service principal ID") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("SP conflict mutated %d times", h.entra.mutationCount())
		}
	})
}

func TestVerifiedOwnerAPIRegistrationAdoptionAddsOwnershipTags(t *testing.T) {
	h := newHarness(t)
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, h.out.String())
	}
	app := h.entra.appByClientID(apiClientID)
	tags, _ := app["tags"].([]any)
	if !ownershipTagsMatch(toStringSlice(tags), h.options(CommandBootstrap, func(o *Options) { o.Config = h.cfg }), appRoleAPI) {
		t.Fatalf("adopted API ownership tags = %#v", tags)
	}
}

func toStringSlice(values []any) []string {
	result := make([]string, 0, len(values))
	for _, value := range values {
		if text, ok := value.(string); ok {
			result = append(result, text)
		}
	}
	return result
}

func TestOperatorCertificatePreservesOwnerCredentialsAndRotatesExplicitly(t *testing.T) {
	h := newHarness(t)
	h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.entra.addGraphServicePrincipal()
	optsTemplate := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web.example/"
		o.Sleep = func(time.Duration) {}
	})
	operatorApp := h.entra.addApp(map[string]any{
		"displayName":    "memorywell-dev-operator",
		"appId":          "existing-operator-client",
		"signInAudience": defaultAudience,
		"tags":           toAnySlice(desiredAppTags(optsTemplate, appRoleOperator)),
		"keyCredentials": []any{map[string]any{
			"displayName":         "owner-existing-credential",
			"keyId":               "owner-key-id",
			"type":                "AsymmetricX509Cert",
			"usage":               "Verify",
			"key":                 "b3duZXItY2VydGlmaWNhdGU=",
			"customKeyIdentifier": "b3duZXItdGh1bWI=",
			"endDateTime":         "2030-01-01T00:00:00Z",
		}},
	})
	h.entra.addServicePrincipal(operatorApp["appId"].(string))
	h.az.tokenScopes = []string{"Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All"}

	if code := Run(context.Background(), optsTemplate); code != 0 {
		t.Fatalf("bootstrap code = %d\n%s", code, h.out.String())
	}
	app := h.entra.appByClientID("existing-operator-client")
	credentials := app["keyCredentials"].([]any)
	if len(credentials) != 2 {
		t.Fatalf("keyCredentials = %#v, want preserved owner + managed operator credential", credentials)
	}
	owner := credentials[0].(map[string]any)
	if owner["displayName"] != "owner-existing-credential" || owner["key"] != "b3duZXItY2VydGlmaWNhdGU=" || owner["keyId"] != "owner-key-id" {
		t.Fatalf("owner credential modified: %#v", owner)
	}
	firstManaged := credentials[1].(map[string]any)
	certificatePath := filepath.Join(filepath.Dir(h.cfg.OutputsPath()), operatorCertificateName)
	beforePEM, err := os.ReadFile(certificatePath)
	if err != nil {
		t.Fatal(err)
	}

	h.entra.resetMutations()
	h.out.Reset()
	rotateOpts := optsTemplate
	rotateOpts.RotateOperatorCertificate = true
	if code := Run(context.Background(), rotateOpts); code != 0 {
		t.Fatalf("rotation code = %d\n%s", code, h.out.String())
	}
	rotated := h.entra.appByClientID("existing-operator-client")
	rotatedCredentials := rotated["keyCredentials"].([]any)
	if len(rotatedCredentials) != 2 {
		t.Fatalf("rotated keyCredentials = %#v", rotatedCredentials)
	}
	if rotatedCredentials[0].(map[string]any)["displayName"] != "owner-existing-credential" {
		t.Fatalf("rotation dropped owner credential: %#v", rotatedCredentials)
	}
	newManaged := rotatedCredentials[1].(map[string]any)
	if newManaged["customKeyIdentifier"] == firstManaged["customKeyIdentifier"] {
		t.Fatal("explicit rotation did not replace the managed operator credential")
	}
	afterPEM, err := os.ReadFile(certificatePath)
	if err != nil {
		t.Fatal(err)
	}
	if string(afterPEM) == string(beforePEM) {
		t.Fatal("explicit rotation did not replace the certificate PEM")
	}
	if strings.Contains(h.out.String(), "PRIVATE KEY") {
		t.Fatalf("rotation output leaked private key material:\n%s", h.out.String())
	}
	if !strings.Contains(h.out.String(), "Unrelated owner credentials were preserved") &&
		!strings.Contains(h.out.String(), "unrelated owner credentials were preserved") {
		t.Fatalf("rotation guidance missing:\n%s", h.out.String())
	}
	if info, statErr := os.Stat(certificatePath); statErr != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("certificate permissions = %v err=%v", info, statErr)
	}

	if err := os.Remove(certificatePath); err != nil {
		t.Fatal(err)
	}
	h.entra.resetMutations()
	h.out.Reset()
	if code := Run(context.Background(), optsTemplate); code != 1 {
		t.Fatalf("missing certificate code = %d, want 1\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("missing certificate mutated Graph %d times", h.entra.mutationCount())
	}
	if !strings.Contains(h.out.String(), "--rotate-operator-certificate") {
		t.Fatalf("missing rotation guidance:\n%s", h.out.String())
	}
}

func TestOperatorCertificateValidationAndInsecurePermissions(t *testing.T) {
	now := time.Date(2026, 12, 30, 12, 0, 0, 0, time.UTC)
	_, certificate, key, err := generateOperatorCertificate(now)
	if err != nil {
		t.Fatal(err)
	}
	if err := validateOperatorCertificate(certificate, key, now); err != nil {
		t.Fatalf("fresh certificate invalid: %v", err)
	}
	if err := validateOperatorCertificate(certificate, key, certificate.NotAfter.Add(time.Minute)); err == nil ||
		!strings.Contains(err.Error(), "expired") {
		t.Fatalf("expired certificate err = %v", err)
	}
	if err := validateOperatorCertificate(certificate, key, certificate.NotBefore.Add(-time.Minute)); err == nil ||
		!strings.Contains(err.Error(), "not valid before") {
		t.Fatalf("not-before certificate err = %v", err)
	}
	_, _, otherKey, err := generateOperatorCertificate(now)
	if err != nil {
		t.Fatal(err)
	}
	if err := validateOperatorCertificate(certificate, otherKey, now); err == nil ||
		!strings.Contains(err.Error(), "does not match") {
		t.Fatalf("mismatched key/cert err = %v", err)
	}

	h := newHarness(t)
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.entra.addGraphServicePrincipal()
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.Sleep = func(time.Duration) {}
	})
	h.az.tokenScopes = []string{"Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All"}
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("bootstrap code = %d\n%s", code, h.out.String())
	}
	certificatePath := filepath.Join(filepath.Dir(h.cfg.OutputsPath()), operatorCertificateName)
	if err := os.Chmod(certificatePath, 0o644); err != nil {
		t.Fatal(err)
	}
	// Make sure rotation/configuration validation checks the certificate before
	// changing application credentials.
	if code := Run(context.Background(), opts); code == 0 {
		t.Fatalf("bootstrap accepted insecure certificate mode\n%s", h.out.String())
	}
}

func TestReconcileUsesLeastPrivilegePermissionsAndDryRunIsReadOnly(t *testing.T) {
	h := newHarness(t)
	h.entra.apps["spa-obj"] = map[string]any{
		"id": "spa-obj", "appId": "spa-id", "displayName": "memorywell-dev-spa",
		"spa": map[string]any{"redirectUris": []any{}}, "web": map[string]any{},
	}
	outputs := &config.Outputs{Identity: map[string]any{
		"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
		"tenantId": testTenant, "spaClientId": "spa-id",
	}}
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	h.az.tokenScopes = []string{"Application.ReadWrite.All"}
	opts := h.options(CommandReconcile, func(o *Options) {
		o.Authorize = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("reconcile with app write permission code = %d\n%s", code, h.out.String())
	}

	h.entra.resetMutations()
	h.az.tokenScopes = []string{"Application.Read.All"}
	opts.DryRun = true
	h.out.Reset()
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("reconcile dry-run with read permission code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("dry-run reconcile mutated %d times", h.entra.mutationCount())
	}

	opts.DryRun = false
	h.entra.resetMutations()
	h.out.Reset()
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("reconcile with read-only token code = %d, want 1", code)
	}
	if !strings.Contains(h.out.String(), "Application.ReadWrite.All") {
		t.Fatalf("output = %s", h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("read-only token reconcile mutated %d times", h.entra.mutationCount())
	}
}

func TestConfiguredOperatorMissingOperationPermissionFailsClosed(t *testing.T) {
	h := newHarness(t)
	h.entra.apps["spa-obj"] = map[string]any{
		"id": "spa-obj", "appId": "spa-id", "displayName": "memorywell-dev-spa",
		"spa": map[string]any{"redirectUris": []any{}}, "web": map[string]any{},
	}
	optsForTags := h.options(CommandBootstrap, nil)
	h.entra.apps["operator-obj"] = map[string]any{
		"id": "operator-obj", "appId": "operator-client", "displayName": "memorywell-dev-operator",
		"tags": toAnySlice(desiredAppTags(optsForTags, appRoleOperator)),
	}
	opts := h.options(CommandBootstrap, func(o *Options) { o.Sleep = func(time.Duration) {} })
	pemBytes, _, _, err := generateOperatorCertificate(opts.Now())
	if err != nil {
		t.Fatal(err)
	}
	certificatePath := filepath.Join(filepath.Dir(h.cfg.OutputsPath()), operatorCertificateName)
	if err := os.MkdirAll(filepath.Dir(certificatePath), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(certificatePath, pemBytes, 0o600); err != nil {
		t.Fatal(err)
	}
	outputs := &config.Outputs{Identity: map[string]any{
		"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
		"tenantId": testTenant, "spaClientId": "spa-id", "operatorClientId": "operator-client",
	}}
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	h.entra.operatorTokenScopes = []string{"Application.Read.All"}
	reconcile := h.options(CommandReconcile, func(o *Options) {
		o.Authorize = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), reconcile); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
	}
	if !strings.Contains(h.out.String(), "Application.ReadWrite.All") {
		t.Fatalf("output = %s", h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("missing operator permission mutated %d times", h.entra.mutationCount())
	}
}

func TestBootstrapReportsPartialChangesAndRetriesWithoutDuplicates(t *testing.T) {
	h := newHarness(t)
	h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"
	posts := 0
	h.entra.forbid = func(method, path string) bool {
		if method != http.MethodPost || path != "/applications" {
			return false
		}
		posts++
		return posts >= 2
	}
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
	}
	out := h.out.String()
	if !strings.Contains(out, "Partial Microsoft Graph changes were applied") {
		t.Fatalf("partial state not reported:\n%s", out)
	}
	if !strings.Contains(out, "re-run the same command") && !strings.Contains(out, "re-run") {
		t.Fatalf("retry guidance missing:\n%s", out)
	}
	h.entra.forbid = nil
	h.out.Reset()
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("retry code = %d\n%s", code, h.out.String())
	}
	if got := len(h.entra.appByDisplayName("memorywell-dev-api")); got != 1 {
		t.Fatalf("API apps = %d, want 1", got)
	}
	if got := len(h.entra.appByDisplayName("memorywell-dev-spa")); got != 1 {
		t.Fatalf("SPA apps = %d, want 1", got)
	}
}

func TestUserFlowUsesSupportedAttributeOperationsAndRejectsUnrelatedAdoption(t *testing.T) {
	t.Run("reconciles attributes with v1.0 ref operations", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("initial bootstrap code = %d\n%s", code, h.out.String())
		}
		flows := h.entra.flowsList()
		if len(flows) != 1 {
			t.Fatalf("flows = %d", len(flows))
		}
		flowID := flows[0]["id"].(string)
		flow := flows[0]
		collection := flow["onAttributeCollection"].(map[string]any)
		collection["attributes"] = []any{map[string]any{"id": "city", "displayName": "City"}}
		collection["attributeCollectionPage"] = map[string]any{"views": []any{map[string]any{"inputs": []any{
			map[string]any{"attribute": "city", "label": "City", "inputType": "text"},
		}}}}
		h.entra.mu.Lock()
		h.entra.flows[flowID] = flow
		h.entra.mutations = nil
		h.entra.mu.Unlock()

		h.out.Reset()
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("reconcile flow code = %d\n%s", code, h.out.String())
		}
		var sawAdd, sawRemove, sawPatch bool
		for _, mutation := range h.entra.mutations {
			if mutation.Method == http.MethodPost && strings.HasSuffix(mutation.Path, "/attributes/$ref") {
				sawAdd = true
			}
			if mutation.Method == http.MethodDelete && strings.Contains(mutation.Path, "/attributes/city/$ref") {
				sawRemove = true
			}
			if mutation.Method == http.MethodPatch && strings.HasPrefix(mutation.Path, "/identity/authenticationEventsFlows/") {
				sawPatch = true
				if collection, ok := mutation.Body["onAttributeCollection"].(map[string]any); ok {
					if _, present := collection["attributes"]; present {
						t.Fatalf("blanket flow PATCH attempted unsupported attributes update: %#v", mutation.Body)
					}
				}
			}
		}
		if !sawAdd || !sawRemove || !sawPatch {
			t.Fatalf("expected add/remove/patch operations, got add=%t remove=%t patch=%t: %#v",
				sawAdd, sawRemove, sawPatch, h.entra.mutations)
		}
		finalFlow := h.entra.flowsList()[0]
		attrs := finalFlow["onAttributeCollection"].(map[string]any)["attributes"].([]any)
		seen := map[string]bool{}
		for _, raw := range attrs {
			seen[raw.(map[string]any)["id"].(string)] = true
		}
		if len(attrs) != 2 || !seen["email"] || !seen["displayName"] || seen["city"] {
			t.Fatalf("final attributes = %#v", attrs)
		}
	})

	t.Run("rejects flow bound to another application", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		h.entra.addFlow(map[string]any{
			"id": "unrelated-flow", "displayName": "memorywell-memwell-dev-email-otp",
			"conditions": map[string]any{"applications": map[string]any{"includeApplications": []any{
				map[string]any{"appId": "some-other-app"},
			}}},
		})
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "refusing unrelated flow adoption") {
			t.Fatalf("output = %s", h.out.String())
		}
	})
}

func TestBootstrapDryRunWithReadOnlyPermissionsMakesNoMutations(t *testing.T) {
	h := newHarness(t)
	h.az.tokenScopes = []string{
		"Application.Read.All",
		"DelegatedPermissionGrant.Read.All",
		"EventListener.Read.All",
		"IdentityProvider.Read.All",
		"Organization.Read.All",
	}
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.DryRun = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 || h.entra.tokenRequests != 0 {
		t.Fatalf("dry-run mutated Graph: mutations=%d tokenRequests=%d", h.entra.mutationCount(), h.entra.tokenRequests)
	}
	if _, err := os.Stat(h.cfg.OutputsPath()); err == nil {
		t.Fatal("dry-run wrote identity outputs")
	}
}

func TestEnsureOperatorCertificateReuseRecoveryAndMismatchBranches(t *testing.T) {
	h := newHarness(t)
	opts := h.options(CommandBootstrap, nil)
	opts.setDefaults()
	now := opts.Now()
	pemBytes, certificate, _, err := generateOperatorCertificate(now)
	if err != nil {
		t.Fatal(err)
	}
	quotedPath := filepath.Join(t.TempDir(), "operator.pem")
	if err := os.WriteFile(quotedPath, pemBytes, 0o600); err != nil {
		t.Fatal(err)
	}
	h.env["ENTRA_OPERATOR_CERTIFICATE"] = quotedPath
	opts.Lookup = func(name string) string { return h.env[name] }
	state := &identityState{}
	key := base64.StdEncoding.EncodeToString(certificate.Raw)
	thumb := base64.StdEncoding.EncodeToString(certificateThumbprint(certificate))
	appMap := map[string]any{
		"id": "operator-app", "appId": "operator-client", "displayName": "memorywell-dev-operator",
		"keyCredentials": []any{map[string]any{
			"displayName": "memorywell identity operator", "key": key,
			"customKeyIdentifier": thumb, "endDateTime": "2030-01-01T00:00:00Z",
		}},
	}
	h.entra.apps["operator-app"] = appMap
	app := &application{
		ID: "operator-app", AppID: "operator-client",
		KeyCredentials: []keyCredential{{
			DisplayName: "memorywell identity operator", Key: key,
			CustomKeyIdentifier: thumb, EndDateTime: "2030-01-01T00:00:00Z",
		}},
	}
	graph := &graphClient{HTTP: h.entra, Token: "token", Tenant: testTenant, Log: opts.Log}
	if path, err := ensureOperatorCertificate(context.Background(), graph, opts, state, app); err != nil || path != quotedPath {
		t.Fatalf("reuse path=%q err=%v", path, err)
	}
	if graph.mutationCount() != 0 {
		t.Fatalf("reuse mutated Graph %d times", graph.mutationCount())
	}

	// Thumbprint-only credential identity is accepted.
	app.KeyCredentials[0].Key = ""
	if _, err := ensureOperatorCertificate(context.Background(), graph, opts, state, app); err != nil {
		t.Fatalf("thumbprint reuse err = %v", err)
	}

	// Expired registered credential fails closed unless explicit rotation.
	app.KeyCredentials[0].EndDateTime = "2020-01-01T00:00:00Z"
	if _, err := ensureOperatorCertificate(context.Background(), graph, opts, state, app); err == nil ||
		!strings.Contains(err.Error(), "expired") {
		t.Fatalf("expired credential err = %v", err)
	}

	// A valid local cert that does not match a different managed credential
	// fails closed before overwriting anything.
	different := &application{ID: "operator-app", AppID: "operator-client", KeyCredentials: []keyCredential{{
		DisplayName: "memorywell identity operator", Key: "b3RoZXI=",
	}}}
	if _, err := ensureOperatorCertificate(context.Background(), graph, opts, state, different); err == nil ||
		!strings.Contains(err.Error(), "does not match") {
		t.Fatalf("mismatched managed credential err = %v", err)
	}

	// Local certificate missing while a managed credential exists requires
	// explicit rotation.
	if err := os.Remove(quotedPath); err != nil {
		t.Fatal(err)
	}
	if _, err := ensureOperatorCertificate(context.Background(), graph, opts, state, app); err == nil ||
		!strings.Contains(err.Error(), "missing") {
		t.Fatalf("missing local cert err = %v", err)
	}

	// Invalid file + explicit rotation recovers while preserving owner credentials.
	if err := os.WriteFile(quotedPath, []byte("not a pem"), 0o600); err != nil {
		t.Fatal(err)
	}
	opts.RotateOperatorCertificate = true
	app.KeyCredentials = []keyCredential{{
		DisplayName: "owner-key", Key: "b3duZXI=", CustomKeyIdentifier: "b3duZXI=",
	}}
	h.entra.apps["operator-app"] = deepCopyMap(appMap)
	h.entra.apps["operator-app"]["keyCredentials"] = []any{map[string]any{
		"displayName": "owner-key", "key": "b3duZXI=", "customKeyIdentifier": "b3duZXI=",
	}}
	graph.mutations = 0
	if _, err := ensureOperatorCertificate(context.Background(), graph, opts, state, app); err != nil {
		t.Fatalf("rotation recovery err = %v", err)
	}
	if len(app.KeyCredentials) != 2 || app.KeyCredentials[0].DisplayName != "owner-key" {
		t.Fatalf("rotation did not preserve owner + replace managed credential: %#v", app.KeyCredentials)
	}

	// Registering a valid local certificate when none is registered preserves
	// unrelated owner credentials.
	if err := os.WriteFile(quotedPath, pemBytes, 0o600); err != nil {
		t.Fatal(err)
	}
	opts.RotateOperatorCertificate = false
	ownerOnly := &application{ID: "operator-app", AppID: "operator-client", KeyCredentials: []keyCredential{{
		DisplayName: "owner-only", Key: "b3duZXI=",
	}}}
	h.entra.apps["operator-app"]["keyCredentials"] = []any{map[string]any{
		"displayName": "owner-only", "key": "b3duZXI=",
	}}
	graph.mutations = 0
	if _, err := ensureOperatorCertificate(context.Background(), graph, opts, state, ownerOnly); err != nil {
		t.Fatalf("register local cert err = %v", err)
	}
	if len(ownerOnly.KeyCredentials) != 2 || ownerOnly.KeyCredentials[0].DisplayName != "owner-only" {
		t.Fatalf("register local cert dropped owner credential: %#v", ownerOnly.KeyCredentials)
	}

	// Direct certificate/key mismatch and invalid PEM failures.
	if _, _, err := parseOperatorCertificate([]byte("invalid")); err == nil {
		t.Fatal("invalid PEM accepted")
	}
}

func TestLegacyUntaggedMemoryWellSpaRequiresVerifiedAPIBindingForAdoption(t *testing.T) {
	t.Run("verified legacy SPA is adopted and tagged", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"
		h.entra.addApp(map[string]any{
			"displayName":    "memorywell-dev-spa",
			"appId":          "legacy-spa-client",
			"signInAudience": defaultAudience,
			"requiredResourceAccess": []any{map[string]any{
				"resourceAppId":  apiClientID,
				"resourceAccess": []any{map[string]any{"id": "legacy-access-scope", "type": "Scope"}},
			}},
			"spa": map[string]any{"redirectUris": []any{"https://custom.example/"}},
			"web": map[string]any{"logoutUrl": "https://custom.example/"},
		})
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web-memwell-dev.azurestaticapps.net/"
		})
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "Adopting verified legacy untagged MemoryWell SPA") {
			t.Fatalf("adoption not reported:\n%s", h.out.String())
		}
		spas := h.entra.appByDisplayName("memorywell-dev-spa")
		if len(spas) != 1 {
			t.Fatalf("SPA apps = %d, want 1", len(spas))
		}
		tags := toStringSlice(spas[0]["tags"].([]any))
		if !ownershipTagsMatch(tags, opts, appRoleSPA) {
			t.Fatalf("adopted SPA tags = %#v", tags)
		}
	})

	t.Run("untagged SPA without API binding is rejected before writes", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		h.entra.addApp(map[string]any{
			"displayName":            "memorywell-dev-spa",
			"appId":                  "unrelated-spa-client",
			"signInAudience":         defaultAudience,
			"requiredResourceAccess": []any{},
		})
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "untagged SPA application") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("unrelated SPA adoption mutated %d times", h.entra.mutationCount())
		}
	})
}

func TestLegacyUntaggedOperatorAdoptionRejectsWrongRequiredRoleShape(t *testing.T) {
	h := newHarness(t)
	h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.entra.addGraphServicePrincipal()
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web.example/"
		o.Sleep = func(time.Duration) {}
	})
	h.az.tokenScopes = []string{
		"Application.ReadWrite.All",
		"AppRoleAssignment.ReadWrite.All",
		"DelegatedPermissionGrant.ReadWrite.All",
		"EventListener.ReadWrite.All",
	}
	wanted := requiredOperatorAppRoleValues(opts)
	wrongAccess := make([]any, 0, len(wanted))
	for i := range wanted {
		wrongAccess = append(wrongAccess, map[string]any{
			"id":   "unrelated-role-" + string(rune('a'+i)),
			"type": "Role",
		})
	}
	operatorApp := h.entra.addApp(map[string]any{
		"displayName":    "memorywell-dev-operator",
		"appId":          "unrelated-operator-client",
		"signInAudience": defaultAudience,
		"requiredResourceAccess": []any{map[string]any{
			"resourceAppId":  graphAppID,
			"resourceAccess": wrongAccess,
		}},
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
	}
	if !strings.Contains(h.out.String(), "untagged identity operator application") {
		t.Fatalf("output = %s", h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("unrelated operator adoption mutated %d times", h.entra.mutationCount())
	}
	if tags := operatorApp["tags"]; tags != nil {
		t.Fatalf("unrelated operator app tags changed: %#v", tags)
	}
}

func TestLegacyUntaggedOperatorAdoptionRequiresVerifiedProvenance(t *testing.T) {
	h := newHarness(t)
	h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.entra.addGraphServicePrincipal()
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web.example/"
		o.Sleep = func(time.Duration) {}
	})
	pemBytes, certificate, _, err := generateOperatorCertificate(opts.Now())
	if err != nil {
		t.Fatal(err)
	}
	certificatePath := filepath.Join(filepath.Dir(h.cfg.OutputsPath()), operatorCertificateName)
	if err := os.MkdirAll(filepath.Dir(certificatePath), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(certificatePath, pemBytes, 0o600); err != nil {
		t.Fatal(err)
	}
	h.entra.addApp(map[string]any{
		"displayName":    "memorywell-dev-operator",
		"appId":          "legacy-operator-client",
		"signInAudience": defaultAudience,
		"keyCredentials": []any{map[string]any{
			"displayName":         "memorywell identity operator",
			"key":                 base64.StdEncoding.EncodeToString(certificate.Raw),
			"customKeyIdentifier": base64.StdEncoding.EncodeToString(certificateThumbprint(certificate)),
		}},
	})
	h.az.tokenScopes = []string{"Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All"}
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, h.out.String())
	}
	if !strings.Contains(h.out.String(), "Adopting verified legacy untagged MemoryWell identity operator") {
		t.Fatalf("legacy operator adoption not reported:\n%s", h.out.String())
	}
	apps := h.entra.appByDisplayName("memorywell-dev-operator")
	if len(apps) != 1 || !ownershipTagsMatch(toStringSlice(apps[0]["tags"].([]any)), opts, appRoleOperator) {
		t.Fatalf("adopted operator app = %#v", apps)
	}
}

func TestOperatorTokenProvisioningAndRotationErrorBranches(t *testing.T) {
	t.Run("rotate without configured operator fails closed", func(t *testing.T) {
		h := newHarness(t)
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.RotateOperatorCertificate = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "no identity operator application is configured") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("unexpected mutations: %d", h.entra.mutationCount())
		}
	})
	t.Run("CLI token missing operator provisioning permission", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		h.az.tokenScopes = []string{"Application.Read.All"}
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "Azure CLI token cannot provision") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("unexpected mutations: %d", h.entra.mutationCount())
		}
	})
}

func TestUserFlowSelectionAndDryRunReconciliationBranches(t *testing.T) {
	t.Run("recorded user flow missing fails closed", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
			"tenantId": testTenant, "apiClientId": apiClientID,
			"userFlowId": "missing-flow",
		}}
		if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1\n%s", code, h.out.String())
		}
		if !strings.Contains(h.out.String(), "refusing to create a replacement") {
			t.Fatalf("output = %s", h.out.String())
		}
	})

	t.Run("dry run reconciles drifting flow without mutation", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		spaID := "spa-client"
		h.entra.addApp(map[string]any{
			"displayName": "memorywell-dev-spa", "appId": spaID, "signInAudience": defaultAudience,
			"tags": toAnySlice(desiredAppTags(h.options(CommandBootstrap, nil), appRoleSPA)),
			"requiredResourceAccess": []any{map[string]any{
				"resourceAppId": apiClientID, "resourceAccess": []any{map[string]any{"id": "scope", "type": "Scope"}},
			}},
		})
		h.entra.addFlow(map[string]any{
			"id": "flow-dry", "displayName": "memorywell-memwell-dev-email-otp",
			"description": "drifted",
			"conditions": map[string]any{"applications": map[string]any{"includeApplications": []any{
				map[string]any{"appId": spaID},
			}}},
			"onInteractiveAuthFlowStart": map[string]any{"isSignUpAllowed": false},
			"onAuthenticationMethodLoadStart": map[string]any{"identityProviders": []any{
				map[string]any{"id": "EmailOtpSignup-OAUTH", "identityProviderType": "EmailOTP"},
			}},
			"onAttributeCollection": map[string]any{"attributes": []any{}},
		})
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
			"tenantId": testTenant, "apiClientId": apiClientID, "spaClientId": spaID,
			"userFlowId": "flow-dry",
		}}
		if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		opts := h.options(CommandBootstrap, func(o *Options) { o.DryRun = true })
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d\n%s", code, h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("dry-run mutated %d times", h.entra.mutationCount())
		}
		if !strings.Contains(h.out.String(), "Dry-run: would reconcile user flow attributes") {
			t.Fatalf("output = %s", h.out.String())
		}
	})
}
