package publish

import (
	"encoding/json"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

const (
	runtimeConfigFileName = "memorywell-config.js"
	httpsPrefix           = "https://"
)

type webRuntimeAuthConfig struct {
	Authority             string   `json:"authority"`
	ClientID              string   `json:"clientId"`
	RedirectURI           string   `json:"redirectUri"`
	PostLogoutRedirectURI string   `json:"postLogoutRedirectUri"`
	Scopes                []string `json:"scopes"`
	Resource              string   `json:"resource,omitempty"`
}

type webRuntimeConfig struct {
	APIBaseURL string                `json:"apiBaseUrl"`
	Auth       *webRuntimeAuthConfig `json:"auth,omitempty"`
}

func normalizeHTTPSOrigin(raw, label string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", fmt.Errorf("%s is required", label)
	}
	if strings.Contains(trimmed, "*") {
		return "", fmt.Errorf("%s must be an explicit HTTPS origin without wildcards", label)
	}
	parsed, err := url.Parse(trimmed)
	if err != nil || parsed.Scheme != "https" || parsed.Host == "" {
		return "", fmt.Errorf("%s must be an explicit HTTPS URL", label)
	}
	if parsed.User != nil || parsed.RawQuery != "" || parsed.Fragment != "" {
		return "", fmt.Errorf("%s must not include userinfo, query or fragment", label)
	}
	if parsed.Path != "" && parsed.Path != "/" {
		return "", fmt.Errorf("%s must be an origin without a path", label)
	}
	return httpsPrefix + parsed.Host, nil
}

func normalizeHTTPSURL(raw, label string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", fmt.Errorf("%s is required", label)
	}
	if strings.Contains(trimmed, "*") {
		return "", fmt.Errorf("%s must not contain wildcards", label)
	}
	parsed, err := url.Parse(trimmed)
	if err != nil || parsed.Scheme != "https" || parsed.Host == "" || parsed.User != nil ||
		parsed.RawQuery != "" || parsed.Fragment != "" {
		return "", fmt.Errorf("%s must be an explicit HTTPS URL", label)
	}
	return strings.TrimRight(trimmed, "/"), nil
}

func requiredEnvValue(lookup func(string) string, key string) string {
	if lookup == nil {
		return ""
	}
	return strings.TrimSpace(lookup(key))
}

// identityConfigValue prefers an explicit environment value and falls back to
// non-secret identity metadata written automatically by `memwell identity`.
func identityConfigValue(lookup func(string) string, key string, data *config.Outputs) string {
	if configured := requiredEnvValue(lookup, key); configured != "" {
		return configured
	}
	if data == nil {
		return ""
	}
	switch key {
	case "ENTRA_EXTERNAL_ID_ISSUER":
		return strings.TrimSpace(data.GetString("identity.issuer"))
	case "ENTRA_API_CLIENT_ID":
		return strings.TrimSpace(data.GetString("identity.apiClientId"))
	case "ENTRA_SPA_CLIENT_ID":
		return strings.TrimSpace(data.GetString("identity.spaClientId"))
	default:
		return ""
	}
}

func resolveAPIBaseURL(lookup func(string) string, data *config.Outputs) (string, error) {
	if configured := requiredEnvValue(lookup, "MEMORYWELL_API_BASE_URL"); configured != "" {
		return normalizeHTTPSOrigin(configured, "MEMORYWELL_API_BASE_URL")
	}
	if fqdn := strings.TrimSpace(data.GetString("bff.functionAppFqdn")); fqdn != "" {
		return normalizeHTTPSOrigin(httpsPrefix+fqdn, "BFF function hostname")
	}
	if name := strings.TrimSpace(data.GetString("bff.functionAppName")); name != "" {
		return normalizeHTTPSOrigin(httpsPrefix+name+".azurewebsites.net", "BFF function hostname")
	}
	return "", fmt.Errorf("BFF API base URL is required; provision outputs or MEMORYWELL_API_BASE_URL must identify the Functions host")
}

func resolveWebOrigin(lookup func(string) string, data *config.Outputs) (string, error) {
	if configured := requiredEnvValue(lookup, "MEMORYWELL_WEB_ORIGIN"); configured != "" {
		return normalizeHTTPSOrigin(configured, "MEMORYWELL_WEB_ORIGIN")
	}
	if configured := strings.TrimSpace(data.GetString("functions.webAppUrl")); configured != "" {
		return normalizeHTTPSOrigin(configured, "Static Web App origin")
	}
	return "", fmt.Errorf("web origin is required; provision outputs or MEMORYWELL_WEB_ORIGIN must identify the Static Web App host")
}

func resolveOIDCScopes(lookup func(string) string, apiClientID string) ([]string, string, error) {
	resource := apiClientID
	if !strings.Contains(resource, "://") {
		resource = "api://" + resource
	}
	resource = strings.TrimRight(resource, "/")
	if raw := requiredEnvValue(lookup, "MEMORYWELL_OIDC_SCOPES"); raw != "" {
		parts := strings.FieldsFunc(raw, func(r rune) bool { return r == ',' || r == ' ' })
		scopes := make([]string, 0, len(parts))
		for _, part := range parts {
			scope := strings.TrimSpace(part)
			if scope == "" {
				continue
			}
			if strings.Contains(scope, "*") {
				return nil, "", fmt.Errorf("MEMORYWELL_OIDC_SCOPES must not contain wildcards")
			}
			scopes = append(scopes, scope)
		}
		if len(scopes) == 0 {
			return nil, "", fmt.Errorf("MEMORYWELL_OIDC_SCOPES must contain at least one scope")
		}
		return scopes, resource, nil
	}
	return []string{"openid", "profile", "offline_access", resource + "/access_as_user"}, resource, nil
}

func resolveWebRuntimeAuth(lookup func(string) string, data *config.Outputs) (*webRuntimeAuthConfig, error) {
	authority, err := normalizeHTTPSURL(identityConfigValue(lookup, "ENTRA_EXTERNAL_ID_ISSUER", data), "ENTRA_EXTERNAL_ID_ISSUER")
	if err != nil {
		return nil, err
	}
	clientID := identityConfigValue(lookup, "ENTRA_SPA_CLIENT_ID", data)
	if clientID == "" || strings.ContainsAny(clientID, " \t\r\n*/") {
		return nil, fmt.Errorf("ENTRA_SPA_CLIENT_ID must be an explicit public SPA client identifier")
	}
	apiClientID := identityConfigValue(lookup, "ENTRA_API_CLIENT_ID", data)
	if apiClientID == "" || strings.ContainsAny(apiClientID, " \t\r\n*") {
		return nil, fmt.Errorf("ENTRA_API_CLIENT_ID must be an explicit API audience client identifier")
	}
	scopes, resource, err := resolveOIDCScopes(lookup, apiClientID)
	if err != nil {
		return nil, err
	}
	return &webRuntimeAuthConfig{
		Authority: authority,
		ClientID:  clientID,
		Scopes:    scopes,
		Resource:  resource,
	}, nil
}

// ValidateWebRuntimeAuth verifies the non-secret Entra values required by the
// generated browser runtime config, without requiring deployed origins. It
// lets provisioning fail before Azure mutations when web publishing would
// otherwise fail closed after deployment.
func ValidateWebRuntimeAuth(lookup func(string) string, data *config.Outputs) error {
	_, err := resolveWebRuntimeAuth(lookup, data)
	return err
}

func resolveWebRuntimeConfig(opts Options, data *config.Outputs) (*webRuntimeConfig, error) {
	apiBaseURL, err := resolveAPIBaseURL(os.Getenv, data)
	if err != nil {
		return nil, err
	}
	webOrigin, err := resolveWebOrigin(os.Getenv, data)
	if err != nil {
		return nil, err
	}
	auth, err := resolveWebRuntimeAuth(os.Getenv, data)
	if err != nil {
		return nil, err
	}
	auth.RedirectURI = webOrigin + "/"
	auth.PostLogoutRedirectURI = webOrigin + "/"
	return &webRuntimeConfig{
		APIBaseURL: apiBaseURL,
		Auth:       auth,
	}, nil
}

func writeWebRuntimeConfig(deployDir string, runtime *webRuntimeConfig) error {
	if runtime == nil || runtime.APIBaseURL == "" || runtime.Auth == nil {
		return fmt.Errorf("runtime configuration is incomplete")
	}
	encoded, err := json.Marshal(runtime)
	if err != nil {
		return fmt.Errorf("encode runtime configuration: %w", err)
	}
	content := "window.__MEMORYWELL_CONFIG__ = " + string(encoded) + ";\n"
	if err := os.WriteFile(filepath.Join(deployDir, runtimeConfigFileName), []byte(content), 0o644); err != nil {
		return fmt.Errorf("write runtime configuration: %w", err)
	}
	return nil
}
