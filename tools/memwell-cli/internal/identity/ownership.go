package identity

import (
	"fmt"
	"sort"
	"strings"
)

const (
	labelAPIApplication   = "API application"
	labelSPAApplication   = "SPA application"
	labelIdentityOperator = "identity operator"

	appOwnershipPrefix   = "memorywell:"
	appTagManaged        = appOwnershipPrefix + "managed"
	appTagRolePrefix     = appOwnershipPrefix + "role="
	appTagEnvironment    = appOwnershipPrefix + "environment="
	appTagBaseName       = appOwnershipPrefix + "baseName="
	appTagSubscriptionID = appOwnershipPrefix + "subscriptionId="

	appRoleAPI      = "api"
	appRoleSPA      = "spa"
	appRoleOperator = "operator"
)

// desiredAppTags binds a MemoryWell application registration to the exact
// subscription, base name, environment and role that own it.
func desiredAppTags(opts Options, role string) []string {
	return []string{
		appTagManaged,
		appTagRolePrefix + role,
		appTagEnvironment + opts.Config.Environment,
		appTagBaseName + opts.Config.BaseName,
		appTagSubscriptionID + opts.Config.SubscriptionID,
	}
}

func memorywellTags(tags []string) []string {
	result := make([]string, 0, len(tags))
	for _, tag := range tags {
		if strings.HasPrefix(strings.ToLower(strings.TrimSpace(tag)), appOwnershipPrefix) {
			result = append(result, strings.TrimSpace(tag))
		}
	}
	return result
}

func ownershipTagsMatch(tags []string, opts Options, role string) bool {
	have := map[string]bool{}
	for _, tag := range memorywellTags(tags) {
		have[tag] = true
	}
	for _, required := range desiredAppTags(opts, role) {
		if !have[required] {
			return false
		}
	}
	return true
}

func hasOwnershipTags(tags []string) bool {
	return len(memorywellTags(tags)) > 0
}

// mergeOwnershipTags preserves unrelated owner tags while replacing only
// MemoryWell ownership metadata with the current verified provenance.
func mergeOwnershipTags(existing, desired []string) []string {
	result := make([]string, 0, len(existing)+len(desired))
	for _, tag := range existing {
		if !strings.HasPrefix(strings.ToLower(strings.TrimSpace(tag)), appOwnershipPrefix) {
			result = append(result, tag)
		}
	}
	result = append(result, desired...)
	seen := map[string]bool{}
	unique := make([]string, 0, len(result))
	for _, tag := range result {
		if seen[tag] {
			continue
		}
		seen[tag] = true
		unique = append(unique, tag)
	}
	sort.Strings(unique)
	return unique
}

func validateApplicationOwnership(app *application, opts Options, role string, allowUntagged bool, reason string) error {
	if app == nil {
		return fmt.Errorf("application missing")
	}
	if hasOwnershipTags(app.Tags) {
		if !ownershipTagsMatch(app.Tags, opts, role) {
			return fmt.Errorf(
				"application %s (%s) ownership tags %v do not match %s environment %s, base name %s, subscription %s, role %s; refusing cross-environment or unrelated adoption",
				app.AppID, app.ID, memorywellTags(app.Tags), role, opts.Config.Environment, opts.Config.BaseName, opts.Config.SubscriptionID, role,
			)
		}
		return nil
	}
	if allowUntagged {
		return nil
	}
	if reason == "" {
		reason = "application is not tagged as a MemoryWell-owned " + role + " registration for this environment"
	}
	return fmt.Errorf("application %s (%s, %q): %s; explicit verified adoption or matching ownership tags are required", app.AppID, app.ID, app.DisplayName, reason)
}

func validateRecordedAppObjectID(app *application, state *identityState, key, label string) error {
	recorded := strings.TrimSpace(state.lookupString(key))
	if recorded == "" || strings.EqualFold(recorded, app.ID) {
		return nil
	}
	return fmt.Errorf("recorded %s object ID %s conflicts with tenant object %s for app %s; refusing mismatched ownership", label, recorded, app.ID, app.AppID)
}

func applicationHasIdentifierURI(app *application, uri string) bool {
	for _, candidate := range app.IdentifierURIs {
		if strings.EqualFold(strings.TrimSpace(candidate), uri) {
			return true
		}
	}
	return false
}
