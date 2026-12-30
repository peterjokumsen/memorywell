package identity

import (
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha1"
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
	graphAppID              = "00000003-0000-0000-c000-000000000000"
	operatorCertificateName = "identity-operator.pem"
)

var operatorProvisioningPermissions = []string{
	"Application.ReadWrite.All",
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

func identityOperatorAppName(opts Options) string {
	return "memorywell-" + opts.Config.Environment + "-operator"
}

func needsOrganizationRead(opts Options) bool {
	return strings.TrimSpace(opts.lookup("ENTRA_TENANT_DOMAIN")) == "" &&
		strings.TrimSpace(opts.lookup("ENTRA_EXTERNAL_ID_ISSUER")) == "" &&
		strings.TrimSpace(opts.lookup("ENTRA_DISCOVERY_URL")) == ""
}

func requiredGraphPermissions(opts Options) []string {
	required := []string{
		"Application.ReadWrite.All",
		"DelegatedPermissionGrant.ReadWrite.All",
		"EventListener.ReadWrite.All",
		"IdentityProvider.Read.All",
	}
	if needsOrganizationRead(opts) {
		required = append(required, "Organization.Read.All")
	}
	return required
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

func missingTokenPermissions(token string, required []string) ([]string, error) {
	granted, err := tokenPermissionSet(token)
	if err != nil {
		return nil, err
	}
	var missing []string
	for _, permission := range required {
		if !granted[permission] {
			missing = append(missing, permission)
		}
	}
	return missing, nil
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
	return acquireIdentityGraphToken(ctx, opts, state, true)
}

func acquireIdentityGraphToken(ctx context.Context, opts Options, state *identityState, allowProvision bool) (string, map[string]any, error) {
	if token, configured, err := configuredOperatorToken(ctx, opts, state); configured {
		return token, nil, err
	}
	token, err := acquireGraphToken(ctx, opts.Az, state.tenantID)
	if err != nil {
		return "", nil, err
	}
	missing, err := missingTokenPermissions(token, requiredGraphPermissions(opts))
	if err != nil {
		return "", nil, err
	}
	if len(missing) == 0 {
		return token, nil, nil
	}
	if !allowProvision || opts.DryRun || !opts.Authorize {
		return "", nil, missingPermissionsError(opts, missing)
	}
	if provisionMissing, err := missingTokenPermissions(token, operatorProvisioningPermissions); err != nil {
		return "", nil, err
	} else if len(provisionMissing) > 0 {
		return "", nil, fmt.Errorf(
			"Azure CLI token cannot provision the identity operator application; missing Graph permission(s): %s. Grant them to the Azure CLI client or sign in with an existing operator service principal.",
			strings.Join(provisionMissing, ", "),
		)
	}
	graph := &graphClient{HTTP: opts.httpClient(), Token: token, Tenant: state.tenantID, DryRun: false, Log: opts.Log}
	credentials, updates, err := ensureOperatorApplication(ctx, graph, opts, state)
	if err != nil {
		return "", nil, err
	}
	appToken, err := acquireOperatorGraphToken(ctx, opts, credentials.ClientID, credentials.CertificatePath, state.tenantID)
	if err != nil {
		return "", nil, err
	}
	return appToken, updates, nil
}

func configuredOperatorToken(ctx context.Context, opts Options, state *identityState) (string, bool, error) {
	clientID := strings.TrimSpace(state.lookupString("operatorClientId"))
	if envClientID := strings.TrimSpace(opts.lookup("ENTRA_OPERATOR_CLIENT_ID")); envClientID != "" {
		clientID = envClientID
	}
	if clientID == "" {
		return "", false, nil
	}
	certificatePath := operatorCertificatePath(opts, state)
	token, err := acquireOperatorGraphToken(ctx, opts, clientID, certificatePath, state.tenantID)
	if err == nil {
		return token, true, nil
	}
	return "", true, fmt.Errorf("configured identity operator credential %s is unavailable: %w", clientID, err)
}

func missingPermissionsError(opts Options, missing []string) error {
	action := "Run `memwell identity bootstrap --authorize --admin-consent` once to provision a dedicated identity operator application, or configure ENTRA_OPERATOR_CLIENT_ID and ENTRA_OPERATOR_CERTIFICATE"
	if opts.DryRun {
		action = "Dry-run is read-only; run `memwell identity bootstrap --authorize --admin-consent` once to provision a dedicated identity operator application, or configure ENTRA_OPERATOR_CLIENT_ID and ENTRA_OPERATOR_CERTIFICATE"
	}
	return fmt.Errorf("Microsoft Graph token lacks required permissions: %s. %s.", strings.Join(missing, ", "), action)
}

func locateOperatorApplication(ctx context.Context, graph *graphClient, opts Options) (*application, error) {
	name := identityOperatorAppName(opts)
	matches, err := findApplicationsByDisplayName(ctx, graph, name)
	if err != nil {
		return nil, graphActionError("look up identity operator application", err)
	}
	if len(matches) > 1 {
		return nil, fmt.Errorf("multiple identity operator applications named %q exist; refusing duplicate selection", name)
	}
	if len(matches) == 1 {
		return &matches[0], nil
	}
	created := &application{}
	if err := graph.post(ctx, "/applications", map[string]any{
		"displayName":    name,
		"description":    "MemoryWell identity operator application (app-only Microsoft Graph permissions).",
		"signInAudience": defaultAudience,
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

func ensureOperatorApplication(ctx context.Context, graph *graphClient, opts Options, state *identityState) (operatorCredentials, map[string]any, error) {
	app, err := locateOperatorApplication(ctx, graph, opts)
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	servicePrincipalID, err := ensureServicePrincipal(ctx, graph, opts, app.AppID, "identity operator")
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	graphSP, roles, err := loadGraphAppRoles(ctx, graph)
	if err != nil {
		return operatorCredentials{}, nil, err
	}
	roleIDs, err := resolveOperatorRoleIDs(roles, requiredOperatorAppRoleValues(opts))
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
	if applicationHasRequiredRoles(app, roles) {
		return nil
	}
	access := make([]resourceAccess, 0, len(roles))
	for _, role := range roles {
		access = append(access, resourceAccess{ID: role.ID, Type: "Role"})
	}
	required := []requiredResourceAccess{{ResourceAppID: graphAppID, ResourceAccess: access}}
	if err := graph.patch(ctx, "/applications/"+url.PathEscape(app.ID), map[string]any{"requiredResourceAccess": required}); err != nil {
		return graphActionError("configure identity operator application permissions", err)
	}
	app.RequiredResourceAccess = required
	return nil
}

func applicationHasRequiredRoles(app *application, roles []graphAppRole) bool {
	want := map[string]bool{}
	for _, role := range roles {
		want[role.ID] = true
	}
	for _, resource := range app.RequiredResourceAccess {
		if !strings.EqualFold(resource.ResourceAppID, graphAppID) {
			continue
		}
		if len(resource.ResourceAccess) != len(want) {
			return false
		}
		for _, access := range resource.ResourceAccess {
			if access.Type != "Role" || !want[access.ID] {
				return false
			}
		}
		return true
	}
	return false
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

func ensureOperatorCertificate(ctx context.Context, graph *graphClient, opts Options, state *identityState, app *application) (string, error) {
	path := operatorCertificatePath(opts, state)
	if raw, err := os.ReadFile(path); err == nil {
		if certificate, _, parseErr := parseOperatorCertificate(raw); parseErr == nil && applicationHasCertificate(app, certificate) {
			return path, nil
		}
	}
	pemBytes, certificate, _, err := generateOperatorCertificate(opts.Now())
	if err != nil {
		return "", err
	}
	credential := keyCredential{
		DisplayName:         "memorywell identity operator",
		Type:                "AsymmetricX509Cert",
		Usage:               "Verify",
		Key:                 base64.StdEncoding.EncodeToString(certificate.Raw),
		CustomKeyIdentifier: base64.StdEncoding.EncodeToString(certificateThumbprint(certificate)),
	}
	if err := graph.patch(ctx, "/applications/"+url.PathEscape(app.ID), map[string]any{
		"keyCredentials": []keyCredential{credential},
	}); err != nil {
		return "", graphActionError("configure identity operator application certificate", err)
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return "", fmt.Errorf("create identity operator certificate directory: %w", err)
	}
	if err := config.WriteFileAtomic(path, pemBytes, 0o600); err != nil {
		return "", fmt.Errorf("write identity operator certificate: %w", err)
	}
	opts.Log.Success("Provisioned identity operator application certificate at " + path)
	return path, nil
}

func applicationHasCertificate(app *application, certificate *x509.Certificate) bool {
	want := base64.StdEncoding.EncodeToString(certificate.Raw)
	for _, credential := range app.KeyCredentials {
		if credential.Key == want {
			return true
		}
	}
	return false
}

func certificateThumbprint(certificate *x509.Certificate) []byte {
	sum := sha1.Sum(certificate.Raw)
	return sum[:]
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
	return certificate, key, nil
}

func acquireOperatorGraphToken(ctx context.Context, opts Options, clientID, certificatePath, tenant string) (string, error) {
	raw, err := os.ReadFile(certificatePath)
	if err != nil {
		return "", fmt.Errorf("read identity operator certificate %s: %w", certificatePath, err)
	}
	certificate, key, err := parseOperatorCertificate(raw)
	if err != nil {
		return "", err
	}
	tokenURL := fmt.Sprintf("https://login.microsoftonline.com/%s/oauth2/v2.0/token", tenant)
	assertion, err := signOperatorAssertion(certificate, key, clientID, tokenURL, opts.Now())
	if err != nil {
		return "", err
	}
	const maxAttempts = 6
	for attempt := 1; attempt <= maxAttempts; attempt++ {
		token, retry, err := requestOperatorGraphToken(ctx, opts, clientID, assertion, tokenURL, tenant)
		if err == nil {
			return token, nil
		}
		if !retry || attempt == maxAttempts {
			return "", err
		}
		opts.Log.Warn("Identity operator certificate is not visible in Microsoft Entra yet; retrying...")
		opts.Sleep(3 * time.Second)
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
	header, err := json.Marshal(map[string]any{
		"alg": "RS256",
		"typ": "JWT",
		"x5t": base64.RawURLEncoding.EncodeToString(certificateThumbprint(certificate)),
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
	signature, err := rsa.SignPKCS1v15(rand.Reader, key, crypto.SHA256, digest[:])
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
