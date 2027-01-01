package publish

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

func decodeRuntimeConfig(t *testing.T, content string) webRuntimeConfig {
	t.Helper()
	const prefix = "window.__MEMORYWELL_CONFIG__ = "
	if !strings.HasPrefix(content, prefix) || !strings.HasSuffix(strings.TrimSpace(content), ";") {
		t.Fatalf("runtime config script shape = %q", content)
	}
	payload := strings.TrimSuffix(strings.TrimPrefix(strings.TrimSpace(content), prefix), ";")
	var cfg webRuntimeConfig
	if err := json.Unmarshal([]byte(payload), &cfg); err != nil {
		t.Fatalf("decode runtime config: %v\n%s", err, content)
	}
	return cfg
}

func TestResolveWebRuntimeConfigDerivesExplicitOriginsAndScopes(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	t.Setenv("MEMORYWELL_API_BASE_URL", "")
	t.Setenv("MEMORYWELL_WEB_ORIGIN", "")
	t.Setenv("MEMORYWELL_OIDC_SCOPES", "")
	data := &config.Outputs{
		BFF:       map[string]any{"functionAppFqdn": "bff-mw-staging.azurewebsites.net"},
		Functions: map[string]any{"webAppUrl": "https://web-mw-staging.azurestaticapps.net/"},
	}
	cfg, err := resolveWebRuntimeConfig(opts, data)
	if err != nil {
		t.Fatalf("resolveWebRuntimeConfig: %v", err)
	}
	if cfg.APIBaseURL != "https://bff-mw-staging.azurewebsites.net" {
		t.Fatalf("apiBaseUrl = %q", cfg.APIBaseURL)
	}
	if cfg.Auth == nil || cfg.Auth.RedirectURI != "https://web-mw-staging.azurestaticapps.net/" ||
		cfg.Auth.PostLogoutRedirectURI != "https://web-mw-staging.azurestaticapps.net/" {
		t.Fatalf("auth redirects = %+v", cfg.Auth)
	}
	if cfg.Auth.Resource != "api://api-client" {
		t.Fatalf("resource = %q", cfg.Auth.Resource)
	}
	joined := strings.Join(cfg.Auth.Scopes, " ")
	for _, want := range []string{"openid", "profile", "offline_access", "api://api-client/access_as_user"} {
		if !strings.Contains(joined, want) {
			t.Errorf("scopes %q missing %q", joined, want)
		}
	}
}

func TestResolveWebRuntimeConfigUsesIdentityOutputsAsFallback(t *testing.T) {
	opts, _ := newPublishOptions(t, nil)
	t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "")
	t.Setenv("ENTRA_API_CLIENT_ID", "")
	t.Setenv("ENTRA_SPA_CLIENT_ID", "")
	t.Setenv("MEMORYWELL_OIDC_SCOPES", "")
	data := &config.Outputs{
		BFF:       map[string]any{"functionAppFqdn": "bff-mw-dev.azurewebsites.net"},
		Functions: map[string]any{"webAppUrl": "https://web-mw-dev.azurestaticapps.net/"},
		Identity: map[string]any{
			"issuer":      "https://tenant-id.ciamlogin.com/tenant-id/v2.0",
			"apiClientId": "api-from-outputs",
			"spaClientId": "spa-from-outputs",
		},
	}
	cfg, err := resolveWebRuntimeConfig(opts, data)
	if err != nil {
		t.Fatalf("resolveWebRuntimeConfig: %v", err)
	}
	if cfg.Auth == nil || cfg.Auth.ClientID != "spa-from-outputs" ||
		cfg.Auth.Authority != "https://tenant-id.ciamlogin.com/tenant-id/v2.0" ||
		cfg.Auth.Resource != "api://api-from-outputs" {
		t.Fatalf("runtime auth = %+v", cfg.Auth)
	}
}

func TestValidateWebRuntimeAuthUsesFallbackOutputsWithoutOrigins(t *testing.T) {
	emptyLookup := func(string) string { return "" }
	data := &config.Outputs{
		Identity: map[string]any{
			"issuer":      "https://tenant-id.ciamlogin.com/tenant-id/v2.0",
			"apiClientId": "api-from-outputs",
			"spaClientId": "spa-from-outputs",
		},
	}
	if err := ValidateWebRuntimeAuth(emptyLookup, data); err != nil {
		t.Fatalf("ValidateWebRuntimeAuth: %v", err)
	}
	if err := ValidateWebRuntimeAuth(emptyLookup, &config.Outputs{}); err == nil ||
		!strings.Contains(err.Error(), "ENTRA_EXTERNAL_ID_ISSUER is required") {
		t.Fatalf("missing identity err = %v", err)
	}
}

func TestResolveWebRuntimeConfigRejectsUnsafeOrMissingValues(t *testing.T) {
	base := func(t *testing.T) Options {
		t.Helper()
		opts, _ := newPublishOptions(t, nil)
		return opts
	}
	tests := []struct {
		name   string
		mutate func(*testing.T)
		want   string
	}{
		{"missing api base", func(t *testing.T) { t.Setenv("MEMORYWELL_API_BASE_URL", "") }, "BFF API base URL is required"},
		{"insecure api base", func(t *testing.T) { t.Setenv("MEMORYWELL_API_BASE_URL", "http://api.example") }, "explicit HTTPS URL"},
		{"wildcard api base", func(t *testing.T) { t.Setenv("MEMORYWELL_API_BASE_URL", "https://*.example") }, "without wildcards"},
		{"api path", func(t *testing.T) { t.Setenv("MEMORYWELL_API_BASE_URL", "https://api.example/prefix") }, "without a path"},
		{"missing web origin", func(t *testing.T) { t.Setenv("MEMORYWELL_WEB_ORIGIN", "") }, "web origin is required"},
		{"wildcard web origin", func(t *testing.T) { t.Setenv("MEMORYWELL_WEB_ORIGIN", "https://*.example") }, "without wildcards"},
		{"missing issuer", func(t *testing.T) { t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "") }, "ENTRA_EXTERNAL_ID_ISSUER is required"},
		{"insecure issuer", func(t *testing.T) { t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "http://tenant.example/v2.0") }, "explicit HTTPS URL"},
		{"missing spa client", func(t *testing.T) { t.Setenv("ENTRA_SPA_CLIENT_ID", "") }, "ENTRA_SPA_CLIENT_ID"},
		{"wildcard spa client", func(t *testing.T) { t.Setenv("ENTRA_SPA_CLIENT_ID", "*") }, "ENTRA_SPA_CLIENT_ID"},
		{"missing api client", func(t *testing.T) { t.Setenv("ENTRA_API_CLIENT_ID", "") }, "ENTRA_API_CLIENT_ID"},
		{"wildcard scopes", func(t *testing.T) { t.Setenv("MEMORYWELL_OIDC_SCOPES", "openid *") }, "must not contain wildcards"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts := base(t)
			tt.mutate(t)
			_, err := resolveWebRuntimeConfig(opts, &config.Outputs{})
			if err == nil || !strings.Contains(err.Error(), tt.want) {
				t.Fatalf("err = %v, want %q", err, tt.want)
			}
		})
	}
}

func TestPublishWebWritesRuntimeConfigWithoutLinkedBackend(t *testing.T) {
	var deployedDir, deployedConfig string
	opts, buf := newPublishOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "staticwebapp secrets"):
			return az.Result{Stdout: "token-123\n"}
		case strings.Contains(joined, "staticwebapp show"):
			return az.Result{Stdout: "westeurope\n"}
		case cmd.Name == "npx" && strings.Contains(joined, "@azure/static-web-apps-cli"):
			deployedDir = cmd.Args[3]
			content, err := os.ReadFile(filepath.Join(deployedDir, runtimeConfigFileName))
			if err != nil {
				t.Fatalf("read staged runtime config: %v", err)
			}
			deployedConfig = string(content)
		}
		return az.Result{}
	})
	opts.Config.Environment = "staging"
	opts.Config.RGName = "rg-mw-staging"
	t.Setenv("MFE_STORAGE_ACCOUNT", "stmock")
	t.Setenv("PUBLISH_APPS", "web-shell")
	t.Setenv("REMOTES_BASE_URL", "https://cdn.example/remotes")
	outputs := &config.Outputs{
		BFF:       map[string]any{"functionAppFqdn": "bff-mw-staging.azurewebsites.net"},
		Functions: map[string]any{"webAppUrl": "https://web-mw-staging.azurestaticapps.net"},
	}
	if err := outputs.Save(opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	t.Setenv("MEMORYWELL_API_BASE_URL", "")
	t.Setenv("MEMORYWELL_WEB_ORIGIN", "")
	shellDist := filepath.Join(opts.Config.Root, "dist", "apps", "web-shell", "browser")
	writeFile(t, filepath.Join(shellDist, "federation.manifest.prod.json"), `{"mfe1":"__REMOTES_BASE_URL__/mfe1"}`)
	if code := PublishWeb(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if deployedDir == "" || deployedConfig == "" {
		t.Fatalf("SWA deploy command or runtime config missing: dir=%q config=%q\n%s", deployedDir, deployedConfig, buf.String())
	}
	cfg := decodeRuntimeConfig(t, deployedConfig)
	if cfg.APIBaseURL != "https://bff-mw-staging.azurewebsites.net" ||
		cfg.Auth == nil ||
		cfg.Auth.Authority != "https://tenant.ciamlogin.com/tenant/v2.0" ||
		cfg.Auth.ClientID != "spa-client" ||
		cfg.Auth.RedirectURI != "https://web-mw-staging.azurestaticapps.net/" {
		t.Fatalf("runtime config = %+v", cfg)
	}
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		joined := strings.Join(cmd.Args, " ")
		if strings.Contains(joined, "staticwebapp backends") {
			t.Fatalf("unexpected linked backend command: %s", joined)
		}
	}
}

func TestWebShellStaticConfigHasDirectSpaRoutingWithoutApiProxyOrPlatformAuth(t *testing.T) {
	root := filepath.Join("..", "..", "..", "..")
	content, err := os.ReadFile(filepath.Join(root, "apps", "web-shell", "public", "staticwebapp.config.json"))
	if err != nil {
		t.Fatal(err)
	}
	text := string(content)
	if strings.Contains(text, ".auth") || strings.Contains(text, "rewrite.*api") {
		t.Fatalf("staticwebapp config must not assume platform auth or API proxy:\n%s", text)
	}
	var config struct {
		Routes []struct {
			Route      string            `json:"route"`
			StatusCode int               `json:"statusCode"`
			Headers    map[string]string `json:"headers"`
		} `json:"routes"`
		NavigationFallback struct {
			Rewrite string   `json:"rewrite"`
			Exclude []string `json:"exclude"`
		} `json:"navigationFallback"`
	}
	if err := json.Unmarshal(content, &config); err != nil {
		t.Fatal(err)
	}
	var hasConfigNoCache, hasApiNotFound, hasFederationNoCache bool
	for _, route := range config.Routes {
		switch route.Route {
		case "/memorywell-config.js":
			hasConfigNoCache = route.Headers["Cache-Control"] == "no-cache, must-revalidate"
		case "/api/*":
			hasApiNotFound = route.StatusCode == 404
		case "/federation.manifest*.json":
			hasFederationNoCache = route.Headers["Cache-Control"] == "no-cache, must-revalidate"
		}
	}
	if !hasConfigNoCache || !hasApiNotFound || !hasFederationNoCache {
		t.Fatalf("missing direct-hosting routing/cache rules: config=%t api404=%t manifest=%t", hasConfigNoCache, hasApiNotFound, hasFederationNoCache)
	}
	if config.NavigationFallback.Rewrite != "/index.html" {
		t.Fatalf("SPA fallback rewrite = %q", config.NavigationFallback.Rewrite)
	}
	index, err := os.ReadFile(filepath.Join(root, "apps", "web-shell", "src", "index.html"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(index), `src="/memorywell-config.js"`) {
		t.Fatalf("web-shell index must load runtime config before app bootstrap")
	}
	publicScript, err := os.ReadFile(filepath.Join(root, "apps", "web-shell", "public", "memorywell-config.js"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(publicScript), "__MEMORYWELL_CONFIG__") {
		t.Fatalf("public runtime config placeholder missing global config assignment")
	}
}

func TestRuntimeConfigValidationEdgeCases(t *testing.T) {
	if _, err := normalizeHTTPSOrigin("https://user:pass@api.example", "api"); err == nil ||
		!strings.Contains(err.Error(), "userinfo") {
		t.Fatalf("userinfo err = %v", err)
	}
	if _, err := normalizeHTTPSOrigin("https://api.example?x=1", "api"); err == nil ||
		!strings.Contains(err.Error(), "userinfo") {
		t.Fatalf("query err = %v", err)
	}
	if _, err := normalizeHTTPSOrigin("https://api.example#frag", "api"); err == nil ||
		!strings.Contains(err.Error(), "userinfo") {
		t.Fatalf("fragment err = %v", err)
	}
	if _, err := normalizeHTTPSURL("https://*.example/v2.0", "issuer"); err == nil ||
		!strings.Contains(err.Error(), "wildcards") {
		t.Fatalf("issuer wildcard err = %v", err)
	}

	newPublishOptions(t, nil)
	t.Setenv("MEMORYWELL_API_BASE_URL", "")
	if _, err := resolveAPIBaseURL(os.Getenv, &config.Outputs{
		BFF: map[string]any{"functionAppName": "bff-mw-staging"},
	}); err == nil || !strings.Contains(err.Error(), "bff.functionAppFqdn") {
		t.Fatalf("guessed hostname fallback should be rejected, err = %v", err)
	}
	base, err := resolveAPIBaseURL(os.Getenv, &config.Outputs{
		BFF: map[string]any{"functionAppFqdn": "bff-mw-staging.azurewebsites.net"},
	})
	if err != nil || base != "https://bff-mw-staging.azurewebsites.net" {
		t.Fatalf("verified FQDN base = %q, err = %v", base, err)
	}

	t.Setenv("MEMORYWELL_OIDC_SCOPES", " , ")
	if _, _, err := resolveOIDCScopes(os.Getenv, "api://client"); err == nil ||
		!strings.Contains(err.Error(), "at least one scope") {
		t.Fatalf("empty scopes err = %v", err)
	}
	t.Setenv("MEMORYWELL_OIDC_SCOPES", "openid, custom/read")
	scopes, resource, err := resolveOIDCScopes(os.Getenv, "api-client/")
	if err != nil || resource != "api://api-client" || len(scopes) != 2 || scopes[1] != "custom/read" {
		t.Fatalf("custom scopes = %v resource=%q err=%v", scopes, resource, err)
	}
}

func TestWriteWebRuntimeConfigRejectsIncompleteAndMissingDirectory(t *testing.T) {
	if err := writeWebRuntimeConfig(t.TempDir(), nil); err == nil ||
		!strings.Contains(err.Error(), "incomplete") {
		t.Fatalf("nil runtime err = %v", err)
	}
	runtime := &webRuntimeConfig{
		APIBaseURL: "https://api.example",
		Auth: &webRuntimeAuthConfig{
			Authority: "https://issuer.example/v2.0",
			ClientID:  "spa-client",
			Scopes:    []string{"openid"},
		},
	}
	if err := writeWebRuntimeConfig(t.TempDir(), runtime); err != nil {
		t.Fatalf("write valid runtime config: %v", err)
	}
	if err := writeWebRuntimeConfig(filepath.Join(t.TempDir(), "missing"), runtime); err == nil ||
		!strings.Contains(err.Error(), "write runtime configuration") {
		t.Fatalf("missing dir err = %v", err)
	}
}
