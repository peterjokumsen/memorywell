package identity

import (
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func TestBootstrapCreatesResourcesForSeparateEnvironment(t *testing.T) {
	h := newHarness(t)
	h.cfg.Environment = "staging"
	h.cfg.RGName = "rg-memwell-staging"
	h.cfg.VaultName = "kv-memwell-staging"
	h.env["ENTRA_TENANT_ID"] = "55555555-5555-5555-5555-555555555555"
	h.entra.tenant = h.env["ENTRA_TENANT_ID"]
	h.az.tokenTenant = h.entra.tenant
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web-memwell-staging.azurestaticapps.net/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("staging bootstrap code = %d\n%s", code, h.out.String())
	}
	apis := h.entra.appByDisplayName("memorywell-staging-api")
	if len(apis) != 1 {
		t.Fatalf("staging API apps = %d, want 1", len(apis))
	}
	spas := h.entra.appByDisplayName("memorywell-staging-spa")
	if len(spas) != 1 {
		t.Fatalf("staging SPA apps = %d, want 1", len(spas))
	}
	flows := h.entra.flowsList()
	if len(flows) != 1 || flows[0]["displayName"] != "memorywell-memwell-staging-email-otp" {
		t.Fatalf("staging flows = %#v", flows)
	}
	outputs, err := config.LoadOutputsFor(h.cfg.OutputsPath(), h.cfg)
	if err != nil {
		t.Fatal(err)
	}
	if outputs.Identity["environment"] != "staging" || outputs.Identity["tenantId"] != h.entra.tenant {
		t.Fatalf("staging identity state = %#v", outputs.Identity)
	}
	for _, key := range []string{"apiClientId", "spaClientId", "issuer", "jwksUri", "discoveryUrl", "userFlowId"} {
		if value, _ := outputs.Identity[key].(string); value == "" {
			t.Errorf("missing identity.%s in staging outputs", key)
		}
	}
	// Dry-run for staging must not mutate and must still validate the tenant.
	h.entra.resetMutations()
	opts.DryRun = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("dry-run staging code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatal("dry-run mutated staging Graph resources")
	}
}

func TestBootstrapRejectsMissingConfiguredSPABeforeMutation(t *testing.T) {
	h := newHarness(t)
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.env["ENTRA_SPA_CLIENT_ID"] = "66666666-6666-6666-6666-666666666666"
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if !strings.Contains(h.out.String(), "refusing to create a replacement application") {
		t.Fatalf("output = %s", h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("missing SPA config initiated %d mutations", h.entra.mutationCount())
	}
}

func TestBootstrapPreventsDuplicateSPAndUserFlow(t *testing.T) {
	t.Run("duplicate service principal", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("first bootstrap code = %d\n%s", code, h.out.String())
		}
		h.entra.addServicePrincipal(apiClientID)
		h.entra.resetMutations()
		h.out.Reset()
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "multiple service principals") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("duplicate service principal test mutated Graph")
		}
	})
	t.Run("duplicate user flow", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 0 {
			t.Fatalf("first bootstrap code = %d\n%s", code, h.out.String())
		}
		firstFlow := h.entra.flowsList()[0]
		h.entra.addFlow(map[string]any{"displayName": firstFlow["displayName"]})
		h.entra.resetMutations()
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("duplicate flow code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "multiple External ID user flows") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("duplicate flow check mutated Graph")
		}
	})
}

func TestBootstrapRejectsOIDCIssuerMismatch(t *testing.T) {
	h := newHarness(t)
	_, _ = h.existingDevAPIApp()
	h.env["ENTRA_EXTERNAL_ID_ISSUER"] = "https://" + testTenant + ".ciamlogin.com/" + testTenant + "/v2.0"
	h.env["ENTRA_DISCOVERY_URL"] = "https://memorywelldev.ciamlogin.com/" + testTenant + "/v2.0/.well-known/openid-configuration"
	h.entra.tenant = "77777777-7777-7777-7777-777777777777"
	h.az.tokenTenant = h.entra.tenant
	h.env["ENTRA_TENANT_ID"] = h.entra.tenant
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d, want 1", code)
	}
	if !strings.Contains(h.out.String(), "does not match configured ENTRA_EXTERNAL_ID_ISSUER") {
		t.Fatalf("output = %s", h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatal("issuer mismatch mutated Graph")
	}
}

func TestReconcileRejectsMissingSPAAndPermissionFailure(t *testing.T) {
	t.Run("missing SPA", func(t *testing.T) {
		h := newHarness(t)
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
			"tenantId": testTenant, "spaClientId": "missing-spa",
		}}
		if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		opts := h.options(CommandReconcile, func(o *Options) {
			o.Authorize = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "refusing to create a replacement") {
			t.Fatalf("output = %s", h.out.String())
		}
	})
	t.Run("permission failure", func(t *testing.T) {
		h := newHarness(t)
		h.entra.apps["spa-obj"] = map[string]any{"id": "spa-obj", "appId": "spa-id", "spa": map[string]any{"redirectUris": []any{}}, "web": map[string]any{}}
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
			"tenantId": testTenant, "spaClientId": "spa-id",
		}}
		if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		h.entra.forbid = func(method, path string) bool {
			return method == "PATCH" && strings.HasPrefix(path, "/applications/")
		}
		opts := h.options(CommandReconcile, func(o *Options) {
			o.Authorize = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "permission denied") || !strings.Contains(h.out.String(), "Application.ReadWrite.All") {
			t.Fatalf("output = %s", h.out.String())
		}
	})
}
