package identity

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	graphBaseURL    = "https://graph.microsoft.com/v1.0"
	graphScopeHint  = "Application.ReadWrite.All, DelegatedPermissionGrant.ReadWrite.All, EventListener.ReadWrite.All, IdentityProvider.Read.All (and Organization.Read.All if deriving the tenant domain)"
	queryFilterKey  = "$filter"
	querySelectKey  = "$select"
	odataTypeKey    = "@odata.type"
	defaultAudience = "AzureADMyOrg"
)

// HTTPDoer issues Graph and OIDC discovery HTTP requests. *http.Client
// satisfies it; tests inject a credential-free fake.
type HTTPDoer interface {
	Do(req *http.Request) (*http.Response, error)
}

type httpClient struct {
	timeout time.Duration
	client  *http.Client
}

func (c *httpClient) Do(req *http.Request) (*http.Response, error) {
	if c.client == nil {
		c.client = &http.Client{Timeout: c.timeout}
	}
	return c.client.Do(req)
}

type tokenResponse struct {
	AccessToken string `json:"accessToken"`
	Tenant      string `json:"tenant"`
}

// graphClient is a minimal Microsoft Graph client authenticated with an Azure
// CLI token for the explicit target tenant. No client secrets are stored.
type graphClient struct {
	HTTP      HTTPDoer
	Token     string
	Tenant    string
	DryRun    bool
	Log       *log.Logger
	mutations int
}

func (g *graphClient) mutationCount() int {
	return g.mutations
}

type graphError struct {
	Status  int
	Code    string
	Message string
	Method  string
	Path    string
}

func (e *graphError) Error() string {
	detail := strings.TrimSpace(e.Message)
	if e.Code != "" {
		detail = strings.TrimSpace(e.Code + ": " + detail)
	}
	if detail == "" {
		return fmt.Sprintf("Microsoft Graph %s %s returned HTTP %d", e.Method, e.Path, e.Status)
	}
	return fmt.Sprintf("Microsoft Graph %s %s returned HTTP %d: %s", e.Method, e.Path, e.Status, detail)
}

func (e *graphError) permissionDenied() bool {
	return e.Status == http.StatusUnauthorized || e.Status == http.StatusForbidden
}

// acquireGraphToken obtains a tenant-scoped Graph token through the Azure CLI
// and verifies that its tenant and audience match the configured External ID
// tenant before any Graph request or mutation.
func acquireGraphToken(ctx context.Context, runner az.Runner, tenant string) (string, error) {
	result := runner.Capture(ctx, az.AZ(
		"account", "get-access-token",
		"--tenant", tenant,
		"--resource-type", "ms-graph",
		"--output", "json",
	), false)
	if result.ExitCode != 0 {
		return "", fmt.Errorf("could not acquire Microsoft Graph token for tenant %s via Azure CLI (run `az login --tenant %s`): %s",
			tenant, tenant, compactError(result.Stderr))
	}
	var payload tokenResponse
	if err := json.Unmarshal([]byte(result.Stdout), &payload); err != nil || strings.TrimSpace(payload.AccessToken) == "" {
		return "", fmt.Errorf("Azure CLI returned an invalid Microsoft Graph token response for tenant %s", tenant)
	}
	if err := validateGraphToken(payload, tenant); err != nil {
		return "", err
	}
	return strings.TrimSpace(payload.AccessToken), nil
}

func validateGraphToken(payload tokenResponse, expectedTenant string) error {
	tokenTenant := strings.TrimSpace(payload.Tenant)
	claims, err := decodeTokenClaims(payload.AccessToken)
	if err == nil {
		if tid, ok := claims["tid"].(string); ok && strings.TrimSpace(tid) != "" {
			if tokenTenant == "" {
				tokenTenant = tid
			} else if !strings.EqualFold(tokenTenant, tid) {
				return fmt.Errorf("Microsoft Graph token tenant %s does not match token claim tid %s", tokenTenant, tid)
			}
		}
		if aud, ok := claims["aud"].(string); ok && strings.TrimSpace(aud) != "" {
			lower := strings.ToLower(aud)
			if !strings.Contains(lower, "graph.microsoft.com") && !strings.Contains(lower, "00000003-0000-0000-c000-000000000000") {
				return fmt.Errorf("Azure CLI token audience %q is not Microsoft Graph", aud)
			}
		}
	}
	if strings.TrimSpace(tokenTenant) == "" {
		return fmt.Errorf("Microsoft Graph token does not identify a tenant; refusing to target %s", expectedTenant)
	}
	if !strings.EqualFold(strings.TrimSpace(tokenTenant), strings.TrimSpace(expectedTenant)) {
		return fmt.Errorf("Microsoft Graph token tenant %s does not match configured External ID tenant %s; sign in to the target tenant with `az login --tenant %s`",
			tokenTenant, expectedTenant, expectedTenant)
	}
	return nil
}

func decodeTokenClaims(token string) (map[string]any, error) {
	parts := strings.Split(token, ".")
	if len(parts) < 2 {
		return nil, errors.New("malformed token")
	}
	encoded := parts[1]
	if pad := len(encoded) % 4; pad != 0 {
		encoded += strings.Repeat("=", 4-pad)
	}
	raw, err := base64.URLEncoding.DecodeString(encoded)
	if err != nil {
		raw, err = base64.RawURLEncoding.DecodeString(strings.TrimRight(parts[1], "="))
	}
	if err != nil {
		return nil, err
	}
	var claims map[string]any
	if err := json.Unmarshal(raw, &claims); err != nil {
		return nil, err
	}
	return claims, nil
}

func compactError(raw string) string {
	text := strings.TrimSpace(raw)
	if len(text) > 300 {
		text = text[:300]
	}
	return strings.ReplaceAll(text, "\n", " ")
}

func (g *graphClient) request(ctx context.Context, method, path string, body, out any) error {
	url := path
	if !strings.HasPrefix(path, "http://") && !strings.HasPrefix(path, "https://") {
		if !strings.HasPrefix(path, "/") {
			path = "/" + path
		}
		url = graphBaseURL + path
	}
	if g.DryRun && method != http.MethodGet {
		return fmt.Errorf("refusing %s %s in dry-run mode", method, path)
	}
	var reader io.Reader
	if body != nil {
		encoded, err := json.Marshal(body)
		if err != nil {
			return fmt.Errorf("encode Microsoft Graph request body: %w", err)
		}
		reader = bytes.NewReader(encoded)
	}
	request, err := http.NewRequestWithContext(ctx, method, url, reader)
	if err != nil {
		return fmt.Errorf("create Microsoft Graph request: %w", err)
	}
	request.Header.Set("Authorization", "Bearer "+g.Token)
	request.Header.Set("Accept", "application/json")
	if body != nil {
		request.Header.Set("Content-Type", "application/json")
	}
	response, err := g.HTTP.Do(request)
	if err != nil {
		return fmt.Errorf("Microsoft Graph %s %s failed: %w", method, path, err)
	}
	defer response.Body.Close()
	raw, readErr := io.ReadAll(io.LimitReader(response.Body, 4<<20))
	if readErr != nil {
		return fmt.Errorf("read Microsoft Graph response: %w", readErr)
	}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return parseGraphError(method, path, response.StatusCode, raw)
	}
	if method != http.MethodGet {
		g.mutations++
	}
	if out != nil && len(bytes.TrimSpace(raw)) > 0 {
		if err := json.Unmarshal(raw, out); err != nil {
			return fmt.Errorf("decode Microsoft Graph response for %s %s: %w", method, path, err)
		}
	}
	return nil
}

func parseGraphError(method, path string, status int, raw []byte) error {
	graphErr := &graphError{Status: status, Method: method, Path: path}
	var payload struct {
		Error struct {
			Code    string `json:"code"`
			Message string `json:"message"`
		} `json:"error"`
	}
	if json.Unmarshal(raw, &payload) == nil {
		graphErr.Code = payload.Error.Code
		graphErr.Message = payload.Error.Message
	}
	if graphErr.Message == "" {
		graphErr.Message = compactError(string(raw))
	}
	return graphErr
}

func (g *graphClient) get(ctx context.Context, path string, out any) error {
	return g.request(ctx, http.MethodGet, path, nil, out)
}

func (g *graphClient) post(ctx context.Context, path string, body, out any) error {
	return g.request(ctx, http.MethodPost, path, body, out)
}

func (g *graphClient) patch(ctx context.Context, path string, body any) error {
	return g.request(ctx, http.MethodPatch, path, body, nil)
}

func (g *graphClient) delete(ctx context.Context, path string) error {
	return g.request(ctx, http.MethodDelete, path, nil, nil)
}

func (g *graphClient) list(ctx context.Context, path string, out any, itemType string) ([]json.RawMessage, error) {
	var items []json.RawMessage
	next := path
	for next != "" {
		var page struct {
			Value    []json.RawMessage `json:"value"`
			NextLink string            `json:"@odata.nextLink"`
		}
		if err := g.get(ctx, next, &page); err != nil {
			return nil, err
		}
		items = append(items, page.Value...)
		next = page.NextLink
	}
	if out != nil {
		encoded, err := json.Marshal(items)
		if err != nil {
			return nil, err
		}
		if err := json.Unmarshal(encoded, out); err != nil {
			return nil, fmt.Errorf("decode Microsoft Graph %s collection: %w", itemType, err)
		}
	}
	return items, nil
}
