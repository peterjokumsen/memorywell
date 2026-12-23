package failure

import (
	"strings"
	"testing"
)

func TestAnalyzeClassifiesErrorCategories(t *testing.T) {
	tests := []struct {
		name         string
		cause        Cause
		wantCategory Category
		wantTitle    string
		wantAction   string
		wantStatus   string
		retry        bool
	}{
		{
			name:         "server busy",
			cause:        Cause{Code: "ServerIsBusy", Message: "Cannot complete operation while server 'pg-mw-dev' is busy processing another operation."},
			wantCategory: CategoryTransientConflict,
			wantTitle:    "PostgreSQL server is busy",
			wantAction:   "Wait for the existing operation to complete, then retry provisioning.",
			wantStatus:   "Conflict",
			retry:        true,
		},
		{
			name:         "generic resource conflict",
			cause:        Cause{Code: "OperationInProgress", Message: "Another operation is in progress."},
			wantCategory: CategoryTransientConflict,
			wantTitle:    "Resource conflict",
			wantAction:   "Review the conflicting resource or wait for any in-progress operation to complete, then retry provisioning.",
			wantStatus:   "Conflict",
			retry:        true,
		},
		{
			name:         "throttling",
			cause:        Cause{Code: "TooManyRequests", Message: "Too many requests."},
			wantCategory: CategoryThrottling,
			wantTitle:    "Azure rate limit reached",
			wantAction:   "Wait for the throttle to clear before retrying provisioning.",
			wantStatus:   "Too Many Requests",
			retry:        true,
		},
		{
			name:         "authentication",
			cause:        Cause{Code: "AuthenticationFailed", Message: "Azure could not authenticate the request."},
			wantCategory: CategoryAuthentication,
			wantTitle:    "Azure authentication failed",
			wantAction:   "Sign in again with `az login` and verify the configured identity, then retry provisioning.",
			wantStatus:   "Unauthorized",
			retry:        true,
		},
		{
			name:         "authorization",
			cause:        Cause{Code: "AuthorizationFailed", Message: "The client does not have authorization to perform action."},
			wantCategory: CategoryAuthorization,
			wantTitle:    "Azure authorization failed",
			wantAction:   "Grant the required Azure role to the current identity, then retry provisioning.",
			wantStatus:   "Forbidden",
			retry:        true,
		},
		{
			name:         "invalid configuration",
			cause:        Cause{Code: "InvalidParameter", Message: "The parameter value is not valid."},
			wantCategory: CategoryConfiguration,
			wantTitle:    "Invalid deployment configuration",
			wantAction:   "Correct the invalid deployment configuration, then retry provisioning.",
			wantStatus:   "Bad Request",
			retry:        true,
		},
		{
			name:         "invalid template",
			cause:        Cause{Code: "InvalidTemplate", Message: "The name property cannot be null or empty."},
			wantCategory: CategoryTemplate,
			wantTitle:    "Deployment template validation failed",
			wantAction:   "Fix the template or required parameter mapping, then retry provisioning.",
			wantStatus:   "Bad Request",
			retry:        true,
		},
		{
			name:         "quota",
			cause:        Cause{Code: "QuotaExceeded", Message: "The subscription exceeds the limit for virtual machines."},
			wantCategory: CategoryQuota,
			wantTitle:    "Azure quota or capacity limit reached",
			wantAction:   "Free capacity or request a quota increase for the subscription/region, then retry provisioning.",
			retry:        true,
		},
		{
			name:         "network",
			cause:        Cause{Code: "NetworkError", Message: "Could not resolve host: management.azure.com"},
			wantCategory: CategoryNetwork,
			wantTitle:    "Network connectivity failure",
			wantAction:   "Verify network access, DNS, private-endpoint/firewall configuration, and the target endpoint, then retry provisioning.",
			retry:        true,
		},
		{
			name:         "timeout",
			cause:        Cause{Code: "GatewayTimeout", Message: "The operation timed out."},
			wantCategory: CategoryTimeout,
			wantTitle:    "Azure operation timed out",
			wantAction:   "Inspect the deployment state and full log before retrying; no automatic retry was attempted.",
			retry:        false,
		},
		{
			name:         "canceled",
			cause:        Cause{Message: "Deployment mw-dep: canceled after 2ms; no automatic retry was attempted."},
			wantCategory: CategoryCanceled,
			wantTitle:    "Deployment canceled",
			wantAction:   "Rerun the deployment only when ready; no automatic retry was attempted.",
			retry:        false,
		},
		{
			name:         "generic wrapper only",
			cause:        Cause{Code: "DeploymentFailed", Message: "At least one resource deployment operation failed."},
			wantCategory: CategoryUnknown,
			wantTitle:    "Root cause could not be determined",
			wantAction:   "Inspect the diagnostic log for the complete Azure error before retrying.",
			retry:        false,
		},
		{
			name:         "unknown error",
			cause:        Cause{Code: "MysteryFailure", Message: "Something unrecognized happened."},
			wantCategory: CategoryUnknown,
			wantTitle:    "Azure reported an unclassified error",
			wantAction:   "Inspect the diagnostic log for the complete Azure error, resolve the cause, then retry provisioning.",
			retry:        false,
		},
		{
			name:         "no diagnostic details",
			cause:        Cause{},
			wantCategory: CategoryUnknown,
			wantTitle:    "Root cause could not be determined",
			wantAction:   "Inspect the diagnostic log for the complete Azure response before retrying.",
			retry:        false,
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := Analyze(tt.cause)
			if got.Category != tt.wantCategory {
				t.Errorf("Category = %q, want %q", got.Category, tt.wantCategory)
			}
			if got.Title != tt.wantTitle {
				t.Errorf("Title = %q, want %q", got.Title, tt.wantTitle)
			}
			if got.Action != tt.wantAction {
				t.Errorf("Action = %q, want %q", got.Action, tt.wantAction)
			}
			if tt.wantStatus != "" && got.Status != tt.wantStatus {
				t.Errorf("Status = %q, want %q", got.Status, tt.wantStatus)
			}
			if got.RetryRecommended != tt.retry {
				t.Errorf("RetryRecommended = %t, want %t", got.RetryRecommended, tt.retry)
			}
			if got.Explanation == "" {
				t.Error("Explanation must not be empty")
			}
		})
	}
}

func TestAnalyzePreservesSpecificMessageAndBoundsIt(t *testing.T) {
	got := Analyze(Cause{Code: "InvalidParameter", Message: strings.Repeat("detail ", 60)})
	if !strings.HasSuffix(got.Explanation, "...") {
		t.Fatalf("long explanation was not bounded: %q", got.Explanation)
	}
	if len(got.Explanation) > 243 {
		t.Fatalf("explanation length = %d", len(got.Explanation))
	}
	if got.Message == "" || got.Explanation == got.Message {
		t.Fatal("raw message should be preserved separately from bounded explanation")
	}
}
