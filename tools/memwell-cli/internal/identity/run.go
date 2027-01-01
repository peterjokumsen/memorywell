package identity

import (
	"context"
	"encoding/json"
	"fmt"
	"net/url"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
)

// Run dispatches an identity subcommand and returns the process exit code.
func Run(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Command = strings.ToLower(strings.TrimSpace(opts.Command))
	switch opts.Command {
	case CommandBootstrap, CommandReconcile, CommandStatus:
	default:
		opts.Log.Error("Unknown identity command: " + opts.Command + " (expected bootstrap, reconcile or status)")
		return 2
	}
	opts.Log.InitCommandLog("identity-" + opts.Command)
	if err := opts.Config.Validate(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	switch opts.Command {
	case CommandBootstrap:
		return runBootstrap(ctx, opts)
	case CommandReconcile:
		return runReconcile(ctx, opts)
	default:
		return runStatus(ctx, opts)
	}
}

func requireOwnerAuthorization(opts Options, requireConsent bool) error {
	if opts.DryRun {
		return nil
	}
	if !opts.Authorize {
		return fmt.Errorf("identity %s performs privileged Microsoft Graph mutations; review the dry-run plan and pass --authorize explicitly", opts.Command)
	}
	if requireConsent && !opts.AdminConsent {
		return fmt.Errorf("administrator consent is a privileged change; pass --admin-consent explicitly together with --authorize")
	}
	return nil
}

func runBootstrap(ctx context.Context, opts Options) int {
	if err := requireOwnerAuthorization(opts, true); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	state, err := loadIdentityState(opts)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	setActiveSubscription(ctx, opts)
	token, operatorUpdates, err := acquireBootstrapToken(ctx, opts, state)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	graph := &graphClient{
		HTTP: opts.httpClient(), Token: token, Tenant: state.tenantID, DryRun: opts.DryRun, Log: opts.Log,
	}
	opts.Log.Step("Discovering External ID OIDC metadata for tenant " + state.tenantID)
	metadata, discoveryURL, err := discoverOIDC(ctx, graph, opts, state.tenantID)
	if err != nil {
		return failGraphStep(opts, graph, err)
	}
	opts.Log.Success("Discovered issuer " + metadata.Issuer)

	opts.Log.Step("Verifying email one-time passcode identity provider...")
	providerID, err := ensureEmailOTPProvider(ctx, graph)
	if err != nil {
		return failGraphStep(opts, graph, err)
	}
	if err := preflightGraphReads(ctx, graph); err != nil {
		return failGraphStep(opts, graph, err)
	}
	if err := validateConfiguredApplications(ctx, graph, opts, state); err != nil {
		return failGraphStep(opts, graph, err)
	}

	apiReg, err := ensureAPIApplication(ctx, graph, opts, state)
	if err != nil {
		return failGraphStep(opts, graph, err)
	}
	apiSPID, err := ensureServicePrincipal(ctx, graph, opts, apiReg.ClientID, "API application", state.lookupString("apiServicePrincipalId"))
	if err != nil {
		return failGraphStep(opts, graph, err)
	}
	spaReg, err := ensureSPAApplication(ctx, graph, opts, state, apiReg)
	if err != nil {
		return failGraphStep(opts, graph, err)
	}
	spaSPID, err := ensureServicePrincipal(ctx, graph, opts, spaReg.ClientID, "SPA application", state.lookupString("spaServicePrincipalId"))
	if err != nil {
		return failGraphStep(opts, graph, err)
	}
	if err := ensureAdminConsent(ctx, graph, opts, spaSPID, apiSPID); err != nil {
		return failGraphStep(opts, graph, err)
	}
	userFlowID, err := ensureUserFlow(ctx, graph, opts, state, spaReg.ClientID, providerID)
	if err != nil {
		return failGraphStep(opts, graph, err)
	}
	resources := bootstrapResources{
		metadata: metadata, discoveryURL: discoveryURL, providerID: providerID,
		api: apiReg, spa: spaReg, apiSPID: apiSPID, spaSPID: spaSPID, userFlowID: userFlowID,
	}
	updates := bootstrapIdentityUpdates(opts, state, resources)
	for key, value := range operatorUpdates {
		updates[key] = value
	}
	if !opts.DryRun {
		state.updateIdentity(updates)
		if err := state.saveOutputs(opts.Config); err != nil {
			opts.Log.Error("could not save identity configuration: " + err.Error())
			return 1
		}
		opts.Log.Success("Saved identity configuration to " + state.outputsPath)
	} else {
		opts.Log.Info("Dry-run: would save non-secret identity configuration to " + state.outputsPath)
		opts.Log.Success("Dry run complete; no Microsoft Graph resources or local outputs were changed.")
		return 0
	}
	opts.Log.Success(fmt.Sprintf("Identity bootstrap complete for %s: API client %s, SPA client %s, user flow %s.",
		opts.Config.Environment, apiReg.ClientID, spaReg.ClientID, userFlowID))
	return 0
}

func failGraphStep(opts Options, graph *graphClient, err error) int {
	opts.Log.Error(err.Error())
	if graph == nil {
		return 1
	}
	if graph.mutationCount() > 0 {
		opts.Log.Warn(fmt.Sprintf("Partial Microsoft Graph changes were applied (%d successful write(s)); re-run the same command to reconcile them idempotently.", graph.mutationCount()))
	} else {
		opts.Log.Info("No partial changes were applied.")
	}
	return 1
}

type bootstrapResources struct {
	metadata     oidcMetadata
	discoveryURL string
	providerID   string
	api          *apiRegistration
	spa          *spaRegistration
	apiSPID      string
	spaSPID      string
	userFlowID   string
}

func bootstrapIdentityUpdates(opts Options, state *identityState, resources bootstrapResources) map[string]any {
	apiReg, spaReg, metadata := resources.api, resources.spa, resources.metadata
	scopeValues := make([]string, 0, len(apiReg.Scopes))
	for _, scope := range apiReg.Scopes {
		if scope.Value != "" && scope.Value != browserScopeValue {
			scopeValues = append(scopeValues, scope.Value)
		}
	}
	updates := map[string]any{
		"tenantId":                state.tenantID,
		"apiClientId":             apiReg.ClientID,
		"apiAppObjectId":          apiReg.ObjectID,
		"apiServicePrincipalId":   resources.apiSPID,
		"spaClientId":             spaReg.ClientID,
		"spaAppObjectId":          spaReg.ObjectID,
		"spaServicePrincipalId":   resources.spaSPID,
		"issuer":                  metadata.Issuer,
		"discoveryUrl":            resources.discoveryURL,
		"jwksUri":                 metadata.JWKSURI,
		"userFlowId":              resources.userFlowID,
		"emailOtpProviderId":      resources.providerID,
		"scopes":                  scopeValues,
		"environment":             opts.Config.Environment,
		"baseName":                opts.Config.BaseName,
		"subscriptionId":          opts.Config.SubscriptionID,
		"mcpAuthorizationServers": metadata.Issuer,
	}
	if state.webOrigin != "" {
		updates["webOrigin"] = state.webOrigin
		updates["redirectUris"] = spaReg.RedirectURIs
		updates["logoutUrl"] = spaReg.LogoutURL
		updates["managedRedirectUris"] = spaReg.ManagedRedirects
		updates["managedLogoutUrl"] = spaReg.ManagedLogout
	}
	if existing := strings.TrimSpace(state.lookupString("mcpResourceUrl")); existing != "" {
		updates["mcpResourceUrl"] = existing
	}
	if value := resolvedMcpResourceURL(opts, state); value != "" {
		updates["mcpResourceUrl"] = value
	}
	return updates
}

func resolvedMcpResourceURL(opts Options, state *identityState) string {
	if explicit := strings.TrimSpace(opts.lookup("MCP_RESOURCE_URL")); explicit != "" {
		return strings.TrimRight(explicit, "/")
	}
	if state == nil || state.outputs == nil {
		return ""
	}
	if fqdn := strings.TrimSpace(state.outputs.GetString("bff.functionAppFqdn")); fqdn != "" {
		return "https://" + strings.Trim(fqdn, "/") + "/api/mcp"
	}
	return ""
}

func runReconcile(ctx context.Context, opts Options) int {
	if err := requireOwnerAuthorization(opts, false); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	state, err := loadIdentityState(opts)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if state.spaClientID == "" {
		opts.Log.Error("ENTRA_SPA_CLIENT_ID is not configured; run identity bootstrap first")
		return 1
	}
	if state.webOrigin == "" {
		opts.Log.Error("web origin is required for reconciliation; provision the Static Web App or set MEMORYWELL_WEB_ORIGIN/--web-origin")
		return 1
	}
	setActiveSubscription(ctx, opts)
	token, err := acquireReconcileToken(ctx, opts, state)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	graph := &graphClient{
		HTTP: opts.httpClient(), Token: token, Tenant: state.tenantID, DryRun: opts.DryRun, Log: opts.Log,
	}
	app, err := getApplicationByAppID(ctx, graph, state.spaClientID)
	if err != nil {
		return failGraphStep(opts, graph, graphActionError("read SPA application", err))
	}
	if app == nil {
		opts.Log.Error("configured ENTRA_SPA_CLIENT_ID " + state.spaClientID + " was not found in tenant " + state.tenantID + "; refusing to create a replacement")
		return 1
	}
	if err := validateRecordedAppObjectID(app, state, "spaAppObjectId", "SPA application"); err != nil {
		return failGraphStep(opts, graph, err)
	}
	if err := validateApplicationOwnership(app, opts, appRoleSPA, state.spaFromState,
		"configured SPA application is untagged and has no recorded MemoryWell ownership for this environment"); err != nil {
		return failGraphStep(opts, graph, err)
	}
	result, err := reconcileSPAURLs(ctx, graph, opts, state, app)
	if err != nil {
		return failGraphStep(opts, graph, graphActionError("reconcile SPA redirect and logout URLs", err))
	}
	updates := map[string]any{
		"webOrigin":           state.webOrigin,
		"redirectUris":        result.RedirectURIs,
		"logoutUrl":           result.LogoutURL,
		"managedRedirectUris": result.ManagedRedirects,
		"managedLogoutUrl":    result.ManagedLogout,
	}
	if value := resolvedMcpResourceURL(opts, state); value != "" {
		updates["mcpResourceUrl"] = value
	}
	if !opts.DryRun {
		state.updateIdentity(updates)
		if err := state.saveOutputs(opts.Config); err != nil {
			opts.Log.Error("could not save identity configuration: " + err.Error())
			return 1
		}
	}
	if opts.DryRun {
		opts.Log.Success("Dry run complete; no Microsoft Graph resources or local outputs were changed.")
		return 0
	}
	opts.Log.Success("SPA redirect and logout URLs reconciled for " + state.webOrigin + ".")
	return 0
}

func reconcileSPAURLs(ctx context.Context, graph *graphClient, opts Options, state *identityState, existing *application) (*spaRegistration, error) {
	existingRedirects := existingSPARedirects(existing)
	existingLogout := existingSPALogout(existing)
	redirects, managedRedirects := reconcileSPARedirectURIs(existingRedirects, state, opts)
	desiredLogout := logoutTarget(state.webOrigin)
	previousLogout := strings.TrimSpace(state.lookupString("managedLogoutUrl"))
	logout, managedLogout := reconcileSPALogout(existingLogout, state, desiredLogout, opts)
	update := map[string]any{}
	if !stringSlicesEqual(existingRedirects, redirects) {
		update["spa"] = spaApplication{RedirectURIs: redirects}
	}
	if existingLogout != logout {
		update["web"] = map[string]any{"logoutUrl": logout}
		opts.Log.Info("Reconciling SPA logout URL to " + logout)
	} else if previousLogout != "" && existingLogout == desiredLogout {
		managedLogout = desiredLogout
	}
	if !ownershipTagsMatch(existing.Tags, opts, appRoleSPA) {
		update["tags"] = mergeOwnershipTags(existing.Tags, desiredAppTags(opts, appRoleSPA))
	}
	if len(update) > 0 && graph.DryRun {
		opts.Log.Info("Dry-run: would update SPA redirect/logout URLs.")
	} else if len(update) > 0 {
		if err := graph.patch(ctx, "/applications/"+url.PathEscape(existing.ID), update); err != nil {
			return nil, err
		}
		opts.Log.Success("Updated SPA redirect and logout URLs")
	} else {
		opts.Log.Info("SPA redirect and logout URLs are already reconciled (idempotent).")
	}
	return &spaRegistration{
		ObjectID:         existing.ID,
		ClientID:         existing.AppID,
		RedirectURIs:     redirects,
		LogoutURL:        logout,
		ManagedLogout:    managedLogout,
		ManagedRedirects: managedRedirects,
	}, nil
}

// setActiveSubscription applies SUBSCRIPTION_ID from .env to the Azure CLI
// context before Graph-backed operations. Dry-runs stay read-only and status
// performs no Azure calls.
func setActiveSubscription(ctx context.Context, opts Options) {
	if opts.DryRun || opts.Az == nil {
		return
	}
	subscription := strings.TrimSpace(opts.Config.SubscriptionID)
	if subscription == "" {
		return
	}
	result := opts.Az.Capture(ctx, az.AZ("account", "set", "--subscription", subscription), false)
	if result.ExitCode != 0 {
		opts.Log.Warn("Could not set active Azure subscription " + subscription + "; continuing with tenant-scoped Microsoft Graph authentication.")
	}
}

func runStatus(_ context.Context, opts Options) int {
	state, err := loadIdentityState(opts)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	report := map[string]any{
		"environment": opts.Config.Environment,
		"baseName":    opts.Config.BaseName,
		"tenantId":    state.tenantID,
		"apiClientId": state.apiClientID,
		"spaClientId": state.spaClientID,
		"webOrigin":   state.webOrigin,
		"configured":  state.tenantID != "" && state.spaClientID != "",
		"outputsPath": state.outputsPath,
	}
	for _, key := range []string{"issuer", "discoveryUrl", "jwksUri", "userFlowId", "emailOtpProviderId", "managedRedirectUris", "managedLogoutUrl", "operatorClientId"} {
		if value, ok := state.previousState[key]; ok {
			report[key] = value
		}
	}
	if opts.JSON {
		encoded, _ := json.MarshalIndent(report, "", "  ")
		fmt.Fprintln(opts.Log.Data(), string(encoded))
		return 0
	}
	opts.Log.Info("Identity environment: " + opts.Config.Environment)
	opts.Log.Info("Tenant ID: " + state.tenantID)
	opts.Log.Info("API client ID: " + state.apiClientID)
	opts.Log.Info("SPA client ID: " + state.spaClientID)
	opts.Log.Info("Issuer: " + state.lookupString("issuer"))
	opts.Log.Info("User flow ID: " + state.lookupString("userFlowId"))
	return 0
}
