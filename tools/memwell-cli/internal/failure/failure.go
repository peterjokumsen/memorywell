// Package failure classifies structured Azure/ARM errors and produces concise,
// actionable recovery guidance for CLI presentations. Error extraction stays
// with each command; this package owns only classification and guidance.
package failure

import (
	"strings"
)

// Category is a coarse recovery-oriented classification for a failure cause.
type Category string

const (
	CategoryTransientConflict Category = "transient-resource-conflict"
	CategoryThrottling        Category = "throttling"
	CategoryAuthentication    Category = "authentication"
	CategoryAuthorization     Category = "authorization"
	CategoryConfiguration     Category = "invalid-configuration"
	CategoryTemplate          Category = "invalid-template"
	CategoryQuota             Category = "quota-or-capacity"
	CategoryNetwork           Category = "network-connectivity"
	CategoryTimeout           Category = "timeout"
	CategoryCanceled          Category = "canceled"
	CategoryUnknown           Category = "unknown"
)

// Cause is the command-independent input to failure classification.
type Cause struct {
	Code         string
	Message      string
	Resource     string
	ResourceType string
	Status       string
	Path         string
	Target       string
	Line         int
	Column       int
}

// Finding combines an extracted cause with its classification and guidance.
type Finding struct {
	Category         Category
	Title            string
	Explanation      string
	Action           string
	Code             string
	Message          string
	Resource         string
	ResourceType     string
	Status           string
	Path             string
	Line             int
	Column           int
	RetryRecommended bool
}

// IsGenericCode reports whether an ARM error code is a deployment wrapper that
// should not hide a more specific cause.
func IsGenericCode(code string) bool {
	switch strings.ToLower(strings.TrimSpace(code)) {
	case "deploymentfailed", "resourcedeploymentfailure":
		return true
	default:
		return false
	}
}

// Analyze classifies one extracted cause and returns human-readable guidance.
const unknownRootCauseTitle = "Root cause could not be determined"

func Analyze(cause Cause) Finding {
	finding := Finding{
		Code:         strings.TrimSpace(cause.Code),
		Message:      strings.TrimSpace(cause.Message),
		Resource:     strings.TrimSpace(cause.Resource),
		ResourceType: strings.TrimSpace(cause.ResourceType),
		Status:       strings.TrimSpace(cause.Status),
		Path:         strings.TrimSpace(cause.Path),
		Line:         cause.Line,
		Column:       cause.Column,
	}
	if finding.Status == "" {
		finding.Status = DefaultStatus(finding.Code)
	}

	code := strings.ToLower(finding.Code)
	message := strings.ToLower(finding.Message)
	text := code + " " + message
	specificMessage := conciseMessage(finding.Message)

	switch {
	case containsAny(text, "canceled", "cancelled"):
		finding.Category = CategoryCanceled
		finding.Title = "Deployment canceled"
		finding.Explanation = defaultText(specificMessage,
			"The deployment was canceled before it completed.")
		finding.Action = "Rerun the deployment only when ready; no automatic retry was attempted."
		finding.RetryRecommended = false

	case containsAny(text,
		"invalidtemplate", "templatevalidationfailed", "deployment template validation failed",
		"template validation failed", "invalidtemplatespec"):
		finding.Category = CategoryTemplate
		finding.Title = "Deployment template validation failed"
		finding.Explanation = defaultText(specificMessage,
			"Azure rejected the deployment template before resources were created.")
		finding.Action = "Fix the template or required parameter mapping, then retry provisioning."
		finding.RetryRecommended = true

	case containsAny(text,
		"invalidrequestcontent", "invalidparameter", "invalidconfiguration",
		"configurationerror", "missingparameter", "invalidvalue",
		"invalid parameter", "invalid configuration", "missing required parameter", "submission rejected"):
		finding.Category = CategoryConfiguration
		finding.Title = "Invalid deployment configuration"
		finding.Explanation = defaultText(specificMessage,
			"Azure rejected a deployment parameter or configuration value.")
		finding.Action = "Correct the invalid deployment configuration, then retry provisioning."
		finding.RetryRecommended = true

	case containsAny(text,
		"authenticationfailed", "unauthenticated", "invalidauthenticationtoken",
		"expiredauthenticationtoken", "authentication failed", "not logged in",
		"az login", "aadsts", "tokenexpired", "credentialunavailable"):
		finding.Category = CategoryAuthentication
		finding.Title = "Azure authentication failed"
		finding.Explanation = defaultText(specificMessage,
			"Azure could not authenticate the current session or identity.")
		finding.Action = "Sign in again with `az login` and verify the configured identity, then retry provisioning."
		finding.RetryRecommended = true

	case containsAny(text,
		"authorizationfailed", "accessdenied", "forbidden",
		"does not have authorization", "not authorized", "insufficient privileges",
		"insufficient permissions", "permission denied", "rbac"):
		finding.Category = CategoryAuthorization
		finding.Title = "Azure authorization failed"
		finding.Explanation = defaultText(specificMessage,
			"The current identity does not have permission to perform this operation.")
		finding.Action = "Grant the required Azure role to the current identity, then retry provisioning."
		finding.RetryRecommended = true

	case containsAny(text,
		"toomanyrequests", "throttled", "throttling", "ratelimitexceeded",
		"requestratetoolarge", "too many requests", "rate limit", "server busy due to throttling"):
		finding.Category = CategoryThrottling
		finding.Title = "Azure rate limit reached"
		finding.Explanation = defaultText(specificMessage,
			"Azure throttled the request because too many operations were sent recently.")
		finding.Action = "Wait for the throttle to clear before retrying provisioning."
		finding.RetryRecommended = true

	case containsAny(text,
		"quotacapped", "quotaexceeded", "subscriptionquotaexceeded",
		"insufficientcapacity", "capacitylimit", "resourcequota",
		"quota exceeded", "exceeds the limit", "exceeds allowed",
		"not enough capacity", "out of capacity", "no available capacity"):
		finding.Category = CategoryQuota
		finding.Title = "Azure quota or capacity limit reached"
		finding.Explanation = defaultText(specificMessage,
			"The subscription or region does not currently have enough quota or capacity for this operation.")
		finding.Action = "Free capacity or request a quota increase for the subscription/region, then retry provisioning."
		finding.RetryRecommended = true

	case containsAny(text, "serverisbusy") ||
		containsAny(message, "busy processing another operation", "busy processing an operation"):
		finding.Category = CategoryTransientConflict
		finding.Title = "PostgreSQL server is busy"
		finding.Explanation = "Another operation is currently being processed by the PostgreSQL server."
		finding.Action = "Wait for the existing operation to complete, then retry provisioning."
		finding.RetryRecommended = true

	case containsAny(text,
		"conflict", "operationinprogress", "anotherOperationInProgress",
		"resourcebusy", "serverbusy", "resourceexists", "alreadyexists",
		"another operation is in progress", "currently being processed",
		"resource is busy", "is busy processing"):
		finding.Category = CategoryTransientConflict
		finding.Title = "Resource conflict"
		finding.Explanation = defaultText(specificMessage,
			"Azure reported a conflict with another operation or the resource's current state.")
		finding.Action = "Review the conflicting resource or wait for any in-progress operation to complete, then retry provisioning."
		finding.RetryRecommended = true

	case containsAny(text,
		"timeout", "timed out", "timeoutexceeded"):
		finding.Category = CategoryTimeout
		finding.Title = "Azure operation timed out"
		finding.Explanation = defaultText(specificMessage,
			"The Azure operation did not complete within the allowed time.")
		finding.Action = "Inspect the deployment state and full log before retrying; no automatic retry was attempted."
		finding.RetryRecommended = false

	case containsAny(text,
		"networkerror", "connectionfailed", "connectionrefused", "connectionreset",
		"connection timed out", "gatewaytimeout", "badgateway", "unabletoconnect",
		"unable to connect", "dnsresolution", "name resolution", "could not resolve host",
		"network is unreachable", "host is unreachable", "econnrefused", "etimedout",
		"serviceunavailable"):
		finding.Category = CategoryNetwork
		finding.Title = "Network connectivity failure"
		finding.Explanation = defaultText(specificMessage,
			"Azure could not connect to a required endpoint or network resource.")
		finding.Action = "Verify network access, DNS, private-endpoint/firewall configuration, and the target endpoint, then retry provisioning."
		finding.RetryRecommended = true

	case IsGenericCode(finding.Code):
		finding.Category = CategoryUnknown
		finding.Title = unknownRootCauseTitle
		finding.Explanation = "Azure reported a generic deployment failure without a more specific cause."
		finding.Action = "Inspect the diagnostic log for the complete Azure error before retrying."
		finding.RetryRecommended = false

	case finding.Code == "" && finding.Message == "":
		finding.Category = CategoryUnknown
		finding.Title = unknownRootCauseTitle
		finding.Explanation = "Azure did not provide a recognizable error code or message."
		finding.Action = "Inspect the diagnostic log for the complete Azure response before retrying."
		finding.RetryRecommended = false

	default:
		finding.Category = CategoryUnknown
		if finding.Code == "" {
			finding.Title = unknownRootCauseTitle
			finding.Explanation = defaultText(specificMessage,
				"Azure returned an error response that could not be parsed.")
			finding.Action = "Inspect the diagnostic log for the complete Azure response before retrying."
			finding.RetryRecommended = false
			break
		}
		finding.Title = "Azure reported an unclassified error"
		finding.Explanation = defaultText(specificMessage,
			"Azure reported an error without a specific remediation match.")
		finding.Action = "Inspect the diagnostic log for the complete Azure error, resolve the cause, then retry provisioning."
		finding.RetryRecommended = false
	}
	return finding
}

// DefaultStatus maps well-known Azure/ARM error codes to a concise HTTP-style
// status when the deployment response does not provide one.
func DefaultStatus(code string) string {
	switch strings.ToLower(strings.TrimSpace(code)) {
	case "serverisbusy", "conflict", "resourceconflict", "operationinprogress",
		"resourcebusy", "serverbusy", "storageaccountalreadyexists", "resourceexists", "alreadyexists":
		return "Conflict"
	case "toomanyrequests", "throttled", "ratelimitexceeded", "requestratetoolarge":
		return "Too Many Requests"
	case "authorizationfailed", "forbidden", "accessdenied":
		return "Forbidden"
	case "authenticationfailed", "unauthenticated", "invalidauthenticationtoken", "expiredauthenticationtoken":
		return "Unauthorized"
	case "invalidtemplate", "invalidrequestcontent", "invalidparameter", "badrequest":
		return "Bad Request"
	case "serviceunavailable":
		return "Service Unavailable"
	case "gatewaytimeout":
		return "Gateway Timeout"
	default:
		return ""
	}
}

func defaultText(value, fallback string) string {
	if value != "" {
		return value
	}
	return fallback
}

func conciseMessage(message string) string {
	clean := strings.Join(strings.Fields(strings.TrimSpace(message)), " ")
	if len(clean) > 240 {
		clean = strings.TrimSpace(clean[:237]) + "..."
	}
	return clean
}

func containsAny(text string, patterns ...string) bool {
	for _, pattern := range patterns {
		if strings.Contains(text, strings.ToLower(pattern)) {
			return true
		}
	}
	return false
}
