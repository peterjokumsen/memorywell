package identity

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const testTenant = "11111111-1111-1111-1111-111111111111"

type mutationRecord struct {
	Method string
	Path   string
	Body   map[string]any
}

type fakeEntra struct {
	mu                  sync.Mutex
	tenant              string
	domain              string
	apps                map[string]map[string]any
	sps                 map[string]map[string]any
	grants              map[string]map[string]any
	flows               map[string]map[string]any
	roleAssignments     map[string]map[string]any
	providers           []map[string]any
	mutations           []mutationRecord
	nextID              int
	forbid              func(method, path string) bool
	discoveryURL        string
	tokenRequests       int
	tokenFailures       int
	spFailures          int
	grantFailures       int
	lastTokenForm       url.Values
	operatorTokenScopes []string
}

func newFakeEntra() *fakeEntra {
	tenant := testTenant
	return &fakeEntra{
		tenant:          tenant,
		domain:          "memorywelldev",
		apps:            map[string]map[string]any{},
		sps:             map[string]map[string]any{},
		grants:          map[string]map[string]any{},
		flows:           map[string]map[string]any{},
		roleAssignments: map[string]map[string]any{},
		providers: []map[string]any{
			{"@odata.type": "#microsoft.graph.builtInIdentityProvider", "id": "EmailOtpSignup-OAUTH", "displayName": "Email One Time Passcode", "identityProviderType": "EmailOTP"},
		},
		discoveryURL: "https://memorywelldev.ciamlogin.com/" + tenant + "/v2.0/.well-known/openid-configuration",
		nextID:       1,
	}
}

func (f *fakeEntra) issuer() string {
	return "https://" + f.tenant + ".ciamlogin.com/" + f.tenant + "/v2.0"
}

func (f *fakeEntra) metadata() map[string]any {
	issuer := f.issuer()
	return map[string]any{
		"issuer":                 issuer,
		"authorization_endpoint": "https://" + f.domain + ".ciamlogin.com/" + f.tenant + "/oauth2/v2.0/authorize",
		"token_endpoint":         "https://" + f.domain + ".ciamlogin.com/" + f.tenant + "/oauth2/v2.0/token",
		"end_session_endpoint":   "https://" + f.domain + ".ciamlogin.com/" + f.tenant + "/oauth2/v2.0/logout",
		"jwks_uri":               "https://" + f.domain + ".ciamlogin.com/" + f.tenant + "/discovery/v2.0/keys",
	}
}

func (f *fakeEntra) newID(prefix string) string {
	f.nextID++
	return fmt.Sprintf("%s-%04d", prefix, f.nextID)
}

func (f *fakeEntra) addApp(app map[string]any) map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	if _, ok := app["id"]; !ok {
		app["id"] = f.newID("app-object")
	}
	if _, ok := app["appId"]; !ok {
		app["appId"] = f.newID("client-id")
	}
	f.apps[app["id"].(string)] = deepCopyMap(app)
	return app
}

func (f *fakeEntra) addServicePrincipal(appID string) map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	sp := map[string]any{"id": f.newID("sp-object"), "appId": appID, "displayName": "app", "servicePrincipalType": "Application"}
	f.sps[sp["id"].(string)] = sp
	return sp
}

func (f *fakeEntra) addGrant(grant map[string]any) map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	if _, ok := grant["id"]; !ok {
		grant["id"] = f.newID("grant")
	}
	f.grants[grant["id"].(string)] = deepCopyMap(grant)
	return grant
}

func (f *fakeEntra) addGraphServicePrincipal() map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	roles := make([]any, 0, len(defaultGraphScopes))
	for i, value := range defaultGraphScopes {
		roles = append(roles, map[string]any{
			"id":          fmt.Sprintf("graph-role-%02d", i+1),
			"value":       value,
			"displayName": value,
		})
	}
	sp := map[string]any{
		"id": "graph-sp-object", "appId": "00000003-0000-0000-c000-000000000000",
		"displayName": "Microsoft Graph", "appRoles": roles,
	}
	f.sps[sp["id"].(string)] = sp
	return deepCopyMap(sp)
}

func (f *fakeEntra) roleAssignmentsList() []map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	out := make([]map[string]any, 0, len(f.roleAssignments))
	for _, assignment := range f.roleAssignments {
		out = append(out, deepCopyMap(assignment))
	}
	return out
}

func (f *fakeEntra) addFlow(flow map[string]any) map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	if _, ok := flow["id"]; !ok {
		flow["id"] = f.newID("flow")
	}
	f.flows[flow["id"].(string)] = deepCopyMap(flow)
	return flow
}

func (f *fakeEntra) setProviders(providers ...map[string]any) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.providers = providers
}

func (f *fakeEntra) mutationCount() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.mutations)
}

func (f *fakeEntra) resetMutations() {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.mutations = nil
}

func (f *fakeEntra) appByClientID(clientID string) map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, app := range f.apps {
		if app["appId"] == clientID {
			return deepCopyMap(app)
		}
	}
	return nil
}

func (f *fakeEntra) appByDisplayName(name string) []map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []map[string]any
	for _, app := range f.apps {
		if app["displayName"] == name {
			out = append(out, deepCopyMap(app))
		}
	}
	return out
}

func (f *fakeEntra) spByAppID(appID string) map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, sp := range f.sps {
		if sp["appId"] == appID {
			return deepCopyMap(sp)
		}
	}
	return nil
}

func (f *fakeEntra) grantsList() []map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	out := make([]map[string]any, 0, len(f.grants))
	for _, grant := range f.grants {
		out = append(out, deepCopyMap(grant))
	}
	return out
}

func (f *fakeEntra) flowsList() []map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	out := make([]map[string]any, 0, len(f.flows))
	for _, flow := range f.flows {
		out = append(out, deepCopyMap(flow))
	}
	return out
}

func (f *fakeEntra) Do(req *http.Request) (*http.Response, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	path := req.URL.Path
	query := req.URL.Query()
	if req.URL.Host == "login.microsoftonline.com" && strings.HasSuffix(path, "/oauth2/v2.0/token") {
		raw, _ := io.ReadAll(req.Body)
		f.lastTokenForm, _ = url.ParseQuery(string(raw))
		f.tokenRequests++
		if f.tokenFailures > 0 {
			f.tokenFailures--
			return jsonResponse(http.StatusUnauthorized, map[string]any{
				"error":             "invalid_client",
				"error_description": "AADSTS700027: The certificate with identifier used to sign the client assertion is not registered on application.",
			}), nil
		}
		scopes := f.operatorTokenScopes
		if scopes == nil {
			scopes = defaultGraphScopes
		}
		return jsonResponse(http.StatusOK, map[string]any{
			"access_token": fakeJWTWithScopes(f.tenant, scopes),
			"token_type":   "Bearer",
			"expires_in":   3600,
		}), nil
	}
	if req.URL.Host == "graph.microsoft.com" {
		path = strings.TrimPrefix(path, "/v1.0")
	}
	if strings.Contains(req.URL.String(), "/.well-known/openid-configuration") {
		return jsonResponse(http.StatusOK, f.metadata()), nil
	}
	if f.forbid != nil && f.forbid(req.Method, path) {
		return jsonResponse(http.StatusForbidden, map[string]any{
			"error": map[string]any{"code": "Authorization_RequestDenied", "message": "Insufficient privileges to complete the operation."},
		}), nil
	}
	var body map[string]any
	if req.Body != nil {
		raw, _ := io.ReadAll(req.Body)
		if len(bytes.TrimSpace(raw)) > 0 {
			_ = json.Unmarshal(raw, &body)
		}
	}
	if req.Method != http.MethodGet {
		f.mutations = append(f.mutations, mutationRecord{Method: req.Method, Path: path, Body: deepCopyMap(body)})
	}
	switch {
	case path == "/organization":
		return jsonResponse(http.StatusOK, map[string]any{"value": []any{map[string]any{
			"id": f.tenant, "displayName": "MemoryWell Test",
			"verifiedDomains": []any{map[string]any{"name": f.domain + ".onmicrosoft.com", "isInitial": true, "isDefault": true}},
		}}}), nil
	case path == "/identity/identityProviders" && req.Method == http.MethodGet:
		return jsonResponse(http.StatusOK, map[string]any{"value": f.providers}), nil
	case path == "/identity/authenticationEventsFlows" && req.Method == http.MethodGet:
		return f.flowsResponse(), nil
	case path == "/identity/authenticationEventsFlows" && req.Method == http.MethodPost:
		created := deepCopyMap(body)
		created["id"] = f.newID("flow")
		f.flows[created["id"].(string)] = created
		return jsonResponse(http.StatusCreated, created), nil
	case strings.HasPrefix(path, "/identity/authenticationEventsFlows/") && req.Method == http.MethodPatch:
		id := strings.TrimPrefix(path, "/identity/authenticationEventsFlows/")
		f.mergeFlow(id, body)
		return emptyResponse(http.StatusNoContent), nil
	case strings.Contains(path, "/onAttributeCollection/microsoft.graph.onAttributeCollectionExternalUsersSelfServiceSignUp/attributes/$ref") && req.Method == http.MethodPost:
		prefix := "/identity/authenticationEventsFlows/"
		flowID := strings.TrimSuffix(strings.TrimPrefix(path, prefix), "/microsoft.graph.externalUsersSelfServiceSignUpEventsFlow/onAttributeCollection/microsoft.graph.onAttributeCollectionExternalUsersSelfServiceSignUp/attributes/$ref")
		odataID, _ := body["@odata.id"].(string)
		attributeID := odataID[strings.LastIndex(odataID, "/")+1:]
		f.addFlowAttribute(flowID, attributeID)
		return emptyResponse(http.StatusNoContent), nil
	case strings.Contains(path, "/onAttributeCollection/microsoft.graph.onAttributeCollectionExternalUsersSelfServiceSignUp/attributes/") && strings.HasSuffix(path, "/$ref") && req.Method == http.MethodDelete:
		prefix := "/identity/authenticationEventsFlows/"
		rest := strings.TrimPrefix(path, prefix)
		flowID := rest[:strings.Index(rest, "/microsoft.graph.externalUsersSelfServiceSignUpEventsFlow/")]
		attrPart := rest[strings.Index(rest, "/attributes/")+len("/attributes/"):]
		attributeID := strings.TrimSuffix(attrPart, "/$ref")
		f.removeFlowAttribute(flowID, attributeID)
		return emptyResponse(http.StatusNoContent), nil
	case path == "/applications" && req.Method == http.MethodGet:
		return f.appsResponse(query.Get("$filter")), nil
	case path == "/applications" && req.Method == http.MethodPost:
		created := deepCopyMap(body)
		created["id"] = f.newID("app-object")
		created["appId"] = f.newID("client-id")
		f.apps[created["id"].(string)] = deepCopyMap(created)
		return jsonResponse(http.StatusCreated, created), nil
	case strings.HasPrefix(path, "/applications(appId='") && req.Method == http.MethodGet:
		appID := strings.TrimSuffix(strings.TrimPrefix(path, "/applications(appId='"), "')")
		for _, app := range f.apps {
			if app["appId"] == appID {
				return jsonResponse(http.StatusOK, app), nil
			}
		}
		return jsonResponse(http.StatusNotFound, map[string]any{"error": map[string]any{"code": "Request_ResourceNotFound", "message": "Resource not found"}}), nil
	case strings.HasPrefix(path, "/applications/") && req.Method == http.MethodPatch:
		id := strings.TrimPrefix(path, "/applications/")
		f.mergeApp(id, body)
		return emptyResponse(http.StatusNoContent), nil
	case path == "/servicePrincipals" && req.Method == http.MethodGet:
		return f.servicePrincipalsResponse(query.Get("$filter")), nil
	case path == "/servicePrincipals" && req.Method == http.MethodPost && f.spFailures > 0:
		f.spFailures--
		appID, _ := body["appId"].(string)
		return jsonResponse(http.StatusBadRequest, map[string]any{
			"error": map[string]any{
				"code":    "Request_BadRequest",
				"message": "The appId '" + appID + "' of the service principal does not reference a valid application object.",
			},
		}), nil
	case path == "/servicePrincipals" && req.Method == http.MethodPost:
		appID, _ := body["appId"].(string)
		sp := map[string]any{"id": f.newID("sp-object"), "appId": appID, "displayName": "app", "servicePrincipalType": "Application"}
		f.sps[sp["id"].(string)] = sp
		return jsonResponse(http.StatusCreated, sp), nil
	case strings.HasPrefix(path, "/servicePrincipals/") && strings.HasSuffix(path, "/appRoleAssignments") && req.Method == http.MethodGet:
		principalID := strings.TrimSuffix(strings.TrimPrefix(path, "/servicePrincipals/"), "/appRoleAssignments")
		value := []any{}
		for _, assignment := range f.roleAssignments {
			if assignment["principalId"] == principalID {
				value = append(value, deepCopyMap(assignment))
			}
		}
		return jsonResponse(http.StatusOK, map[string]any{"value": value}), nil
	case strings.HasPrefix(path, "/servicePrincipals/") && strings.HasSuffix(path, "/appRoleAssignments") && req.Method == http.MethodPost:
		principalID := strings.TrimSuffix(strings.TrimPrefix(path, "/servicePrincipals/"), "/appRoleAssignments")
		created := deepCopyMap(body)
		created["id"] = f.newID("app-role-assignment")
		if created["principalId"] == nil || created["principalId"] == "" {
			created["principalId"] = principalID
		}
		f.roleAssignments[created["id"].(string)] = created
		return jsonResponse(http.StatusCreated, created), nil
	case path == "/oauth2PermissionGrants" && req.Method == http.MethodGet && query.Get("$filter") != "" && f.grantFailures > 0:
		f.grantFailures--
		return jsonResponse(http.StatusNotFound, map[string]any{
			"error": map[string]any{
				"code":    "Request_ResourceNotFound",
				"message": "Resource '' does not exist or one of its queried reference-property objects are not present.",
			},
		}), nil
	case path == "/oauth2PermissionGrants" && req.Method == http.MethodGet:
		return f.grantsResponse(query.Get("$filter")), nil
	case path == "/oauth2PermissionGrants" && req.Method == http.MethodPost:
		created := deepCopyMap(body)
		created["id"] = f.newID("grant")
		f.grants[created["id"].(string)] = deepCopyMap(created)
		return jsonResponse(http.StatusCreated, created), nil
	case strings.HasPrefix(path, "/oauth2PermissionGrants/") && req.Method == http.MethodPatch:
		id := strings.TrimPrefix(path, "/oauth2PermissionGrants/")
		if grant, ok := f.grants[id]; ok {
			for key, value := range body {
				grant[key] = value
			}
		}
		return emptyResponse(http.StatusNoContent), nil
	default:
		return jsonResponse(http.StatusNotFound, map[string]any{"error": map[string]any{"code": "NotFound", "message": "unhandled fake endpoint " + req.Method + " " + req.URL.String()}}), nil
	}
}

func (f *fakeEntra) mergeApp(id string, body map[string]any) {
	app, ok := f.apps[id]
	if !ok {
		return
	}
	deepMergeMap(app, body)
}

func (f *fakeEntra) mergeFlow(id string, body map[string]any) {
	flow, ok := f.flows[id]
	if !ok {
		return
	}
	deepMergeMap(flow, body)
}

func (f *fakeEntra) addFlowAttribute(flowID, attributeID string) {
	flow, ok := f.flows[flowID]
	if !ok {
		return
	}
	collection, _ := flow["onAttributeCollection"].(map[string]any)
	if collection == nil {
		collection = map[string]any{}
		flow["onAttributeCollection"] = collection
	}
	attributes, _ := collection["attributes"].([]any)
	for _, raw := range attributes {
		if attr, ok := raw.(map[string]any); ok && attr["id"] == attributeID {
			return
		}
	}
	collection["attributes"] = append(attributes, map[string]any{
		"id": attributeID, "displayName": attributeID, "userFlowAttributeType": "builtIn", "dataType": "string",
	})
	page, _ := collection["attributeCollectionPage"].(map[string]any)
	views, _ := page["views"].([]any)
	if len(views) == 0 {
		views = []any{map[string]any{"inputs": []any{}}}
	}
	view, _ := views[0].(map[string]any)
	if view == nil {
		view = map[string]any{"inputs": []any{}}
		views[0] = view
	}
	inputs, _ := view["inputs"].([]any)
	inputs = append(inputs, map[string]any{"attribute": attributeID, "label": attributeID, "inputType": "text"})
	view["inputs"] = inputs
	page["views"] = views
	collection["attributeCollectionPage"] = page
}

func (f *fakeEntra) removeFlowAttribute(flowID, attributeID string) {
	flow, ok := f.flows[flowID]
	if !ok {
		return
	}
	collection, _ := flow["onAttributeCollection"].(map[string]any)
	if collection == nil {
		return
	}
	if attributes, ok := collection["attributes"].([]any); ok {
		kept := make([]any, 0, len(attributes))
		for _, raw := range attributes {
			if attr, ok := raw.(map[string]any); ok && attr["id"] == attributeID {
				continue
			}
			kept = append(kept, raw)
		}
		collection["attributes"] = kept
	}
	page, _ := collection["attributeCollectionPage"].(map[string]any)
	views, _ := page["views"].([]any)
	if len(views) > 0 {
		if view, ok := views[0].(map[string]any); ok {
			if inputs, ok := view["inputs"].([]any); ok {
				kept := make([]any, 0, len(inputs))
				for _, raw := range inputs {
					if input, ok := raw.(map[string]any); ok && input["attribute"] == attributeID {
						continue
					}
					kept = append(kept, raw)
				}
				view["inputs"] = kept
			}
		}
	}
}

func (f *fakeEntra) appsResponse(filter string) *http.Response {
	var value []any
	name := filterDisplayName(filter)
	for _, app := range f.apps {
		if name == "" || app["displayName"] == name {
			value = append(value, deepCopyMap(app))
		}
	}
	return jsonResponse(http.StatusOK, map[string]any{"value": value})
}

func (f *fakeEntra) flowsResponse() *http.Response {
	value := make([]any, 0, len(f.flows))
	for _, flow := range f.flows {
		value = append(value, deepCopyMap(flow))
	}
	return jsonResponse(http.StatusOK, map[string]any{"value": value})
}

func (f *fakeEntra) servicePrincipalsResponse(filter string) *http.Response {
	appID := filterAppID(filter)
	var value []any
	for _, sp := range f.sps {
		if appID == "" || sp["appId"] == appID {
			value = append(value, deepCopyMap(sp))
		}
	}
	return jsonResponse(http.StatusOK, map[string]any{"value": value})
}

func (f *fakeEntra) grantsResponse(filter string) *http.Response {
	clientID := filterClientID(filter)
	var value []any
	for _, grant := range f.grants {
		if clientID == "" || grant["clientId"] == clientID {
			value = append(value, deepCopyMap(grant))
		}
	}
	return jsonResponse(http.StatusOK, map[string]any{"value": value})
}

var (
	displayNameFilter = regexp.MustCompile(`^displayName eq '(.*)'$`)
	appIDFilter       = regexp.MustCompile(`^appId eq '(.*)'$`)
	clientIDFilter    = regexp.MustCompile(`^clientId eq '(.*)'$`)
)

func filterDisplayName(filter string) string {
	m := displayNameFilter.FindStringSubmatch(filter)
	if len(m) == 2 {
		return strings.ReplaceAll(m[1], "''", "'")
	}
	return ""
}

func filterAppID(filter string) string {
	m := appIDFilter.FindStringSubmatch(filter)
	if len(m) == 2 {
		return m[1]
	}
	return ""
}

func filterClientID(filter string) string {
	m := clientIDFilter.FindStringSubmatch(filter)
	if len(m) == 2 {
		return m[1]
	}
	return ""
}

func jsonResponse(status int, value any) *http.Response {
	encoded, _ := json.Marshal(value)
	return &http.Response{
		StatusCode: status,
		Header:     http.Header{"Content-Type": []string{"application/json"}},
		Body:       io.NopCloser(bytes.NewReader(encoded)),
	}
}

func emptyResponse(status int) *http.Response {
	return &http.Response{StatusCode: status, Header: http.Header{}, Body: io.NopCloser(strings.NewReader(""))}
}

func deepCopyMap(value map[string]any) map[string]any {
	if value == nil {
		return nil
	}
	encoded, _ := json.Marshal(value)
	var out map[string]any
	_ = json.Unmarshal(encoded, &out)
	return out
}

func deepMergeMap(dst, src map[string]any) {
	for key, value := range src {
		srcMap, srcIsMap := value.(map[string]any)
		dstMap, dstIsMap := dst[key].(map[string]any)
		if srcIsMap && dstIsMap {
			deepMergeMap(dstMap, srcMap)
			continue
		}
		dst[key] = value
	}
}

type fakeAz struct {
	tokenTenant         string
	tokenScopes         []string
	failSubscriptionSet bool
	commands            []az.Command
	az.Result
}

func (f *fakeAz) Run(_ context.Context, cmd az.Command) az.Result {
	f.commands = append(f.commands, cmd)
	return az.Result{}
}

func (f *fakeAz) Capture(_ context.Context, cmd az.Command, _ bool) az.Result {
	f.commands = append(f.commands, cmd)
	joined := strings.Join(cmd.Args, " ")
	if strings.Contains(joined, "account get-access-token") {
		tenant := f.tokenTenant
		if tenant == "" {
			tenant = testTenant
		}
		scopes := f.tokenScopes
		if scopes == nil {
			scopes = defaultGraphScopes
		}
		return az.Result{Stdout: fmt.Sprintf(`{"accessToken":%q,"tenant":%q}`, fakeJWTWithScopes(tenant, scopes), tenant)}
	}
	if strings.Contains(joined, "account set --subscription") && f.failSubscriptionSet {
		return az.Result{ExitCode: 1, Stderr: "subscription not found"}
	}
	return az.Result{}
}

func (f *fakeAz) commandStrings() []string {
	result := make([]string, 0, len(f.commands))
	for _, cmd := range f.commands {
		result = append(result, strings.Join(append([]string{cmd.Name}, cmd.Args...), " "))
	}
	return result
}

var defaultGraphScopes = []string{
	"Application.ReadWrite.All",
	"AppRoleAssignment.ReadWrite.All",
	"DelegatedPermissionGrant.ReadWrite.All",
	"EventListener.ReadWrite.All",
	"IdentityProvider.Read.All",
	"Organization.Read.All",
}

func fakeJWT(tenant string) string {
	return fakeJWTWithScopes(tenant, defaultGraphScopes)
}

func fakeJWTWithScopes(tenant string, scopes []string) string {
	header := base64.RawURLEncoding.EncodeToString([]byte(`{"alg":"none","typ":"JWT"}`))
	payload, _ := json.Marshal(map[string]any{
		"tid": tenant, "aud": "https://graph.microsoft.com/", "sub": "user",
		"scp": strings.Join(scopes, " "),
	})
	return header + "." + base64.RawURLEncoding.EncodeToString(payload) + ".signature"
}

type testHarness struct {
	entra *fakeEntra
	az    *fakeAz
	cfg   config.Config
	env   map[string]string
	log   *log.Logger
	out   *bytes.Buffer
}

func newHarness(t *testing.T) *testHarness {
	t.Helper()
	root := t.TempDir()
	cfg := config.FromEnv(root, map[string]string{
		"BASE_NAME": "memwell", "ENVIRONMENT": "dev", "LOCATION": "westeurope", "SUBSCRIPTION_ID": "sub-1",
	})
	cfg.CacheDir = t.TempDir()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Data: io.Discard, Format: log.FormatLocal})
	entra := newFakeEntra()
	return &testHarness{
		entra: entra,
		az:    &fakeAz{},
		cfg:   cfg,
		env:   map[string]string{"ENTRA_TENANT_ID": testTenant},
		log:   logger,
		out:   buf,
	}
}

func (h *testHarness) options(command string, mutate func(*Options)) Options {
	opts := Options{
		Config:  h.cfg,
		Log:     h.log,
		Az:      h.az,
		HTTP:    h.entra,
		Command: command,
		Lookup:  func(name string) string { return h.env[name] },
		Now:     func() time.Time { return time.Date(2026, 12, 30, 12, 0, 0, 0, time.UTC) },
	}
	if mutate != nil {
		mutate(&opts)
	}
	return opts
}

func (h *testHarness) existingDevAPIApp() (apiClientID string, apiSPID string) {
	apiClientID = "960b81e0-32f6-46c0-8f05-3f3a3a9ca5f6"
	h.entra.addApp(map[string]any{
		"displayName":    "memorywell-dev-api",
		"appId":          apiClientID,
		"signInAudience": "AzureADMyOrg",
		"identifierUris": []any{"api://" + apiClientID},
		"api": map[string]any{
			"requestedAccessTokenVersion": 2,
			"oauth2PermissionScopes":      []any{},
		},
		"requiredResourceAccess": []any{},
	})
	sp := h.entra.addServicePrincipal(apiClientID)
	apiSPID = sp["id"].(string)
	return apiClientID, apiSPID
}

func TestBootstrapSetsSubscriptionFromConfigBeforeGraphToken(t *testing.T) {
	h := newHarness(t)
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web-memwell-dev.azurestaticapps.net/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("bootstrap code = %d\n%s", code, h.out.String())
	}
	commands := h.az.commandStrings()
	setIndex, tokenIndex := -1, -1
	for i, command := range commands {
		if command == "az account set --subscription sub-1" {
			setIndex = i
		}
		if strings.Contains(command, "account get-access-token") && tokenIndex < 0 {
			tokenIndex = i
		}
	}
	if setIndex < 0 {
		t.Fatalf("bootstrap did not set subscription: %v", commands)
	}
	if tokenIndex < 0 || setIndex > tokenIndex {
		t.Fatalf("subscription was not set before Graph token request: %v", commands)
	}

	h.az.commands = nil
	opts.DryRun = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("dry-run code = %d\n%s", code, h.out.String())
	}
	for _, command := range h.az.commandStrings() {
		if strings.Contains(command, "account set") {
			t.Fatalf("dry-run set active subscription: %v", h.az.commandStrings())
		}
	}
}

func TestBootstrapWarnsWhenSubscriptionSetFails(t *testing.T) {
	h := newHarness(t)
	h.az.failSubscriptionSet = true
	setActiveSubscription(context.Background(), h.options(CommandBootstrap, nil))
	if !strings.Contains(h.out.String(), "Could not set active Azure subscription sub-1") {
		t.Fatalf("warning missing: %s", h.out.String())
	}
}

func TestStatusDoesNotCallAzureCLI(t *testing.T) {
	h := newHarness(t)
	outputs := &config.Outputs{Identity: map[string]any{
		"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
		"tenantId": testTenant, "spaClientId": "spa-id",
	}}
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	if code := Run(context.Background(), h.options(CommandStatus, nil)); code != 0 {
		t.Fatalf("status code = %d\n%s", code, h.out.String())
	}
	if len(h.az.commands) != 0 {
		t.Fatalf("status called Azure CLI: %v", h.az.commandStrings())
	}
}

func TestBootstrapConfiguresAndIsIdempotent(t *testing.T) {
	h := newHarness(t)
	apiClientID, apiSPID := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID

	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://web-memwell-dev.azurestaticapps.net/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("bootstrap code = %d\n%s", code, h.out.String())
	}
	api := h.entra.appByClientID(apiClientID)
	if api == nil {
		t.Fatal("API app was not preserved")
	}
	apiSection := api["api"].(map[string]any)
	if apiSection["requestedAccessTokenVersion"] != float64(2) {
		t.Fatalf("requestedAccessTokenVersion = %#v", apiSection["requestedAccessTokenVersion"])
	}
	scopes := apiSection["oauth2PermissionScopes"].([]any)
	if len(scopes) != len(managedScopes) {
		t.Fatalf("scopes = %d, want %d", len(scopes), len(managedScopes))
	}
	seen := map[string]string{}
	for _, raw := range scopes {
		scope := raw.(map[string]any)
		seen[scope["value"].(string)] = scope["id"].(string)
	}
	for _, spec := range managedScopes {
		if seen[spec.Value] == "" {
			t.Errorf("missing scope %s", spec.Value)
		}
	}
	identifierURIs := api["identifierUris"].([]any)
	if len(identifierURIs) != 1 || identifierURIs[0] != "api://"+apiClientID {
		t.Fatalf("identifierUris = %#v", identifierURIs)
	}

	spaApps := h.entra.appByDisplayName("memorywell-dev-spa")
	if len(spaApps) != 1 {
		t.Fatalf("SPA apps = %d, want 1", len(spaApps))
	}
	spa := spaApps[0]
	spaRedirects := spa["spa"].(map[string]any)["redirectUris"].([]any)
	if len(spaRedirects) != 1 || spaRedirects[0] != "https://web-memwell-dev.azurestaticapps.net/" {
		t.Fatalf("SPA redirects = %#v", spaRedirects)
	}
	web := spa["web"].(map[string]any)
	if web["logoutUrl"] != "https://web-memwell-dev.azurestaticapps.net/" {
		t.Fatalf("logoutUrl = %#v", web["logoutUrl"])
	}
	implicit := web["implicitGrantSettings"].(map[string]any)
	if implicit["enableAccessTokenIssuance"] != false || implicit["enableIdTokenIssuance"] != false {
		t.Fatalf("implicit grant settings = %#v", implicit)
	}
	rra := spa["requiredResourceAccess"].([]any)
	if len(rra) != 1 {
		t.Fatalf("requiredResourceAccess = %#v", rra)
	}
	resourceAccess := rra[0].(map[string]any)["resourceAccess"].([]any)
	if len(resourceAccess) != 1 || resourceAccess[0].(map[string]any)["id"] != seen["access_as_user"] {
		t.Fatalf("SPA resource access = %#v", rra)
	}
	if h.entra.spByAppID(spa["appId"].(string)) == nil {
		t.Fatal("SPA service principal missing")
	}
	grants := h.entra.grantsList()
	if len(grants) != 1 {
		t.Fatalf("grants = %d, want 1: %#v", len(grants), grants)
	}
	grant := grants[0]
	if grant["consentType"] != "AllPrincipals" || grant["scope"] != "access_as_user" || grant["resourceId"] != apiSPID {
		t.Fatalf("grant = %#v", grant)
	}
	flows := h.entra.flowsList()
	if len(flows) != 1 {
		t.Fatalf("flows = %d, want 1", len(flows))
	}
	flow := flows[0]
	if flow["displayName"] != "memorywell-memwell-dev-email-otp" {
		t.Fatalf("flow displayName = %#v", flow["displayName"])
	}
	conditions := flow["conditions"].(map[string]any)["applications"].(map[string]any)["includeApplications"].([]any)
	if conditions[0].(map[string]any)["appId"] != spa["appId"] {
		t.Fatalf("flow app binding = %#v", conditions)
	}
	providers := flow["onAuthenticationMethodLoadStart"].(map[string]any)["identityProviders"].([]any)
	if len(providers) != 1 || providers[0].(map[string]any)["id"] != "EmailOtpSignup-OAUTH" {
		t.Fatalf("flow providers = %#v", providers)
	}

	outputs, err := config.LoadOutputsFor(h.cfg.OutputsPath(), h.cfg)
	if err != nil {
		t.Fatal(err)
	}
	identity := outputs.Identity
	for key, want := range map[string]string{
		"tenantId":                testTenant,
		"apiClientId":             apiClientID,
		"spaClientId":             spa["appId"].(string),
		"issuer":                  "https://" + testTenant + ".ciamlogin.com/" + testTenant + "/v2.0",
		"discoveryUrl":            h.entra.discoveryURL,
		"jwksUri":                 "https://memorywelldev.ciamlogin.com/" + testTenant + "/discovery/v2.0/keys",
		"webOrigin":               "https://web-memwell-dev.azurestaticapps.net",
		"managedLogoutUrl":        "https://web-memwell-dev.azurestaticapps.net/",
		"mcpAuthorizationServers": "https://" + testTenant + ".ciamlogin.com/" + testTenant + "/v2.0",
	} {
		if identity[key] != want {
			t.Errorf("identity.%s = %#v, want %q", key, identity[key], want)
		}
	}
	if identity["userFlowId"] != flow["id"] {
		t.Errorf("userFlowId = %#v, want %v", identity["userFlowId"], flow["id"])
	}
	if _, ok := identity["mcpResourceUrl"]; ok {
		t.Errorf("unexpected mcpResourceUrl without BFF outputs: %#v", identity["mcpResourceUrl"])
	}

	spaClientID := spa["appId"].(string)
	flowID := flow["id"].(string)
	// Remove explicit env IDs so the second run relies on saved identity state.
	delete(h.env, "ENTRA_API_CLIENT_ID")
	h.entra.resetMutations()
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("second bootstrap code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("second bootstrap performed %d mutations: %#v", h.entra.mutationCount(), h.entra.mutations)
	}
	if len(h.entra.appByDisplayName("memorywell-dev-spa")) != 1 {
		t.Fatal("duplicate SPA application created")
	}
	if got := h.entra.appByClientID(spaClientID); got == nil {
		t.Fatal("SPA client ID changed")
	}
	if got := h.entra.appByClientID(apiClientID); got == nil {
		t.Fatal("API client ID changed")
	}
	if len(h.entra.flowsList()) != 1 || h.entra.flowsList()[0]["id"] != flowID {
		t.Fatal("user flow duplicated or replaced")
	}
}

func TestBootstrapDryRunAndAuthorizationGates(t *testing.T) {
	h := newHarness(t)
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID

	if code := Run(context.Background(), h.options(CommandBootstrap, nil)); code != 1 {
		t.Fatalf("unauthorized bootstrap code = %d, want 1", code)
	}
	if !strings.Contains(h.out.String(), "--authorize") {
		t.Fatalf("missing authorization guidance: %s", h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatal("unauthorized bootstrap attempted mutations")
	}

	h.out.Reset()
	if code := Run(context.Background(), h.options(CommandBootstrap, func(o *Options) { o.Authorize = true })); code != 1 {
		t.Fatalf("missing admin consent code = %d, want 1", code)
	}
	if !strings.Contains(h.out.String(), "--admin-consent") {
		t.Fatalf("missing admin consent guidance: %s", h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatal("bootstrap without admin consent attempted mutations")
	}

	h.out.Reset()
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.DryRun = true
		o.WebOrigin = "https://web.example/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("dry-run code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("dry-run attempted %d mutations", h.entra.mutationCount())
	}
	if _, err := config.LoadOutputsFor(h.cfg.OutputsPath(), h.cfg); err != nil {
		t.Fatal(err)
	}
	if _, err := os.ReadFile(h.cfg.OutputsPath()); err == nil {
		t.Fatal("dry-run wrote outputs file")
	}
	if !strings.Contains(h.out.String(), "Dry-run") || !strings.Contains(h.out.String(), "no Microsoft Graph resources") {
		t.Fatalf("dry-run output missing guidance: %s", h.out.String())
	}
}

func TestBootstrapPermissionFailureFailsSafely(t *testing.T) {
	h := newHarness(t)
	apiClientID, _ := h.existingDevAPIApp()
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.entra.forbid = func(method, path string) bool { return path == "/identity/identityProviders" }
	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("permission failure code = %d, want 1", code)
	}
	out := h.out.String()
	for _, want := range []string{"permission denied", "IdentityProvider.Read.All", "No partial changes"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("permission failure attempted %d mutations", h.entra.mutationCount())
	}

	t.Run("late read permission failure still performs no mutations", func(t *testing.T) {
		h := newHarness(t)
		apiClientID, _ := h.existingDevAPIApp()
		h.env["ENTRA_API_CLIENT_ID"] = apiClientID
		h.entra.forbid = func(method, path string) bool {
			return method == http.MethodGet && path == "/oauth2PermissionGrants"
		}
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
			o.WebOrigin = "https://web.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "DelegatedPermissionGrant.ReadWrite.All") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatalf("late read permission failure attempted %d mutations", h.entra.mutationCount())
		}
	})
}

func TestBootstrapTenantAndEnvironmentMismatchFailBeforeMutation(t *testing.T) {
	t.Run("token tenant mismatch", func(t *testing.T) {
		h := newHarness(t)
		h.az.tokenTenant = "22222222-2222-2222-2222-222222222222"
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "does not match configured External ID tenant") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("tenant mismatch mutated Graph")
		}
	})
	t.Run("environment state mismatch", func(t *testing.T) {
		h := newHarness(t)
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "staging", "tenantId": testTenant, "baseName": "memwell", "subscriptionId": "sub-1",
		}}
		if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "belongs to environment staging") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("environment mismatch mutated Graph")
		}
	})
	t.Run("env tenant conflicts with state", func(t *testing.T) {
		h := newHarness(t)
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "tenantId": "33333333-3333-3333-3333-333333333333", "baseName": "memwell", "subscriptionId": "sub-1",
		}}
		if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		opts := h.options(CommandBootstrap, func(o *Options) {
			o.Authorize = true
			o.AdminConsent = true
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "tenant mismatch") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("tenant state conflict mutated Graph")
		}
	})
}

func TestBootstrapRejectsMissingEmailOTPProviderAndConfiguredAppDrift(t *testing.T) {
	t.Run("missing email otp provider", func(t *testing.T) {
		h := newHarness(t)
		h.entra.setProviders(map[string]any{"id": "EmailPassword-OAUTH", "identityProviderType": "EmailPassword"})
		opts := h.options(CommandBootstrap, func(o *Options) { o.Authorize = true; o.AdminConsent = true })
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "EmailOTP") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("missing provider mutated Graph")
		}
	})
	t.Run("missing configured API app refuses replacement", func(t *testing.T) {
		h := newHarness(t)
		h.env["ENTRA_API_CLIENT_ID"] = "44444444-4444-4444-4444-444444444444"
		opts := h.options(CommandBootstrap, func(o *Options) { o.Authorize = true; o.AdminConsent = true })
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "refusing to create a replacement") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("missing configured app mutated Graph")
		}
	})
	t.Run("duplicate applications and flows fail closed", func(t *testing.T) {
		h := newHarness(t)
		h.entra.addApp(map[string]any{"displayName": "memorywell-dev-api", "appId": "a1"})
		h.entra.addApp(map[string]any{"displayName": "memorywell-dev-api", "appId": "a2"})
		opts := h.options(CommandBootstrap, func(o *Options) { o.Authorize = true; o.AdminConsent = true })
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h.out.String(), "multiple API applications") {
			t.Fatalf("output = %s", h.out.String())
		}
		if h.entra.mutationCount() != 0 {
			t.Fatal("duplicate apps mutated Graph")
		}
	})
}

func TestBootstrapRepairsConfigurationDriftAndReconcilesURLs(t *testing.T) {
	h := newHarness(t)
	apiClientID, apiSPID := h.existingDevAPIApp()
	// Corrupt API app configuration.
	api := h.entra.appByClientID(apiClientID)
	api["identifierUris"] = []any{}
	api["api"] = map[string]any{
		"requestedAccessTokenVersion": 1,
		"oauth2PermissionScopes": []any{
			map[string]any{"id": "legacy-scope-id", "value": "access_as_user", "type": "User", "isEnabled": true},
			map[string]any{"id": "owner-custom-scope", "value": "owner.custom", "type": "User", "isEnabled": true},
		},
	}
	h.entra.apps[api["id"].(string)] = api

	spaClientID := "spa-client-existing"
	spaObjectID := "spa-object-existing"
	spaSP := h.entra.addServicePrincipal(spaClientID)
	oldSWA := "https://old-swarm-123.azurestaticapps.net/"
	h.entra.apps[spaObjectID] = map[string]any{
		"id":             spaObjectID,
		"appId":          spaClientID,
		"displayName":    "memorywell-dev-spa",
		"signInAudience": "AzureADMyOrg",
		"tags": []any{
			"memorywell:managed", "memorywell:role=spa", "memorywell:environment=dev",
			"memorywell:baseName=memwell", "memorywell:subscriptionId=sub-1",
		},
		"spa": map[string]any{"redirectUris": []any{oldSWA, "https://custom.example/"}},
		"web": map[string]any{
			"logoutUrl": "https://old-swarm-123.azurestaticapps.net/",
			"implicitGrantSettings": map[string]any{
				"enableAccessTokenIssuance": true,
				"enableIdTokenIssuance":     true,
			},
		},
		"requiredResourceAccess": []any{
			map[string]any{"resourceAppId": apiClientID, "resourceAccess": []any{
				map[string]any{"id": "legacy-scope-id", "type": "Scope"},
				map[string]any{"id": "owner-custom-scope", "type": "Scope"},
			}},
		},
	}
	h.entra.addGrant(map[string]any{
		"id": "grant-existing", "clientId": spaSP["id"], "resourceId": apiSPID,
		"consentType": "AllPrincipals", "scope": "access_as_user owner.custom",
	})
	flowID := "flow-existing"
	h.entra.flows[flowID] = map[string]any{
		"id":                         flowID,
		"displayName":                "memorywell-memwell-dev-email-otp",
		"description":                "drifted",
		"conditions":                 map[string]any{"applications": map[string]any{"includeApplications": []any{map[string]any{"appId": spaClientID}}}},
		"onInteractiveAuthFlowStart": map[string]any{"isSignUpAllowed": false},
		"onAuthenticationMethodLoadStart": map[string]any{"identityProviders": []any{
			map[string]any{"id": "EmailPassword-OAUTH"},
		}},
		"onAttributeCollection": map[string]any{"attributes": []any{}, "attributeCollectionPage": map[string]any{"views": []any{}}},
	}
	h.env["ENTRA_API_CLIENT_ID"] = apiClientID
	h.env["ENTRA_SPA_CLIENT_ID"] = spaClientID
	h.env["ENTRA_TENANT_DOMAIN"] = "memorywelldev"

	opts := h.options(CommandBootstrap, func(o *Options) {
		o.Authorize = true
		o.AdminConsent = true
		o.WebOrigin = "https://new-swarm-456.azurestaticapps.net/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("bootstrap drift code = %d\n%s", code, h.out.String())
	}
	repaired := h.entra.appByClientID(apiClientID)
	apiSection := repaired["api"].(map[string]any)
	if apiSection["requestedAccessTokenVersion"] != float64(2) {
		t.Fatalf("API token version = %#v", apiSection["requestedAccessTokenVersion"])
	}
	scopes := apiSection["oauth2PermissionScopes"].([]any)
	values := map[string]string{}
	for _, raw := range scopes {
		scope := raw.(map[string]any)
		values[scope["value"].(string)] = scope["id"].(string)
	}
	if values["access_as_user"] != "legacy-scope-id" {
		t.Fatalf("existing scope ID was not preserved: %#v", values)
	}
	if values["owner.custom"] != "owner-custom-scope" {
		t.Fatal("unrelated owner scope was dropped")
	}
	if len(scopes) != len(managedScopes)+1 {
		t.Fatalf("scopes = %d, want managed + preserved owner scope", len(scopes))
	}
	if identifiers := repaired["identifierUris"].([]any); len(identifiers) != 1 || identifiers[0] != "api://"+apiClientID {
		t.Fatalf("identifierUris = %#v", identifiers)
	}

	repairedSPA := h.entra.appByClientID(spaClientID)
	redirects := repairedSPA["spa"].(map[string]any)["redirectUris"].([]any)
	wantRedirects := []string{oldSWA, "https://custom.example/", "https://new-swarm-456.azurestaticapps.net/"}
	if len(redirects) != len(wantRedirects) {
		t.Fatalf("SPA redirects = %#v, want %v", redirects, wantRedirects)
	}
	for i, want := range wantRedirects {
		if redirects[i] != want {
			t.Fatalf("SPA redirects[%d] = %#v, want %s", i, redirects[i], want)
		}
	}
	web := repairedSPA["web"].(map[string]any)
	if web["logoutUrl"] != oldSWA {
		t.Fatalf("untracked logout URL should be preserved on first adoption: %#v", web["logoutUrl"])
	}
	implicit := web["implicitGrantSettings"].(map[string]any)
	if implicit["enableAccessTokenIssuance"] != false || implicit["enableIdTokenIssuance"] != false {
		t.Fatalf("implicit grant not disabled: %#v", implicit)
	}
	rra := repairedSPA["requiredResourceAccess"].([]any)
	if len(rra) != 1 {
		t.Fatalf("requiredResourceAccess = %#v", rra)
	}
	access := rra[0].(map[string]any)["resourceAccess"].([]any)
	if len(access) != 1 || access[0].(map[string]any)["id"] != "legacy-scope-id" {
		t.Fatalf("SPA required scopes = %#v", access)
	}
	grants := h.entra.grantsList()
	if len(grants) != 1 || grants[0]["id"] != "grant-existing" || grants[0]["scope"] != "access_as_user" {
		t.Fatalf("grants = %#v", grants)
	}
	if len(h.entra.flows) != 1 {
		t.Fatalf("flows = %d, want 1", len(h.entra.flows))
	}
	flow := h.entra.flowsList()[0]
	if flow["id"] != flowID || flow["description"] != userFlowDescription(opts) {
		t.Fatalf("flow not repaired: %#v", flow)
	}
	providers := flow["onAuthenticationMethodLoadStart"].(map[string]any)["identityProviders"].([]any)
	if len(providers) != 1 || providers[0].(map[string]any)["id"] != "EmailOtpSignup-OAUTH" {
		t.Fatalf("flow provider not repaired: %#v", providers)
	}

	// Reconcile after SWA host changes again: tracked managed URL is removed, custom/untracked preserved.
	h.entra.resetMutations()
	reconcile := h.options(CommandReconcile, func(o *Options) {
		o.Authorize = true
		o.WebOrigin = "https://final-swarm-789.azurestaticapps.net/"
	})
	if code := Run(context.Background(), reconcile); code != 0 {
		t.Fatalf("reconcile code = %d\n%s", code, h.out.String())
	}
	finalSPA := h.entra.appByClientID(spaClientID)
	finalRedirects := finalSPA["spa"].(map[string]any)["redirectUris"].([]any)
	if len(finalRedirects) != 3 || finalRedirects[0] != oldSWA ||
		finalRedirects[1] != "https://custom.example/" ||
		finalRedirects[2] != "https://final-swarm-789.azurestaticapps.net/" {
		t.Fatalf("final SPA redirects = %#v", finalRedirects)
	}
	if finalSPA["web"].(map[string]any)["logoutUrl"] != oldSWA {
		t.Fatalf("untracked owner logout should be preserved: %#v", finalSPA["web"])
	}
	for _, mutation := range h.entra.mutations {
		if strings.Contains(mutation.Path, "oauth2PermissionGrants") ||
			strings.Contains(mutation.Path, "authenticationEventsFlows") ||
			strings.Contains(mutation.Path, "servicePrincipals") {
			t.Fatalf("reconcile touched non-SPA resource: %#v", mutation)
		}
	}
	h.entra.resetMutations()
	reconcile.WebOrigin = "https://final-swarm-789.azurestaticapps.net/"
	if code := Run(context.Background(), reconcile); code != 0 {
		t.Fatalf("second reconcile code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatalf("idempotent reconcile mutated %d times", h.entra.mutationCount())
	}
}

func TestReconcilePreservesOwnerLogoutAndRejectsMissingPrerequisites(t *testing.T) {
	h := newHarness(t)
	spaClientID := "spa-client-existing"
	h.entra.apps["spa-obj"] = map[string]any{
		"id": "spa-obj", "appId": spaClientID, "displayName": "memorywell-dev-spa",
		"spa": map[string]any{"redirectUris": []any{"https://old.azurestaticapps.net/"}},
		"web": map[string]any{"logoutUrl": "https://owner-logout.example/"},
	}
	outputs := &config.Outputs{Identity: map[string]any{
		"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
		"tenantId": testTenant, "spaClientId": spaClientID,
		"managedRedirectUris": []any{"https://old.azurestaticapps.net/"},
	}}
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	opts := h.options(CommandReconcile, func(o *Options) {
		o.Authorize = true
		o.WebOrigin = "https://new.azurestaticapps.net/"
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("reconcile code = %d\n%s", code, h.out.String())
	}
	spa := h.entra.appByClientID(spaClientID)
	if spa["web"].(map[string]any)["logoutUrl"] != "https://owner-logout.example/" {
		t.Fatalf("owner logout overwritten: %#v", spa["web"])
	}
	if !strings.Contains(h.out.String(), "Preserving owner-managed SPA logout URL") {
		t.Fatalf("warning missing: %s", h.out.String())
	}
	redirects := spa["spa"].(map[string]any)["redirectUris"].([]any)
	if len(redirects) != 1 || redirects[0] != "https://new.azurestaticapps.net/" {
		t.Fatalf("redirects = %#v", redirects)
	}

	t.Run("missing web origin", func(t *testing.T) {
		h2 := newHarness(t)
		outputs := &config.Outputs{Identity: map[string]any{
			"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
			"tenantId": testTenant, "spaClientId": spaClientID,
		}}
		if err := outputs.Save(h2.cfg.OutputsPath()); err != nil {
			t.Fatal(err)
		}
		opts := h2.options(CommandReconcile, func(o *Options) { o.Authorize = true })
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h2.out.String(), "web origin is required") {
			t.Fatalf("output = %s", h2.out.String())
		}
	})
	t.Run("reconcile requires authorization", func(t *testing.T) {
		h2 := newHarness(t)
		opts := h2.options(CommandReconcile, func(o *Options) {
			o.WebOrigin = "https://new.example/"
		})
		if code := Run(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d, want 1", code)
		}
		if !strings.Contains(h2.out.String(), "--authorize") {
			t.Fatalf("output = %s", h2.out.String())
		}
	})
}

func TestStatusReportsPersistedIdentityWithoutGraph(t *testing.T) {
	h := newHarness(t)
	outputs := &config.Outputs{Identity: map[string]any{
		"environment": "dev", "baseName": "memwell", "subscriptionId": "sub-1",
		"tenantId": testTenant, "apiClientId": "api-id", "spaClientId": "spa-id",
		"issuer": "https://issuer.example/v2.0", "userFlowId": "flow-1",
	}}
	if err := outputs.Save(h.cfg.OutputsPath()); err != nil {
		t.Fatal(err)
	}
	opts := h.options(CommandStatus, func(o *Options) { o.JSON = true })
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("status code = %d\n%s", code, h.out.String())
	}
	if h.entra.mutationCount() != 0 {
		t.Fatal("status mutated Graph")
	}
	opts.JSON = false
	h.out.Reset()
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("status text code = %d", code)
	}
	if !strings.Contains(h.out.String(), "Tenant ID: "+testTenant) {
		t.Fatalf("status output = %s", h.out.String())
	}
}

func TestIdentityUnknownCommand(t *testing.T) {
	h := newHarness(t)
	if code := Run(context.Background(), h.options("bogus", nil)); code != 2 {
		t.Fatalf("code = %d, want 2", code)
	}
}
