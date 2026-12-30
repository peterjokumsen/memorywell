package identity

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"strings"
)

const (
	emailOTPType              = "EmailOTP"
	emailOTPProviderID        = "EmailOtpSignup-OAUTH"
	emailOTPFlowODataType     = "#microsoft.graph.externalUsersSelfServiceSignUpEventsFlow"
	onAttributeCollectionType = "#microsoft.graph.onAttributeCollectionExternalUsersSelfServiceSignUp"

	userFlowAttributePathSuffix = "/microsoft.graph.externalUsersSelfServiceSignUpEventsFlow/onAttributeCollection/microsoft.graph.onAttributeCollectionExternalUsersSelfServiceSignUp/attributes"
)

type identityProviderSummary struct {
	ID                   string `json:"id"`
	DisplayName          string `json:"displayName"`
	IdentityProviderType string `json:"identityProviderType"`
}

type userFlowAttribute struct {
	ID                    string `json:"id"`
	DisplayName           string `json:"displayName,omitempty"`
	Description           string `json:"description,omitempty"`
	UserFlowAttributeType string `json:"userFlowAttributeType,omitempty"`
	DataType              string `json:"dataType,omitempty"`
}

type userFlowInput struct {
	Attribute        string `json:"attribute"`
	Label            string `json:"label"`
	InputType        string `json:"inputType"`
	Hidden           bool   `json:"hidden"`
	Editable         bool   `json:"editable"`
	WriteToDirectory bool   `json:"writeToDirectory"`
	Required         bool   `json:"required"`
	ValidationRegEx  string `json:"validationRegEx,omitempty"`
}

type userFlowView struct {
	Inputs []userFlowInput `json:"inputs"`
}

type userFlow struct {
	ID          string `json:"id"`
	DisplayName string `json:"displayName"`
	Description string `json:"description"`
	Conditions  struct {
		Applications struct {
			IncludeApplications []struct {
				AppID string `json:"appId"`
			} `json:"includeApplications"`
		} `json:"applications"`
	} `json:"conditions"`
	OnInteractiveAuthFlowStart struct {
		IsSignUpAllowed bool `json:"isSignUpAllowed"`
	} `json:"onInteractiveAuthFlowStart"`
	OnAuthenticationMethodLoadStart struct {
		IdentityProviders []struct {
			ID                   string `json:"id"`
			IdentityProviderType string `json:"identityProviderType"`
		} `json:"identityProviders"`
	} `json:"onAuthenticationMethodLoadStart"`
	OnAttributeCollection struct {
		Attributes              []userFlowAttribute `json:"attributes"`
		AttributeCollectionPage struct {
			Views []userFlowView `json:"views"`
		} `json:"attributeCollectionPage"`
	} `json:"onAttributeCollection"`
	OnUserCreateStart struct {
		UserTypeToCreate string `json:"userTypeToCreate"`
	} `json:"onUserCreateStart"`
}

var desiredUserFlowAttributes = []string{"email", "displayName"}

// ensureEmailOTPProvider verifies that the external tenant has the built-in
// email one-time passcode identity provider enabled. SMS and premium methods
// are never configured.
func ensureEmailOTPProvider(ctx context.Context, graph *graphClient) (string, error) {
	var providers []identityProviderSummary
	if _, err := graph.list(ctx, "/identity/identityProviders", &providers, "identityProvider"); err != nil {
		return "", graphActionError("verify email one-time passcode identity provider", err)
	}
	for _, provider := range providers {
		if strings.EqualFold(strings.TrimSpace(provider.IdentityProviderType), emailOTPType) {
			return strings.TrimSpace(provider.ID), nil
		}
	}
	return "", fmt.Errorf("the external tenant does not have the EmailOTP identity provider enabled; enable Email one-time passcode sign-in in External ID (SMS and premium methods are intentionally not configured)")
}

func userFlowDescription(opts Options) string {
	return "MemoryWell email one-time passcode sign-up and sign-in (" + opts.Config.BaseName + "-" + opts.Config.Environment + ")"
}

func desiredUserFlowAttributesBody() []map[string]any {
	return []map[string]any{
		{
			"id":                    "email",
			"displayName":           "Email Address",
			"description":           "Email address of the user",
			"userFlowAttributeType": "builtIn",
			"dataType":              "string",
		},
		{
			"id":                    "displayName",
			"displayName":           "Display Name",
			"description":           "Display name of the user",
			"userFlowAttributeType": "builtIn",
			"dataType":              "string",
		},
	}
}

func desiredUserFlowInputs() []map[string]any {
	const emailPattern = `^[^@\s]+@[^@\s]+\.[^@\s]+$`
	return []map[string]any{
		{
			"attribute":        "email",
			"label":            "Email Address",
			"inputType":        "text",
			"defaultValue":     nil,
			"hidden":           true,
			"editable":         false,
			"writeToDirectory": true,
			"required":         true,
			"validationRegEx":  emailPattern,
			"options":          []any{},
		},
		{
			"attribute":        "displayName",
			"label":            "Display Name",
			"inputType":        "text",
			"defaultValue":     nil,
			"hidden":           false,
			"editable":         true,
			"writeToDirectory": true,
			"required":         false,
			"validationRegEx":  "",
			"options":          []any{},
		},
	}
}

func desiredUserFlowPage() map[string]any {
	return map[string]any{
		"views": []map[string]any{{
			"title":       nil,
			"description": nil,
			"inputs":      desiredUserFlowInputs(),
		}},
	}
}

func desiredUserFlowConditions(spaClientID string) map[string]any {
	return map[string]any{
		"applications": map[string]any{
			"includeApplications": []map[string]any{{"appId": spaClientID}},
		},
	}
}

func desiredUserFlowBody(opts Options, spaClientID, providerID string) map[string]any {
	return map[string]any{
		odataTypeKey:  emailOTPFlowODataType,
		"displayName": userFlowDisplayName(opts),
		"description": userFlowDescription(opts),
		"priority":    500,
		"conditions":  desiredUserFlowConditions(spaClientID),
		"onInteractiveAuthFlowStart": map[string]any{
			odataTypeKey:      "#microsoft.graph.onInteractiveAuthFlowStartExternalUsersSelfServiceSignUp",
			"isSignUpAllowed": true,
		},
		"onAuthenticationMethodLoadStart": map[string]any{
			odataTypeKey:        "#microsoft.graph.onAuthenticationMethodLoadStartExternalUsersSelfServiceSignUp",
			"identityProviders": []map[string]any{{"id": providerID}},
		},
		"onAttributeCollection": map[string]any{
			odataTypeKey:              onAttributeCollectionType,
			"attributes":              desiredUserFlowAttributesBody(),
			"attributeCollectionPage": desiredUserFlowPage(),
		},
		"onUserCreateStart": map[string]any{
			odataTypeKey:       "#microsoft.graph.onUserCreateStartExternalUsersSelfServiceSignUp",
			"userTypeToCreate": "member",
		},
	}
}

func ensureUserFlow(ctx context.Context, graph *graphClient, opts Options, state *identityState, spaClientID, providerID string) (string, error) {
	var flows []userFlow
	if _, err := graph.list(ctx, "/identity/authenticationEventsFlows", &flows, "authenticationEventsFlow"); err != nil {
		return "", graphActionError("list External ID user flows", err)
	}
	name := userFlowDisplayName(opts)
	var named []userFlow
	for _, flow := range flows {
		if strings.TrimSpace(flow.DisplayName) == name {
			named = append(named, flow)
		}
	}
	if len(named) > 1 {
		return "", fmt.Errorf("multiple External ID user flows named %q exist; refusing duplicate selection", name)
	}
	recordedID := strings.TrimSpace(state.lookupString("userFlowId"))
	var existing *userFlow
	if recordedID != "" {
		for i := range flows {
			if strings.EqualFold(strings.TrimSpace(flows[i].ID), recordedID) {
				existing = &flows[i]
				break
			}
		}
		if existing == nil {
			return "", fmt.Errorf("recorded External ID user flow %s was not found in tenant %s; refusing to create a replacement", recordedID, state.tenantID)
		}
	} else if len(named) == 1 {
		candidate := named[0]
		if !userFlowBoundToApp(candidate, spaClientID) {
			return "", fmt.Errorf("External ID user flow %q (%s) is not bound to the intended SPA application %s; refusing unrelated flow adoption", name, candidate.ID, spaClientID)
		}
		existing = &candidate
	}
	if existing == nil {
		if graph.DryRun {
			opts.Log.Info("Dry-run: would create email-OTP-only sign-up/sign-in user flow " + userFlowDisplayName(opts) + " for SPA " + spaClientID + ".")
			return dryRunPlaceholderID, nil
		}
		var created userFlow
		if err := graph.post(ctx, "/identity/authenticationEventsFlows", desiredUserFlowBody(opts, spaClientID, providerID), &created); err != nil {
			return "", graphActionError("create External ID user flow", err)
		}
		if strings.TrimSpace(created.ID) == "" {
			return "", fmt.Errorf("Microsoft Graph created user flow %q without an id", userFlowDisplayName(opts))
		}
		opts.Log.Success("Created email-OTP sign-up/sign-in user flow " + userFlowDisplayName(opts))
		return created.ID, nil
	}
	return reconcileUserFlow(ctx, graph, opts, *existing, spaClientID, providerID)
}

func userFlowBoundToApp(flow userFlow, spaClientID string) bool {
	apps := flow.Conditions.Applications.IncludeApplications
	if len(apps) != 1 {
		return false
	}
	return strings.EqualFold(strings.TrimSpace(apps[0].AppID), strings.TrimSpace(spaClientID))
}

func userFlowAttributeIDs(flow userFlow) map[string]bool {
	result := map[string]bool{}
	for _, attribute := range flow.OnAttributeCollection.Attributes {
		result[strings.TrimSpace(attribute.ID)] = true
	}
	return result
}

func userFlowPageMatches(flow userFlow) bool {
	views := flow.OnAttributeCollection.AttributeCollectionPage.Views
	if len(views) != 1 {
		return false
	}
	inputs := views[0].Inputs
	if len(inputs) != 2 {
		return false
	}
	email, display := inputs[0], inputs[1]
	if !strings.EqualFold(email.Attribute, "email") || !strings.EqualFold(display.Attribute, "displayName") {
		return false
	}
	if email.Label != "Email Address" || email.InputType != "text" || !email.Hidden || email.Editable ||
		!email.WriteToDirectory || !email.Required {
		return false
	}
	if display.Label != "Display Name" || display.InputType != "text" || display.Hidden || !display.Editable ||
		!display.WriteToDirectory || display.Required {
		return false
	}
	return strings.TrimSpace(email.ValidationRegEx) != ""
}

func reconcileUserFlow(ctx context.Context, graph *graphClient, opts Options, flow userFlow, spaClientID, providerID string) (string, error) {
	existingAttributes := userFlowAttributeIDs(flow)
	var toAdd, toRemove []string
	for _, attribute := range desiredUserFlowAttributes {
		if !existingAttributes[attribute] {
			toAdd = append(toAdd, attribute)
		}
	}
	for attribute := range existingAttributes {
		if !containsString(desiredUserFlowAttributes, attribute) {
			toRemove = append(toRemove, attribute)
		}
	}
	if len(toRemove) > 0 {
		sortStrings(toRemove)
	}
	attributesChanged := len(toAdd) > 0 || len(toRemove) > 0
	if attributesChanged {
		action := "Dry-run: would reconcile user flow attributes"
		if !graph.DryRun {
			action = "Reconciling External ID user flow attributes"
		}
		opts.Log.Info(action + " for " + userFlowDisplayName(opts) + ".")
		if !graph.DryRun {
			for _, attribute := range toAdd {
				if err := addUserFlowAttribute(ctx, graph, flow.ID, attribute); err != nil {
					return "", graphActionError("add attribute "+attribute+" to External ID user flow", err)
				}
			}
			for _, attribute := range toRemove {
				if err := removeUserFlowAttribute(ctx, graph, flow.ID, attribute); err != nil {
					return "", graphActionError("remove attribute "+attribute+" from External ID user flow", err)
				}
			}
		}
	}

	body := userFlowUpdateBody(opts, flow, spaClientID, providerID, attributesChanged)
	if len(body) <= 1 {
		if !attributesChanged {
			opts.Log.Detail("External ID user flow configuration is already reconciled (idempotent).")
		}
		return flow.ID, nil
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would reconcile email-OTP user flow supported settings/page configuration.")
		return flow.ID, nil
	}
	if err := graph.patch(ctx, "/identity/authenticationEventsFlows/"+url.PathEscape(flow.ID), body); err != nil {
		return "", graphActionError("update External ID user flow", err)
	}
	opts.Log.Success("Reconciled email-OTP sign-up/sign-in user flow " + userFlowDisplayName(opts))
	return flow.ID, nil
}

func userFlowUpdateBody(opts Options, flow userFlow, spaClientID, providerID string, attributesChanged bool) map[string]any {
	body := map[string]any{odataTypeKey: emailOTPFlowODataType}
	if strings.TrimSpace(flow.Description) != userFlowDescription(opts) {
		body["description"] = userFlowDescription(opts)
	}
	if !userFlowBoundToApp(flow, spaClientID) {
		body["conditions"] = desiredUserFlowConditions(spaClientID)
	}
	if !flow.OnInteractiveAuthFlowStart.IsSignUpAllowed {
		body["onInteractiveAuthFlowStart"] = map[string]any{
			odataTypeKey:      "#microsoft.graph.onInteractiveAuthFlowStartExternalUsersSelfServiceSignUp",
			"isSignUpAllowed": true,
		}
	}
	providers := flow.OnAuthenticationMethodLoadStart.IdentityProviders
	if len(providers) != 1 ||
		!strings.EqualFold(strings.TrimSpace(providers[0].ID), strings.TrimSpace(providerID)) ||
		(providers[0].IdentityProviderType != "" && !strings.EqualFold(strings.TrimSpace(providers[0].IdentityProviderType), emailOTPType)) {
		body["onAuthenticationMethodLoadStart"] = map[string]any{
			odataTypeKey:        "#microsoft.graph.onAuthenticationMethodLoadStartExternalUsersSelfServiceSignUp",
			"identityProviders": []map[string]any{{"id": providerID}},
		}
	}
	if !userFlowPageMatches(flow) || attributesChanged {
		body["onAttributeCollection"] = map[string]any{
			odataTypeKey:              onAttributeCollectionType,
			"attributeCollectionPage": desiredUserFlowPage(),
		}
	}
	if !strings.EqualFold(strings.TrimSpace(flow.OnUserCreateStart.UserTypeToCreate), "member") {
		body["onUserCreateStart"] = map[string]any{
			odataTypeKey:       "#microsoft.graph.onUserCreateStartExternalUsersSelfServiceSignUp",
			"userTypeToCreate": "member",
		}
	}
	return body
}

func addUserFlowAttribute(ctx context.Context, graph *graphClient, flowID, attributeID string) error {
	path := "/identity/authenticationEventsFlows/" + url.PathEscape(flowID) + userFlowAttributePathSuffix + "/$ref"
	return graph.post(ctx, path, map[string]any{
		"@odata.id": graphBaseURL + "/identity/userFlowAttributes/" + url.PathEscape(attributeID),
	}, nil)
}

func removeUserFlowAttribute(ctx context.Context, graph *graphClient, flowID, attributeID string) error {
	path := "/identity/authenticationEventsFlows/" + url.PathEscape(flowID) + userFlowAttributePathSuffix + "/" + url.PathEscape(attributeID) + "/$ref"
	return graph.request(ctx, http.MethodDelete, path, nil, nil)
}

func sortStrings(values []string) {
	for i := 1; i < len(values); i++ {
		for j := i; j > 0 && values[j] < values[j-1]; j-- {
			values[j], values[j-1] = values[j-1], values[j]
		}
	}
}
