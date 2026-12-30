package identity

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

type failingTokenAz struct{}

func (failingTokenAz) Run(context.Context, az.Command) az.Result { return az.Result{} }
func (failingTokenAz) Capture(context.Context, az.Command, bool) az.Result {
	return az.Result{ExitCode: 1, Stderr: "login required"}
}

func fmtWrap(err error) error { return fmt.Errorf("wrapped: %w", err) }
func errString(message string) error {
	return errors.New(message)
}

func jwtWithClaims(claims map[string]any) string {
	header := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"none"}`))
	payload, _ := json.Marshal(claims)
	return header + "." + base64.RawURLEncoding.EncodeToString(payload) + ".sig"
}

func TestTokenValidationAndAcquisitionErrors(t *testing.T) {
	valid := fakeJWT(testTenant)
	if err := validateGraphToken(tokenResponse{AccessToken: valid, Tenant: testTenant}, testTenant); err != nil {
		t.Fatalf("valid token: %v", err)
	}
	if err := validateGraphToken(tokenResponse{AccessToken: valid, Tenant: "other"}, testTenant); err == nil {
		t.Fatal("mismatched response tenant accepted")
	}
	if err := validateGraphToken(tokenResponse{AccessToken: fakeJWT("other"), Tenant: "other"}, testTenant); err == nil {
		t.Fatal("mismatched token tenant accepted")
	}
	mismatch := jwtWithClaims(map[string]any{"tid": "other", "aud": "https://graph.microsoft.com/"})
	if err := validateGraphToken(tokenResponse{AccessToken: mismatch, Tenant: testTenant}, testTenant); err == nil {
		t.Fatal("token tenant/response tenant mismatch accepted")
	}
	badAudience := jwtWithClaims(map[string]any{"tid": testTenant, "aud": "https://example.test/"})
	if err := validateGraphToken(tokenResponse{AccessToken: badAudience, Tenant: testTenant}, testTenant); err == nil ||
		!strings.Contains(err.Error(), "audience") {
		t.Fatalf("bad audience err = %v", err)
	}
	noTenant := jwtWithClaims(map[string]any{"aud": "https://graph.microsoft.com/"})
	if err := validateGraphToken(tokenResponse{AccessToken: noTenant}, testTenant); err == nil {
		t.Fatal("token without tenant accepted")
	}
	if _, err := acquireGraphToken(context.Background(), failingTokenAz{}, testTenant); err == nil ||
		!strings.Contains(err.Error(), "az login") {
		t.Fatalf("token failure err = %v", err)
	}
	if _, err := acquireGraphToken(context.Background(), &fakeAz{}, ""); err != nil {
		// empty tenant still validates token tenant against empty expected and fails
		if !strings.Contains(err.Error(), "does not match") {
			t.Fatalf("empty tenant err = %v", err)
		}
	}
}

func TestOIDCAndDomainValidationErrors(t *testing.T) {
	good := oidcMetadata{
		Issuer:        "https://" + testTenant + ".ciamlogin.com/" + testTenant + "/v2.0",
		JWKSURI:       "https://example.test/keys",
		TokenEndpoint: "https://example.test/token",
	}
	if err := validateOIDCMetadata(good, testTenant, good.Issuer); err != nil {
		t.Fatalf("valid metadata: %v", err)
	}
	tests := []struct {
		name     string
		metadata oidcMetadata
		tenant   string
		issuer   string
		want     string
	}{
		{"missing issuer", oidcMetadata{JWKSURI: "https://example.test/keys"}, testTenant, "", "missing issuer"},
		{"insecure issuer", oidcMetadata{Issuer: "http://example.test/v2.0", JWKSURI: "https://example.test/keys"}, testTenant, "", "HTTPS"},
		{"wrong tenant", oidcMetadata{Issuer: good.Issuer, JWKSURI: "https://example.test/keys"}, "other", "", "does not belong"},
		{"configured mismatch", good, testTenant, "https://" + testTenant + ".ciamlogin.com/" + testTenant + "/v3.0", "does not match"},
		{"missing jwks", oidcMetadata{Issuer: good.Issuer}, testTenant, "", "jwks_uri"},
		{"insecure jwks", oidcMetadata{Issuer: good.Issuer, JWKSURI: "http://example.test/keys"}, testTenant, "", "HTTPS"},
		{"insecure endpoint", oidcMetadata{Issuer: good.Issuer, JWKSURI: good.JWKSURI, TokenEndpoint: "http://example.test/token"}, testTenant, "", "HTTPS"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			err := validateOIDCMetadata(tt.metadata, tt.tenant, tt.issuer)
			if err == nil || !strings.Contains(err.Error(), tt.want) {
				t.Fatalf("err = %v, want %q", err, tt.want)
			}
		})
	}
	if _, err := normalizeTenantDomain("bad domain!"); err == nil {
		t.Fatal("invalid tenant domain accepted")
	}
	if got, err := normalizeTenantDomain("https://MemoryWellDev.onmicrosoft.com/"); err != nil || got != "memorywelldev" {
		t.Fatalf("normalize domain = %q, err = %v", got, err)
	}
	if err := validateHTTPSURL("not-a-url", "url"); err == nil {
		t.Fatal("invalid HTTPS URL accepted")
	}
	wrapped := fmtWrap(&graphError{Status: 500, Message: "boom"})
	var perr *graphError
	if !asGraphError(wrapped, &perr) || perr.Status != 500 {
		t.Fatal("wrapped graph error not detected")
	}
	if asGraphError(errString("plain"), &perr) {
		t.Fatal("plain error misclassified")
	}
}

func TestStateOriginAndIdentifierValidation(t *testing.T) {
	for _, raw := range []string{"http://example.test", "https://*.example.test", "https://example.test/path", "https://user@example.test", "https://example.test?q=1", "https://example.test#frag"} {
		if _, err := normalizeWebOrigin(raw); err == nil {
			t.Errorf("normalizeWebOrigin(%q) accepted", raw)
		}
	}
	if got, err := normalizeWebOrigin("https://web.example.test/"); err != nil || got != "https://web.example.test" {
		t.Fatalf("normalizeWebOrigin = %q, err = %v", got, err)
	}
	if err := validateIdentifier("bad id", "X"); err == nil {
		t.Fatal("invalid identifier accepted")
	}
	if _, err := bindValue("saved", "different", "ENTRA_X", "X"); err == nil || !strings.Contains(err.Error(), "refusing to replace") {
		t.Fatalf("bindValue conflict err = %v", err)
	}

	outputs := &config.Outputs{Identity: map[string]any{
		"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
		"tenantId": testTenant, "apiClientId": "api-id",
	}}
	h := newHarness(t)
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if _, err := loadIdentityState(h.options(CommandBootstrap, func(o *Options) { o.OutputsPath = h.cfg.OutputsPath() })); err != nil {
		t.Fatalf("valid state: %v", err)
	}
	h.env["ENTRA_API_CLIENT_ID"] = "different-api"
	if _, err := loadIdentityState(h.options(CommandBootstrap, nil)); err == nil || !strings.Contains(err.Error(), "API application client ID mismatch") {
		t.Fatalf("api client mismatch err = %v", err)
	}
	delete(h.env, "ENTRA_API_CLIENT_ID")
	for key, value := range map[string]string{"baseName": "other"} {
		outputs.Identity[key] = value
	}
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if _, err := loadIdentityState(h.options(CommandBootstrap, nil)); err == nil || !strings.Contains(err.Error(), "base name other") {
		t.Fatalf("base name mismatch err = %v", err)
	}

	outputs.Identity["baseName"] = "memwell"
	outputs.Identity["subscriptionId"] = "other-sub"
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if _, err := loadIdentityState(h.options(CommandBootstrap, nil)); err == nil || !strings.Contains(err.Error(), "subscription other-sub") {
		t.Fatalf("subscription mismatch err = %v", err)
	}

	if err := os.WriteFile(h.cfg.OutputsPath(), []byte("{bad"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := loadIdentityState(h.options(CommandBootstrap, nil)); err == nil {
		t.Fatal("malformed outputs accepted")
	}
}

func TestReconcileDryRunAndBootstrapOutputsFallbacks(t *testing.T) {
	h := newHarness(t)
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	spaClientID := "spa-client"
	h.entra.apps["spa-obj"] = map[string]any{
		"id": "spa-obj", "appId": spaClientID, "displayName": "memorywell-dev-spa",
		"spa": map[string]any{"redirectUris": []any{"https://old.azurestaticapps.net/"}},
		"web": map[string]any{"logoutUrl": "https://old.azurestaticapps.net/"},
	}
	outputs := &config.Outputs{
		Functions: map[string]any{"webAppUrl": "https://web-memwell-dev.azurestaticapps.net/"},
		BFF:       map[string]any{"functionAppFqdn": "bff-memwell-dev.azurewebsites.net"},
		Identity: map[string]any{
			"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
			"tenantId": testTenant, "apiClientId": apiClientID, "spaClientId": spaClientID,
		},
	}
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	dry := h.options(CommandReconcile, func(o *Options) { o.DryRun = true })
	if code := Run(context.Background(), dry); code != 0 {
		t.Fatalf("reconcile dry-run code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatal("reconcile dry-run mutated Graph")
	}
	if !strings.Contains(h.out.String(), "Dry-run: would update SPA redirect/logout URLs") {
		t.Fatalf("dry-run output = %s", h.out.String())
	}

	// Bootstrap consumes functions.webAppUrl and bff.functionAppFqdn outputs.
	h.out.Reset()
	bootstrap := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
	})
	if code := Run(context.Background(), bootstrap); code != 0 {
		t.Fatalf("bootstrap with outputs code = %d\n%s", code, h.out.String())
	}
	saved, err := config.LoadOutputsFor(h.cfg.OutputsPath(), h.cfg)
	if err != nil {
		t.Fatal(err)
	}
	if saved.Identity["webOrigin"] != "https://web-memwell-dev.azurestaticapps.net" {
		t.Fatalf("webOrigin = %#v", saved.Identity["webOrigin"])
	}
	if saved.Identity["mcpResourceUrl"] != "https://bff-memwell-dev.azurewebsites.net/api/mcp" {
		t.Fatalf("mcpResourceUrl = %#v", saved.Identity["mcpResourceUrl"])
	}
}

func TestBootstrapDryRunFreshPlanMakesNoMutations(t *testing.T) {
	h := newHarness(t)
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.DryRun = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("dry-run fresh code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("dry-run fresh mutated %d times", h.entra.mutationCount())
	}
	out := h.out.String()
	for _, want := range []string{"would create API application", "would ensure service principal", "would create SPA application", "would ensure administrator consent", "would create email-OTP"} {
		if !strings.Contains(out, want) {
			t.Errorf("dry-run output missing %q:\n%s", want, out)
		}
	}
	if _, err := os.Stat(h.cfg.OutputsPath()); err == nil {
		t.Fatal("dry-run fresh wrote outputs")
	}
}
