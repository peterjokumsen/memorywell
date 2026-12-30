package identity

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"time"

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

type keyCredential struct {
	DisplayName         string `json:"displayName,omitempty"`
	KeyID               string `json:"keyId,omitempty"`
	Type                string `json:"type"`
	Usage               string `json:"usage"`
	Key                 string `json:"key"`
	CustomKeyIdentifier string `json:"customKeyIdentifier,omitempty"`
	StartDateTime       string `json:"startDateTime,omitempty"`
	EndDateTime         string `json:"endDateTime,omitempty"`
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
	KeyCredentials         []keyCredential          `json:"keyCredentials,omitempty"`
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
	return "$select=id,appId,displayName,signInAudience,identifierUris,tags,api,spa,web,requiredResourceAccess,keyCredentials"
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
	query.Set(queryFilterKey, "displayName eq '"+escapeOData(name)+"'")
	query.Set(querySelectKey, "id,appId,displayName,signInAudience,identifierUris,tags,api,spa,web,requiredResourceAccess,keyCredentials")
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
	app, err := ensureAPIRegistrationExists(ctx, graph, opts, existing)
	if err != nil {
		return nil, err
	}
	desiredScopes, scopeIDs, err := reconcileScopes(app.AppID, app.API)
	if err != nil {
		return nil, err
	}
	update := apiApplicationUpdate(app, desiredScopes)
	if !ownershipTagsMatch(app.Tags, opts, appRoleAPI) {
		update["tags"] = mergeOwnershipTags(app.Tags, desiredAppTags(opts, appRoleAPI))
	}
	if len(update) > 0 {
		if err := updateApplication(ctx, graph, opts, app.ID, update, "API application "+apiDisplayName(opts)); err != nil {
			return nil, err
		}
	}
	return &apiRegistration{
		ObjectID: app.ID,
		ClientID: app.AppID,
		ScopeIDs: scopeIDs,
		Scopes:   desiredScopes,
	}, nil
}

func ensureAPIRegistrationExists(ctx context.Context, graph *graphClient, opts Options, existing *application) (application, error) {
	if existing != nil {
		return *existing, nil
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would create API application " + apiDisplayName(opts) + " (reusing configured API apps when present).")
		return application{
			AppID:          dryRunPlaceholderID,
			DisplayName:    apiDisplayName(opts),
			SignInAudience: defaultAudience,
		}, nil
	}
	created, err := createApplication(ctx, graph, map[string]any{
		"displayName":    apiDisplayName(opts),
		"description":    "MemoryWell API (" + opts.Config.Environment + ")",
		"signInAudience": defaultAudience,
		"tags":           desiredAppTags(opts, appRoleAPI),
	})
	if err != nil {
		return application{}, graphActionError("create API application", err)
	}
	opts.Log.Success("Created API application " + apiDisplayName(opts))
	return *created, nil
}

func apiApplicationUpdate(app application, desiredScopes []permissionScope) map[string]any {
	update := map[string]any{}
	identifierURI := "api://" + app.AppID
	if !containsString(app.IdentifierURIs, identifierURI) {
		update["identifierUris"] = ensureStringMember(app.IdentifierURIs, identifierURI)
	}
	if app.SignInAudience != defaultAudience {
		update["signInAudience"] = defaultAudience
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
	return update
}

// preflightGraphReads verifies the delegated read permissions required by the
// bootstrap workflow before any mutation is attempted, so missing permissions
// fail without partial Graph writes.
func preflightGraphReads(ctx context.Context, graph *graphClient) error {
	paths := []string{
		"/applications?$top=1&$select=id",
		"/servicePrincipals?$top=1&$select=id",
		"/oauth2PermissionGrants?$top=1&$select=id",
		"/identity/authenticationEventsFlows",
	}
	for _, path := range paths {
		if err := graph.request(ctx, http.MethodGet, path, nil, nil); err != nil {
			return graphActionError("verify Microsoft Graph read permissions", err)
		}
	}
	return nil
}

func validateConfiguredApplications(ctx context.Context, graph *graphClient, opts Options, state *identityState) error {
	apiApp, err := locateAPIApplication(ctx, graph, opts, state)
	if err != nil {
		return err
	}
	if apiApp != nil {
		if err := validateRecordedServicePrincipal(ctx, graph, opts, labelAPIApplication, apiApp.AppID, state.lookupString("apiServicePrincipalId")); err != nil {
			return err
		}
	}
	apiClientID := state.apiClientID
	if apiApp != nil {
		apiClientID = apiApp.AppID
	}
	spaApp, err := locateSPAApplication(ctx, graph, opts, state, apiClientID)
	if err != nil {
		return err
	}
	if spaApp != nil {
		if err := validateRecordedServicePrincipal(ctx, graph, opts, labelSPAApplication, spaApp.AppID, state.lookupString("spaServicePrincipalId")); err != nil {
			return err
		}
	}
	return nil
}

func validateRecordedServicePrincipal(ctx context.Context, graph *graphClient, opts Options, label, appID, expectedID string) error {
	if strings.TrimSpace(expectedID) == "" {
		return nil
	}
	query := url.Values{}
	query.Set(queryFilterKey, "appId eq '"+escapeOData(appID)+"'")
	query.Set(querySelectKey, "id,appId")
	var principals []struct {
		ID    string `json:"id"`
		AppID string `json:"appId"`
	}
	if _, err := graph.list(ctx, "/servicePrincipals?"+query.Encode(), &principals, "servicePrincipal"); err != nil {
		return graphActionError("validate recorded "+label+" service principal", err)
	}
	if len(principals) > 1 {
		return fmt.Errorf("multiple service principals exist for %s app %s; refusing duplicate selection", label, appID)
	}
	if len(principals) == 0 {
		return fmt.Errorf("recorded %s service principal was not found for app %s; refusing mismatched recorded ownership", label, appID)
	}
	if !strings.EqualFold(strings.TrimSpace(expectedID), strings.TrimSpace(principals[0].ID)) {
		return fmt.Errorf("recorded %s service principal ID %s conflicts with tenant service principal %s for app %s; refusing mismatched ownership", label, expectedID, principals[0].ID, appID)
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
		if err := validateRecordedAppObjectID(app, state, "apiAppObjectId", labelAPIApplication); err != nil {
			return nil, err
		}
		explicit := state.apiFromState || strings.TrimSpace(opts.lookup("ENTRA_API_CLIENT_ID")) != ""
		allowUntagged := false
		if explicit && !hasOwnershipTags(app.Tags) {
			if applicationHasIdentifierURI(app, "api://"+app.AppID) ||
				strings.EqualFold(strings.TrimSpace(app.DisplayName), apiDisplayName(opts)) {
				allowUntagged = true
			}
		}
		if err := validateApplicationOwnership(app, opts, appRoleAPI, allowUntagged,
			"configured API application is untagged and does not verify as the owner's MemoryWell API registration (expected identifier URI api://"+app.AppID+" or display name "+apiDisplayName(opts)+")"); err != nil {
			return nil, err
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
		if err := validateApplicationOwnership(&matches[0], opts, appRoleAPI, false,
			"untagged API application discovered by display name is not verified MemoryWell ownership"); err != nil {
			return nil, err
		}
		if err := validateRecordedAppObjectID(&matches[0], state, "apiAppObjectId", labelAPIApplication); err != nil {
			return nil, err
		}
		return &matches[0], nil
	}
	return nil, nil
}

func reconcileScopes(clientID string, existing *apiApplication) ([]permissionScope, map[string]string, error) {
	var current []permissionScope
	if existing != nil {
		current = append(current, existing.OAuth2PermissionScopes...)
	}
	result := unmanagedScopes(current)
	scopeIDs := map[string]string{}
	for _, spec := range managedScopes {
		desired := desiredScope(clientID, spec, current)
		if scopeIDCollision(result, desired) {
			return nil, nil, fmt.Errorf("scope id collision for %s while reconciling API application %s", spec.Value, clientID)
		}
		scopeIDs[spec.Value] = desired.ID
		result = append(result, desired)
	}
	return result, scopeIDs, nil
}

func unmanagedScopes(current []permissionScope) []permissionScope {
	managedValues := map[string]bool{}
	for _, spec := range managedScopes {
		managedValues[spec.Value] = true
	}
	result := make([]permissionScope, 0, len(current)+len(managedScopes))
	for _, scope := range current {
		if !managedValues[strings.TrimSpace(scope.Value)] {
			result = append(result, scope)
		}
	}
	return result
}

func desiredScope(clientID string, spec scopeSpec, current []permissionScope) permissionScope {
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
		if strings.TrimSpace(candidate.Value) == spec.Value && candidate.ID != "" {
			desired.ID = candidate.ID
			break
		}
	}
	return desired
}

func scopeIDCollision(existing []permissionScope, desired permissionScope) bool {
	for _, other := range existing {
		if other.ID == desired.ID && other.Value != desired.Value {
			return true
		}
	}
	return false
}

func ensureServicePrincipal(ctx context.Context, graph *graphClient, opts Options, appID, label, expectedID string) (string, error) {
	if strings.HasPrefix(appID, dryRunPlaceholderID) {
		opts.Log.Info("Dry-run: would ensure service principal for " + label + " (" + appID + ").")
		return dryRunPlaceholderID, nil
	}
	query := url.Values{}
	query.Set(queryFilterKey, "appId eq '"+escapeOData(appID)+"'")
	query.Set(querySelectKey, "id,appId,displayName,servicePrincipalType")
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
		if expectedID != "" && !strings.EqualFold(strings.TrimSpace(expectedID), strings.TrimSpace(principals[0].ID)) {
			return "", fmt.Errorf("recorded %s service principal ID %s conflicts with tenant service principal %s for app %s; refusing mismatched ownership", label, expectedID, principals[0].ID, appID)
		}
		return principals[0].ID, nil
	}
	if expectedID != "" {
		return "", fmt.Errorf("recorded %s service principal %s for app %s was not found; refusing to create a replacement", label, expectedID, appID)
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would create service principal for " + label + " (" + appID + ").")
		return dryRunPlaceholderID, nil
	}
	servicePrincipalID, err := createServicePrincipalWithRetry(ctx, graph, opts, appID, label)
	if err != nil {
		return "", err
	}
	opts.Log.Success("Created service principal for " + label)
	return servicePrincipalID, nil
}

func createServicePrincipalWithRetry(ctx context.Context, graph *graphClient, opts Options, appID, label string) (string, error) {
	const maxAttempts = 6
	for attempt := 1; attempt <= maxAttempts; attempt++ {
		var created struct {
			ID string `json:"id"`
		}
		err := graph.post(ctx, "/servicePrincipals", map[string]any{"appId": appID}, &created)
		if err == nil {
			if created.ID == "" {
				return "", fmt.Errorf("Microsoft Graph created a service principal for %s without an id", label)
			}
			return created.ID, nil
		}
		if !isServicePrincipalAppPropagationError(err) || attempt == maxAttempts {
			return "", graphActionError("create service principal for "+label, err)
		}
		opts.Log.Warn("Application " + appID + " is not visible in Microsoft Entra yet; retrying service principal creation...")
		opts.Sleep(3 * time.Second)
	}
	return "", fmt.Errorf("create service principal for %s did not complete", label)
}

func isServicePrincipalAppPropagationError(err error) bool {
	var graphErr *graphError
	if !asGraphError(err, &graphErr) || graphErr.Status != http.StatusBadRequest {
		return false
	}
	message := strings.ToLower(graphErr.Message)
	return strings.Contains(message, "does not reference a valid application object") ||
		strings.Contains(message, "queried reference-property objects are not present")
}

func ensureSPAApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState, apiReg *apiRegistration) (*spaRegistration, error) {
	existing, err := locateSPAApplication(ctx, graph, opts, state, apiReg.ClientID)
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
			"signInAudience":         defaultAudience,
			"tags":                   desiredAppTags(opts, appRoleSPA),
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

func locateSPAApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState, apiClientID string) (*application, error) {
	if state.spaClientID != "" {
		app, err := getApplicationByAppID(ctx, graph, state.spaClientID)
		if err != nil {
			return nil, graphActionError("read configured SPA application", err)
		}
		if app == nil {
			return nil, fmt.Errorf("configured ENTRA_SPA_CLIENT_ID %s was not found in tenant %s; refusing to create a replacement application", state.spaClientID, state.tenantID)
		}
		if err := validateRecordedAppObjectID(app, state, "spaAppObjectId", labelSPAApplication); err != nil {
			return nil, err
		}
		allowUntagged := state.spaFromState || legacySPAAdoptionVerified(app, opts, apiClientID)
		if err := validateApplicationOwnership(app, opts, appRoleSPA, allowUntagged,
			"configured SPA application is untagged and does not verify as the legacy MemoryWell SPA bound to API "+apiClientID+" for environment "+opts.Config.Environment); err != nil {
			return nil, err
		}
		opts.logLegacyAdoption(app, allowUntagged && !hasOwnershipTags(app.Tags))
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
		allowUntagged := legacySPAAdoptionVerified(&matches[0], opts, apiClientID)
		if err := validateApplicationOwnership(&matches[0], opts, appRoleSPA, allowUntagged,
			"untagged SPA application discovered by display name is not verified as the legacy MemoryWell SPA bound to API "+apiClientID+" for environment "+opts.Config.Environment); err != nil {
			return nil, err
		}
		if err := validateRecordedAppObjectID(&matches[0], state, "spaAppObjectId", labelSPAApplication); err != nil {
			return nil, err
		}
		opts.logLegacyAdoption(&matches[0], allowUntagged && !hasOwnershipTags(matches[0].Tags))
		return &matches[0], nil
	}
	return nil, nil
}

func legacySPAAdoptionVerified(app *application, opts Options, apiClientID string) bool {
	if app == nil || strings.TrimSpace(apiClientID) == "" {
		return false
	}
	if !strings.EqualFold(strings.TrimSpace(app.DisplayName), spaDisplayName(opts)) {
		return false
	}
	if !strings.EqualFold(strings.TrimSpace(app.SignInAudience), defaultAudience) {
		return false
	}
	for _, entry := range app.RequiredResourceAccess {
		if !strings.EqualFold(strings.TrimSpace(entry.ResourceAppID), strings.TrimSpace(apiClientID)) {
			continue
		}
		for _, access := range entry.ResourceAccess {
			if strings.EqualFold(strings.TrimSpace(access.Type), "Scope") && strings.TrimSpace(access.ID) != "" {
				return true
			}
		}
	}
	return false
}

func (o Options) logLegacyAdoption(app *application, adopted bool) {
	if !adopted || o.Log == nil {
		return
	}
	o.Log.Warn("Adopting verified legacy untagged MemoryWell SPA application " + app.AppID + " and adding ownership tags; API binding verified.")
}

func reconcileSPAApplication(
	ctx context.Context,
	graph *graphClient,
	opts Options,
	state *identityState,
	_ *apiRegistration,
	existing *application,
	apiAccess []requiredResourceAccess,
) (*spaRegistration, error) {
	existingRedirects := existingSPARedirects(existing)
	redirects, managedRedirects := reconcileSPARedirectURIs(existingRedirects, state, opts)
	existingLogout := existingSPALogout(existing)
	desiredLogout := logoutTarget(state.webOrigin)
	logout, managedLogout := reconcileSPALogout(existingLogout, state, desiredLogout, opts)
	update := spaApplicationUpdate(existing, existingRedirects, redirects, state.webOrigin, existingLogout, logout, apiAccess)
	if !ownershipTagsMatch(existing.Tags, opts, appRoleSPA) {
		update["tags"] = mergeOwnershipTags(existing.Tags, desiredAppTags(opts, appRoleSPA))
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

func existingSPARedirects(app *application) []string {
	if app.SPA == nil {
		return nil
	}
	return append([]string{}, app.SPA.RedirectURIs...)
}

func existingSPALogout(app *application) string {
	if app.Web == nil {
		return ""
	}
	return strings.TrimSpace(app.Web.LogoutURL)
}

func reconcileSPARedirectURIs(existing []string, state *identityState, opts Options) ([]string, []string) {
	previous := state.lookupStringSlice("managedRedirectUris")
	desired := logoutTarget(state.webOrigin)
	if desired == "" {
		return append([]string{}, existing...), previous
	}
	removed, added := []string{}, []string{}
	redirects := reconcileRedirectURIs(existing, previous, desired, &removed, &added)
	for _, uri := range removed {
		opts.Log.Info("Removing obsolete MemoryWell-managed SPA redirect URI: " + uri)
	}
	for _, uri := range added {
		opts.Log.Info("Adding SPA redirect URI: " + uri)
	}
	return redirects, []string{desired}
}

func reconcileSPALogout(existingLogout string, state *identityState, desiredLogout string, opts Options) (string, string) {
	previous := strings.TrimSpace(state.lookupString("managedLogoutUrl"))
	if desiredLogout == "" {
		return existingLogout, previous
	}
	if existingLogout == desiredLogout {
		return desiredLogout, desiredLogout
	}
	if existingLogout == "" || (previous != "" && existingLogout == previous) {
		opts.Log.Info("Reconciling SPA logout URL to " + desiredLogout)
		return desiredLogout, desiredLogout
	}
	opts.Log.Warn("Preserving owner-managed SPA logout URL " + existingLogout + " (expected deployment URL is " + desiredLogout + ").")
	return existingLogout, previous
}

func spaApplicationUpdate(
	existing *application,
	existingRedirects, redirects []string,
	webOrigin, existingLogout, logout string,
	apiAccess []requiredResourceAccess,
) map[string]any {
	update := map[string]any{}
	if webOrigin != "" && !stringSlicesEqual(existingRedirects, redirects) {
		update["spa"] = spaApplication{RedirectURIs: redirects}
	}
	if webUpdate, changed := spaWebUpdate(existing, existingLogout, logout); changed {
		update["web"] = webUpdate
	}
	desiredAccess := mergeRequiredResourceAccess(existing.RequiredResourceAccess, apiAccess)
	if !requiredResourceAccessEqual(existing.RequiredResourceAccess, desiredAccess) {
		update["requiredResourceAccess"] = desiredAccess
	}
	return update
}

func spaWebUpdate(existing *application, existingLogout, logout string) (webApplication, bool) {
	update := webApplication{}
	changed := false
	if existing.Web == nil || existing.Web.ImplicitGrantSettings == nil ||
		existing.Web.ImplicitGrantSettings.EnableAccessTokenIssuance ||
		existing.Web.ImplicitGrantSettings.EnableIDTokenIssuance {
		update.ImplicitGrantSettings = &implicitGrantSettings{}
		changed = true
	}
	if existingLogout != logout {
		update.LogoutURL = logout
		changed = true
	}
	return update, changed
}

func logoutTarget(webOrigin string) string {
	if strings.TrimSpace(webOrigin) == "" {
		return ""
	}
	return webOrigin + "/"
}

func reconcileRedirectURIs(existing, previous []string, desired string, removed, added *[]string) []string {
	previousSet := stringSet(previous)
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
		if isObsoleteManagedURI(trimmed, previousSet) {
			appendOptional(removed, trimmed)
			continue
		}
		result = append(result, trimmed)
	}
	if desired != "" && !existingSet[desired] {
		result = append(result, desired)
		appendOptional(added, desired)
	}
	return result
}

func stringSet(values []string) map[string]bool {
	result := make(map[string]bool, len(values))
	for _, value := range values {
		result[value] = true
	}
	return result
}

func isObsoleteManagedURI(uri string, previous map[string]bool) bool {
	return previous[uri]
}

func appendOptional(target *[]string, value string) {
	if target != nil {
		*target = append(*target, value)
	}
}

func mergeRequiredResourceAccess(existing, desired []requiredResourceAccess) []requiredResourceAccess {
	desiredByApp := map[string]requiredResourceAccess{}
	for _, wanted := range desired {
		desiredByApp[strings.ToLower(wanted.ResourceAppID)] = wanted
	}
	result := make([]requiredResourceAccess, 0, len(existing)+len(desired))
	seen := map[string]bool{}
	for _, entry := range existing {
		key := strings.ToLower(entry.ResourceAppID)
		if wanted, ok := desiredByApp[key]; ok {
			if !seen[key] {
				result = append(result, wanted)
				seen[key] = true
			}
			continue
		}
		result = append(result, entry)
	}
	for _, wanted := range desired {
		key := strings.ToLower(wanted.ResourceAppID)
		if seen[key] {
			continue
		}
		result = append(result, wanted)
		seen[key] = true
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

type permissionGrant struct {
	ID          string `json:"id"`
	ClientID    string `json:"clientId"`
	ConsentType string `json:"consentType"`
	ResourceID  string `json:"resourceId"`
	Scope       string `json:"scope"`
}

func ensureAdminConsent(ctx context.Context, graph *graphClient, opts Options, spaSPID, apiSPID string) error {
	if strings.HasPrefix(spaSPID, dryRunPlaceholderID) || strings.HasPrefix(apiSPID, dryRunPlaceholderID) {
		opts.Log.Info("Dry-run: would ensure administrator consent grant (AllPrincipals) for browser scope " + browserScopeValue + ".")
		return nil
	}
	grants, err := listPermissionGrants(ctx, graph, opts, spaSPID)
	if err != nil {
		return err
	}
	matching, count := matchingAdminGrants(grants, apiSPID)
	if count > 1 {
		return fmt.Errorf("multiple administrator consent grants exist for SPA %s to API %s; refusing duplicate selection", spaSPID, apiSPID)
	}
	if count == 1 {
		if err := reconcileAdminConsentGrant(ctx, graph, opts, matching); err != nil {
			return err
		}
		return verifyAdminConsentGrant(ctx, graph, opts, spaSPID, apiSPID)
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would create administrator consent grant (AllPrincipals) for browser scope " + browserScopeValue + ".")
		return nil
	}
	body := map[string]any{
		"clientId":    spaSPID,
		"consentType": "AllPrincipals",
		"resourceId":  apiSPID,
		"scope":       browserScopeValue,
	}
	var created struct {
		ID string `json:"id"`
	}
	if err := graph.post(ctx, "/oauth2PermissionGrants", body, &created); err != nil {
		return graphActionError("create administrator consent grant", err)
	}
	opts.Log.Success("Granted administrator consent for browser scope " + browserScopeValue)
	return verifyAdminConsentGrant(ctx, graph, opts, spaSPID, apiSPID)
}

func verifyAdminConsentGrant(ctx context.Context, graph *graphClient, opts Options, spaSPID, apiSPID string) error {
	if graph.DryRun {
		return nil
	}
	var lastProblem string
	for attempt := 1; attempt <= 5; attempt++ {
		grants, err := listPermissionGrants(ctx, graph, opts, spaSPID)
		if err != nil {
			return err
		}
		matching, count := matchingAdminGrants(grants, apiSPID)
		switch {
		case count == 1 && strings.TrimSpace(matching.Scope) == browserScopeValue:
			return nil
		case count > 1:
			return fmt.Errorf("multiple administrator consent grants exist for SPA %s to API %s; refusing ambiguous consent", spaSPID, apiSPID)
		case count == 0:
			lastProblem = "administrator consent grant is not visible yet"
		default:
			lastProblem = "administrator consent grant scope drifted to " + strconv.Quote(matching.Scope)
		}
		if attempt == 5 {
			break
		}
		opts.Log.Warn("Verifying administrator consent grant: " + lastProblem + "; retrying...")
		opts.Sleep(3 * time.Second)
	}
	return fmt.Errorf("administrator consent was not verified for SPA %s to API %s: %s", spaSPID, apiSPID, lastProblem)
}

func listPermissionGrants(ctx context.Context, graph *graphClient, opts Options, spaSPID string) ([]permissionGrant, error) {
	query := url.Values{}
	query.Set(queryFilterKey, "clientId eq '"+escapeOData(spaSPID)+"'")
	query.Set(querySelectKey, "id,clientId,consentType,principalId,resourceId,scope")
	const maxAttempts = 6
	var lastErr error
	for attempt := 1; attempt <= maxAttempts; attempt++ {
		var grants []permissionGrant
		_, err := graph.list(ctx, "/oauth2PermissionGrants?"+query.Encode(), &grants, "oauth2PermissionGrant")
		if err == nil {
			return grants, nil
		}
		lastErr = err
		if !isGrantLookupPropagationError(err) || attempt == maxAttempts {
			break
		}
		opts.Log.Warn("Service principal " + spaSPID + " is not visible in permission grants yet; retrying...")
		opts.Sleep(3 * time.Second)
	}
	return nil, graphActionError("read delegated permission grants", lastErr)
}

func isGrantLookupPropagationError(err error) bool {
	var graphErr *graphError
	if !asGraphError(err, &graphErr) || graphErr.Status != http.StatusNotFound {
		return false
	}
	message := strings.ToLower(graphErr.Message)
	return strings.Contains(message, "does not exist") ||
		strings.Contains(message, "reference-property objects are not present")
}

func matchingAdminGrants(grants []permissionGrant, apiSPID string) (permissionGrant, int) {
	var match permissionGrant
	count := 0
	for _, grant := range grants {
		if strings.EqualFold(grant.ResourceID, apiSPID) && strings.EqualFold(grant.ConsentType, "AllPrincipals") {
			match = grant
			count++
		}
	}
	return match, count
}

func reconcileAdminConsentGrant(ctx context.Context, graph *graphClient, opts Options, grant permissionGrant) error {
	if strings.TrimSpace(grant.Scope) == browserScopeValue {
		return nil
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would update administrator consent scope to least privilege " + browserScopeValue + ".")
		return nil
	}
	if err := graph.patch(ctx, "/oauth2PermissionGrants/"+url.PathEscape(grant.ID), map[string]any{"scope": browserScopeValue}); err != nil {
		return graphActionError("update administrator consent grant", err)
	}
	opts.Log.Success("Reconciled administrator consent scope to " + browserScopeValue)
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
