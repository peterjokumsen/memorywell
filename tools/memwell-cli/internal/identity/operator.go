package identity

import (
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	_ "crypto/sha1" // registers SHA-1 for Entra-mandated X.509 certificate thumbprints
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

const (
	graphAppID                        = "00000003-0000-0000-c000-000000000000"
	operatorCertificateName           = "identity-operator.pem"
	operatorCredentialPrefix          = "memorywell identity operator"
	operatorRetryMaxAttempts          = 6
	operatorRetryDelay                = 3 * time.Second
	operatorRotationSuffixHint        = "--rotate-operator-certificate"
	permissionApplicationReadWriteAll = "Application.ReadWrite.All"
	graphApplicationsPath             = "/applications/"
	thumbprintLabel                   = "thumbprint="
)

var operatorProvisioningPermissions = []string{
	permissionApplicationReadWriteAll,
	"AppRoleAssignment.ReadWrite.All",
}

type graphAppRole struct {
	ID          string `json:"id"`
	Value       string `json:"value"`
	DisplayName string `json:"displayName"`
}

type graphServicePrincipal struct {
	ID       string         `json:"id"`
	AppID    string         `json:"appId"`
	AppRoles []graphAppRole `json:"appRoles"`
}

type appRoleAssignment struct {
	ID          string `json:"id"`
	AppRoleID   string `json:"appRoleId"`
	PrincipalID string `json:"principalId"`
	ResourceID  string `json:"resourceId"`
}

type operatorCredentials struct {
	ClientID           string
	AppObjectID        string
	ServicePrincipalID string
	CertificatePath    string
}

type graphTokenRequest struct {
	operation      string
	required       []string
	allowProvision bool
	prevalidate    func(context.Context, *graphClient) error
}

func identityOperatorAppName(opts Options) string {
	return "memorywell-" + opts.Config.Environment + "-operator"
}

func needsOrganizationRead(opts Options) bool {
	return strings.TrimSpace(opts.lookup("ENTRA_TENANT_DOMAIN")) == "" &&
		strings.TrimSpace(opts.lookup("ENTRA_EXTERNAL_ID_ISSUER")) == "" &&
		strings.TrimSpace(opts.lookup("ENTRA_DISCOVERY_URL")) == ""
}

// requiredGraphPermissions lists the delegated permissions needed for a
// mutating identity bootstrap.
func requiredGraphPermissions(opts Options) []string {
	required := []string{
		permissionApplicationReadWriteAll,
		"DelegatedPermissionGrant.ReadWrite.All",
		"EventListener.ReadWrite.All",
		"IdentityProvider.Read.All",
	}
	if needsOrganizationRead(opts) {
		required = append(required, "Organization.Read.All")
	}
	return required
}

// requiredBootstrapReadPermissions lists the read-only permissions needed for
// a bootstrap dry run. ReadWrite grants satisfy the corresponding Read grant.
func requiredBootstrapReadPermissions(opts Options) []string {
	required := []string{
		"Application.Read.All",
		"DelegatedPermissionGrant.Read.All",
		"EventListener.Read.All",
		"IdentityProvider.Read.All",
	}
	if needsOrganizationRead(opts) {
		required = append(required, "Organization.Read.All")
	}
	return required
}

// requiredReconcilePermissions is deliberately limited to the SPA application
// update permission (or read permission for a read-only dry run).
func requiredReconcilePermissions(dryRun bool) []string {
	if dryRun {
		return []string{"Application.Read.All"}
	}
	return []string{permissionApplicationReadWriteAll}
}

func requiredOperatorAppRoleValues(opts Options) []string {
	values := append([]string{}, requiredGraphPermissions(opts)...)
	sort.Strings(values)
	return values
}

func tokenPermissionSet(token string) (map[string]bool, error) {
	claims, err := decodeTokenClaims(token)
	if err != nil {
		return nil, fmt.Errorf("decode Microsoft Graph token claims: %w", err)
	}
	granted := map[string]bool{}
	if scopes, ok := claims["scp"].(string); ok {
		for _, scope := range strings.Fields(scopes) {
			granted[scope] = true
		}
	}
	switch roles := claims["roles"].(type) {
	case []any:
		for _, raw := range roles {
			if role, ok := raw.(string); ok {
				granted[role] = true
			}
		}
	case string:
		for _, role := range strings.Fields(roles) {
			granted[role] = true
		}
	}
	return granted, nil
}

func permissionGranted(granted map[string]bool, required string) bool {
	if granted[required] {
		return true
	}
	if strings.HasSuffix(required, ".Read.All") {
		write := strings.TrimSuffix(required, ".Read.All") + ".ReadWrite.All"
		return granted[write]
	}
	return false
}

func missingTokenPermissions(token string, required []string) ([]string, error) {
	granted, err := tokenPermissionSet(token)
	if err != nil {
		return nil, err
	}
	var missing []string
	for _, permission := range required {
		if !permissionGranted(granted, permission) {
			missing = append(missing, permission)
		}
	}
	return missing, nil
}

func validateTokenPermissions(token, tenant string, required []string) error {
	if err := validateGraphToken(tokenResponse{AccessToken: token, Tenant: tenant}, tenant); err != nil {
		return err
	}
	missing, err := missingTokenPermissions(token, required)
	if err != nil {
		return err
	}
	if len(missing) > 0 {
		return fmt.Errorf("Microsoft Graph token lacks required permissions: %s", strings.Join(missing, ", "))
	}
	return nil
}

func operatorCertificatePath(opts Options, state *identityState) string {
	if configured := strings.TrimSpace(opts.lookup("ENTRA_OPERATOR_CERTIFICATE")); configured != "" {
		return configured
	}
	if state == nil || state.outputsPath == "" {
		return operatorCertificateName
	}
	return filepath.Join(filepath.Dir(state.outputsPath), operatorCertificateName)
}

func acquireBootstrapToken(ctx context.Context, opts Options, state *identityState) (string, map[string]any, error) {
	required := requiredGraphPermissions(opts)
	if opts.DryRun {
		required = requiredBootstrapReadPermissions(opts)
	}
	return acquireIdentityGraphToken(ctx, opts, state, graphTokenRequest{
		operation:      "identity bootstrap",
		required:       required,
		allowProvision: !opts.DryRun,
		prevalidate: func(ctx context.Context, graph *graphClient) error {
			return validateConfiguredApplications(ctx, graph, opts, state)
		},
	})
}

func acquireReconcileToken(ctx context.Context, opts Options, state *identityState) (string, error) {
	token, _, err := acquireIdentityGraphToken(ctx, opts, state, graphTokenRequest{
		operation: "identity reconcile",
		required:  requiredReconcilePermissions(opts.DryRun),
	})
	return token, err
}

func acquireIdentityGraphToken(ctx context.Context, opts Options, state *identityState, req graphTokenRequest) (string, map[string]any, error) {
	operatorConfigured := hasConfiguredOperator(opts, state)
	rotate := opts.RotateOperatorCertificate && opts.Authorize && !opts.DryRun
	if rotate && !operatorConfigured {
		return "", nil, fmt.Errorf("operator certificate rotation requested but no identity operator application is configured; run bootstrap without %s first", operatorRotationSuffixHint)
	}
	if !rotate {
		if token, configured, err := configuredOperatorToken(ctx, opts, state, req.required); configured {
			return token, nil, err
		}
	}
	cliToken, err := acquireGraphToken(ctx, opts.Az, state.tenantID)
	if err != nil {
		return "", nil, err
	}
	missing, err := missingTokenPermissions(cliToken, req.required)
	if err != nil {
		return "", nil, err
	}
	if len(missing) == 0 && !rotate {
		return cliToken, nil, nil
	}
	if !rotate && (!req.allowProvision || opts.DryRun || !opts.Authorize) {
		return "", nil, missingPermissionsError(opts, missing, req.operation)
	}
	if err := requireOperatorProvisioningPermissions(cliToken, rotate); err != nil {
		return "", nil, err
	}
	return provisionOperatorWithCLIToken(ctx, opts, state, cliToken, req)
}

func hasConfiguredOperator(opts Options, state *identityState) bool {
	return strings.TrimSpace(state.lookupString("operatorClientId")) != "" ||
		strings.TrimSpace(opts.lookup("ENTRA_OPERATOR_CLIENT_ID")) != ""
}

func requireOperatorProvisioningPermissions(token string, rotate bool) error {
	missing, err := missingTokenPermissions(token, operatorProvisioningPermissions)
	if err != nil {
		return err
	}
	if len(missing) == 0 {
		return nil
	}
	action := "provision"
	if rotate {
		action = "rotate"
	}
	return fmt.Errorf(
		"Azure CLI token cannot %s the identity operator %s; missing Microsoft Graph permission(s): %s. Sign in with an authorized Azure CLI principal or configure an existing operator credential.",
		action, map[bool]string{true: "certificate", false: "application"}[rotate], strings.Join(missing, ", "),
	)
}

func provisionOperatorWithCLIToken(
	ctx context.Context,
	opts Options,
	state *identityState,
	cliToken string,
	req graphTokenRequest,
) (string, map[string]any, error) {
	cliGraph := &graphClient{HTTP: opts.httpClient(), Token: cliToken, Tenant: state.tenantID, DryRun: false, Log: opts.Log}
	if req.prevalidate != nil {
		if err := req.prevalidate(ctx, cliGraph); err != nil {
			return "", nil, err
		}
	}
	credentials, updates, err := ensureOperatorApplication(ctx, cliGraph, opts, state)
	if err != nil {
		return "", nil, err
	}
	appToken, err := acquireVerifiedOperatorToken(ctx, opts, state, credentials, req.required, true)
	if err != nil {
		return "", nil, err
	}
	return appToken, updates, nil
}

func configuredOperatorToken(ctx context.Context, opts Options, state *identityState, required []string) (string, bool, error) {
	clientID := strings.TrimSpace(state.lookupString("operatorClientId"))
	if envClientID := strings.TrimSpace(opts.lookup("ENTRA_OPERATOR_CLIENT_ID")); envClientID != "" {
		clientID = envClientID
	}
	if clientID == "" {
		return "", false, nil
	}
	certificatePath := operatorCertificatePath(opts, state)
	token, err := acquireOperatorGraphToken(ctx, opts, clientID, certificatePath, state.tenantID)
	if err != nil {
		return "", true, fmt.Errorf("configured identity operator credential %s is unavailable: %w; if the certificate is missing or unusable, pass %s with an authorized Azure CLI principal", clientID, err, operatorRotationSuffixHint)
	}
	if err := validateTokenPermissions(token, state.tenantID, required); err != nil {
		return "", true, fmt.Errorf("configured identity operator credential %s is not authorized for this operation: %w", clientID, err)
	}
	graph := &graphClient{HTTP: opts.httpClient(), Token: token, Tenant: state.tenantID, DryRun: true, Log: opts.Log}
	app, err := getApplicationByAppID(ctx, graph, clientID)
	if err != nil {
		return "", true, graphActionError("verify configured identity operator application", err)
	}
	if app == nil {
		return "", true, fmt.Errorf("configured identity operator application %s was not found in tenant %s; refusing to create a replacement", clientID, state.tenantID)
	}
	if err := validateRecordedAppObjectID(app, state, "operatorAppObjectId", labelIdentityOperator); err != nil {
		return "", true, err
	}
	if err := validateApplicationOwnership(app, opts, appRoleOperator, true, ""); err != nil {
		return "", true, err
	}
	return token, true, nil
}

func missingPermissionsError(opts Options, missing []string, operation string) error {
	action := "Run `memwell identity bootstrap --authorize --admin-consent` once to provision a dedicated identity operator application, or configure ENTRA_OPERATOR_CLIENT_ID and ENTRA_OPERATOR_CERTIFICATE"
	if opts.DryRun {
		action = "Dry-run is read-only; run `memwell identity bootstrap --authorize --admin-consent` once to provision a dedicated identity operator application, or configure ENTRA_OPERATOR_CLIENT_ID and ENTRA_OPERATOR_CERTIFICATE"
	}
	if operation == "" {
		operation = "identity mutation"
	}
	return fmt.Errorf("Microsoft Graph token lacks required permissions for %s: %s. %s.", operation, strings.Join(missing, ", "), action)
}

func locateOperatorApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState, requiredRoles []graphAppRole) (*application, error) {
	if explicitID := configuredOperatorClientID(opts, state); explicitID != "" {
		return loadConfiguredOperatorApplication(ctx, graph, opts, state, explicitID)
	}
	name := identityOperatorAppName(opts)
	matches, err := findApplicationsByDisplayName(ctx, graph, name)
	if err != nil {
		return nil, graphActionError("look up identity operator application", err)
	}
	switch len(matches) {
	case 0:
		return createOperatorApplication(ctx, graph, opts, name)
	case 1:
		return adoptOperatorApplication(opts, state, &matches[0], requiredRoles)
	default:
		return nil, fmt.Errorf("multiple identity operator applications named %q exist; refusing duplicate selection", name)
	}
}

func configuredOperatorClientID(opts Options, state *identityState) string {
	if explicitID := strings.TrimSpace(opts.lookup("ENTRA_OPERATOR_CLIENT_ID")); explicitID != "" {
		return explicitID
	}
	return strings.TrimSpace(state.lookupString("operatorClientId"))
}

func loadConfiguredOperatorApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState, explicitID string) (*application, error) {
	app, err := getApplicationByAppID(ctx, graph, explicitID)
	if err != nil {
		return nil, graphActionError("read configured identity operator application", err)
	}
	if app == nil {
		return nil, fmt.Errorf("configured identity operator application %s was not found in tenant %s; refusing to create a replacement", explicitID, state.tenantID)
	}
	if err := validateRecordedAppObjectID(app, state, "operatorAppObjectId", labelIdentityOperator); err != nil {
		return nil, err
	}
	if err := validateApplicationOwnership(app, opts, appRoleOperator, true, ""); err != nil {
		return nil, err
	}
	return app, nil
}

func adoptOperatorApplication(opts Options, state *identityState, app *application, requiredRoles []graphAppRole) (*application, error) {
	allowUntagged := legacyOperatorAdoptionVerified(app, opts, state, requiredRoles)
	if err := validateApplicationOwnership(app, opts, appRoleOperator, allowUntagged,
		"untagged identity operator application discovered by display name is not verified MemoryWell ownership; set ENTRA_OPERATOR_CLIENT_ID with verified credentials or remove the unrelated application"); err != nil {
		return nil, err
	}
	if err := validateRecordedAppObjectID(app, state, "operatorAppObjectId", labelIdentityOperator); err != nil {
		return nil, err
	}
	opts.logLegacyOperatorAdoption(app, allowUntagged && !hasOwnershipTags(app.Tags))
	return app, nil
}

func createOperatorApplication(ctx context.Context, graph *graphClient, opts Options, name string) (*application, error) {
	created := &application{}
	if err := graph.post(ctx, "/applications", map[string]any{
		"displayName":    name,
		"description":    "MemoryWell identity operator application (app-only Microsoft Graph permissions).",
		"signInAudience": defaultAudience,
		"tags":           desiredAppTags(opts, appRoleOperator),
	}, created); err != nil {
		return nil, graphActionError("create identity operator application", err)
	}
	if created.ID == "" || created.AppID == "" {
		return nil, fmt.Errorf("Microsoft Graph created the identity operator application without an id or appId")
	}
	created.DisplayName = name
	created.SignInAudience = defaultAudience
	opts.Log.Success("Created identity operator application " + name)
	return created, nil
}

func legacyOperatorAdoptionVerified(app *application, opts Options, state *identityState, requiredRoles []graphAppRole) bool {
	if app == nil {
		return false
	}
	if !strings.EqualFold(strings.TrimSpace(app.DisplayName), identityOperatorAppName(opts)) ||
		!strings.EqualFold(strings.TrimSpace(app.SignInAudience), defaultAudience) {
		return false
	}
	if envID := strings.TrimSpace(opts.lookup("ENTRA_OPERATOR_CLIENT_ID")); envID != "" && strings.EqualFold(envID, app.AppID) {
		return true
	}
	if state != nil {
		if savedID := strings.TrimSpace(state.lookupString("operatorClientId")); savedID != "" && strings.EqualFold(savedID, app.AppID) {
			return true
		}
	}
	if path := operatorCertificatePath(opts, state); path != "" {
		certificate, key, parseErr := parseOperatorCertificateFile(path)
		if parseErr == nil && validateOperatorCertificate(certificate, key, opts.Now()) == nil &&
			findMatchingCredential(app, certificate) != nil {
			return true
		}
	}
	if hasManagedOperatorCredential(app) {
		return true
	}
	return operatorRequiredAccessShapeMatches(app, requiredRoles)
}

func parseOperatorCertificateFile(path string) (*x509.Certificate, *rsa.PrivateKey, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, nil, err
	}
	return parseOperatorCertificate(raw)
}

func operatorRequiredAccessShapeMatches(app *application, requiredRoles []graphAppRole) bool {
	wanted := requiredRoleIDSet(requiredRoles)
	if len(wanted) == 0 {
		return false
	}
	found, ok := operatorGraphRoleIDSet(app)
	if !ok || len(found) != len(wanted) {
		return false
	}
	for id := range wanted {
		if !found[id] {
			return false
		}
	}
	return true
}

func requiredRoleIDSet(roles []graphAppRole) map[string]bool {
	ids := map[string]bool{}
	for _, role := range roles {
		id := strings.ToLower(strings.TrimSpace(role.ID))
		if id == "" {
			return nil
		}
		ids[id] = true
	}
	return ids
}

func operatorGraphRoleIDSet(app *application) (map[string]bool, bool) {
	found := map[string]bool{}
	matchedGraphResource := false
	for _, entry := range app.RequiredResourceAccess {
		if !strings.EqualFold(strings.TrimSpace(entry.ResourceAppID), graphAppID) {
			continue
		}
		matchedGraphResource = true
		if !collectRoleAccessIDs(entry.ResourceAccess, found) {
			return nil, false
		}
	}
	if !matchedGraphResource {
		return nil, false
	}
	return found, true
}

func collectRoleAccessIDs(accesses []resourceAccess, found map[string]bool) bool {
	for _, access := range accesses {
		if !strings.EqualFold(strings.TrimSpace(access.Type), "Role") {
			return false
		}
		id := strings.ToLower(strings.TrimSpace(access.ID))
		if id == "" || found[id] {
			return false
		}
		found[id] = true
	}
	return true
}

func (o Options) logLegacyOperatorAdoption(app *application, adopted bool) {
	if !adopted || o.Log == nil {
		return
	}
	o.Log.Warn("Adopting verified legacy untagged MemoryWell identity operator application " + app.AppID + " and adding ownership tags.")
}

func ensureOperatorApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState) (operatorCredentials, map[string]any, error) {
	graphSP, roles, err := loadGraphAppRoles(ctx, graph)
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	roleIDs, err := resolveOperatorRoleIDs(roles, requiredOperatorAppRoleValues(opts))
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	app, err := locateOperatorApplication(ctx, graph, opts, state, roleIDs)
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	if !ownershipTagsMatch(app.Tags, opts, appRoleOperator) {
		tags := mergeOwnershipTags(app.Tags, desiredAppTags(opts, appRoleOperator))
		if err := graph.patch(ctx, graphApplicationsPath+url.PathEscape(app.ID), map[string]any{"tags": tags}); err != nil {
			return operatorCredentials{}, nil, graphActionError("tag identity operator application ownership", err)
		}
		app.Tags = tags
	}
	servicePrincipalID, err := ensureServicePrincipal(ctx, graph, opts, app.AppID, labelIdentityOperator, state.lookupString("operatorServicePrincipalId"))
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	if err := ensureOperatorRequiredAccess(ctx, graph, app, roleIDs); err != nil {
		return operatorCredentials{}, nil, err
	}
	if err := ensureOperatorRoleAssignments(ctx, graph, opts, servicePrincipalID, graphSP.ID, roleIDs); err != nil {
		return operatorCredentials{}, nil, err
	}
	certificatePath, err := ensureOperatorCertificate(ctx, graph, opts, state, app)
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	updates := map[string]any{
		"operatorClientId":           app.AppID,
		"operatorAppObjectId":        app.ID,
		"operatorServicePrincipalId": servicePrincipalID,
	}
	return operatorCredentials{
		ClientID:           app.AppID,
		AppObjectID:        app.ID,
		ServicePrincipalID: servicePrincipalID,
		CertificatePath:    certificatePath,
	}, updates, nil
}

func loadGraphAppRoles(ctx context.Context, graph *graphClient) (graphServicePrincipal, []graphAppRole, error) {
	query := url.Values{}
	query.Set(queryFilterKey, "appId eq '"+graphAppID+"'")
	query.Set(querySelectKey, "id,appId,appRoles")
	var principals []graphServicePrincipal
	if _, err := graph.list(ctx, "/servicePrincipals?"+query.Encode(), &principals, "servicePrincipal"); err != nil {
		return graphServicePrincipal{}, nil, graphActionError("read Microsoft Graph service principal roles", err)
	}
	if len(principals) != 1 {
		return graphServicePrincipal{}, nil, fmt.Errorf("expected one Microsoft Graph service principal, found %d", len(principals))
	}
	return principals[0], principals[0].AppRoles, nil
}

func resolveOperatorRoleIDs(roles []graphAppRole, values []string) ([]graphAppRole, error) {
	byValue := map[string]graphAppRole{}
	for _, role := range roles {
		if role.Value != "" && role.ID != "" {
			byValue[role.Value] = role
		}
	}
	resolved := make([]graphAppRole, 0, len(values))
	for _, value := range values {
		role, ok := byValue[value]
		if !ok {
			return nil, fmt.Errorf("Microsoft Graph application permission %q was not found on the Graph service principal", value)
		}
		resolved = append(resolved, role)
	}
	return resolved, nil
}

func ensureOperatorRequiredAccess(ctx context.Context, graph *graphClient, app *application, roles []graphAppRole) error {
	access := make([]resourceAccess, 0, len(roles))
	for _, role := range roles {
		access = append(access, resourceAccess{ID: role.ID, Type: "Role"})
	}
	desired := make([]requiredResourceAccess, 0, len(app.RequiredResourceAccess)+1)
	for _, entry := range app.RequiredResourceAccess {
		if !strings.EqualFold(entry.ResourceAppID, graphAppID) {
			desired = append(desired, entry)
		}
	}
	desired = append(desired, requiredResourceAccess{ResourceAppID: graphAppID, ResourceAccess: access})
	if requiredResourceAccessEqual(app.RequiredResourceAccess, desired) {
		return nil
	}
	if err := graph.patch(ctx, graphApplicationsPath+url.PathEscape(app.ID), map[string]any{"requiredResourceAccess": desired}); err != nil {
		return graphActionError("configure identity operator application permissions", err)
	}
	app.RequiredResourceAccess = desired
	return nil
}

func ensureOperatorRoleAssignments(ctx context.Context, graph *graphClient, opts Options, operatorSPID, graphSPID string, roles []graphAppRole) error {
	path := "/servicePrincipals/" + url.PathEscape(operatorSPID) + "/appRoleAssignments"
	var existing []appRoleAssignment
	if _, err := graph.list(ctx, path, &existing, "appRoleAssignment"); err != nil {
		return graphActionError("list identity operator application permissions", err)
	}
	granted := map[string]bool{}
	for _, assignment := range existing {
		if strings.EqualFold(assignment.ResourceID, graphSPID) {
			granted[assignment.AppRoleID] = true
		}
	}
	for _, role := range roles {
		if granted[role.ID] {
			continue
		}
		if err := graph.post(ctx, path, map[string]any{
			"principalId": operatorSPID,
			"resourceId":  graphSPID,
			"appRoleId":   role.ID,
		}, nil); err != nil {
			return graphActionError("grant identity operator application permission "+role.Value, err)
		}
		granted[role.ID] = true
		opts.Log.Success("Granted identity operator application permission " + role.Value)
	}
	return nil
}

func operatorCredentialDisplayName(opts Options) string {
	return operatorCredentialPrefix + " (" + opts.Config.BaseName + "/" + opts.Config.Environment + ")"
}

func isManagedOperatorCredential(credential keyCredential) bool {
	return strings.HasPrefix(strings.ToLower(strings.TrimSpace(credential.DisplayName)), operatorCredentialPrefix)
}

func credentialMatchesCertificate(credential keyCredential, certificate *x509.Certificate) bool {
	if credential.Key != "" && credential.Key == base64.StdEncoding.EncodeToString(certificate.Raw) {
		return true
	}
	thumbprint := base64.StdEncoding.EncodeToString(certificateThumbprint(certificate))
	return credential.CustomKeyIdentifier != "" && credential.CustomKeyIdentifier == thumbprint
}

func findMatchingCredential(app *application, certificate *x509.Certificate) *keyCredential {
	for i := range app.KeyCredentials {
		if credentialMatchesCertificate(app.KeyCredentials[i], certificate) {
			return &app.KeyCredentials[i]
		}
	}
	return nil
}

func hasManagedOperatorCredential(app *application) bool {
	for _, credential := range app.KeyCredentials {
		if isManagedOperatorCredential(credential) {
			return true
		}
	}
	return false
}

func sanitizeCredentialForPatch(credential keyCredential) keyCredential {
	return keyCredential{
		DisplayName:         credential.DisplayName,
		KeyID:               credential.KeyID,
		Type:                credential.Type,
		Usage:               credential.Usage,
		Key:                 credential.Key,
		CustomKeyIdentifier: credential.CustomKeyIdentifier,
		StartDateTime:       credential.StartDateTime,
		EndDateTime:         credential.EndDateTime,
	}
}

func ensureOperatorCertificate(ctx context.Context, graph *graphClient, opts Options, state *identityState, app *application) (string, error) {
	path := operatorCertificatePath(opts, state)
	now := opts.Now()
	localCertificate, fileExists, err := loadLocalOperatorCertificate(path, opts, now)
	if err != nil {
		return "", err
	}
	if localCertificate != nil && !opts.RotateOperatorCertificate {
		return reuseOrRegisterLocalOperatorCertificate(ctx, graph, opts, app, path, localCertificate, now)
	}
	if !opts.RotateOperatorCertificate && !fileExists && hasManagedOperatorCredential(app) {
		return "", fmt.Errorf("identity operator certificate %s is missing but a MemoryWell operator credential is registered; pass %s to mint a replacement while preserving unrelated credentials", path, operatorRotationSuffixHint)
	}
	return mintAndRegisterOperatorCertificate(ctx, graph, opts, app, path, now)
}

func loadLocalOperatorCertificate(path string, opts Options, now time.Time) (*x509.Certificate, bool, error) {
	raw, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, fmt.Errorf("read identity operator certificate %s: %w", path, err)
	}
	if info, statErr := os.Stat(path); statErr == nil && info.Mode().Perm()&0o077 != 0 && !opts.RotateOperatorCertificate {
		return nil, true, fmt.Errorf("existing identity operator certificate %s has insecure permissions %o (require 0600 or stricter)", path, info.Mode().Perm())
	}
	certificate, key, parseErr := parseOperatorCertificate(raw)
	if parseErr != nil {
		if !opts.RotateOperatorCertificate {
			return nil, true, fmt.Errorf("existing identity operator certificate %s is invalid (%v); pass %s to mint a replacement while preserving unrelated credentials", path, parseErr, operatorRotationSuffixHint)
		}
		return nil, true, nil
	}
	if err := validateOperatorCertificate(certificate, key, now); err != nil {
		if !opts.RotateOperatorCertificate {
			return nil, true, fmt.Errorf("existing identity operator certificate %s is unusable (%v); pass %s to mint a replacement while preserving unrelated credentials", path, err, operatorRotationSuffixHint)
		}
		return nil, true, nil
	}
	return certificate, true, nil
}

func reuseOrRegisterLocalOperatorCertificate(
	ctx context.Context,
	graph *graphClient,
	opts Options,
	app *application,
	path string,
	certificate *x509.Certificate,
	now time.Time,
) (string, error) {
	if credential := findMatchingCredential(app, certificate); credential != nil {
		if credentialExpired(*credential, now) {
			return "", fmt.Errorf("registered identity operator credential %s is expired; pass %s to rotate it without altering unrelated credentials", credentialIdentity(*credential, certificate), operatorRotationSuffixHint)
		}
		opts.Log.Detail("Reusing identity operator certificate " + path + " (" + credentialIdentity(*credential, certificate) + ")")
		return path, nil
	}
	if hasManagedOperatorCredential(app) {
		return "", fmt.Errorf("local identity operator certificate %s does not match the registered MemoryWell operator credential; pass %s to rotate it without altering unrelated credentials", path, operatorRotationSuffixHint)
	}
	if err := registerOperatorCredential(ctx, graph, opts, app, certificate, app.KeyCredentials); err != nil {
		return "", err
	}
	return path, nil
}

func mintAndRegisterOperatorCertificate(
	ctx context.Context,
	graph *graphClient,
	opts Options,
	app *application,
	path string,
	now time.Time,
) (string, error) {
	pemBytes, certificate, _, err := generateOperatorCertificate(now)
	if err != nil {
		return "", err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return "", fmt.Errorf("create identity operator certificate directory: %w", err)
	}
	if err := config.WriteFileAtomic(path, pemBytes, 0o600); err != nil {
		return "", fmt.Errorf("write identity operator certificate: %w", err)
	}
	if err := registerOperatorCredential(ctx, graph, opts, app, certificate, app.KeyCredentials); err != nil {
		return "", fmt.Errorf("certificate written to %s but registering it failed: %w; re-run the same bootstrap (or %s for rotation) to reconcile", path, err, operatorRotationSuffixHint)
	}
	opts.Log.Success("Provisioned identity operator application certificate at " + path + " (" + certificateSummary(certificate) + ")")
	return path, nil
}

func registerOperatorCredential(
	ctx context.Context,
	graph *graphClient,
	opts Options,
	app *application,
	certificate *x509.Certificate,
	existing []keyCredential,
) error {
	preserved := make([]keyCredential, 0, len(existing)+1)
	var removed []string
	for _, credential := range existing {
		if isManagedOperatorCredential(credential) {
			removed = append(removed, credentialIdentity(credential, nil))
			continue
		}
		preserved = append(preserved, sanitizeCredentialForPatch(credential))
	}
	credential := keyCredential{
		DisplayName:         operatorCredentialDisplayName(opts),
		Type:                "AsymmetricX509Cert",
		Usage:               "Verify",
		Key:                 base64.StdEncoding.EncodeToString(certificate.Raw),
		CustomKeyIdentifier: base64.StdEncoding.EncodeToString(certificateThumbprint(certificate)),
	}
	updated := append(preserved, credential)
	if err := graph.patch(ctx, graphApplicationsPath+url.PathEscape(app.ID), map[string]any{
		"keyCredentials": updated,
	}); err != nil {
		return graphActionError("register identity operator application certificate", err)
	}
	app.KeyCredentials = updated
	if len(removed) > 0 {
		opts.Log.Warn("Rotated MemoryWell operator credentials; removed: " + strings.Join(removed, ", "))
		opts.Log.Info("Verify remaining credentials with `az ad app credential list --id " + app.AppID + "` and revoke stale entries with `az ad app credential delete --id " + app.AppID + " --key-id <key-id>`; unrelated owner credentials were preserved.")
	}
	return nil
}

func credentialExpired(credential keyCredential, now time.Time) bool {
	if strings.TrimSpace(credential.EndDateTime) == "" {
		return false
	}
	parsed, err := time.Parse(time.RFC3339, strings.TrimSpace(credential.EndDateTime))
	if err != nil {
		return false
	}
	return !now.Before(parsed)
}

func credentialIdentity(credential keyCredential, certificate *x509.Certificate) string {
	parts := []string{}
	if credential.DisplayName != "" {
		parts = append(parts, "name="+credential.DisplayName)
	}
	if credential.KeyID != "" {
		parts = append(parts, "keyId="+credential.KeyID)
	}
	if credential.CustomKeyIdentifier != "" {
		parts = append(parts, thumbprintLabel+credential.CustomKeyIdentifier)
	} else if certificate != nil {
		parts = append(parts, thumbprintLabel+base64.StdEncoding.EncodeToString(certificateThumbprint(certificate)))
	}
	if credential.EndDateTime != "" {
		parts = append(parts, "expires="+credential.EndDateTime)
	}
	return strings.Join(parts, " ")
}

func certificateSummary(certificate *x509.Certificate) string {
	return thumbprintLabel + base64.StdEncoding.EncodeToString(certificateThumbprint(certificate)) + ", expires=" + certificate.NotAfter.UTC().Format(time.RFC3339)
}

func validateOperatorCertificate(certificate *x509.Certificate, key *rsa.PrivateKey, now time.Time) error {
	if certificate == nil || key == nil {
		return fmt.Errorf("certificate and private key are required")
	}
	publicKey, ok := certificate.PublicKey.(*rsa.PublicKey)
	if !ok || !publicKey.Equal(&key.PublicKey) {
		return fmt.Errorf("private key does not match certificate public key")
	}
	if now.Before(certificate.NotBefore) {
		return fmt.Errorf("certificate is not valid before %s", certificate.NotBefore.UTC().Format(time.RFC3339))
	}
	if !now.Before(certificate.NotAfter) {
		return fmt.Errorf("certificate expired at %s", certificate.NotAfter.UTC().Format(time.RFC3339))
	}
	return nil
}

func certificateThumbprint(certificate *x509.Certificate) []byte {
	hash := crypto.SHA1.New()
	_, _ = hash.Write(certificate.Raw)
	return hash.Sum(nil)
}

func generateOperatorCertificate(now time.Time) ([]byte, *x509.Certificate, *rsa.PrivateKey, error) {
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		return nil, nil, nil, fmt.Errorf("generate identity operator private key: %w", err)
	}
	serialLimit := new(big.Int).Lsh(big.NewInt(1), 128)
	serial, err := rand.Int(rand.Reader, serialLimit)
	if err != nil {
		return nil, nil, nil, fmt.Errorf("generate identity operator certificate serial: %w", err)
	}
	template := &x509.Certificate{
		SerialNumber: serial,
		Subject:      pkix.Name{CommonName: "memorywell-identity-operator"},
		NotBefore:    now.Add(-5 * time.Minute),
		NotAfter:     now.Add(365 * 24 * time.Hour),
		KeyUsage:     x509.KeyUsageDigitalSignature,
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth},
	}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		return nil, nil, nil, fmt.Errorf("create identity operator certificate: %w", err)
	}
	certificate, err := x509.ParseCertificate(der)
	if err != nil {
		return nil, nil, nil, fmt.Errorf("parse identity operator certificate: %w", err)
	}
	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		return nil, nil, nil, fmt.Errorf("encode identity operator private key: %w", err)
	}
	pemBytes := append(
		pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}),
		pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER})...,
	)
	return pemBytes, certificate, key, nil
}

func parseOperatorCertificate(pemBytes []byte) (*x509.Certificate, *rsa.PrivateKey, error) {
	var certificate *x509.Certificate
	var key *rsa.PrivateKey
	for remaining := pemBytes; len(remaining) > 0; {
		block, rest := pem.Decode(remaining)
		if block == nil {
			break
		}
		remaining = rest
		switch block.Type {
		case "CERTIFICATE":
			parsed, err := x509.ParseCertificate(block.Bytes)
			if err != nil {
				return nil, nil, fmt.Errorf("parse certificate: %w", err)
			}
			certificate = parsed
		case "PRIVATE KEY":
			parsed, err := x509.ParsePKCS8PrivateKey(block.Bytes)
			if err != nil {
				return nil, nil, fmt.Errorf("parse private key: %w", err)
			}
			rsaKey, ok := parsed.(*rsa.PrivateKey)
			if !ok {
				return nil, nil, fmt.Errorf("operator private key is not RSA")
			}
			key = rsaKey
		case "RSA PRIVATE KEY":
			parsed, err := x509.ParsePKCS1PrivateKey(block.Bytes)
			if err != nil {
				return nil, nil, fmt.Errorf("parse RSA private key: %w", err)
			}
			key = parsed
		}
	}
	if certificate == nil || key == nil {
		return nil, nil, fmt.Errorf("operator certificate file must contain both certificate and private key")
	}
	publicKey, ok := certificate.PublicKey.(*rsa.PublicKey)
	if !ok || !publicKey.Equal(&key.PublicKey) {
		return nil, nil, fmt.Errorf("operator private key does not match certificate public key")
	}
	return certificate, key, nil
}

func acquireVerifiedOperatorToken(
	ctx context.Context,
	opts Options,
	state *identityState,
	credentials operatorCredentials,
	required []string,
	retryPermissions bool,
) (string, error) {
	var lastErr error
	for attempt := 1; attempt <= operatorRetryMaxAttempts; attempt++ {
		token, err := acquireOperatorGraphToken(ctx, opts, credentials.ClientID, credentials.CertificatePath, state.tenantID)
		if err != nil {
			return "", err
		}
		missing, err := missingTokenPermissions(token, required)
		if err != nil {
			return "", err
		}
		if len(missing) == 0 {
			return token, nil
		}
		lastErr = fmt.Errorf(
			"identity operator token for client %s lacks required Microsoft Graph permissions: %s; verify role assignments/consent and propagation before retrying",
			credentials.ClientID, strings.Join(missing, ", "),
		)
		if !retryPermissions || attempt == operatorRetryMaxAttempts {
			break
		}
		opts.Log.Warn("Identity operator token does not expose newly assigned Microsoft Graph permissions yet; retrying...")
		opts.Sleep(operatorRetryDelay)
	}
	return "", lastErr
}

func acquireOperatorGraphToken(ctx context.Context, opts Options, clientID, certificatePath, tenant string) (string, error) {
	if info, statErr := os.Stat(certificatePath); statErr == nil && info.Mode().Perm()&0o077 != 0 {
		return "", fmt.Errorf("identity operator certificate %s has insecure permissions %o (require 0600 or stricter)", certificatePath, info.Mode().Perm())
	}
	raw, err := os.ReadFile(certificatePath)
	if err != nil {
		return "", fmt.Errorf("read identity operator certificate %s: %w", certificatePath, err)
	}
	certificate, key, err := parseOperatorCertificate(raw)
	if err != nil {
		return "", err
	}
	if err := validateOperatorCertificate(certificate, key, opts.Now()); err != nil {
		return "", err
	}
	tokenURL := fmt.Sprintf("https://login.microsoftonline.com/%s/oauth2/v2.0/token", tenant)
	assertion, err := signOperatorAssertion(certificate, key, clientID, tokenURL, opts.Now())
	if err != nil {
		return "", err
	}
	for attempt := 1; attempt <= operatorRetryMaxAttempts; attempt++ {
		token, retry, err := requestOperatorGraphToken(ctx, opts, clientID, assertion, tokenURL, tenant)
		if err == nil {
			return token, nil
		}
		if !retry || attempt == operatorRetryMaxAttempts {
			return "", err
		}
		opts.Log.Warn("Identity operator certificate is not visible in Microsoft Entra yet; retrying...")
		opts.Sleep(operatorRetryDelay)
	}
	return "", fmt.Errorf("identity operator token acquisition did not complete")
}

func requestOperatorGraphToken(
	ctx context.Context,
	opts Options,
	clientID, assertion, tokenURL, tenant string,
) (token string, retry bool, err error) {
	form := url.Values{
		"grant_type":            {"client_credentials"},
		"client_id":             {clientID},
		"scope":                 {"https://graph.microsoft.com/.default"},
		"client_assertion_type": {"urn:ietf:params:oauth:client-assertion-type:jwt-bearer"},
		"client_assertion":      {assertion},
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, tokenURL, strings.NewReader(form.Encode()))
	if err != nil {
		return "", false, fmt.Errorf("create identity operator token request: %w", err)
	}
	request.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	response, err := opts.httpClient().Do(request)
	if err != nil {
		return "", false, fmt.Errorf("request identity operator token: %w", err)
	}
	defer response.Body.Close()
	rawResponse, err := readLimitedResponse(response)
	if err != nil {
		return "", false, err
	}
	if response.StatusCode != http.StatusOK {
		return "", isCertificatePropagationFailure(rawResponse), fmt.Errorf(
			"identity operator token endpoint returned HTTP %d: %s",
			response.StatusCode, compactError(string(rawResponse)),
		)
	}
	var payload struct {
		AccessToken string `json:"access_token"`
	}
	if err := json.Unmarshal(rawResponse, &payload); err != nil || strings.TrimSpace(payload.AccessToken) == "" {
		return "", false, fmt.Errorf("identity operator token endpoint returned an invalid response")
	}
	if err := validateGraphToken(tokenResponse{AccessToken: strings.TrimSpace(payload.AccessToken)}, tenant); err != nil {
		return "", false, err
	}
	return strings.TrimSpace(payload.AccessToken), false, nil
}

func isCertificatePropagationFailure(body []byte) bool {
	text := string(body)
	return strings.Contains(text, "AADSTS700027") || strings.Contains(text, "AADSTS7000215")
}

func signOperatorAssertion(certificate *x509.Certificate, key *rsa.PrivateKey, clientID, audience string, now time.Time) (string, error) {
	thumbprintSHA256 := sha256.Sum256(certificate.Raw)
	header, err := json.Marshal(map[string]any{
		"alg":      "PS256",
		"typ":      "JWT",
		"x5t":      base64.RawURLEncoding.EncodeToString(certificateThumbprint(certificate)),
		"x5t#S256": base64.RawURLEncoding.EncodeToString(thumbprintSHA256[:]),
	})
	if err != nil {
		return "", err
	}
	jtiBytes := make([]byte, 16)
	if _, err := rand.Read(jtiBytes); err != nil {
		return "", fmt.Errorf("generate operator assertion id: %w", err)
	}
	payload, err := json.Marshal(map[string]any{
		"aud": audience,
		"iss": clientID,
		"sub": clientID,
		"jti": hex.EncodeToString(jtiBytes),
		"nbf": now.Add(-time.Minute).Unix(),
		"exp": now.Add(10 * time.Minute).Unix(),
	})
	if err != nil {
		return "", err
	}
	unsigned := base64.RawURLEncoding.EncodeToString(header) + "." + base64.RawURLEncoding.EncodeToString(payload)
	digest := sha256.Sum256([]byte(unsigned))
	signature, err := rsa.SignPSS(rand.Reader, key, crypto.SHA256, digest[:], &rsa.PSSOptions{
		SaltLength: rsa.PSSSaltLengthEqualsHash,
		Hash:       crypto.SHA256,
	})
	if err != nil {
		return "", fmt.Errorf("sign operator assertion: %w", err)
	}
	return unsigned + "." + base64.RawURLEncoding.EncodeToString(signature), nil
}

func readLimitedResponse(response *http.Response) ([]byte, error) {
	raw, err := io.ReadAll(io.LimitReader(response.Body, 1<<20))
	if err != nil {
		return nil, fmt.Errorf("read identity operator response: %w", err)
	}
	return raw, nil
}
