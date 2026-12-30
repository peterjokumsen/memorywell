package identity

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
)

type orgSummary struct {
	ID              string `json:"id"`
	DisplayName     string `json:"displayName"`
	VerifiedDomains []struct {
		Name      string `json:"name"`
		IsDefault bool   `json:"isDefault"`
		IsInitial bool   `json:"isInitial"`
	} `json:"verifiedDomains"`
}

type oidcMetadata struct {
	Issuer                string `json:"issuer"`
	AuthorizationEndpoint string `json:"authorization_endpoint"`
	TokenEndpoint         string `json:"token_endpoint"`
	EndSessionEndpoint    string `json:"end_session_endpoint"`
	JWKSURI               string `json:"jwks_uri"`
}

// resolveTenantDomain discovers the external tenant's initial subdomain. An
// explicit ENTRA_TENANT_DOMAIN avoids the organization read permission.
func resolveTenantDomain(ctx context.Context, graph *graphClient, cfg Options, tenant string) (string, error) {
	if explicit := strings.TrimSpace(cfg.lookup("ENTRA_TENANT_DOMAIN")); explicit != "" {
		return normalizeTenantDomain(explicit)
	}
	var payload struct {
		Value []orgSummary `json:"value"`
	}
	if err := graph.get(ctx, "/organization?$select=id,displayName,verifiedDomains", &payload); err != nil {
		return "", graphActionError("read organization/domain metadata", err)
	}
	var org *orgSummary
	for i := range payload.Value {
		if strings.EqualFold(strings.TrimSpace(payload.Value[i].ID), tenant) {
			org = &payload.Value[i]
			break
		}
	}
	if org == nil {
		ids := make([]string, 0, len(payload.Value))
		for _, item := range payload.Value {
			ids = append(ids, item.ID)
		}
		return "", fmt.Errorf("organization response tenant(s) %v do not match configured External ID tenant %s", ids, tenant)
	}
	for _, domain := range org.VerifiedDomains {
		if domain.IsInitial || strings.HasSuffix(strings.ToLower(domain.Name), ".onmicrosoft.com") {
			return normalizeTenantDomain(domain.Name)
		}
	}
	return "", fmt.Errorf("organization %s has no initial onmicrosoft.com domain; set ENTRA_TENANT_DOMAIN explicitly", tenant)
}

func normalizeTenantDomain(raw string) (string, error) {
	domain := strings.ToLower(strings.TrimSpace(raw))
	domain = strings.TrimPrefix(domain, "https://")
	domain = strings.TrimSuffix(domain, "/")
	if idx := strings.Index(domain, "/"); idx >= 0 {
		domain = domain[:idx]
	}
	domain = strings.TrimSuffix(domain, ".onmicrosoft.com")
	if domain == "" || strings.ContainsAny(domain, " \t\r\n.*@:") || strings.Contains(domain, "..") {
		return "", fmt.Errorf("invalid ENTRA_TENANT_DOMAIN %q (expected the initial tenant subdomain)", raw)
	}
	return domain, nil
}

// discoverOIDC resolves the issuer and fetches the external tenant's OIDC
// metadata, validating that the metadata belongs to the configured tenant.
func discoverOIDC(ctx context.Context, graph *graphClient, opts Options, tenant string) (oidcMetadata, string, error) {
	configuredIssuer := strings.TrimRight(strings.TrimSpace(opts.lookup("ENTRA_EXTERNAL_ID_ISSUER")), "/")
	explicitDiscovery := strings.TrimSpace(opts.lookup("ENTRA_DISCOVERY_URL"))
	discoveryURL := explicitDiscovery
	switch {
	case discoveryURL != "":
	case configuredIssuer != "":
		discoveryURL = configuredIssuer + "/.well-known/openid-configuration"
	default:
		domain, err := resolveTenantDomain(ctx, graph, opts, tenant)
		if err != nil {
			return oidcMetadata{}, "", err
		}
		discoveryURL = fmt.Sprintf("https://%s.ciamlogin.com/%s/v2.0/.well-known/openid-configuration", domain, tenant)
	}
	parsed, err := url.Parse(discoveryURL)
	if err != nil || parsed.Scheme != "https" || parsed.Host == "" || parsed.User != nil {
		return oidcMetadata{}, "", fmt.Errorf("OIDC discovery URL must be an explicit HTTPS URL: %q", discoveryURL)
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, discoveryURL, nil)
	if err != nil {
		return oidcMetadata{}, "", fmt.Errorf("create OIDC discovery request: %w", err)
	}
	response, err := opts.httpClient().Do(request)
	if err != nil {
		return oidcMetadata{}, "", fmt.Errorf("fetch OIDC discovery metadata %s: %w", discoveryURL, err)
	}
	defer response.Body.Close()
	raw, readErr := io.ReadAll(io.LimitReader(response.Body, 1<<20))
	if readErr != nil {
		return oidcMetadata{}, "", fmt.Errorf("read OIDC discovery metadata: %w", readErr)
	}
	if response.StatusCode != http.StatusOK {
		return oidcMetadata{}, "", fmt.Errorf("OIDC discovery %s returned HTTP %d", discoveryURL, response.StatusCode)
	}
	var metadata oidcMetadata
	if err := json.Unmarshal(raw, &metadata); err != nil {
		return oidcMetadata{}, "", fmt.Errorf("decode OIDC discovery metadata %s: %w", discoveryURL, err)
	}
	if err := validateOIDCMetadata(metadata, tenant, configuredIssuer); err != nil {
		return oidcMetadata{}, "", err
	}
	metadata.Issuer = strings.TrimRight(strings.TrimSpace(metadata.Issuer), "/")
	return metadata, discoveryURL, nil
}

func validateOIDCMetadata(metadata oidcMetadata, tenant, configuredIssuer string) error {
	issuer := strings.TrimRight(strings.TrimSpace(metadata.Issuer), "/")
	if issuer == "" {
		return fmt.Errorf("OIDC discovery metadata is missing issuer")
	}
	if err := validateHTTPSURL(issuer, "OIDC issuer"); err != nil {
		return err
	}
	if !strings.Contains(strings.ToLower(issuer), strings.ToLower(tenant)) {
		return fmt.Errorf("OIDC issuer %s does not belong to configured External ID tenant %s", issuer, tenant)
	}
	if configuredIssuer != "" && !strings.EqualFold(issuer, strings.TrimRight(configuredIssuer, "/")) {
		return fmt.Errorf("OIDC issuer %s does not match configured ENTRA_EXTERNAL_ID_ISSUER %s", issuer, configuredIssuer)
	}
	if strings.TrimSpace(metadata.JWKSURI) == "" {
		return fmt.Errorf("OIDC discovery metadata is missing jwks_uri")
	}
	if err := validateHTTPSURL(metadata.JWKSURI, "OIDC jwks_uri"); err != nil {
		return err
	}
	for label, endpoint := range map[string]string{
		"authorization_endpoint": metadata.AuthorizationEndpoint,
		"token_endpoint":         metadata.TokenEndpoint,
		"end_session_endpoint":   metadata.EndSessionEndpoint,
	} {
		if strings.TrimSpace(endpoint) != "" {
			if err := validateHTTPSURL(endpoint, "OIDC "+label); err != nil {
				return err
			}
		}
	}
	return nil
}

func validateHTTPSURL(raw, label string) error {
	parsed, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || parsed.Scheme != "https" || parsed.Host == "" || parsed.User != nil || parsed.RawQuery != "" || parsed.Fragment != "" {
		return fmt.Errorf("%s must be an explicit HTTPS URL without userinfo, query or fragment: %q", label, raw)
	}
	return nil
}

func graphActionError(action string, err error) error {
	var perr *graphError
	if ok := asGraphError(err, &perr); ok && perr.permissionDenied() {
		return fmt.Errorf("Microsoft Graph permission denied while trying to %s: %w. Required delegated permissions: %s. Assign an Entra role such as Application Administrator or Cloud Application Administrator and External ID User Flow Administrator, then sign in to the target tenant (`az login --tenant <tenant-id>`). No partial changes were saved.",
			action, err, graphScopeHint)
	}
	return fmt.Errorf("failed to %s: %w", action, err)
}

func asGraphError(err error, target **graphError) bool {
	for err != nil {
		if typed, ok := err.(*graphError); ok {
			*target = typed
			return true
		}
		type unwrapper interface{ Unwrap() error }
		unwrapped, ok := err.(unwrapper)
		if !ok {
			return false
		}
		err = unwrapped.Unwrap()
	}
	return false
}
