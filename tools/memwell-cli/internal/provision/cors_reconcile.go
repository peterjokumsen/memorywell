package provision

import (
	"context"
	"encoding/json"
	"fmt"
	"sort"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

const (
	storageCORSRuleMaxAge    = "600"
	flagAllowedOrigins       = "--allowed-origins"
	flagResourceGroup        = "--resource-group"
	cliAccountName           = "--account-name"
	cliFunctionApp           = "functionapp"
	cliCORS                  = "cors"
	cliBlobServiceProperties = "blob-service-properties"
	cliBlobCORSRule          = "cors-rule"
)

type functionAppCORS struct {
	AllowedOrigins     []string `json:"allowedOrigins"`
	SupportCredentials bool     `json:"supportCredentials"`
}

type storageCORSRule struct {
	AllowedOrigins  []string `json:"allowedOrigins"`
	AllowedMethods  []string `json:"allowedMethods"`
	AllowedHeaders  []string `json:"allowedHeaders"`
	ExposedHeaders  []string `json:"exposedHeaders"`
	MaxAgeInSeconds int      `json:"maxAgeInSeconds"`
}

var storageCORSAllowedMethods = []string{"GET", "HEAD", "OPTIONS"}
var storageCORSAllowedHeaders = []string{"Content-Type", "Authorization", "Range"}

func (o *Options) reconcileCORSSurfaces(
	ctx context.Context,
	outputs *config.Outputs,
	origins []string,
) error {
	if err := o.ensureFunctionAppPlatformCORS(ctx, outputs, origins); err != nil {
		return err
	}
	return o.ensureStorageBlobCORS(ctx, outputs, origins)
}

func (o *Options) ensureFunctionAppPlatformCORS(
	ctx context.Context,
	outputs *config.Outputs,
	origins []string,
) error {
	name := strings.TrimSpace(outputs.GetString("bff.functionAppName"))
	if name == "" {
		return fmt.Errorf("verified BFF function app name output (bff.functionAppName) is required")
	}
	current, err := o.readFunctionAppCORS(ctx, name)
	if err != nil {
		return err
	}
	if !current.SupportCredentials {
		if result := o.Az.Run(ctx, az.AZ(
			cliFunctionApp, cliCORS, "credentials",
			flagName, name, flagResourceGroup, o.Config.RGName,
			"--enable", "true",
		)); result.ExitCode != 0 {
			return fmt.Errorf("could not enable BFF platform CORS credentials: %s", strings.TrimSpace(result.Stderr))
		}
		o.Log.Detail("Enabled BFF platform CORS credentials support.")
	}
	missing := missingOrigins(origins, current.AllowedOrigins)
	if len(missing) > 0 {
		args := []string{cliFunctionApp, cliCORS, "add", flagName, name, flagResourceGroup, o.Config.RGName, flagAllowedOrigins}
		args = append(args, missing...)
		if result := o.Az.Run(ctx, az.AZ(args...)); result.ExitCode != 0 {
			return fmt.Errorf("could not add BFF platform CORS origins: %s", strings.TrimSpace(result.Stderr))
		}
		o.Log.Detail("Added BFF platform CORS origins: " + strings.Join(missing, ", "))
	}
	extra := missingOrigins(current.AllowedOrigins, origins)
	if len(extra) > 0 {
		args := []string{cliFunctionApp, cliCORS, "remove", flagName, name, flagResourceGroup, o.Config.RGName, flagAllowedOrigins}
		args = append(args, extra...)
		if result := o.Az.Run(ctx, az.AZ(args...)); result.ExitCode != 0 {
			return fmt.Errorf("could not remove obsolete BFF platform CORS origins: %s", strings.TrimSpace(result.Stderr))
		}
		o.Log.Detail("Removed obsolete BFF platform CORS origins: " + strings.Join(extra, ", "))
	}
	return nil
}

func (o *Options) readFunctionAppCORS(ctx context.Context, name string) (functionAppCORS, error) {
	result := o.Az.Capture(ctx, az.AZ(
		cliFunctionApp, cliCORS, "show",
		flagName, name, flagResourceGroup, o.Config.RGName, "-o", "json",
	), false)
	if result.ExitCode != 0 {
		return functionAppCORS{}, fmt.Errorf("could not read BFF platform CORS: %s", strings.TrimSpace(result.Stderr))
	}
	var current functionAppCORS
	if strings.TrimSpace(result.Stdout) != "" {
		if err := json.Unmarshal([]byte(result.Stdout), &current); err != nil {
			return functionAppCORS{}, fmt.Errorf("parse BFF platform CORS: %w", err)
		}
	}
	return current, nil
}

func (o *Options) ensureStorageBlobCORS(
	ctx context.Context,
	outputs *config.Outputs,
	origins []string,
) error {
	account := strings.TrimSpace(outputs.GetString("foundation.storageAccountName"))
	if account == "" || len(origins) == 0 {
		return nil
	}
	rules, err := o.readStorageBlobCORS(ctx, account)
	if err != nil {
		return err
	}
	desired := storageCORSRule{
		AllowedOrigins:  append([]string{}, origins...),
		AllowedMethods:  append([]string{}, storageCORSAllowedMethods...),
		AllowedHeaders:  append([]string{}, storageCORSAllowedHeaders...),
		ExposedHeaders:  nil,
		MaxAgeInSeconds: 600,
	}
	if len(rules) == 1 && storageCORSRuleMatches(rules[0], desired) {
		o.Log.Detail("Storage blob CORS for MFE remotes is already reconciled (idempotent).")
		return nil
	}
	if result := o.Az.Run(ctx, az.AZ(
		"storage", "account", cliBlobServiceProperties, cliBlobCORSRule, "clear",
		cliAccountName, account, flagResourceGroup, o.Config.RGName,
	)); result.ExitCode != 0 {
		return fmt.Errorf("could not clear storage blob CORS rules: %s", strings.TrimSpace(result.Stderr))
	}
	args := []string{
		"storage", "account", cliBlobServiceProperties, cliBlobCORSRule, "add",
		cliAccountName, account, flagResourceGroup, o.Config.RGName,
		flagAllowedOrigins,
	}
	args = append(args, desired.AllowedOrigins...)
	args = append(args, "--allowed-methods")
	args = append(args, desired.AllowedMethods...)
	args = append(args, "--max-age", storageCORSRuleMaxAge, "--allowed-headers")
	args = append(args, desired.AllowedHeaders...)
	if result := o.Az.Run(ctx, az.AZ(args...)); result.ExitCode != 0 {
		return fmt.Errorf("could not add storage blob CORS rule: %s", strings.TrimSpace(result.Stderr))
	}
	o.Log.Detail("Reconciled storage blob CORS for MFE remotes.")
	return nil
}

func (o *Options) readStorageBlobCORS(ctx context.Context, account string) ([]storageCORSRule, error) {
	result := o.Az.Capture(ctx, az.AZ(
		"storage", "account", cliBlobServiceProperties, cliBlobCORSRule, "list",
		cliAccountName, account, flagResourceGroup, o.Config.RGName, "-o", "json",
	), false)
	if result.ExitCode != 0 {
		return nil, fmt.Errorf("could not read storage blob CORS rules: %s", strings.TrimSpace(result.Stderr))
	}
	if strings.TrimSpace(result.Stdout) == "" {
		return nil, nil
	}
	var rules []storageCORSRule
	if err := json.Unmarshal([]byte(result.Stdout), &rules); err != nil {
		return nil, fmt.Errorf("parse storage blob CORS rules: %w", err)
	}
	return rules, nil
}

func storageCORSRuleMatches(actual, desired storageCORSRule) bool {
	return stringSetEqual(actual.AllowedOrigins, desired.AllowedOrigins) &&
		stringSetEqual(actual.AllowedMethods, desired.AllowedMethods) &&
		stringSetEqual(actual.AllowedHeaders, desired.AllowedHeaders) &&
		stringSetEqual(actual.ExposedHeaders, desired.ExposedHeaders) &&
		actual.MaxAgeInSeconds == desired.MaxAgeInSeconds
}

func missingOrigins(desired, current []string) []string {
	present := map[string]bool{}
	for _, origin := range current {
		normalized := normalizeOriginForCompare(origin)
		if normalized != "" {
			present[normalized] = true
		}
	}
	var missing []string
	seen := map[string]bool{}
	for _, origin := range desired {
		normalized := normalizeOriginForCompare(origin)
		if normalized == "" || seen[normalized] || present[normalized] {
			continue
		}
		seen[normalized] = true
		missing = append(missing, strings.TrimSpace(origin))
	}
	sort.Strings(missing)
	return missing
}

func normalizeOriginForCompare(origin string) string {
	return strings.ToLower(strings.TrimSpace(origin))
}

func stringSetEqual(left, right []string) bool {
	return len(stringSet(left)) == len(stringSet(right)) && missingOrigins(left, right) == nil && missingOrigins(right, left) == nil
}

func stringSet(values []string) map[string]bool {
	result := map[string]bool{}
	for _, value := range values {
		normalized := normalizeOriginForCompare(value)
		if normalized != "" {
			result[normalized] = true
		}
	}
	return result
}
