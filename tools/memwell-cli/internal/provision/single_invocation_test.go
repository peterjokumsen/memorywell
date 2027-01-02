package provision

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type orderedEvents struct {
	mu     sync.Mutex
	events []string
}

func (e *orderedEvents) add(event string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.events = append(e.events, event)
}

func (e *orderedEvents) all() []string {
	e.mu.Lock()
	defer e.mu.Unlock()
	return append([]string{}, e.events...)
}

func (e *orderedEvents) index(substr string) int {
	for i, event := range e.all() {
		if strings.Contains(event, substr) {
			return i
		}
	}
	return -1
}

func (e *orderedEvents) count(substr string) int {
	n := 0
	for _, event := range e.all() {
		if strings.Contains(event, substr) {
			n++
		}
	}
	return n
}

type orderedProvisionHarness struct {
	opts              Options
	buf               *bytes.Buffer
	events            *orderedEvents
	settingsMu        sync.Mutex
	settings          map[string]string
	platformCORS      []string
	platformCORSCreds bool
	storageCORS       []storageCORSRule
	webURL            string
	fqdn              string
	deployments       []az.Command
}

func newOrderedProvisionHarness(t *testing.T, webURL, fqdn string) *orderedProvisionHarness {
	t.Helper()
	t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "https://tenant.ciamlogin.com/tenant/v2.0")
	t.Setenv("ENTRA_API_CLIENT_ID", "api-client")
	t.Setenv("ENTRA_SPA_CLIENT_ID", "spa-client")
	t.Setenv("MEMORYWELL_OIDC_SCOPES", "")
	t.Setenv("CORS_ALLOWED_ORIGINS", "")
	h := &orderedProvisionHarness{
		buf:      &bytes.Buffer{},
		events:   &orderedEvents{},
		settings: map[string]string{},
		webURL:   webURL,
		fqdn:     fqdn,
	}
	logger := log.New(log.Options{Out: h.buf, Format: log.FormatLocal})
	cfg := config.FromEnv(t.TempDir(), map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "LOCATION": "westeurope", "SUBSCRIPTION_ID": "sub",
	})
	cfg.CacheDir = t.TempDir()
	fake := &az.Fake{Handler: h.azHandler}
	sub := deploy.New(fake, logger)
	sub.Sleep = func(time.Duration) {}
	sub.OutputAttempts = 2
	sub.OutputDelay = 0
	sub.PollEvery = time.Millisecond
	sub.Start = func(_ context.Context, cmd az.Command) (deploy.Process, error) {
		template := filepath.Base(flagValue(cmd.Args, "--template-file"))
		h.events.add("deploy:" + template)
		if strings.Contains(strings.Join(cmd.Args, " "), "functions.bicep") {
			h.deployments = append(h.deployments, cmd)
		}
		return &fakeProcess{exitCode: 0}, nil
	}
	h.opts = Options{
		Config: cfg, Log: logger, Az: fake, Sub: sub,
		Action: "create", DeploymentMode: "all",
		Sleep: func(time.Duration) {}, Now: fixedNow, Lookup: os.Getenv,
		SkipPreflight: true,
	}
	return h
}

func (h *orderedProvisionHarness) azHandler(cmd az.Command) az.Result {
	joined := strings.Join(cmd.Args, " ")
	switch {
	case strings.Contains(joined, "functionapp cors show"):
		h.settingsMu.Lock()
		origins := append([]string{}, h.platformCORS...)
		creds := h.platformCORSCreds
		h.settingsMu.Unlock()
		h.events.add("platformcors:show")
		if origins == nil {
			origins = []string{}
		}
		raw, _ := json.Marshal(functionAppCORS{AllowedOrigins: origins, SupportCredentials: creds})
		return az.Result{Stdout: string(raw)}
	case strings.Contains(joined, "functionapp cors credentials"):
		h.settingsMu.Lock()
		h.platformCORSCreds = flagValue(cmd.Args, "--enable") == "true"
		h.settingsMu.Unlock()
		h.events.add("platformcors:credentials")
		return az.Result{}
	case strings.Contains(joined, "functionapp cors add"):
		h.settingsMu.Lock()
		h.platformCORS = appendUniqueStrings(h.platformCORS, flagValues(cmd.Args, "--allowed-origins")...)
		h.settingsMu.Unlock()
		h.events.add("platformcors:add")
		return az.Result{}
	case strings.Contains(joined, "functionapp cors remove"):
		remove := normalizeStringSet(flagValues(cmd.Args, "--allowed-origins"))
		h.settingsMu.Lock()
		kept := h.platformCORS[:0]
		for _, origin := range h.platformCORS {
			if !remove[strings.ToLower(strings.TrimSpace(origin))] {
				kept = append(kept, origin)
			}
		}
		h.platformCORS = kept
		h.settingsMu.Unlock()
		h.events.add("platformcors:remove")
		return az.Result{}
	case strings.Contains(joined, "blob-service-properties cors-rule list"):
		h.settingsMu.Lock()
		rules := append([]storageCORSRule{}, h.storageCORS...)
		h.settingsMu.Unlock()
		h.events.add("storagecors:list")
		if rules == nil {
			rules = []storageCORSRule{}
		}
		raw, _ := json.Marshal(rules)
		return az.Result{Stdout: string(raw)}
	case strings.Contains(joined, "blob-service-properties cors-rule clear"):
		h.settingsMu.Lock()
		h.storageCORS = nil
		h.settingsMu.Unlock()
		h.events.add("storagecors:clear")
		return az.Result{}
	case strings.Contains(joined, "blob-service-properties cors-rule add"):
		maxAge, _ := strconv.Atoi(flagValue(cmd.Args, "--max-age"))
		rule := storageCORSRule{
			AllowedOrigins:  flagValues(cmd.Args, "--allowed-origins"),
			AllowedMethods:  flagValues(cmd.Args, "--allowed-methods"),
			AllowedHeaders:  flagValues(cmd.Args, "--allowed-headers"),
			ExposedHeaders:  flagValues(cmd.Args, "--exposed-headers"),
			MaxAgeInSeconds: maxAge,
		}
		h.settingsMu.Lock()
		h.storageCORS = append(h.storageCORS, rule)
		h.settingsMu.Unlock()
		h.events.add("storagecors:add")
		return az.Result{}
	case strings.Contains(joined, "functionapp config appsettings list"):
		h.settingsMu.Lock()
		defer h.settingsMu.Unlock()
		h.events.add("appsettings:list")
		entries := make([]string, 0, len(h.settings))
		for key, value := range h.settings {
			entries = append(entries, fmt.Sprintf(`{"name":%q,"value":%q}`, key, value))
		}
		return az.Result{Stdout: "[" + strings.Join(entries, ",") + "]"}
	case strings.Contains(joined, "functionapp config appsettings set"):
		h.settingsMu.Lock()
		for i, arg := range cmd.Args {
			if arg == "--settings" && i+1 < len(cmd.Args) {
				for _, setting := range cmd.Args[i+1:] {
					key, value, ok := strings.Cut(setting, "=")
					if ok {
						h.settings[key] = value
					}
				}
			}
		}
		h.settingsMu.Unlock()
		h.events.add("appsettings:set")
		return az.Result{}
	}
	if strings.Contains(joined, "deployment sub show") && strings.Contains(joined, "--query") &&
		strings.Contains(joined, "properties.outputs.") {
		names := queryOutputNames(flagValue(cmd.Args, "--query"))
		fields := make([]string, len(names))
		for i, name := range names {
			switch name {
			case "webAppUrl":
				fields[i] = h.webURL
			case "bffFunctionAppFqdn":
				fields[i] = h.fqdn
			case "bffFunctionAppName":
				fields[i] = "bff-mw-dev"
			default:
				fields[i] = fmt.Sprintf("out-%d", i)
			}
		}
		return az.Result{Stdout: strings.Join(fields, "\t") + "\n"}
	}
	if strings.Contains(joined, "functionapp config appsettings") {
		return az.Result{}
	}
	return provisioningHandler(cmd)
}

func (h *orderedProvisionHarness) deploymentArgs() []az.Command {
	return h.deployments
}

func flagValues(args []string, flag string) []string {
	start := -1
	for i, arg := range args {
		if arg == flag {
			start = i + 1
			break
		}
	}
	if start < 0 {
		return nil
	}
	var values []string
	for _, arg := range args[start:] {
		if strings.HasPrefix(arg, "--") {
			break
		}
		values = append(values, arg)
	}
	return values
}

func normalizeStringSet(values []string) map[string]bool {
	result := map[string]bool{}
	for _, value := range values {
		normalized := strings.ToLower(strings.TrimSpace(value))
		if normalized != "" {
			result[normalized] = true
		}
	}
	return result
}

func appendUniqueStrings(existing []string, additions ...string) []string {
	seen := normalizeStringSet(existing)
	for _, value := range additions {
		normalized := strings.ToLower(strings.TrimSpace(value))
		if normalized == "" || seen[normalized] {
			continue
		}
		seen[normalized] = true
		existing = append(existing, value)
	}
	return existing
}

func (h *orderedProvisionHarness) writeIdentityOutputs(t *testing.T, values map[string]any) {
	t.Helper()
	outputs := &config.Outputs{Identity: values}
	outputs.SetProvenance(h.opts.Config)
	if err := outputs.Save(h.opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
}

func newEventPublisher(events *orderedEvents, outputsPath string, t *testing.T, check func(*config.Outputs)) *eventPublisher {
	return &eventPublisher{events: events, outputsPath: outputsPath, t: t, check: check}
}

type eventPublisher struct {
	events      *orderedEvents
	outputsPath string
	t           *testing.T
	check       func(*config.Outputs)
}

func (p *eventPublisher) BFF(_ context.Context, _ bool) int {
	p.events.add("publish:bff")
	return 0
}

func (p *eventPublisher) Web(context.Context) int {
	p.events.add("publish:web")
	if p.check != nil {
		outputs, err := config.LoadOutputs(p.outputsPath)
		if err != nil {
			p.t.Fatalf("load outputs before web publish: %v", err)
		}
		p.check(outputs)
	}
	return 0
}

type recordingValidator struct{ events *orderedEvents }

func (v *recordingValidator) Resources(context.Context) int {
	v.events.add("validate")
	return 0
}

func TestFreshProvisionAllSingleInvocationBootstrapsIdentityReconcilesBeforePublish(t *testing.T) {
	h := newOrderedProvisionHarness(t, "https://web-mw-dev.azurestaticapps.net/", "bff-mw-dev.azurewebsites.net")
	t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "")
	t.Setenv("ENTRA_API_CLIENT_ID", "")
	t.Setenv("ENTRA_SPA_CLIENT_ID", "")
	h.opts.BootstrapIdentity = true
	h.opts.AdminConsent = true
	h.opts.ReconcileIdentity = true
	h.opts.OwnerProvider = "aad"
	h.opts.OwnerUserID = "owner-1"
	var bootstrapped, reconciled int
	h.opts.IdentityBootstrapper = func(_ context.Context, cfg config.Config, _ *log.Logger, action IdentityAction) int {
		bootstrapped++
		h.events.add("identity:bootstrap")
		if !action.AdminConsent {
			t.Errorf("bootstrap action missing admin consent")
		}
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "baseName": "mw", "subscriptionId": "sub",
			"tenantId": "tenant", "apiClientId": "api-from-bootstrap", "spaClientId": "spa-from-bootstrap",
			"issuer":       "https://tenant.ciamlogin.com/tenant/v2.0",
			"discoveryUrl": "https://tenant.ciamlogin.com/tenant/v2.0/.well-known/openid-configuration",
			"jwksUri":      "https://tenant.ciamlogin.com/tenant/v2.0/keys",
		}}
		outputs.SetProvenance(cfg)
		if err := outputs.Save(cfg.OutputsPath()); err != nil {
			t.Fatalf("save bootstrap outputs: %v", err)
		}
		return 0
	}
	h.opts.IdentityReconciler = func(_ context.Context, cfg config.Config, _ *log.Logger, action IdentityAction) int {
		reconciled++
		h.events.add("identity:reconcile")
		if action.WebOrigin != "https://web-mw-dev.azurestaticapps.net" {
			t.Errorf("reconcile origin = %q", action.WebOrigin)
		}
		outputs, err := config.LoadOutputsFor(cfg.OutputsPath(), cfg)
		if err != nil {
			t.Fatalf("load outputs during reconcile: %v", err)
		}
		if outputs.Identity == nil {
			outputs.Identity = map[string]any{}
		}
		outputs.Identity["webOrigin"] = action.WebOrigin
		outputs.Identity["managedRedirectUris"] = []string{action.WebOrigin + "/"}
		if err := outputs.Save(cfg.OutputsPath()); err != nil {
			t.Fatalf("save reconcile outputs: %v", err)
		}
		return 0
	}
	h.opts.Publisher = newEventPublisher(h.events, h.opts.Config.OutputsPath(), t, func(outputs *config.Outputs) {
		if outputs.Identity["issuer"] != "https://tenant.ciamlogin.com/tenant/v2.0" {
			t.Errorf("web publish did not see persisted identity outputs: %#v", outputs.Identity)
		}
		if !strings.Contains(outputs.GetString("functions.corsAllowedOrigins"), "https://web-mw-dev.azurestaticapps.net") {
			t.Errorf("web publish CORS outputs = %q", outputs.GetString("functions.corsAllowedOrigins"))
		}
	})
	h.opts.Validator = &recordingValidator{events: h.events}
	h.opts.OwnerRunner = func(context.Context, config.Config, *log.Logger, string, string) int {
		h.events.add("owner:bootstrap")
		return 0
	}

	if code := ProvisionAll(context.Background(), h.opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, h.buf.String())
	}
	if bootstrapped != 1 || reconciled != 1 {
		t.Fatalf("bootstrap=%d reconcile=%d, want single calls", bootstrapped, reconciled)
	}
	events := h.events.all()
	ordered := []string{
		"identity:bootstrap",
		"deploy:shared.bicep",
		"deploy:foundation.bicep",
		"deploy:databases.bicep",
		"deploy:functions.bicep",
		"appsettings:set",
		"identity:reconcile",
		"publish:bff",
		"publish:web",
		"owner:bootstrap",
		"validate",
	}
	last := -1
	for _, want := range ordered {
		idx := h.events.index(want)
		if idx < 0 || idx <= last {
			t.Fatalf("event order broken at %q (index %d, previous %d): %v", want, idx, last, events)
		}
		last = idx
	}
	if got := h.events.count("deploy:functions.bicep"); got != 1 {
		t.Fatalf("functions deployed %d times, want exactly once", got)
	}
	funcDeployments := h.deploymentArgs()
	if len(funcDeployments) != 1 {
		t.Fatalf("functions deployments = %d", len(funcDeployments))
	}
	args := funcDeployments[0].Args
	if paramFromArgs(args, "entraIssuer") != "https://tenant.ciamlogin.com/tenant/v2.0" ||
		paramFromArgs(args, "entraApiClientId") != "api-from-bootstrap" {
		t.Fatalf("functions Bicep did not consume bootstrap identity outputs: %v", args)
	}
	h.settingsMu.Lock()
	cors := h.settings["CORS_ALLOWED_ORIGINS"]
	mcp := h.settings["MCP_RESOURCE_URL"]
	h.settingsMu.Unlock()
	if !strings.Contains(cors, "https://web-mw-dev.azurestaticapps.net") ||
		mcp != "https://bff-mw-dev.azurewebsites.net/api/mcp" {
		t.Fatalf("reconciled runtime settings cors=%q mcp=%q", cors, mcp)
	}
	outputs, err := config.LoadOutputs(h.opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("functions.webAppUrl") != "https://web-mw-dev.azurestaticapps.net/" ||
		outputs.GetString("identity.mcpResourceUrl") != "https://bff-mw-dev.azurewebsites.net/api/mcp" {
		t.Fatalf("final outputs = %+v", outputs)
	}
}

func TestProvisionWithExistingIdentitySkipsBootstrapAndUsesPersistedOutputs(t *testing.T) {
	h := newOrderedProvisionHarness(t, "https://web-mw-dev.azurestaticapps.net/", "bff-mw-dev.azurewebsites.net")
	h.writeIdentityOutputs(t, map[string]any{
		"environment": "dev", "baseName": "mw", "subscriptionId": "sub", "tenantId": "tenant",
		"apiClientId": "persisted-api", "spaClientId": "persisted-spa",
		"issuer": "https://tenant.ciamlogin.com/tenant/v2.0",
	})
	bootstrapCalls, reconcileCalls := 0, 0
	h.opts.IdentityBootstrapper = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
		bootstrapCalls++
		return 0
	}
	h.opts.IdentityReconciler = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
		reconcileCalls++
		return 0
	}
	h.opts.Publisher = newEventPublisher(h.events, h.opts.Config.OutputsPath(), t, nil)
	h.opts.Validator = &recordingValidator{events: h.events}
	h.opts.SkipVerify = false
	t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "")
	t.Setenv("ENTRA_API_CLIENT_ID", "")
	t.Setenv("ENTRA_SPA_CLIENT_ID", "")
	if code := ProvisionEnv(context.Background(), h.opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, h.buf.String())
	}
	if bootstrapCalls != 0 || reconcileCalls != 0 {
		t.Fatalf("routine provisioning called bootstrap=%d reconcile=%d", bootstrapCalls, reconcileCalls)
	}
	if len(h.deploymentArgs()) != 1 {
		t.Fatalf("functions deployments = %d", len(h.deploymentArgs()))
	}
	args := h.deploymentArgs()[0].Args
	if paramFromArgs(args, "entraApiClientId") != "persisted-api" {
		t.Fatalf("functions Bicep did not consume persisted identity output: %v", args)
	}
	outputs, err := config.LoadOutputs(h.opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.Identity["tenantId"] != "tenant" || outputs.GetString("identity.apiClientId") != "persisted-api" {
		t.Fatalf("persisted identity outputs overwritten: %+v", outputs.Identity)
	}
}

func TestReprovisionWithChangedSWAHostnameReconcilesCORSAndRuntime(t *testing.T) {
	h := newOrderedProvisionHarness(t, "https://web-new.azurestaticapps.net/", "bff-new.azurewebsites.net")
	t.Setenv("CORS_ALLOWED_ORIGINS", "https://custom.example,http://localhost:4200")
	outputs := &config.Outputs{
		Functions: map[string]any{
			"webAppUrl":          "https://web-old.azurestaticapps.net/",
			"corsAllowedOrigins": "https://custom.example,http://localhost:4200,https://web-old.azurestaticapps.net",
			"managedCorsOrigins": []any{"https://web-old.azurestaticapps.net"},
		},
		BFF: map[string]any{"functionAppName": "bff-mw-dev", "functionAppFqdn": "bff-old.azurewebsites.net"},
		Identity: map[string]any{
			"environment": "dev", "baseName": "mw", "subscriptionId": "sub",
			"tenantId": "tenant", "apiClientId": "api-client", "spaClientId": "spa-client",
			"issuer":              "https://tenant.ciamlogin.com/tenant/v2.0",
			"webOrigin":           "https://web-old.azurestaticapps.net",
			"managedRedirectUris": []any{"https://web-old.azurestaticapps.net/"},
		},
	}
	outputs.SetProvenance(h.opts.Config)
	if err := outputs.Save(h.opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	h.opts.ReconcileIdentity = true
	var reconciledOrigin string
	h.opts.IdentityReconciler = func(_ context.Context, _ config.Config, _ *log.Logger, action IdentityAction) int {
		reconciledOrigin = action.WebOrigin
		h.events.add("identity:reconcile")
		return 0
	}
	h.opts.Publisher = newEventPublisher(h.events, h.opts.Config.OutputsPath(), t, func(outputs *config.Outputs) {
		cors := outputs.GetString("functions.corsAllowedOrigins")
		if strings.Contains(cors, "web-old.azurestaticapps.net") || !strings.Contains(cors, "web-new.azurestaticapps.net") {
			t.Errorf("published CORS outputs retain stale/unrelated origin: %q", cors)
		}
	})
	h.opts.SkipVerify = true
	if code := ProvisionEnv(context.Background(), h.opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, h.buf.String())
	}
	if reconciledOrigin != "https://web-new.azurestaticapps.net" {
		t.Fatalf("reconcile origin = %q", reconciledOrigin)
	}
	h.settingsMu.Lock()
	cors := h.settings["CORS_ALLOWED_ORIGINS"]
	mcp := h.settings["MCP_RESOURCE_URL"]
	h.settingsMu.Unlock()
	if strings.Contains(cors, "web-old.azurestaticapps.net") ||
		!strings.Contains(cors, "https://web-new.azurestaticapps.net") ||
		!strings.Contains(cors, "https://custom.example") ||
		!strings.Contains(cors, "http://localhost:4200") {
		t.Fatalf("runtime CORS = %q", cors)
	}
	if mcp != "https://bff-new.azurewebsites.net/api/mcp" {
		t.Fatalf("MCP resource URL = %q", mcp)
	}
	saved, err := config.LoadOutputs(h.opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(saved.GetString("functions.corsAllowedOrigins"), "web-old.azurestaticapps.net") ||
		!strings.Contains(saved.GetString("functions.corsAllowedOrigins"), "web-new.azurestaticapps.net") {
		t.Fatalf("saved CORS = %q", saved.GetString("functions.corsAllowedOrigins"))
	}
	if saved.GetString("identity.mcpResourceUrl") != "https://bff-new.azurewebsites.net/api/mcp" {
		t.Fatalf("saved MCP = %q", saved.GetString("identity.mcpResourceUrl"))
	}
}

func TestProvisionReconciliationFailureStopsBeforePublishAndRetrySucceeds(t *testing.T) {
	h := newOrderedProvisionHarness(t, "https://web-mw-dev.azurestaticapps.net/", "bff-mw-dev.azurewebsites.net")
	h.writeIdentityOutputs(t, map[string]any{
		"environment": "dev", "baseName": "mw", "subscriptionId": "sub", "tenantId": "tenant",
		"apiClientId": "persisted-api", "spaClientId": "persisted-spa",
		"issuer": "https://tenant.ciamlogin.com/tenant/v2.0",
	})
	h.opts.ReconcileIdentity = true
	attempts := 0
	h.opts.IdentityReconciler = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
		attempts++
		h.events.add(fmt.Sprintf("identity:reconcile:%d", attempts))
		if attempts == 1 {
			return 3
		}
		return 0
	}
	h.opts.Publisher = newEventPublisher(h.events, h.opts.Config.OutputsPath(), t, nil)
	h.opts.Validator = &recordingValidator{events: h.events}
	if code := ProvisionEnv(context.Background(), h.opts); code != 3 {
		t.Fatalf("first attempt code = %d, want 3\n%s", code, h.buf.String())
	}
	if h.events.count("publish:") != 0 || h.events.count("validate") != 0 {
		t.Fatalf("failed reconciliation published/validated: %v", h.events.all())
	}
	saved, err := config.LoadOutputs(h.opts.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if saved.GetString("functions.webAppUrl") != "https://web-mw-dev.azurestaticapps.net/" {
		t.Fatalf("partial outputs not persisted: %+v", saved)
	}
	if saved.Identity["tenantId"] != "tenant" {
		t.Fatalf("partial failure dropped identity outputs: %+v", saved.Identity)
	}

	// Retry reuses the recorded functions deployment cache, still runs
	// reconciliation, and publishes once.
	retry := h.opts
	retry.state = &runState{}
	retry.view = nil
	retry.Log = log.New(log.Options{Out: h.buf, Format: log.FormatLocal})
	retry.Sub = deploy.New(retry.Az, retry.Log)
	retry.Sub.Sleep = func(time.Duration) {}
	retry.Sub.PollEvery = time.Millisecond
	retry.Sub.OutputAttempts = 2
	retry.Sub.OutputDelay = 0
	retry.Sub.Start = func(ctx context.Context, cmd az.Command) (deploy.Process, error) {
		t.Fatalf("retry unexpectedly redeployed infrastructure: %v", cmd.Args)
		return nil, nil
	}
	h.events = &orderedEvents{}
	retry.Publisher = newEventPublisher(h.events, retry.Config.OutputsPath(), t, nil)
	retry.Validator = &recordingValidator{events: h.events}
	if code := ProvisionEnv(context.Background(), retry); code != 0 {
		t.Fatalf("retry code = %d\n%s", code, h.buf.String())
	}
	if h.events.count("publish:bff") != 1 || h.events.count("publish:web") != 1 || h.events.count("validate") != 1 {
		t.Fatalf("retry events = %v", h.events.all())
	}
	if h.events.index("identity:reconcile:2") > h.events.index("publish:bff") {
		t.Fatalf("retry published before reconciliation: %v", h.events.all())
	}
}

func TestCachedInfrastructureProvisioningRefreshesOutputsAndRunsReconciliation(t *testing.T) {
	h := newOrderedProvisionHarness(t, "https://web-first.azurestaticapps.net/", "bff-first.azurewebsites.net")
	h.writeIdentityOutputs(t, map[string]any{
		"environment": "dev", "baseName": "mw", "subscriptionId": "sub", "tenantId": "tenant",
		"apiClientId": "api", "spaClientId": "spa",
		"issuer": "https://tenant.ciamlogin.com/tenant/v2.0",
	})
	h.opts.ReconcileIdentity = true
	reconciledOrigins := []string{}
	h.opts.IdentityReconciler = func(_ context.Context, _ config.Config, _ *log.Logger, action IdentityAction) int {
		reconciledOrigins = append(reconciledOrigins, action.WebOrigin)
		h.events.add("identity:reconcile")
		return 0
	}
	h.opts.Publisher = newEventPublisher(h.events, h.opts.Config.OutputsPath(), t, nil)
	h.opts.SkipVerify = true
	if code := ProvisionEnv(context.Background(), h.opts); code != 0 {
		t.Fatalf("initial code = %d\n%s", code, h.buf.String())
	}
	if len(h.deploymentArgs()) != 1 {
		t.Fatalf("initial functions deployments = %d", len(h.deploymentArgs()))
	}

	// Second run has a cache hit; the cached deployment now reports a changed
	// SWA hostname, so refresh + reconciliation must still run without redeploy.
	h.webURL = "https://web-second.azurestaticapps.net/"
	h.fqdn = "bff-second.azurewebsites.net"
	h.events = &orderedEvents{}
	retry := h.opts
	retry.state = &runState{}
	retry.view = nil
	retry.Log = log.New(log.Options{Out: h.buf, Format: log.FormatLocal})
	retry.Sub = deploy.New(retry.Az, retry.Log)
	retry.Sub.Sleep = func(time.Duration) {}
	retry.Sub.PollEvery = time.Millisecond
	retry.Sub.OutputAttempts = 2
	retry.Sub.OutputDelay = 0
	retry.Sub.Start = func(ctx context.Context, cmd az.Command) (deploy.Process, error) {
		t.Fatalf("cache hit unexpectedly redeployed infrastructure: %v", cmd.Args)
		return nil, nil
	}
	retry.Publisher = newEventPublisher(h.events, retry.Config.OutputsPath(), t, nil)
	if code := ProvisionEnv(context.Background(), retry); code != 0 {
		t.Fatalf("cached code = %d\n%s", code, h.buf.String())
	}
	if len(reconciledOrigins) != 2 || reconciledOrigins[1] != "https://web-second.azurestaticapps.net" {
		t.Fatalf("reconcile origins = %v", reconciledOrigins)
	}
	outputs, err := config.LoadOutputs(retry.Config.OutputsPath())
	if err != nil {
		t.Fatal(err)
	}
	if outputs.GetString("functions.webAppUrl") != "https://web-second.azurestaticapps.net/" {
		t.Fatalf("cache hit did not refresh outputs: %q", outputs.GetString("functions.webAppUrl"))
	}
	cors := outputs.GetString("functions.corsAllowedOrigins")
	if strings.Contains(cors, "web-first.azurestaticapps.net") || !strings.Contains(cors, "web-second.azurestaticapps.net") {
		t.Fatalf("cached CORS = %q", cors)
	}
	h.settingsMu.Lock()
	appCORS := h.settings["CORS_ALLOWED_ORIGINS"]
	h.settingsMu.Unlock()
	if !strings.Contains(appCORS, "web-second.azurestaticapps.net") {
		t.Fatalf("runtime settings not reconciled on cache hit: %q", appCORS)
	}
	if h.events.count("publish:web") != 1 {
		t.Fatalf("cache hit did not publish: %v", h.events.all())
	}
}

func TestProvisionIdentityFlagsRequireExplicitAuthorizationAndRemainReadOnlySafe(t *testing.T) {
	t.Run("bootstrap requires admin consent and reconcile before web publish", func(t *testing.T) {
		h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
		bootstrapCalls := 0
		h.opts.BootstrapIdentity = true
		h.opts.ReconcileIdentity = true
		h.opts.IdentityBootstrapper = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
			bootstrapCalls++
			return 0
		}
		h.opts.IdentityReconciler = func(context.Context, config.Config, *log.Logger, IdentityAction) int { return 0 }
		if code := ProvisionAll(context.Background(), h.opts); code != 1 {
			t.Fatalf("bootstrap without admin consent code = %d, want 1", code)
		}
		if bootstrapCalls != 0 || h.events.count("deploy:") != 0 {
			t.Fatalf("unauthorized bootstrap ran: calls=%d events=%v", bootstrapCalls, h.events.all())
		}
		h.opts.AdminConsent = true
		h.opts.ReconcileIdentity = false
		h.buf.Reset()
		if code := ProvisionAll(context.Background(), h.opts); code != 1 {
			t.Fatalf("bootstrap without reconcile code = %d, want 1", code)
		}
		if bootstrapCalls != 0 || h.events.count("deploy:") != 0 {
			t.Fatalf("incomplete bootstrap flags ran: calls=%d events=%v", bootstrapCalls, h.events.all())
		}
	})

	t.Run("dry-run bootstrap and reconcile never invoke identity mutations", func(t *testing.T) {
		h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
		h.opts.Log.SetDryRun(true)
		h.opts.BicepOnly = true
		h.opts.SkipVerify = true
		bootstrapCalls, reconcileCalls := 0, 0
		h.opts.BootstrapIdentity = true
		h.opts.AdminConsent = true
		h.opts.ReconcileIdentity = true
		h.opts.IdentityBootstrapper = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
			bootstrapCalls++
			return 0
		}
		h.opts.IdentityReconciler = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
			reconcileCalls++
			return 0
		}
		if code := ProvisionEnv(context.Background(), h.opts); code != 1 {
			t.Fatalf("dry-run bootstrap code = %d, want 1", code)
		}
		if bootstrapCalls != 0 || reconcileCalls != 0 || h.events.count("deploy:") != 0 {
			t.Fatalf("dry-run identity flags mutated: bootstrap=%d reconcile=%d events=%v",
				bootstrapCalls, reconcileCalls, h.events.all())
		}
	})

	t.Run("partial and bicep-only flows make no identity calls", func(t *testing.T) {
		for _, tc := range []struct {
			name   string
			mutate func(*Options)
		}{
			{name: "databases only", mutate: func(o *Options) { o.DeploymentMode = "databases"; o.Only = "databases"; o.SkipVerify = true }},
			{name: "bicep only", mutate: func(o *Options) { o.BicepOnly = true }},
		} {
			t.Run(tc.name, func(t *testing.T) {
				h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
				bootstrapCalls, reconcileCalls := 0, 0
				h.opts.BootstrapIdentity = false
				h.opts.ReconcileIdentity = true
				h.opts.IdentityBootstrapper = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
					bootstrapCalls++
					return 0
				}
				h.opts.IdentityReconciler = func(context.Context, config.Config, *log.Logger, IdentityAction) int {
					reconcileCalls++
					return 0
				}
				tc.mutate(&h.opts)
				t.Setenv("ENTRA_EXTERNAL_ID_ISSUER", "")
				t.Setenv("ENTRA_API_CLIENT_ID", "")
				t.Setenv("ENTRA_SPA_CLIENT_ID", "")
				if code := ProvisionEnv(context.Background(), h.opts); code != 0 {
					t.Fatalf("code = %d\n%s", code, h.buf.String())
				}
				if bootstrapCalls != 0 || reconcileCalls != 0 {
					t.Fatalf("partial run called identity bootstrap=%d reconcile=%d", bootstrapCalls, reconcileCalls)
				}
			})
		}
	})
}

func TestDesiredCORSOriginsRejectsWildcardsAndPreservesExplicitOrigins(t *testing.T) {
	opts := Options{}
	env := map[string]string{"CORS_ALLOWED_ORIGINS": "https://custom.example,https://old.azurestaticapps.net"}
	opts.Lookup = func(name string) string { return env[name] }
	outputs := &config.Outputs{Functions: map[string]any{"webAppUrl": "https://current.azurestaticapps.net/"}}
	origins, err := opts.desiredCORSOrigins(outputs, "")
	if err != nil {
		t.Fatal(err)
	}
	joined := strings.Join(origins, ",")
	for _, want := range []string{"https://custom.example", "https://old.azurestaticapps.net", "https://current.azurestaticapps.net"} {
		if !strings.Contains(joined, want) {
			t.Errorf("origins %q missing explicitly approved/current %q", joined, want)
		}
	}
	for _, bad := range []string{"*", "https://*.example", "http://remote.example", "https://example/path"} {
		env["CORS_ALLOWED_ORIGINS"] = bad
		if _, err := opts.desiredCORSOrigins(outputs, ""); err == nil {
			t.Errorf("invalid CORS origin %q accepted", bad)
		}
	}
	if _, err := parseVerifiedWebOrigin("http://web.example"); err == nil {
		t.Fatal("insecure SWA origin accepted")
	}
	if _, err := parseVerifiedAPIFQDN("bff.example/path"); err == nil {
		t.Fatal("invalid API hostname accepted")
	}
	if _, err := parseVerifiedAPIFQDN("bff-mw-dev"); err != nil {
		t.Fatalf("valid API hostname rejected: %v", err)
	}
	emptyOpts := Options{Lookup: func(string) string { return "" }}
	if _, err := emptyOpts.explicitCORSOrigins(); err != nil {
		t.Fatal(err)
	}
}

func TestRuntimeReconciliationConfiguresPlatformAndStorageCORS(t *testing.T) {
	h := newOrderedProvisionHarness(t, "https://web-mw-dev.azurestaticapps.net/", "bff-mw-dev.azurewebsites.net")
	t.Setenv("CORS_ALLOWED_ORIGINS", "https://custom.example,http://localhost:4200")
	outputs := &config.Outputs{
		Foundation: map[string]any{"storageAccountName": "stmwdev"},
		Functions:  map[string]any{"webAppUrl": "https://web-mw-dev.azurestaticapps.net/"},
		BFF: map[string]any{
			"functionAppName": "bff-mw-dev",
			"functionAppFqdn": "bff-mw-dev.azurewebsites.net",
		},
		Identity: map[string]any{
			"environment": "dev", "baseName": "mw", "subscriptionId": "sub",
			"tenantId": "tenant", "apiClientId": "api", "spaClientId": "spa",
			"issuer": "https://tenant.ciamlogin.com/tenant/v2.0",
		},
	}
	outputs.SetProvenance(h.opts.Config)
	if err := outputs.Save(h.opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	h.platformCORS = []string{"https://web-old.azurestaticapps.net", "https://custom.example"}
	h.platformCORSCreds = false
	h.storageCORS = []storageCORSRule{{AllowedOrigins: []string{"https://web-old.azurestaticapps.net"}}}
	wantOrigins := []string{
		"https://custom.example",
		"http://localhost:4200",
		"https://web-mw-dev.azurestaticapps.net",
	}
	if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 0 {
		t.Fatalf("code = %d\n%s", code, h.buf.String())
	}
	h.settingsMu.Lock()
	platform := append([]string{}, h.platformCORS...)
	creds := h.platformCORSCreds
	storageRules := append([]storageCORSRule{}, h.storageCORS...)
	h.settingsMu.Unlock()
	if !creds {
		t.Fatal("platform CORS credentials were not enabled")
	}
	if !stringSetEqual(platform, wantOrigins) {
		t.Fatalf("platform CORS = %v, want %v", platform, wantOrigins)
	}
	for _, event := range []string{"platformcors:credentials", "platformcors:add", "platformcors:remove", "storagecors:clear", "storagecors:add"} {
		if h.events.count(event) != 1 {
			t.Errorf("event %s count = %d, want 1 (events=%v)", event, h.events.count(event), h.events.all())
		}
	}
	if len(storageRules) != 1 {
		t.Fatalf("storage CORS rules = %#v", storageRules)
	}
	rule := storageRules[0]
	if !stringSetEqual(rule.AllowedOrigins, wantOrigins) ||
		!stringSetEqual(rule.AllowedMethods, []string{"GET", "HEAD", "OPTIONS"}) ||
		!stringSetEqual(rule.AllowedHeaders, []string{"Content-Type", "Authorization", "Range"}) ||
		len(rule.ExposedHeaders) != 0 || rule.MaxAgeInSeconds != 600 {
		t.Fatalf("storage CORS rule = %#v", rule)
	}

	h.events = &orderedEvents{}
	if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 0 {
		t.Fatalf("idempotent code = %d\n%s", code, h.buf.String())
	}
	for _, event := range []string{"platformcors:credentials", "platformcors:add", "platformcors:remove", "storagecors:clear", "storagecors:add"} {
		if h.events.count(event) != 0 {
			t.Errorf("idempotent retry repeated %s: %v", event, h.events.all())
		}
	}
}

func TestRuntimeReconciliationFailsClosedOnCORSErrors(t *testing.T) {
	tests := []struct {
		name    string
		command string
		result  az.Result
		want    string
	}{
		{name: "platform show failure", command: "functionapp cors show", result: az.Result{ExitCode: 1, Stderr: "denied"}, want: "could not read BFF platform CORS"},
		{name: "platform show malformed", command: "functionapp cors show", result: az.Result{Stdout: "{bad"}, want: "parse BFF platform CORS"},
		{name: "platform credentials failure", command: "functionapp cors credentials", result: az.Result{ExitCode: 1, Stderr: "denied"}, want: "could not enable BFF platform CORS credentials"},
		{name: "platform add failure", command: "functionapp cors add", result: az.Result{ExitCode: 1, Stderr: "denied"}, want: "could not add BFF platform CORS origins"},
		{name: "platform remove failure", command: "functionapp cors remove", result: az.Result{ExitCode: 1, Stderr: "denied"}, want: "could not remove obsolete BFF platform CORS origins"},
		{name: "storage list failure", command: "cors-rule list", result: az.Result{ExitCode: 1, Stderr: "denied"}, want: "could not read storage blob CORS rules"},
		{name: "storage list malformed", command: "cors-rule list", result: az.Result{Stdout: "{bad"}, want: "parse storage blob CORS rules"},
		{name: "storage clear failure", command: "cors-rule clear", result: az.Result{ExitCode: 1, Stderr: "denied"}, want: "could not clear storage blob CORS rules"},
		{name: "storage add failure", command: "cors-rule add", result: az.Result{ExitCode: 1, Stderr: "denied"}, want: "could not add storage blob CORS rule"},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			h := newOrderedProvisionHarness(t, "https://web-mw-dev.azurestaticapps.net/", "bff-mw-dev.azurewebsites.net")
			outputs := &config.Outputs{
				Foundation: map[string]any{"storageAccountName": "stmwdev"},
				Functions:  map[string]any{"webAppUrl": "https://web-mw-dev.azurestaticapps.net/"},
				BFF:        map[string]any{"functionAppName": "bff-mw-dev", "functionAppFqdn": "bff-mw-dev.azurewebsites.net"},
			}
			outputs.SetProvenance(h.opts.Config)
			if err := outputs.Save(h.opts.Config.OutputsPath()); err != nil {
				t.Fatal(err)
			}
			h.platformCORS = []string{"https://web-old.azurestaticapps.net"}
			h.opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), tc.command) {
					return tc.result
				}
				return h.azHandler(cmd)
			}}
			if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 1 {
				t.Fatalf("code = %d, want 1\n%s", code, h.buf.String())
			}
			if !strings.Contains(h.buf.String(), tc.want) {
				t.Fatalf("output missing %q: %s", tc.want, h.buf.String())
			}
		})
	}
}

func TestRuntimeReconciliationRejectsMissingOrFailedVerifiedConfiguration(t *testing.T) {
	t.Run("missing verified SWA URL", func(t *testing.T) {
		h := newOrderedProvisionHarness(t, "", "bff-mw-dev.azurewebsites.net")
		if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.buf.String(), "functions.webAppUrl") {
			t.Fatalf("output = %s", h.buf.String())
		}
	})
	t.Run("missing verified BFF FQDN", func(t *testing.T) {
		h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
		outputs := &config.Outputs{
			Functions: map[string]any{"webAppUrl": "https://web.example/"},
			BFF:       map[string]any{"functionAppName": "bff-mw-dev"},
		}
		outputs.SetProvenance(h.opts.Config)
		if err := outputs.Save(h.opts.Config.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.buf.String(), "bff.functionAppFqdn") {
			t.Fatalf("output = %s", h.buf.String())
		}
	})
	t.Run("invalid explicit CORS rejected", func(t *testing.T) {
		h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
		seedOutputsForRuntimeTest(t, h)
		env := map[string]string{"CORS_ALLOWED_ORIGINS": "*"}
		h.opts.Lookup = func(name string) string { return env[name] }
		if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.buf.String(), "wildcards") {
			t.Fatalf("output = %s", h.buf.String())
		}
	})
	t.Run("appsettings failures stop reconciliation", func(t *testing.T) {
		for _, tc := range []struct {
			name    string
			handler func(az.Command) az.Result
			want    string
		}{
			{
				name: "list failure",
				handler: func(cmd az.Command) az.Result {
					if strings.Contains(strings.Join(cmd.Args, " "), "appsettings list") {
						return az.Result{ExitCode: 1, Stderr: "denied"}
					}
					return az.Result{}
				},
				want: "could not read BFF app settings",
			},
			{
				name: "malformed list",
				handler: func(cmd az.Command) az.Result {
					if strings.Contains(strings.Join(cmd.Args, " "), "appsettings list") {
						return az.Result{Stdout: "{bad"}
					}
					return az.Result{}
				},
				want: "parse BFF app settings",
			},
			{
				name: "set failure",
				handler: func(cmd az.Command) az.Result {
					if strings.Contains(strings.Join(cmd.Args, " "), "appsettings set") {
						return az.Result{ExitCode: 1, Stderr: "denied"}
					}
					return az.Result{}
				},
				want: "could not update BFF runtime settings",
			},
		} {
			t.Run(tc.name, func(t *testing.T) {
				h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
				seedOutputsForRuntimeTest(t, h)
				h.opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
					if strings.Contains(strings.Join(cmd.Args, " "), "functionapp config appsettings") {
						return tc.handler(cmd)
					}
					return h.azHandler(cmd)
				}}
				if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 1 {
					t.Fatalf("code = %d, want 1", code)
				}
				if !strings.Contains(h.buf.String(), tc.want) {
					t.Fatalf("output missing %q: %s", tc.want, h.buf.String())
				}
			})
		}
	})
	t.Run("missing reconciler fails closed", func(t *testing.T) {
		h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
		seedOutputsForRuntimeTest(t, h)
		h.opts.ReconcileIdentity = true
		if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.buf.String(), "no reconciler") {
			t.Fatalf("output = %s", h.buf.String())
		}
	})
	t.Run("explicit MCP URL and read-only modes", func(t *testing.T) {
		h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
		env := map[string]string{"MCP_RESOURCE_URL": "https://mcp.example/api/mcp/"}
		h.opts.Lookup = func(name string) string { return env[name] }
		if got := h.opts.desiredMCPResourceURL(&config.Outputs{}, ""); got != "https://mcp.example/api/mcp" {
			t.Fatalf("explicit MCP URL = %q", got)
		}
		h.opts.BicepOnly = true
		if code := h.opts.reconcileRuntimeAfterInfrastructure(context.Background()); code != 0 {
			t.Fatalf("bicep-only code = %d", code)
		}
		if h.events.count("appsettings:set") != 0 {
			t.Fatalf("bicep-only reconciled runtime settings")
		}
	})
}

func seedOutputsForRuntimeTest(t *testing.T, h *orderedProvisionHarness) {
	t.Helper()
	outputs := &config.Outputs{
		Functions: map[string]any{"webAppUrl": "https://web.example/"},
		BFF: map[string]any{
			"functionAppName": "bff-mw-dev",
			"functionAppFqdn": "bff.example",
		},
		Identity: map[string]any{
			"environment": "dev", "baseName": "mw", "subscriptionId": "sub",
			"tenantId": "tenant", "apiClientId": "api", "spaClientId": "spa",
			"issuer": "https://tenant.ciamlogin.com/tenant/v2.0",
		},
	}
	outputs.SetProvenance(h.opts.Config)
	if err := outputs.Save(h.opts.Config.OutputsPath()); err != nil {
		t.Fatal(err)
	}
}

func TestValidateEnvArgsIdentityFlagBranches(t *testing.T) {
	tests := []struct {
		name   string
		mutate func(*Options)
		want   int
	}{
		{name: "invalid action", mutate: func(o *Options) { o.Action = "delete" }, want: 1},
		{name: "invalid mode", mutate: func(o *Options) { o.DeploymentMode = "bogus" }, want: 1},
		{name: "bicep what-if", mutate: func(o *Options) { o.Action = "what-if"; o.BicepOnly = true }, want: 1},
		{name: "invalid only", mutate: func(o *Options) { o.Only = "bogus" }, want: 1},
		{name: "admin consent without bootstrap", mutate: func(o *Options) { o.AdminConsent = true }, want: 1},
		{name: "rotate without bootstrap", mutate: func(o *Options) { o.RotateOperatorCertificate = true }, want: 1},
		{name: "bootstrap without admin consent", mutate: func(o *Options) { o.BootstrapIdentity = true }, want: 1},
		{name: "bootstrap without reconcile", mutate: func(o *Options) {
			o.BootstrapIdentity = true
			o.AdminConsent = true
		}, want: 1},
		{name: "bootstrap with only", mutate: func(o *Options) {
			o.BootstrapIdentity = true
			o.AdminConsent = true
			o.ReconcileIdentity = true
			o.Only = "functions"
		}, want: 1},
		{name: "valid bootstrap flags", mutate: func(o *Options) {
			o.BootstrapIdentity = true
			o.AdminConsent = true
			o.ReconcileIdentity = true
		}, want: 0},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
			tt.mutate(&h.opts)
			if code := validateEnvArgs(h.opts); code != tt.want {
				t.Fatalf("code = %d, want %d\n%s", code, tt.want, h.buf.String())
			}
		})
	}
	// Dry-run logger rejects bootstrap.
	h := newOrderedProvisionHarness(t, "https://web.example/", "bff.example")
	h.opts.Log.SetDryRun(true)
	h.opts.BootstrapIdentity = true
	h.opts.AdminConsent = true
	h.opts.ReconcileIdentity = true
	if code := validateEnvArgs(h.opts); code != 1 {
		t.Fatalf("dry-run bootstrap validation code = %d, want 1", code)
	}
}
