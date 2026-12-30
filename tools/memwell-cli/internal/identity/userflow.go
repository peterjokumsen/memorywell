package identity

import (
	"context"
	"fmt"
	"net/url"
	"strings"
)

const (
	emailOTPType          = "EmailOTP"
	emailOTPProviderID    = "EmailOtpSignup-OAUTH"
	emailOTPFlowODataType = "#microsoft.graph.externalUsersSelfServiceSignUpEventsFlow"
)

type identityProviderSummary struct {
	ID                   string `json:"id"`
	DisplayName          string `json:"displayName"`
	IdentityProviderType string `json:"identityProviderType"`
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
			ID string `json:"id"`
		} `json:"identityProviders"`
	} `json:"onAuthenticationMethodLoadStart"`
	OnAttributeCollection struct {
		Attributes []struct {
			ID string `json:"id"`
		} `json:"attributes"`
		AttributeCollectionPage struct {
			Views []struct {
				Inputs []struct {
					Attribute string `json:"attribute"`
				} `json:"inputs"`
			} `json:"views"`
		} `json:"attributeCollectionPage"`
	} `json:"onAttributeCollection"`
}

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

func desiredUserFlowBody(opts Options, spaClientID, providerID string) map[string]any {
	const emailPattern = `^[^@\s]+@[^@\s]+\.[^@\s]+$`
	return map[string]any{
		"@odata.type": emailOTPFlowODataType,
		"displayName": userFlowDisplayName(opts),
		"description": userFlowDescription(opts),
		"priority":    500,
		"conditions": map[string]any{
			"applications": map[string]any{
				"includeApplications": []map[string]any{{"appId": spaClientID}},
			},
		},
		"onInteractiveAuthFlowStart": map[string]any{
			"@odata.type":     "#microsoft.graph.onInteractiveAuthFlowStartExternalUsersSelfServiceSignUp",
			"isSignUpAllowed": true,
		},
		"onAuthenticationMethodLoadStart": map[string]any{
			"@odata.type":       "#microsoft.graph.onAuthenticationMethodLoadStartExternalUsersSelfServiceSignUp",
			"identityProviders": []map[string]any{{"id": providerID}},
		},
		"onAttributeCollection": map[string]any{
			"@odata.type": "#microsoft.graph.onAttributeCollectionExternalUsersSelfServiceSignUp",
			"attributes": []map[string]any{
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
			},
			"attributeCollectionPage": map[string]any{
				"views": []map[string]any{{
					"inputs": []map[string]any{
						{
							"attribute":        "email",
							"label":            "Email Address",
							"inputType":        "text",
							"hidden":           true,
							"editable":         false,
							"writeToDirectory": true,
							"required":         true,
							"validationRegEx":  emailPattern,
						},
						{
							"attribute":        "displayName",
							"label":            "Display Name",
							"inputType":        "text",
							"hidden":           false,
							"editable":         true,
							"writeToDirectory": true,
							"required":         false,
						},
					},
				}},
			},
		},
		"onUserCreateStart": map[string]any{
			"@odata.type":      "#microsoft.graph.onUserCreateStartExternalUsersSelfServiceSignUp",
			"userTypeToCreate": "member",
		},
	}
}

func ensureUserFlow(ctx context.Context, graph *graphClient, opts Options, spaClientID, providerID string) (string, error) {
	var flows []userFlow
	if _, err := graph.list(ctx, "/identity/authenticationEventsFlows", &flows, "authenticationEventsFlow"); err != nil {
		return "", graphActionError("list External ID user flows", err)
	}
	name := userFlowDisplayName(opts)
	var matches []userFlow
	for _, flow := range flows {
		if strings.TrimSpace(flow.DisplayName) == name {
			matches = append(matches, flow)
		}
	}
	if len(matches) > 1 {
		return "", fmt.Errorf("multiple External ID user flows named %q exist; refusing duplicate selection", name)
	}
	body := desiredUserFlowBody(opts, spaClientID, providerID)
	if len(matches) == 0 {
		if graph.DryRun {
			opts.Log.Info("Dry-run: would create email-OTP-only sign-up/sign-in user flow " + name + " for SPA " + spaClientID + ".")
			return dryRunPlaceholderID, nil
		}
		var created userFlow
		if err := graph.post(ctx, "/identity/authenticationEventsFlows", body, &created); err != nil {
			return "", graphActionError("create External ID user flow", err)
		}
		if strings.TrimSpace(created.ID) == "" {
			return "", fmt.Errorf("Microsoft Graph created user flow %q without an id", name)
		}
		opts.Log.Success("Created email-OTP sign-up/sign-in user flow " + name)
		return created.ID, nil
	}
	flow := matches[0]
	if userFlowMatches(flow, opts, spaClientID, providerID) {
		return flow.ID, nil
	}
	if graph.DryRun {
		opts.Log.Info("Dry-run: would reconcile email-OTP user flow " + name + " configuration drift.")
		return flow.ID, nil
	}
	if err := graph.patch(ctx, "/identity/authenticationEventsFlows/"+url.PathEscape(flow.ID), body); err != nil {
		return "", graphActionError("update External ID user flow", err)
	}
	opts.Log.Success("Reconciled email-OTP sign-up/sign-in user flow " + name)
	return flow.ID, nil
}

func userFlowMatches(flow userFlow, opts Options, spaClientID, providerID string) bool {
	if strings.TrimSpace(flow.Description) != userFlowDescription(opts) {
		return false
	}
	apps := flow.Conditions.Applications.IncludeApplications
	if len(apps) != 1 || !strings.EqualFold(strings.TrimSpace(apps[0].AppID), strings.TrimSpace(spaClientID)) {
		return false
	}
	if !flow.OnInteractiveAuthFlowStart.IsSignUpAllowed {
		return false
	}
	providers := flow.OnAuthenticationMethodLoadStart.IdentityProviders
	if len(providers) != 1 || !strings.EqualFold(strings.TrimSpace(providers[0].ID), strings.TrimSpace(providerID)) {
		return false
	}
	attributes := map[string]bool{}
	for _, attribute := range flow.OnAttributeCollection.Attributes {
		attributes[strings.TrimSpace(attribute.ID)] = true
	}
	if !attributes["email"] || !attributes["displayName"] {
		return false
	}
	if len(flow.OnAttributeCollection.AttributeCollectionPage.Views) == 0 {
		return false
	}
	return true
}
