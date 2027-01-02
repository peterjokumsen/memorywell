package provision

import (
	"context"
	"encoding/json"
	"fmt"
	"net/url"
	"sort"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

const (
	httpsScheme               = "https://"
	runtimeReconcileLogPrefix = "Runtime reconciliation failed: "
	runtimeReconcileFailure   = "runtime reconciliation failed"
	identityReconcileFailure  = "identity reconciliation failed"
)

type verifiedEndpoints struct {
	WebOrigin  string
	APIFQDN    string
	APIBaseURL string
}

func parseVerifiedWebOrigin(raw string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", fmt.Errorf("verified Static Web App URL output (functions.webAppUrl) is required")
	}
	if strings.Contains(trimmed, "*") {
		return "", fmt.Errorf("Static Web App URL must be an explicit HTTPS origin without wildcards: %q", raw)
	}
	parsed, err := url.Parse(trimmed)
	if err != nil || parsed.Scheme != "https" || parsed.Host == "" || parsed.User != nil ||
		parsed.RawQuery != "" || parsed.Fragment != "" || (parsed.Path != "" && parsed.Path != "/") {
		return "", fmt.Errorf("Static Web App URL must be an explicit HTTPS origin: %q", raw)
	}
	return httpsScheme + parsed.Host, nil
}

func parseVerifiedAPIFQDN(raw string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", fmt.Errorf("verified BFF function hostname output (bff.functionAppFqdn) is required")
	}
	if strings.Contains(trimmed, "://") || strings.ContainsAny(trimmed, " \t\r\n/?#@*") {
		return "", fmt.Errorf("BFF function hostname output is not a verified hostname: %q", raw)
	}
	parsed, err := url.Parse(httpsScheme + trimmed)
	if err != nil || parsed.Hostname() == "" || parsed.Port() != "" {
		return "", fmt.Errorf("BFF function hostname output is not a verified hostname: %q", raw)
	}
	return trimmed, nil
}

func resolveVerifiedEndpoints(outputs *config.Outputs) (verifiedEndpoints, error) {
	if outputs == nil {
		return verifiedEndpoints{}, fmt.Errorf("verified deployment outputs are required")
	}
	webOrigin, err := parseVerifiedWebOrigin(outputs.GetString("functions.webAppUrl"))
	if err != nil {
		return verifiedEndpoints{}, err
	}
	fqdn, err := parseVerifiedAPIFQDN(outputs.GetString("bff.functionAppFqdn"))
	if err != nil {
		return verifiedEndpoints{}, err
	}
	return verifiedEndpoints{
		WebOrigin:  webOrigin,
		APIFQDN:    fqdn,
		APIBaseURL: httpsScheme + fqdn,
	}, nil
}

func normalizeCORSOrigin(raw string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", fmt.Errorf("CORS origin must not be empty")
	}
	if strings.Contains(trimmed, "*") {
		return "", fmt.Errorf("CORS origin must not contain wildcards: %q", raw)
	}
	parsed, err := url.Parse(trimmed)
	if err != nil || parsed.Host == "" || parsed.User != nil ||
		parsed.RawQuery != "" || parsed.Fragment != "" || (parsed.Path != "" && parsed.Path != "/") {
		return "", fmt.Errorf("CORS origin must be an explicit origin without path/query/userinfo: %q", raw)
	}
	host := strings.ToLower(parsed.Hostname())
	switch strings.ToLower(parsed.Scheme) {
	case "https":
	case "http":
		if host != "localhost" && host != "127.0.0.1" && host != "[::1]" {
			return "", fmt.Errorf("CORS origin must use HTTPS unless it is localhost: %q", raw)
		}
	default:
		return "", fmt.Errorf("CORS origin must use HTTP(S): %q", raw)
	}
	return strings.ToLower(parsed.Scheme) + "://" + strings.ToLower(parsed.Host), nil
}

func splitCORSOrigins(raw string) ([]string, error) {
	if strings.TrimSpace(raw) == "" {
		return nil, nil
	}
	parts := strings.Split(raw, ",")
	result := make([]string, 0, len(parts))
	seen := map[string]bool{}
	for _, part := range parts {
		origin, err := normalizeCORSOrigin(part)
		if err != nil {
			return nil, err
		}
		if seen[origin] {
			continue
		}
		seen[origin] = true
		result = append(result, origin)
	}
	return result, nil
}

func (o *Options) explicitCORSOrigins() ([]string, error) {
	return splitCORSOrigins(o.lookup("CORS_ALLOWED_ORIGINS"))
}

// desiredCORSOrigins combines explicitly approved origins (which are always
// preserved) with the current verified SWA HTTPS origin. Obsolete MemoryWell
// managed origins are not carried forward.
func (o *Options) desiredCORSOrigins(outputs *config.Outputs, webOrigin string) ([]string, error) {
	explicit, err := o.explicitCORSOrigins()
	if err != nil {
		return nil, err
	}
	result := append([]string{}, explicit...)
	if strings.TrimSpace(webOrigin) == "" && outputs != nil {
		if derived, deriveErr := parseVerifiedWebOrigin(outputs.GetString("functions.webAppUrl")); deriveErr == nil {
			webOrigin = derived
		}
	}
	if strings.TrimSpace(webOrigin) != "" {
		origin, err := normalizeCORSOrigin(webOrigin)
		if err != nil {
			return nil, err
		}
		if !strings.Contains(origin, "://") || !strings.HasPrefix(origin, httpsScheme) {
			return nil, fmt.Errorf("Static Web App origin must use HTTPS: %q", webOrigin)
		}
		found := false
		for _, existing := range result {
			if existing == origin {
				found = true
				break
			}
		}
		if !found {
			result = append(result, origin)
		}
	}
	return result, nil
}

func (o *Options) desiredMCPResourceURL(outputs *config.Outputs, apiBaseURL string) string {
	if explicit := strings.TrimSpace(o.lookup("MCP_RESOURCE_URL")); explicit != "" {
		return strings.TrimRight(explicit, "/")
	}
	if strings.TrimSpace(apiBaseURL) == "" && outputs != nil {
		if fqdn, err := parseVerifiedAPIFQDN(outputs.GetString("bff.functionAppFqdn")); err == nil {
			apiBaseURL = httpsScheme + fqdn
		}
	}
	if strings.TrimSpace(apiBaseURL) == "" {
		return ""
	}
	return strings.TrimRight(apiBaseURL, "/") + "/api/mcp"
}

func (o *Options) updateRuntimeOutputs(
	outputs *config.Outputs,
	endpoints verifiedEndpoints,
	corsOrigins []string,
	mcpResourceURL string,
) {
	if outputs.Functions == nil {
		outputs.Functions = map[string]any{}
	}
	outputs.Functions["corsAllowedOrigins"] = strings.Join(corsOrigins, ",")
	outputs.Functions["managedCorsOrigins"] = []string{endpoints.WebOrigin}
	if outputs.Identity == nil {
		outputs.Identity = map[string]any{}
	}
	if strings.TrimSpace(mcpResourceURL) != "" {
		outputs.Identity["mcpResourceUrl"] = mcpResourceURL
	}
}

func (o *Options) reconcileRuntimeAfterInfrastructure(ctx context.Context) int {
	if o.Action != "create" || o.BicepOnly || o.Log.DryRun() {
		return 0
	}
	outputs := o.loadOutputs()
	endpoints, err := resolveVerifiedEndpoints(outputs)
	if err != nil {
		o.Log.Error(runtimeReconcileLogPrefix + err.Error())
		o.failOperation(phaseFunctions, "", opReconcileRuntime, "verified deployment outputs are incomplete")
		o.failPhase(phaseFunctions, 1, runtimeReconcileFailure)
		return 1
	}
	corsOrigins, err := o.desiredCORSOrigins(outputs, endpoints.WebOrigin)
	if err != nil {
		o.Log.Error(runtimeReconcileLogPrefix + err.Error())
		o.failOperation(phaseFunctions, "", opReconcileRuntime, "invalid CORS configuration")
		o.failPhase(phaseFunctions, 1, runtimeReconcileFailure)
		return 1
	}
	mcpResourceURL := o.desiredMCPResourceURL(outputs, endpoints.APIBaseURL)
	settings := map[string]string{
		"CORS_ALLOWED_ORIGINS": strings.Join(corsOrigins, ","),
	}
	if mcpResourceURL != "" {
		settings["MCP_RESOURCE_URL"] = mcpResourceURL
	}
	o.startOperation(phaseFunctions, "", opReconcileRuntime, "Reconcile CORS and runtime configuration")
	if err := o.ensureBFFRuntimeSettings(ctx, outputs, settings); err != nil {
		o.Log.Error(runtimeReconcileLogPrefix + err.Error())
		o.failOperation(phaseFunctions, "", opReconcileRuntime, "runtime configuration update failed")
		o.failPhase(phaseFunctions, 1, runtimeReconcileFailure)
		return 1
	}
	if err := o.reconcileCORSSurfaces(ctx, outputs, corsOrigins); err != nil {
		o.Log.Error(runtimeReconcileLogPrefix + err.Error())
		o.failOperation(phaseFunctions, "", opReconcileRuntime, "CORS surface reconciliation failed")
		o.failPhase(phaseFunctions, 1, runtimeReconcileFailure)
		return 1
	}
	o.updateRuntimeOutputs(outputs, endpoints, corsOrigins, mcpResourceURL)
	if err := o.saveOutputs(outputs); err != nil {
		o.failOperation(phaseFunctions, "", opReconcileRuntime, "saving runtime configuration outputs failed")
		o.failPhase(phaseFunctions, 1, runtimeReconcileFailure)
		return 1
	}
	o.succeedOperation(phaseFunctions, "", opReconcileRuntime, "")
	if o.Action == "create" {
		o.recordSuccess("env:functions", o.functionsFingerprint(o.loadOutputs()))
	}
	if o.ReconcileIdentity {
		if o.IdentityReconciler == nil {
			o.Log.Error("identity reconciliation requested but no reconciler is configured")
			o.failOperation(phaseFunctions, "", opReconcileIdentity, "reconciler is not configured")
			o.failPhase(phaseFunctions, 1, identityReconcileFailure)
			return 1
		}
		o.startOperation(phaseFunctions, "", opReconcileIdentity, "Reconcile Entra External ID application URLs")
		rc := o.IdentityReconciler(ctx, o.Config, o.Log, IdentityAction{
			WebOrigin: endpoints.WebOrigin,
		})
		if rc != 0 {
			o.Log.Error("Entra External ID identity reconciliation failed before publish")
			o.failOperation(phaseFunctions, "", opReconcileIdentity, identityReconcileFailure)
			o.failPhase(phaseFunctions, rc, identityReconcileFailure)
			return rc
		}
		o.succeedOperation(phaseFunctions, "", opReconcileIdentity, "")
	}
	return 0
}

func (o *Options) ensureBFFRuntimeSettings(ctx context.Context, outputs *config.Outputs, desired map[string]string) error {
	name := strings.TrimSpace(outputs.GetString("bff.functionAppName"))
	if name == "" {
		return fmt.Errorf("verified BFF function app name output (bff.functionAppName) is required")
	}
	if len(desired) == 0 {
		return nil
	}
	result := o.Az.Capture(ctx, az.AZ(
		"functionapp", "config", "appsettings", "list",
		"--name", name,
		"--resource-group", o.Config.RGName,
		"-o", "json",
	), false)
	if result.ExitCode != 0 {
		return fmt.Errorf("could not read BFF app settings: %s", strings.TrimSpace(result.Stderr))
	}
	current := map[string]string{}
	if strings.TrimSpace(result.Stdout) != "" {
		var entries []struct {
			Name  string `json:"name"`
			Value string `json:"value"`
		}
		if err := json.Unmarshal([]byte(result.Stdout), &entries); err != nil {
			return fmt.Errorf("parse BFF app settings: %w", err)
		}
		for _, entry := range entries {
			current[entry.Name] = entry.Value
		}
	}
	keys := make([]string, 0, len(desired))
	changed := make([]string, 0, len(desired))
	for key, value := range desired {
		keys = append(keys, key)
		if current[key] != value {
			changed = append(changed, key)
		}
	}
	if len(changed) == 0 {
		o.Log.Detail("BFF CORS/runtime configuration is already reconciled (idempotent).")
		return nil
	}
	sort.Strings(keys)
	sort.Strings(changed)
	args := []string{
		"functionapp", "config", "appsettings", "set",
		"--name", name,
		"--resource-group", o.Config.RGName,
		"--settings",
	}
	for _, key := range keys {
		args = append(args, key+"="+desired[key])
	}
	update := o.Az.Run(ctx, az.AZ(args...))
	if update.ExitCode != 0 {
		return fmt.Errorf("could not update BFF runtime settings (%s): %s", strings.Join(changed, ", "), strings.TrimSpace(update.Stderr))
	}
	return nil
}
