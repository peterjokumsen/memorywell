package validate

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// HTTPDoer issues probe requests; *http.Client satisfies it.
type HTTPDoer interface {
	Do(req *http.Request) (*http.Response, error)
}

// DefaultHTTPClient returns the production probe client.
func DefaultHTTPClient() HTTPDoer { return &http.Client{Timeout: 20 * time.Second} }

// Probe is one read-only validation unit.
type Probe interface {
	Run(ctx context.Context) (failures, skips int)
}

// ProbeOptions are shared probe dependencies.
type ProbeOptions struct {
	Az            az.Runner
	Log           *log.Logger
	HTTP          HTTPDoer
	MaxAttempts   int
	RetryDelay    time.Duration
	Sleep         func(time.Duration)
	RGName        string
	SharedACRName string
}

func (o ProbeOptions) capture(ctx context.Context, cmd az.Command) az.Result {
	return o.Az.Capture(ctx, cmd, false)
}

var safeHostPattern = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$`)

func isSafeHost(host string) bool {
	if host == "" || strings.ContainsAny(host, "/?#@") {
		return false
	}
	return safeHostPattern.MatchString(host)
}

func (o ProbeOptions) attempts() int {
	if o.MaxAttempts <= 0 {
		return 3
	}
	return o.MaxAttempts
}

func (o ProbeOptions) sleep() {
	if o.Sleep != nil {
		o.Sleep(o.RetryDelay)
	}
}

// get performs one validated HTTPS GET, returning status and body.
func (o ProbeOptions) get(rawURL string) (int, string) {
	parsed, err := url.Parse(rawURL)
	if err != nil || parsed.Scheme != "https" || !isSafeHost(parsed.Hostname()) {
		o.Log.Error("Refusing request to unsafe URL: " + rawURL)
		return 0, ""
	}
	o.Log.Info("Requesting " + rawURL)
	request, err := http.NewRequest(http.MethodGet, rawURL, nil)
	if err != nil {
		o.Log.Warn(fmt.Sprintf("Request failed for %s: %v", rawURL, err))
		return 0, ""
	}
	response, err := o.HTTP.Do(request)
	if err != nil {
		o.Log.Warn(fmt.Sprintf("Request failed for %s: %v", rawURL, err))
		return 0, ""
	}
	defer response.Body.Close()
	body, _ := io.ReadAll(response.Body)
	o.Log.Info(fmt.Sprintf("Response %d from %s", response.StatusCode, parsed.Hostname()))
	return response.StatusCode, string(body)
}

// FunctionAppProbe verifies a Function App exists and is running.
type FunctionAppProbe struct {
	opts ProbeOptions
	app  string
}

// Run implements Probe.
func (p FunctionAppProbe) Run(ctx context.Context) (int, int) {
	if p.app == "" {
		p.opts.Log.Info("Function App: skipped (not provisioned yet).")
		return 0, 1
	}
	result := p.opts.capture(ctx, az.AZ(
		"functionapp", "show", flagName, p.app, flagResourceGroup, p.opts.RGName,
		flagQuery, "name", "-o", "tsv",
	))
	if result.ExitCode != 0 {
		p.opts.Log.Info(functionAppLabel + p.app + ": skipped (not provisioned yet).")
		return 0, 1
	}
	state := p.opts.capture(ctx, az.AZ(
		"functionapp", "show", flagName, p.app, flagResourceGroup, p.opts.RGName,
		flagQuery, "properties.state", "-o", "tsv",
	))
	if strings.TrimSpace(state.Stdout) == "Running" {
		p.opts.Log.Success(functionAppLabel + p.app + ": Running.")
		return 0, 0
	}
	p.opts.Log.Error(functionAppLabel + p.app + ": state=" + orUnknown(strings.TrimSpace(state.Stdout)) + ".")
	return 1, 0
}

// ContainerAppProbe verifies a Container App is running.
type ContainerAppProbe struct {
	opts ProbeOptions
	app  string
}

// Run implements Probe.
func (p ContainerAppProbe) Run(ctx context.Context) (int, int) {
	if p.app == "" {
		p.opts.Log.Info("Container App: skipped (not provisioned yet).")
		return 0, 1
	}
	result := p.opts.capture(ctx, az.AZ(
		"containerapp", "show", flagName, p.app, flagResourceGroup, p.opts.RGName,
		flagQuery, "properties.runningStatus", "-o", "tsv",
	))
	status := strings.TrimSpace(result.Stdout)
	if status == "Running" || status == "Ready" {
		p.opts.Log.Success("Container App " + p.app + ": " + status + ".")
		return 0, 0
	}
	p.opts.Log.Error("Container App " + p.app + ": runningStatus=" + orUnknown(status) + ".")
	return 1, 0
}

// AcrProbe verifies the shared registry is healthy.
type AcrProbe struct{ opts ProbeOptions }

// Run implements Probe.
func (p AcrProbe) Run(ctx context.Context) (int, int) {
	show := p.opts.capture(ctx, az.AZ(
		"acr", "show", flagName, p.opts.SharedACRName, flagQuery, "name", "-o", "tsv",
	))
	if show.ExitCode != 0 {
		p.opts.Log.Info("ACR " + p.opts.SharedACRName + ": skipped (not provisioned yet).")
		return 0, 1
	}
	health := p.opts.capture(ctx, az.AZ(
		"acr", "check-health", flagName, p.opts.SharedACRName, "--yes", "--ignore-errors",
	))
	if health.ExitCode == 0 {
		p.opts.Log.Success("ACR " + p.opts.SharedACRName + ": healthy.")
		return 0, 0
	}
	p.opts.Log.Error("ACR " + p.opts.SharedACRName + ": health check failed.")
	return 1, 0
}

// APIProbe checks /health and /ready on the API.
type APIProbe struct {
	opts ProbeOptions
	fqdn string
}

// Run implements Probe.
func (p APIProbe) Run(ctx context.Context) (int, int) {
	if p.fqdn == "" {
		p.opts.Log.Info("API: skipped (container app not provisioned yet).")
		return 0, 1
	}
	if !isSafeHost(p.fqdn) {
		p.opts.Log.Error("API host is not a valid hostname: " + p.fqdn)
		return 1, 0
	}
	failures := 0
	for _, path := range []string{"/health", "/ready"} {
		if !p.checkEndpoint(path) {
			failures++
		}
	}
	return failures, 0
}

// checkEndpoint requests one API path and validates its status payload.
func (p APIProbe) checkEndpoint(path string) bool {
	code, body := p.requestWithRetries(path)
	if code != 200 {
		p.opts.Log.Error(fmt.Sprintf("API %s: HTTP %d after %d attempt(s).", path, code, p.opts.attempts()))
		return false
	}
	var payload struct {
		Status string `json:"status"`
	}
	_ = json.Unmarshal([]byte(body), &payload)
	if payload.Status == "ok" {
		p.opts.Log.Success("API " + path + ": HTTP 200 (status=ok).")
		return true
	}
	p.opts.Log.Error("API " + path + ": HTTP 200 but status=" + orMissing(payload.Status) + ".")
	return false
}

func (p APIProbe) requestWithRetries(path string) (int, string) {
	code, body := 0, ""
	for attempt := 1; attempt <= p.opts.attempts(); attempt++ {
		code, body = p.opts.get("https://" + p.fqdn + path)
		if code == 200 {
			break
		}
		if attempt < p.opts.attempts() {
			p.opts.Log.Warn(fmt.Sprintf("API %s: attempt %d/%d failed (HTTP %d); retrying...", path, attempt, p.opts.attempts(), code))
			p.opts.sleep()
		}
	}
	return code, body
}

// BFFProbe validates the BFF OpenAPI document.
type BFFProbe struct {
	opts ProbeOptions
	fqdn string
}

// Run implements Probe.
func (p BFFProbe) Run(ctx context.Context) (int, int) {
	if p.fqdn == "" {
		p.opts.Log.Info("BFF: skipped (not provisioned yet).")
		return 0, 1
	}
	if !isSafeHost(p.fqdn) {
		p.opts.Log.Error("BFF host is not a valid hostname: " + p.fqdn)
		return 1, 0
	}
	code, body := 0, ""
	for attempt := 1; attempt <= p.opts.attempts(); attempt++ {
		code, body = p.opts.get("https://" + p.fqdn + "/api/openapi.json")
		if code == 200 || code == http.StatusUnauthorized {
			break
		}
		if attempt < p.opts.attempts() {
			p.opts.Log.Warn(fmt.Sprintf("BFF: attempt %d/%d failed (HTTP %d); retrying...", attempt, p.opts.attempts(), code))
			p.opts.sleep()
		}
	}
	if code == http.StatusUnauthorized {
		p.opts.Log.Success("BFF /api/openapi.json: HTTP 401 (auth-protected).")
		return 0, 0
	}
	if code != 200 {
		p.opts.Log.Error(fmt.Sprintf("BFF /api/openapi.json: HTTP %d after %d attempt(s).", code, p.opts.attempts()))
		return 1, 0
	}
	if json.Valid([]byte(body)) && strings.Contains(body, `"openapi"`) {
		p.opts.Log.Success("BFF /api/openapi.json: HTTP 200 (valid OpenAPI).")
		return 0, 0
	}
	p.opts.Log.Error("BFF /api/openapi.json: HTTP 200 but body is not valid OpenAPI.")
	return 1, 0
}

// WebProbe verifies the web app responds over HTTPS.
type WebProbe struct {
	opts ProbeOptions
	url  string
}

// Run implements Probe.
func (p WebProbe) Run(ctx context.Context) (int, int) {
	if p.url == "" {
		p.opts.Log.Info("Web app: skipped (not provisioned yet).")
		return 0, 1
	}
	parsed, err := url.Parse(p.url)
	if err != nil || parsed.Scheme != "https" || !isSafeHost(parsed.Hostname()) {
		p.opts.Log.Error("Web app URL is not a safe https URL: " + p.url)
		return 1, 0
	}
	code := 0
	for attempt := 1; attempt <= p.opts.attempts(); attempt++ {
		code, _ = p.opts.get(p.url)
		if code == 200 {
			break
		}
		if attempt < p.opts.attempts() {
			p.opts.Log.Warn(fmt.Sprintf("Web: attempt %d/%d failed (HTTP %d); retrying...", attempt, p.opts.attempts(), code))
			p.opts.sleep()
		}
	}
	if code == 200 {
		p.opts.Log.Success("Web app " + p.url + ": HTTP 200.")
		return 0, 0
	}
	p.opts.Log.Error(fmt.Sprintf("Web app %s: HTTP %d after %d attempt(s).", p.url, code, p.opts.attempts()))
	return 1, 0
}

func orUnknown(value string) string {
	if value == "" {
		return "unknown"
	}
	return value
}

func orMissing(value string) string {
	if value == "" {
		return "<missing>"
	}
	return value
}
