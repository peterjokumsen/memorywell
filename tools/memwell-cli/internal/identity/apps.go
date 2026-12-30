package identity

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"sort"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
)

const (
	dryRunPlaceholderID = "dry-run-placeholder"
	apiScopeType        = "User"
	browserScopeValue   = "access_as_user"
	accessTokenVersion2 = 2
)

type scopeSpec struct {
	Value       string
	DisplayName string
	Description string
}

var managedScopes = []scopeSpec{
	{
		Value:       browserScopeValue,
		DisplayName: "Access MemoryWell as the signed-in user",
		Description: "Allows the MemoryWell browser application to call the MemoryWell API as the signed-in user.",
	},
	{
		Value:       "memory.read",
		DisplayName: "Read MemoryWell memories",
		Description: "Allows the app to read memories visible to the signed-in user in granted chronicles.",
	},
	{
		Value:       "memory.write",
		DisplayName: "Write MemoryWell memories",
		Description: "Allows the app to create and update memories in granted chronicles.",
	},
	{
		Value:       "media.read",
		DisplayName: "Read MemoryWell media",
		Description: "Allows the app to read authorized private MemoryWell media.",
	},
	{
		Value:       "media.write",
		DisplayName: "Write MemoryWell media",
		Description: "Allows the app to attach uploaded media to mutable memories.",
	},
	{
		Value:       "transcript.write",
		DisplayName: "Submit MemoryWell transcripts",
		Description: "Allows the app to submit an optional transcript for an authorized audio memory.",
	},
}

type permissionScope struct {
	ID                      string `json:"id"`
	Value                   string `json:"value"`
	Type                    string `json:"type"`
	IsEnabled               bool   `json:"isEnabled"`
	AdminConsentDescription string `json:"adminConsentDescription"`
	AdminConsentDisplayName string `json:"adminConsentDisplayName"`
	UserConsentDescription  string `json:"userConsentDescription"`
	UserConsentDisplayName  string `json:"userConsentDisplayName"`
}

type apiApplication struct {
	OAuth2PermissionScopes      []permissionScope `json:"oauth2PermissionScopes,omitempty"`
	RequestedAccessTokenVersion *int              `json:"requestedAccessTokenVersion,omitempty"`
}

type spaApplication struct {
	RedirectURIs []string `json:"redirectUris,omitempty"`
}

type implicitGrantSettings struct {
	EnableAccessTokenIssuance bool `json:"enableAccessTokenIssuance"`
	EnableIDTokenIssuance     bool `json:"enableIdTokenIssuance"`
}

type webApplication struct {
	RedirectURIs          []string               `json:"redirectUris,omitempty"`
	LogoutURL             string                 `json:"logoutUrl,omitempty"`
	ImplicitGrantSettings *implicitGrantSettings `json:"implicitGrantSettings,omitempty"`
}

type resourceAccess struct {
	ID   string `json:"id"`
	Type string `json:"type"`
}

type requiredResourceAccess struct {
	ResourceAppID  string           `json:"resourceAppId"`
	ResourceAccess []resourceAccess `json:"resourceAccess"`
}

type application struct {
	ID                     string                   `json:"id"`
	AppID                  string                   `json:"appId"`
	DisplayName            string                   `json:"displayName"`
	SignInAudience         string                   `json:"signInAudience"`
	IdentifierURIs         []string                 `json:"identifierUris"`
	Tags                   []string                 `json:"tags"`
	API                    *apiApplication          `json:"api"`
	SPA                    *spaApplication          `json:"spa"`
	Web                    *webApplication          `json:"web"`
	RequiredResourceAccess []requiredResourceAccess `json:"requiredResourceAccess"`
}

type apiRegistration struct {
	ObjectID string
	ClientID string
	ScopeIDs map[string]string
	Scopes   []permissionScope
}

type spaRegistration struct {
	ObjectID         string
	ClientID         string
	RedirectURIs     []string
	LogoutURL        string
	ManagedLogout    string
	ManagedRedirects []string
}

func apiDisplayName(cfg Options) string {
	return "memorywell-" + cfg.Config.Environment + "-api"
}

func spaDisplayName(cfg Options) string {
	return "memorywell-" + cfg.Config.Environment + "-spa"
}

func userFlowDisplayName(cfg Options) string {
	return fmt.Sprintf("memorywell-%s-%s-email-otp", cfg.Config.BaseName, cfg.Config.Environment)
}

func applicationSelect() string {
	return "$select=id,appId,displayName,signInAudience,identifierUris,tags,api,spa,web,requiredResourceAccess"
}

func getApplicationByAppID(ctx context.Context, graph *graphClient, appID string) (*application, error) {
	var app application
	path := fmt.Sprintf("/applications(appId='%s')?%s", url.PathEscape(appID), applicationSelect())
	if err := graph.get(ctx, path, &app); err != nil {
		if isGraphNotFound(err) {
			return nil, nil
		}
		return nil, err
	}
	return &app, nil
}

func findApplicationsByDisplayName(ctx context.Context, graph *graphClient, name string) ([]application, error) {
	query := url.Values{}
	query.Set("$filter", "displayName eq '"+escapeOData(name)+"'")
	query.Set("$select", "id,appId,displayName,signInAudience,identifierUris,tags,api,spa,web,requiredResourceAccess")
	var apps []application
	if _, err := graph.list(ctx, "/applications?"+query.Encode(), &apps, "application"); err != nil {
		return nil, err
	}
	return apps, nil
}

func escapeOData(value string) string {
	return strings.ReplaceAll(value, "'", "''")
}

func isGraphNotFound(err error) bool {
	var graphErr *graphError
	return asGraphError(err, &graphErr) && graphErr.Status == http.StatusNotFound
}

func ensureAPIApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState) (*apiRegistration, error) {
	existing, err := locateAPIApplication(ctx, graph, opts, state)
	if err != nil {
		return nil, err
	}
	created := false
	var app application
	switch {
	case existing != nil:
		app = *existing
	default:
		created = true
		app = application{
			AppID:          dryRunPlaceholderID,
			DisplayName:    apiDisplayName(opts),
			SignInAudience: "AzureADMyOrg",
		}
	}
	desiredScopes, scopeIDs, err := reconcileScopes(app.AppID, app.API, opts)
	if err != nil {
		return nil, err
	}
	if created && graph.DryRun {
		opts.Log.Info("Dry-run: would create API application " + apiDisplayName(opts) + " (reusing configured API apps when present).")
	} else if created {
		createdApp, createErr := createApplication(ctx, graph, map[string]any{
			"displayName":    apiDisplayName(opts),
			"description":    "MemoryWell API (" + opts.Config.Environment + ")",
			"signInAudience": "AzureADMyOrg",
		})
		if createErr != nil {
			return nil, graphActionError("create API application", createErr)
		}
		app = *createdApp
		desiredScopes, scopeIDs, err = reconcileScopes(app.AppID, nil, opts)
		if err != nil {
			return nil, err
		}
	}
	identifierURI := "api://" + app.AppID
	update := map[string]any{}
	desiredIdentifiers := ensureStringMember(app.IdentifierURIs, identifierURI)
	if created || !stringSlicesEqual(app.IdentifierURIs, desiredIdentifiers) {
		if created {
			update["identifierUris"] = desiredIdentifiers
		} else if !containsString(app.IdentifierURIs, identifierURI) {
			update["identifierUris"] = desiredIdentifiers
		}
	}
	if app.SignInAudience != "AzureADMyOrg" {
		update["signInAudience"] = "AzureADMyOrg"
	}
	currentVersion := 0
	if app.API != nil && app.API.RequestedAccessTokenVersion != nil {
		currentVersion = *app.API.RequestedAccessTokenVersion
	}
	if app.API == nil || currentVersion != accessTokenVersion2 || !permissionScopesEqual(app.API.OAuth2PermissionScopes, desiredScopes) {
		version := accessTokenVersion2
		update["api"] = apiApplication{
			OAuth2PermissionScopes:      desiredScopes,
			RequestedAccessTokenVersion: &version,
		}
	}
	if len(update) > 0 {
		if !created || len(update) > 0 {
			if err := updateApplication(ctx, graph, opts, app.ID, update, "API application "+apiDisplayName(opts)); err != nil {
				return nil, err
			}
		}
	}
	return &apiRegistration{
		ObjectID: app.ID,
		ClientID: app.AppID,
		ScopeIDs: scopeIDs,
		Scopes:   desiredScopes,
	}, nil
}

// preflightGraphReads verifies the delegated read permissions required by the
// bootstrap workflow before any mutation is attempted, so missing permissions
// fail without partial Graph writes.
func preflightGraphReads(ctx context.Context, graph *graphClient) error {
	paths := []string{
		"/applications?$top=1&$select=id",
		"/servicePrincipals?$top=1&$select=id",
		"/oauth2PermissionGrants?$top=1&$select=id",
		"/identity/authenticationEventsFlows?$top=1&$select=id",
	}
	for _, path := range paths {
		if err := graph.request(ctx, http.MethodGet, path, nil, nil); err != nil {
			return graphActionError("verify Microsoft Graph read permissions", err)
		}
	}
	return nil
}

func validateConfiguredApplications(ctx context.Context, graph *graphClient, opts Options, state *identityState) error {
	if _, err := locateAPIApplication(ctx, graph, opts, state); err != nil {
		return err
	}
	if _, err := locateSPAApplication(ctx, graph, opts, state); err != nil {
		return err
	}
	return nil
}

func locateAPIApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState) (*application, error) {
	if state.apiClientID != "" {
		app, err := getApplicationByAppID(ctx, graph, state.apiClientID)
		if err != nil {
			return nil, graphActionError("read configured API application", err)
		}
		if app == nil {
			return nil, fmt.Errorf("configured ENTRA_API_CLIENT_ID %s was not found in tenant %s; refusing to create a replacement application", state.apiClientID, state.tenantID)
		}
		return app, nil
	}
	matches, err := findApplicationsByDisplayName(ctx, graph, apiDisplayName(opts))
	if err != nil {
		return nil, graphActionError("look up API application by display name", err)
	}
	if len(matches) > 1 {
		return nil, fmt.Errorf("multiple API applications named %q exist in tenant %s; refusing duplicate selection", apiDisplayName(opts), state.tenantID)
	}
	if len(matches) == 1 {
		return &matches[0], nil
	}
	return nil, nil
}

func reconcileScopes(clientID string, existing *apiApplication, opts Options) ([]permissionScope, map[string]string, error) {
	var current []permissionScope
	if existing != nil {
		current = append(current, existing.OAuth2PermissionScopes...)
	}
	managedValues := map[string]bool{}
	for _, spec := range managedScopes {
		managedValues[spec.Value] = true
	}
	result := make([]permissionScope, 0, len(current)+len(managedScopes))
	// Preserve unrelated owner-defined scopes in their existing order.
	for _, scope := range current {
		if !managedValues[strings.TrimSpace(scope.Value)] {
			result = append(result, scope)
		}
	}
	scopeIDs := map[string]string{}
	for _, spec := range managedScopes {
		desired := permissionScope{
			ID:                      ids.UUID5(ids.NamespaceURL, "memorywell-scope:"+strings.ToLower(clientID)+":"+spec.Value),
			Value:                   spec.Value,
			Type:                    apiScopeType,
			IsEnabled:               true,
			AdminConsentDescription: spec.Description,
			AdminConsentDisplayName: spec.DisplayName,
			UserConsentDescription:  spec.Description,
			UserConsentDisplayName:  spec.DisplayName,
		}
		for _, candidate := range current {
			if strings.TrimSpace(candidate.Value) == spec.Value {
				if candidate.ID != "" {
					desired.ID = candidate.ID
				}
				break
			}
		}
		for _, other := range result {
			if other.ID == desired.ID && other.Value != desired.Value {
				return nil, nil, fmt.Errorf("scope id collision for %s while reconciling API application %s", spec.Value, clientID)
			}
		}
		scopeIDs[spec.Value] = desired.ID
		result = append(result, desired)
	}
	if opts.DryRun {
		// no side effects; caller compares and logs the planned update
	}
	return result, scopeIDs, nil
}

func ensureServicePrincipal(ctx context.Context, graph *graphClient, opts Options, appID string, label string) (string, error) {
	if strings.HasPrefix(appID, dryRunPlaceholderID) {
		opts.Log.Info("Dry-run: would ensure service principal for " + label + " (" + appID + ").")
		return dryRunPlaceholderID, nil
	}
	query := url.Values{}
	query.Set("$filter", "appId eq '"+escapeOData(appID)+"'")
	query.Set("$select", "id,appId,displayName,servicePrincipalType")
	var principals []struct {
		ID          string `json:"id"`
		AppID       string `json:"appId"`
		DisplayName string `json:"displayName"`
	}
	if _, err := graph.list(ctx, "/servicePrincipals?"+query.Encode(), &principals, "servicePrincipal"); err != nil {
		return "", graphActionError("look up service principal for "+label, err)
	}
	if len(principals) > 1 {
		return "", fmt.Errorf("multiple service principals exist for %s app %s; refusing duplicate selection", label, appID)
	}
	if len(principals) == 1 {
		return principals[0].ID, nil
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would create service principal for " + label + " (" + appID + ").")
		return dryRunPlaceholderID, nil
	}
	var created struct {
		ID string `json:"id"`
	}
	if err := graph.post(ctx, "/servicePrincipals", map[string]any{"appId": appID}, &created); err != nil {
		return "", graphActionError("create service principal for "+label, err)
	}
	if created.ID == "" {
		return "", fmt.Errorf("Microsoft Graph created a service principal for %s without an id", label)
	}
	opts.Log.Success("Created service principal for " + label)
	return created.ID, nil
}

func ensureSPAApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState, apiReg *apiRegistration) (*spaRegistration, error) {
	existing, err := locateSPAApplication(ctx, graph, opts, state)
	if err != nil {
		return nil, err
	}
	apiAccess := []requiredResourceAccess{{
		ResourceAppID: apiReg.ClientID,
		ResourceAccess: []resourceAccess{{
			ID:   apiReg.ScopeIDs[browserScopeValue],
			Type: "Scope",
		}},
	}}
	desiredRedirects := []string{}
	if state.webOrigin != "" {
		desiredRedirects = []string{state.webOrigin + "/"}
	}
	if existing == nil {
		app := &application{AppID: dryRunPlaceholderID, ID: dryRunPlaceholderID, DisplayName: spaDisplayName(opts)}
		body := map[string]any{
			"displayName":            spaDisplayName(opts),
			"description":            "MemoryWell browser SPA (" + opts.Config.Environment + ")",
			"signInAudience":         "AzureADMyOrg",
			"requiredResourceAccess": apiAccess,
			"spa":                    spaApplication{RedirectURIs: desiredRedirects},
			"web": webApplication{
				LogoutURL:             logoutTarget(state.webOrigin),
				ImplicitGrantSettings: &implicitGrantSettings{},
			},
		}
		if graph.DryRun {
			opts.Log.Info("Dry-run: would create SPA application " + spaDisplayName(opts) + " with authorization-code/PKCE redirect " + strings.Join(desiredRedirects, ", ") + ".")
			app.SPA = &spaApplication{RedirectURIs: desiredRedirects}
			app.Web = &webApplication{LogoutURL: logoutTarget(state.webOrigin), ImplicitGrantSettings: &implicitGrantSettings{}}
			app.RequiredResourceAccess = apiAccess
			return &spaRegistration{
				ObjectID:         app.ID,
				ClientID:         app.AppID,
				RedirectURIs:     desiredRedirects,
				LogoutURL:        logoutTarget(state.webOrigin),
				ManagedLogout:    logoutTarget(state.webOrigin),
				ManagedRedirects: desiredRedirects,
			}, nil
		}
		created, createErr := createApplication(ctx, graph, body)
		if createErr != nil {
			return nil, graphActionError("create SPA application", createErr)
		}
		opts.Log.Success("Created SPA application " + spaDisplayName(opts))
		return &spaRegistration{
			ObjectID:         created.ID,
			ClientID:         created.AppID,
			RedirectURIs:     desiredRedirects,
			LogoutURL:        logoutTarget(state.webOrigin),
			ManagedLogout:    logoutTarget(state.webOrigin),
			ManagedRedirects: desiredRedirects,
		}, nil
	}
	return reconcileSPAApplication(ctx, graph, opts, state, apiReg, existing, apiAccess)
}

func locateSPAApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState) (*application, error) {
	if state.spaClientID != "" {
		app, err := getApplicationByAppID(ctx, graph, state.spaClientID)
		if err != nil {
			return nil, graphActionError("read configured SPA application", err)
		}
		if app == nil {
			return nil, fmt.Errorf("configured ENTRA_SPA_CLIENT_ID %s was not found in tenant %s; refusing to create a replacement application", state.spaClientID, state.tenantID)
		}
		return app, nil
	}
	matches, err := findApplicationsByDisplayName(ctx, graph, spaDisplayName(opts))
	if err != nil {
		return nil, graphActionError("look up SPA application by display name", err)
	}
	if len(matches) > 1 {
		return nil, fmt.Errorf("multiple SPA applications named %q exist in tenant %s; refusing duplicate selection", spaDisplayName(opts), state.tenantID)
	}
	if len(matches) == 1 {
		return &matches[0], nil
	}
	return nil, nil
}

func reconcileSPAApplication(
	ctx context.Context,
	graph *graphClient,
	opts Options,
	state *identityState,
	apiReg *apiRegistration,
	existing *application,
	apiAccess []requiredResourceAccess,
) (*spaRegistration, error) {
	existingRedirects := []string{}
	if existing.SPA != nil {
		existingRedirects = append(existingRedirects, existing.SPA.RedirectURIs...)
	}
	previousManaged := state.lookupStringSlice("managedRedirectUris")
	desiredRedirect := ""
	if state.webOrigin != "" {
		desiredRedirect = state.webOrigin + "/"
	}
	redirects := existingRedirects
	managedRedirects := previousManaged
	if desiredRedirect != "" {
		removed, added := []string{}, []string{}
		redirects = reconcileRedirectURIs(existingRedirects, previousManaged, desiredRedirect, &removed, &added)
		managedRedirects = []string{desiredRedirect}
		for _, uri := range removed {
			opts.Log.Info("Removing obsolete MemoryWell-managed SPA redirect URI: " + uri)
		}
		for _, uri := range added {
			opts.Log.Info("Adding SPA redirect URI: " + uri)
		}
	}
	existingLogout := ""
	if existing.Web != nil {
		existingLogout = strings.TrimSpace(existing.Web.LogoutURL)
	}
	desiredLogout := logoutTarget(state.webOrigin)
	logout := existingLogout
	managedLogout := strings.TrimSpace(state.lookupString("managedLogoutUrl"))
	if desiredLogout != "" {
		previousLogout := strings.TrimSpace(state.lookupString("managedLogoutUrl"))
		switch {
		case existingLogout == desiredLogout:
			logout, managedLogout = desiredLogout, desiredLogout
		case existingLogout == "" || isSWAManagedURI(existingLogout) || (previousLogout != "" && existingLogout == previousLogout):
			logout, managedLogout = desiredLogout, desiredLogout
			opts.Log.Info("Reconciling SPA logout URL to " + desiredLogout)
		default:
			opts.Log.Warn("Preserving owner-managed SPA logout URL " + existingLogout + " (expected deployment URL is " + desiredLogout + ").")
		}
	}
	update := map[string]any{}
	if desiredRedirect != "" && !stringSlicesEqual(existingRedirects, redirects) {
		update["spa"] = spaApplication{RedirectURIs: redirects}
	}
	webUpdate := webApplication{}
	webChanged := false
	implicitOK := existing.Web != nil && existing.Web.ImplicitGrantSettings != nil &&
		!existing.Web.ImplicitGrantSettings.EnableAccessTokenIssuance &&
		!existing.Web.ImplicitGrantSettings.EnableIDTokenIssuance
	if !implicitOK {
		webUpdate.ImplicitGrantSettings = &implicitGrantSettings{}
		webChanged = true
	}
	if desiredLogout != "" && existingLogout != logout {
		webUpdate.LogoutURL = logout
		webChanged = true
	}
	if webChanged {
		update["web"] = webUpdate
	}
	desiredAccess := mergeRequiredResourceAccess(existing.RequiredResourceAccess, apiAccess)
	if !requiredResourceAccessEqual(existing.RequiredResourceAccess, desiredAccess) {
		update["requiredResourceAccess"] = desiredAccess
	}
	if len(update) > 0 && graph.DryRun {
		opts.Log.Info("Dry-run: would update SPA application " + spaDisplayName(opts) + " configuration (redirects/logout/PKCE/permissions).")
	} else if len(update) > 0 {
		if err := updateApplication(ctx, graph, opts, existing.ID, update, "SPA application "+spaDisplayName(opts)); err != nil {
			return nil, err
		}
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

func logoutTarget(webOrigin string) string {
	if strings.TrimSpace(webOrigin) == "" {
		return ""
	}
	return webOrigin + "/"
}

func reconcileRedirectURIs(existing, previous []string, desired string, removed, added *[]string) []string {
	previousSet := map[string]bool{}
	for _, uri := range previous {
		previousSet[uri] = true
	}
	existingSet := map[string]bool{}
	result := make([]string, 0, len(existing)+1)
	for _, uri := range existing {
		trimmed := strings.TrimSpace(uri)
		if trimmed == "" || existingSet[trimmed] {
			continue
		}
		existingSet[trimmed] = true
		if trimmed == desired {
			result = append(result, trimmed)
			continue
		}
		if previousSet[trimmed] || isSWAManagedURI(trimmed) {
			if removed != nil {
				*removed = append(*removed, trimmed)
			}
			continue
		}
		result = append(result, trimmed)
	}
	if desired != "" && !existingSet[desired] {
		result = append(result, desired)
		if added != nil {
			*added = append(*added, desired)
		}
	}
	return result
}

func isSWAManagedURI(raw string) bool {
	parsed, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || parsed.Host == "" {
		return false
	}
	host := strings.ToLower(parsed.Hostname())
	return strings.HasSuffix(host, ".azurestaticapps.net")
}

func mergeRequiredResourceAccess(existing, desired []requiredResourceAccess) []requiredResourceAccess {
	result := make([]requiredResourceAccess, 0, len(existing)+len(desired))
	for _, entry := range existing {
		replaced := false
		for _, wanted := range desired {
			if strings.EqualFold(entry.ResourceAppID, wanted.ResourceAppID) {
				result = append(result, wanted)
				replaced = true
				break
			}
		}
		if !replaced {
			result = append(result, entry)
		}
	}
	for _, wanted := range desired {
		found := false
		for _, entry := range result {
			if strings.EqualFold(entry.ResourceAppID, wanted.ResourceAppID) {
				found = true
				break
			}
		}
		if !found {
			result = append(result, wanted)
		}
	}
	return result
}

func jsonString(value any) string {
	encoded, _ := json.Marshal(value)
	return string(encoded)
}

func requiredResourceAccessEqual(left, right []requiredResourceAccess) bool {
	return jsonString(normalizeRRA(left)) == jsonString(normalizeRRA(right))
}

func normalizeRRA(items []requiredResourceAccess) []requiredResourceAccess {
	result := append([]requiredResourceAccess{}, items...)
	for i := range result {
		access := append([]resourceAccess{}, result[i].ResourceAccess...)
		sort.Slice(access, func(a, b int) bool {
			if access[a].ID == access[b].ID {
				return access[a].Type < access[b].Type
			}
			return access[a].ID < access[b].ID
		})
		result[i].ResourceAccess = access
	}
	sort.Slice(result, func(a, b int) bool { return result[a].ResourceAppID < result[b].ResourceAppID })
	return result
}

func ensureAdminConsent(ctx context.Context, graph *graphClient, opts Options, spaSPID, apiSPID string) error {
	desiredScope := browserScopeValue
	if strings.HasPrefix(spaSPID, dryRunPlaceholderID) || strings.HasPrefix(apiSPID, dryRunPlaceholderID) {
		opts.Log.Info("Dry-run: would ensure administrator consent grant (AllPrincipals) for browser scope " + desiredScope + ".")
		return nil
	}
	query := url.Values{}
	query.Set("$filter", "clientId eq '"+escapeOData(spaSPID)+"'")
	query.Set("$select", "id,clientId,consentType,principalId,resourceId,scope")
	var grants []struct {
		ID          string `json:"id"`
		ClientID    string `json:"clientId"`
		ConsentType string `json:"consentType"`
		ResourceID  string `json:"resourceId"`
		Scope       string `json:"scope"`
	}
	if _, err := graph.list(ctx, "/oauth2PermissionGrants?"+query.Encode(), &grants, "oauth2PermissionGrant"); err != nil {
		return graphActionError("read delegated permission grants", err)
	}
	var matching []int
	for i, grant := range grants {
		if strings.EqualFold(grant.ResourceID, apiSPID) && strings.EqualFold(grant.ConsentType, "AllPrincipals") {
			matching = append(matching, i)
		}
	}
	if len(matching) > 1 {
		return fmt.Errorf("multiple administrator consent grants exist for SPA %s to API %s; refusing duplicate selection", spaSPID, apiSPID)
	}
	if len(matching) == 1 {
		grant := grants[matching[0]]
		if strings.TrimSpace(grant.Scope) == desiredScope {
			return nil
		}
		if graph.DryRun {
			opts.Log.Info("Dry-run: would update administrator consent scope to least privilege " + desiredScope + ".")
			return nil
		}
		if err := graph.patch(ctx, "/oauth2PermissionGrants/"+url.PathEscape(grant.ID), map[string]any{"scope": desiredScope}); err != nil {
			return graphActionError("update administrator consent grant", err)
		}
		opts.Log.Success("Reconciled administrator consent scope to " + desiredScope)
		return nil
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would create administrator consent grant (AllPrincipals) for browser scope " + desiredScope + ".")
		return nil
	}
	var created struct {
		ID string `json:"id"`
	}
	body := map[string]any{
		"clientId":    spaSPID,
		"consentType": "AllPrincipals",
		"resourceId":  apiSPID,
		"scope":       desiredScope,
	}
	if err := graph.post(ctx, "/oauth2PermissionGrants", body, &created); err != nil {
		return graphActionError("create administrator consent grant", err)
	}
	opts.Log.Success("Granted administrator consent for browser scope " + desiredScope)
	return nil
}

func createApplication(ctx context.Context, graph *graphClient, body map[string]any) (*application, error) {
	var created application
	if err := graph.post(ctx, "/applications", body, &created); err != nil {
		return nil, err
	}
	if created.ID == "" || created.AppID == "" {
		return nil, fmt.Errorf("Microsoft Graph created an application without id/appId")
	}
	return &created, nil
}

func updateApplication(ctx context.Context, graph *graphClient, opts Options, objectID string, update map[string]any, label string) error {
	if len(update) == 0 {
		return nil
	}
	if graph.DryRun {
		keys := make([]string, 0, len(update))
		for key := range update {
			keys = append(keys, key)
		}
		sort.Strings(keys)
		opts.Log.Info("Dry-run: would update " + label + " fields [" + strings.Join(keys, ", ") + "].")
		return nil
	}
	if err := graph.patch(ctx, "/applications/"+url.PathEscape(objectID), update); err != nil {
		return graphActionError("update "+label, err)
	}
	opts.Log.Success("Updated " + label)
	return nil
}

func permissionScopesEqual(existing, desired []permissionScope) bool {
	if len(existing) != len(desired) {
		return false
	}
	byValue := map[string]permissionScope{}
	for _, scope := range existing {
		byValue[scope.Value] = scope
	}
	for _, wanted := range desired {
		got, ok := byValue[wanted.Value]
		if !ok || got != wanted {
			return false
		}
	}
	return true
}

func ensureStringMember(existing []string, value string) []string {
	if containsString(existing, value) {
		return append([]string{}, existing...)
	}
	result := append([]string{}, existing...)
	return append(result, value)
}

func containsString(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}

func stringSlicesEqual(left, right []string) bool {
	if len(left) != len(right) {
		return false
	}
	for i := range left {
		if left[i] != right[i] {
			return false
		}
	}
	return true
}
