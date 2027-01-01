// Package identity configures Microsoft Entra External ID resources through
// Microsoft Graph using secretless Azure CLI credentials.
package identity

import (
	"fmt"
	"net/url"
	"os"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	CommandBootstrap = "bootstrap"
	CommandReconcile = "reconcile"
	CommandStatus    = "status"

	identityHTTPRequestTimeout = 120 * time.Second
)

// Options are the dependencies and flags for one identity command invocation.
type Options struct {
	Config       config.Config
	Log          *log.Logger
	Az           az.Runner
	HTTP         HTTPDoer
	OutputsPath  string
	Command      string
	DryRun       bool
	Authorize    bool
	AdminConsent bool
	WebOrigin    string
	JSON         bool
	Lookup       func(string) string
	Now          func() time.Time
	Sleep        func(time.Duration)

	RotateOperatorCertificate bool
}

func (o *Options) setDefaults() {
	if o.Log == nil {
		o.Log = log.New(log.Options{Out: os.Stderr, Data: os.Stdout})
	}
	if o.Lookup == nil {
		o.Lookup = os.Getenv
	}
	if o.HTTP == nil {
		o.HTTP = &httpClient{timeout: identityHTTPRequestTimeout}
	}
	if o.Now == nil {
		o.Now = time.Now
	}
	if o.Sleep == nil {
		o.Sleep = time.Sleep
	}
}

func (o *Options) lookup(name string) string {
	if o.Lookup == nil {
		return ""
	}
	return o.Lookup(name)
}

func (o *Options) httpClient() HTTPDoer {
	if o.HTTP == nil {
		o.HTTP = &httpClient{timeout: identityHTTPRequestTimeout}
	}
	return o.HTTP
}

// identityState is the non-secret persisted configuration bound to the
// environment's provenance-checked outputs file.
type identityState struct {
	outputs       *config.Outputs
	outputsPath   string
	tenantID      string
	apiClientID   string
	spaClientID   string
	apiFromState  bool
	spaFromState  bool
	webOrigin     string
	previousState map[string]any
}

func loadIdentityState(opts Options) (*identityState, error) {
	path := opts.OutputsPath
	if path == "" {
		path = opts.Config.OutputsPath()
	}
	outputs := &config.Outputs{}
	if _, err := os.Stat(path); err == nil {
		loaded, loadErr := config.LoadOutputsFor(path, opts.Config)
		if loadErr != nil {
			return nil, fmt.Errorf("reject identity outputs %s: %w", path, loadErr)
		}
		outputs = loaded
	} else if !os.IsNotExist(err) {
		return nil, fmt.Errorf("inspect identity outputs %s: %w", path, err)
	}
	previous := map[string]any{}
	for key, value := range outputs.Identity {
		previous[key] = value
	}
	state := &identityState{
		outputs:       outputs,
		outputsPath:   path,
		previousState: previous,
	}
	if err := state.validateEnvironment(opts); err != nil {
		return nil, err
	}
	var err error
	if state.tenantID, err = bindValue(state.lookupString("tenantId"), opts.lookup("ENTRA_TENANT_ID"), "ENTRA_TENANT_ID", "External ID tenant"); err != nil {
		return nil, err
	}
	if state.tenantID == "" {
		return nil, fmt.Errorf("ENTRA_TENANT_ID is required (or configure it through identity provisioning state)")
	}
	if err := validateIdentifier(state.tenantID, "ENTRA_TENANT_ID"); err != nil {
		return nil, err
	}
	savedAPI := strings.TrimSpace(state.lookupString("apiClientId"))
	savedSPA := strings.TrimSpace(state.lookupString("spaClientId"))
	if state.apiClientID, err = bindValue(savedAPI, opts.lookup("ENTRA_API_CLIENT_ID"), "ENTRA_API_CLIENT_ID", "API application client ID"); err != nil {
		return nil, err
	}
	if state.apiClientID != "" {
		if err := validateIdentifier(state.apiClientID, "ENTRA_API_CLIENT_ID"); err != nil {
			return nil, err
		}
	}
	state.apiFromState = savedAPI != "" && strings.EqualFold(savedAPI, state.apiClientID)
	if state.spaClientID, err = bindValue(savedSPA, opts.lookup("ENTRA_SPA_CLIENT_ID"), "ENTRA_SPA_CLIENT_ID", "SPA application client ID"); err != nil {
		return nil, err
	}
	if state.spaClientID != "" {
		if err := validateIdentifier(state.spaClientID, "ENTRA_SPA_CLIENT_ID"); err != nil {
			return nil, err
		}
	}
	state.spaFromState = savedSPA != "" && strings.EqualFold(savedSPA, state.spaClientID)
	if state.apiClientID != "" && state.spaClientID != "" && strings.EqualFold(state.apiClientID, state.spaClientID) {
		return nil, fmt.Errorf("ENTRA_API_CLIENT_ID and ENTRA_SPA_CLIENT_ID must be distinct; refusing shared API/SPA application %s", state.apiClientID)
	}
	origin, err := resolveWebOrigin(opts, outputs)
	if err != nil {
		return nil, err
	}
	state.webOrigin = origin
	return state, nil
}

func (s *identityState) validateEnvironment(opts Options) error {
	if value := strings.TrimSpace(s.lookupString("environment")); value != "" && value != opts.Config.Environment {
		return fmt.Errorf("identity state belongs to environment %s, not %s; refusing cross-environment reuse", value, opts.Config.Environment)
	}
	if value := strings.TrimSpace(s.lookupString("baseName")); value != "" && value != opts.Config.BaseName {
		return fmt.Errorf("identity state belongs to base name %s, not %s; refusing cross-environment reuse", value, opts.Config.BaseName)
	}
	if value := strings.TrimSpace(s.lookupString("subscriptionId")); value != "" && value != opts.Config.SubscriptionID {
		return fmt.Errorf("identity state belongs to subscription %s, not %s; refusing cross-environment reuse", value, opts.Config.SubscriptionID)
	}
	return nil
}

func (s *identityState) lookupString(key string) string {
	if s.outputs == nil || s.outputs.Identity == nil {
		return ""
	}
	value, _ := s.outputs.Identity[key].(string)
	return strings.TrimSpace(value)
}

func (s *identityState) lookupStringSlice(key string) []string {
	if s.outputs == nil || s.outputs.Identity == nil {
		return nil
	}
	return stringSliceValue(s.outputs.Identity[key])
}

func stringSliceValue(value any) []string {
	if direct, ok := value.([]string); ok {
		return append([]string{}, direct...)
	}
	raw, ok := value.([]any)
	if !ok {
		return nil
	}
	result := make([]string, 0, len(raw))
	for _, item := range raw {
		if text, ok := item.(string); ok && strings.TrimSpace(text) != "" {
			result = append(result, strings.TrimSpace(text))
		}
	}
	return result
}

func bindValue(saved, env, envName, label string) (string, error) {
	saved = strings.TrimSpace(saved)
	env = strings.TrimSpace(env)
	if saved != "" && env != "" && !strings.EqualFold(saved, env) {
		return "", fmt.Errorf("%s mismatch: %s=%s conflicts with recorded %s identity state %s; refusing to replace existing identity resources", label, envName, env, label, saved)
	}
	if env != "" {
		return env, nil
	}
	return saved, nil
}

func validateIdentifier(value, label string) error {
	if value == "" {
		return fmt.Errorf("%s is required", label)
	}
	if strings.ContainsAny(value, " \t\r\n*/?#@") {
		return fmt.Errorf("invalid %s %q", label, value)
	}
	return nil
}

func resolveWebOrigin(opts Options, outputs *config.Outputs) (string, error) {
	raw := strings.TrimSpace(opts.WebOrigin)
	if raw == "" {
		raw = strings.TrimSpace(opts.lookup("MEMORYWELL_WEB_ORIGIN"))
	}
	if raw == "" && outputs != nil {
		raw = strings.TrimSpace(outputs.GetString("functions.webAppUrl"))
	}
	if raw == "" {
		return "", nil
	}
	return normalizeWebOrigin(raw)
}

func normalizeWebOrigin(raw string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", fmt.Errorf("web origin is required")
	}
	if strings.Contains(trimmed, "*") {
		return "", fmt.Errorf("web origin must be an explicit HTTPS origin without wildcards")
	}
	parsed, err := url.Parse(trimmed)
	if err != nil || parsed.Scheme != "https" || parsed.Host == "" {
		return "", fmt.Errorf("web origin must be an explicit HTTPS origin: %q", raw)
	}
	if parsed.User != nil || parsed.RawQuery != "" || parsed.Fragment != "" {
		return "", fmt.Errorf("web origin must not include userinfo, query or fragment: %q", raw)
	}
	if parsed.Path != "" && parsed.Path != "/" {
		return "", fmt.Errorf("web origin must be an origin without a path: %q", raw)
	}
	return "https://" + parsed.Host, nil
}

func (s *identityState) updateIdentity(updates map[string]any) {
	identity := map[string]any{}
	for key, value := range s.previousState {
		identity[key] = value
	}
	for key, value := range updates {
		identity[key] = value
	}
	s.outputs.Identity = identity
	s.previousState = identity
}

func (s *identityState) saveOutputs(cfg config.Config) error {
	s.outputs.SetProvenance(cfg)
	return s.outputs.Save(s.outputsPath)
}
