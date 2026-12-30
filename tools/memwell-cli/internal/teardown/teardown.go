// Package teardown deletes explicitly disposable development resource groups
// and optionally purges their soft-deleted Key Vault.
package teardown

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	flagName                 = "--name"
	keyVaultLabel            = "Key Vault "
	resourceGroupLabel       = "Resource group "
	sharedResourceGroupLabel = "Shared resource group "
	flagQuery                = "--query"
	tagLifecycle             = "Lifecycle"
	tagDataClass             = "DataClass"
	tagEnvironment           = "Environment"
	tagBaseName              = "BaseName"
	disposableValue          = "disposable"
	syntheticValue           = "synthetic"
	defaultAllowlist         = "dev"
	allowlistEnv             = "TEARDOWN_ALLOWED_ENVIRONMENTS"
	allowSharedDelete        = "TEARDOWN_ALLOW_SHARED_DELETE"
)

// Options are the dependencies for one teardown run.
type Options struct {
	Config     config.Config
	Log        *log.Logger
	Az         az.Runner
	Sub        *deploy.Deployment
	Stdin      io.Reader
	PurgeVault bool
	Shared     bool
	Yes        bool
	// DryRun performs a read-only inventory against real Azure without
	// deleting anything; it is separate from command-mocking dry-run mode.
	DryRun      bool
	Sleep       func(time.Duration)
	WaitMinutes int
	IsTTY       func(io.Reader) bool

	// AllowedEnvironments overrides the env-derived disposable allowlist.
	AllowedEnvironments []string
	// AllowSharedDelete authorizes deleting the persistent shared resource group.
	AllowSharedDelete bool
}

type resourceInfo struct {
	Name string            `json:"name"`
	Type string            `json:"type"`
	Tags map[string]string `json:"tags"`
}

type groupInfo struct {
	Tags map[string]string `json:"tags"`
}

type teardownPlan struct {
	envExists       bool
	envGroup        groupInfo
	envResources    []resourceInfo
	sharedExists    bool
	sharedResources []resourceInfo
}

// Run tears down an allowlisted disposable environment resource group,
// optionally purging the vault and deleting the shared resource group.
func Run(ctx context.Context, opts Options) int {
	opts.prepare()
	cfg := opts.Config
	opts.Log.InitCommandLog("teardown")
	opts.Log.LogVars(
		"Subscription="+cfg.SubscriptionID,
		"Environment="+cfg.Environment,
		"Resource group="+cfg.RGName,
		"KeyVault="+cfg.VaultName,
		fmt.Sprintf("PurgeVault=%t", opts.PurgeVault),
		fmt.Sprintf("DeleteShared=%t", opts.Shared),
	)

	if code := opts.validateSelection(); code != 0 {
		return code
	}
	if opts.Shared && !opts.sharedDeleteAuthorized() {
		opts.Log.Error("Refusing to delete persistent shared resource group " + cfg.SharedRGName +
			". Pass --allow-shared-delete or set " + allowSharedDelete + "=true after confirming no dependent environments.")
		return 1
	}
	plan, code := opts.buildTeardownPlan(ctx)
	if code != 0 {
		return code
	}
	if opts.DryRun || opts.Log.DryRun() {
		return opts.dryRun(ctx, plan)
	}
	if !opts.confirmDestructive() {
		return 1
	}

	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", cfg.SubscriptionID))
	opts.logSubscriptionGroups(ctx)

	if plan.envExists {
		opts.Log.Step("Deleting resource group " + cfg.RGName + "...")
		opts.Az.Run(ctx, az.AZ("group", "delete", flagName, cfg.RGName, "--yes", "--no-wait"))
	} else {
		opts.Log.Info(resourceGroupLabel + cfg.RGName + " not found; skipping delete.")
	}
	if opts.PurgeVault {
		opts.purgeRequestedVault(ctx, plan.envExists)
	}
	if opts.Shared {
		deleteShared(ctx, opts)
	} else {
		opts.Log.Info(sharedResourceGroupLabel + cfg.SharedRGName +
			" kept (pass --shared to delete it too).")
	}
	return 0
}

// buildTeardownPlan inventories every selected resource group before any
// mutation (including dry-run). Any inventory failure or persistent identity
// resource in either the environment or shared resource group aborts.
func (o *Options) buildTeardownPlan(ctx context.Context) (*teardownPlan, int) {
	plan := &teardownPlan{}
	envExists, err := o.Sub.GroupExists(ctx, o.Config.RGName)
	if err != nil {
		return nil, 1
	}
	plan.envExists = envExists == "true"
	if plan.envExists {
		group, resources, code := o.inspectEnvironment(ctx)
		if code != 0 {
			return nil, code
		}
		plan.envGroup = group
		plan.envResources = resources
	}
	if o.Shared {
		sharedExists, err := o.Sub.GroupExists(ctx, o.Config.SharedRGName)
		if err != nil {
			return nil, 1
		}
		plan.sharedExists = sharedExists == "true"
		if plan.sharedExists {
			resources, code := o.inspectSharedGroup(ctx)
			if code != 0 {
				return nil, code
			}
			plan.sharedResources = resources
		}
	}
	return plan, 0
}

func (o *Options) inspectSharedGroup(ctx context.Context) ([]resourceInfo, int) {
	show := o.Az.Capture(ctx, az.AZ("group", "show", flagName, o.Config.SharedRGName, "-o", "json"), false)
	if show.ExitCode != 0 {
		o.Log.Error("Could not read shared resource group inventory metadata; refusing teardown.")
		return nil, 1
	}
	var group groupInfo
	if err := json.Unmarshal([]byte(show.Stdout), &group); err != nil {
		o.Log.Error("Could not parse shared resource group inventory metadata; refusing teardown.")
		return nil, 1
	}
	list := o.Az.Capture(ctx, az.AZ(
		"resource", "list",
		"--resource-group", o.Config.SharedRGName,
		flagQuery, "[].{name:name,type:type,tags:tags}",
		"-o", "json",
	), false)
	if list.ExitCode != 0 {
		o.Log.Error("Could not inventory shared resource group resources; refusing teardown.")
		return nil, 1
	}
	var resources []resourceInfo
	if strings.TrimSpace(list.Stdout) != "" {
		if err := json.Unmarshal([]byte(list.Stdout), &resources); err != nil {
			o.Log.Error("Could not parse shared resource group resource inventory; refusing teardown.")
			return nil, 1
		}
	}
	for _, resource := range resources {
		if persistentIdentityResource(resource) {
			o.Log.Error("Refusing teardown: shared resource " + resource.Name + " (" + resource.Type +
				") is a persistent identity resource or billing association; keep External ID tenants outside deleted resource groups.")
			return nil, 1
		}
	}
	return resources, 0
}

func (o *Options) logSubscriptionGroups(ctx context.Context) {
	o.Log.Step("Groups in subscription:")
	result := o.Az.Capture(ctx, az.AZ("group", "list", flagQuery, "[].name", "-o", "tsv"), true)
	if result.ExitCode != 0 {
		o.Log.Warn("Could not list resource groups in subscription.")
		return
	}
	names := splitNonEmptyLines(result.Stdout)
	if len(names) == 0 {
		o.Log.Info("  (none)")
		return
	}
	for _, name := range names {
		o.Log.Info("  " + name)
	}
}

func splitNonEmptyLines(output string) []string {
	normalized := strings.ReplaceAll(output, "\r\n", "\n")
	var names []string
	for _, line := range strings.Split(normalized, "\n") {
		if name := strings.TrimSpace(line); name != "" {
			names = append(names, name)
		}
	}
	return names
}

func (o *Options) prepare() {
	if o.Sleep == nil {
		o.Sleep = time.Sleep
	}
	if o.IsTTY == nil {
		o.IsTTY = deploy.IsTTY
	}
	if o.WaitMinutes > 0 {
		return
	}
	o.WaitMinutes = 10
	if raw := os.Getenv("VAULT_PURGE_WAIT_MINUTES"); raw != "" {
		if minutes, err := strconv.Atoi(raw); err == nil {
			o.WaitMinutes = minutes
		}
	}
}

func (o *Options) validateSelection() int {
	if o.Config.Environment == "" {
		o.Log.Error("Refusing teardown: ENVIRONMENT is not set.")
		return 1
	}
	if err := o.Config.ValidateProfile(); err != nil {
		o.Log.Error("Refusing teardown: " + err.Error())
		return 1
	}
	if o.Config.Environment == "prod" {
		o.Log.Error("Refusing teardown: production environments are never disposable.")
		return 1
	}
	allowed := o.allowedEnvironments()
	for _, env := range allowed {
		if env == "staging" {
			continue
		}
		if env == "prod" || strings.Contains(env, "prod") || !strings.HasPrefix(env, "dev") {
			o.Log.Error("Invalid teardown allowlist entry " + strconv.Quote(env) + ": only disposable dev environments are allowed; staging requires an explicit 'staging' allowlist entry.")
			return 1
		}
	}
	if !contains(allowed, o.Config.Environment) {
		o.Log.Error("Refusing teardown: environment " + strconv.Quote(o.Config.Environment) +
			" is not in the disposable allowlist [" + strings.Join(allowed, ", ") + "].")
		return 1
	}
	if o.Config.Environment == "staging" {
		// Staging is synthetic but protected; deletion requires both the
		// explicit allowlist entry and an operator-scoped deployment identity
		// (enforced by the workflow's protected environment and OIDC login).
		o.Log.Info("Staging teardown authorized by explicit allowlist; verifying protected/synthetic classification.")
	}
	return 0
}

func (o *Options) allowedEnvironments() []string {
	if o.AllowedEnvironments != nil {
		return o.AllowedEnvironments
	}
	raw, ok := os.LookupEnv(allowlistEnv)
	if !ok {
		return []string{defaultAllowlist}
	}
	var result []string
	for _, entry := range strings.Split(raw, ",") {
		if trimmed := strings.TrimSpace(entry); trimmed != "" {
			result = append(result, trimmed)
		}
	}
	return result
}

func (o *Options) sharedDeleteAuthorized() bool {
	if o.AllowSharedDelete {
		return true
	}
	raw := strings.ToLower(strings.TrimSpace(os.Getenv(allowSharedDelete)))
	return raw == "1" || raw == "true" || raw == "yes"
}

func (o *Options) confirmDestructive() bool {
	if o.Yes {
		return true
	}
	// `deploy.ConfirmDestructive` treats non-TTY input as approval for
	// provisioning; teardown is intentionally stricter and fails closed.
	if o.Stdin == nil || !o.IsTTY(o.Stdin) {
		o.Log.Error("Refusing destructive teardown non-interactively; pass --yes after reviewing the dry run.")
		return false
	}
	fmt.Fprint(o.Log.Out(), "Delete "+o.Config.RGName+
		" and the listed disposable resources? [y/N] ")
	line, _ := bufio.NewReader(o.Stdin).ReadString('\n')
	answer := strings.ToLower(strings.TrimSpace(line))
	if answer != "y" && answer != "yes" {
		o.Log.Info("Teardown cancelled.")
		return false
	}
	return true
}

func (o *Options) dryRun(ctx context.Context, plan *teardownPlan) int {
	o.Log.Step("Dry-run teardown inventory")
	if plan.envExists {
		o.Log.Info(resourceGroupLabel + o.Config.RGName + " classification: " + formatTags(plan.envGroup.Tags))
		o.Log.Info(fmt.Sprintf("Disposable resources to delete: %d", len(plan.envResources)))
		for _, resource := range plan.envResources {
			o.Log.Info("  - " + resource.Type + " " + resource.Name)
		}
	} else {
		o.Log.Info(resourceGroupLabel + o.Config.RGName + " not found; only a pending vault purge may apply.")
	}
	o.Log.Info("Entra External ID tenants, app registrations, user flows and billing associations are persistent external resources and are never deleted by teardown.")
	if o.PurgeVault {
		o.Log.Info("Key Vault purge planned: " + o.Config.VaultName + " (soft-deleted only).")
	}
	if o.Shared {
		if plan.sharedExists {
			o.Log.Info(fmt.Sprintf("Shared resource group %s resources to delete: %d", o.Config.SharedRGName, len(plan.sharedResources)))
			for _, resource := range plan.sharedResources {
				o.Log.Info("  - " + resource.Type + " " + resource.Name)
			}
		} else {
			o.Log.Info(sharedResourceGroupLabel + o.Config.SharedRGName + " not found; skipping shared delete.")
		}
		o.Log.Info("Shared resource group deletion planned: " + o.Config.SharedRGName + " (explicitly authorized).")
	} else {
		o.Log.Info("Shared resource group kept: " + o.Config.SharedRGName)
	}
	_ = ctx
	o.Log.Success("Dry run complete; nothing in Azure was changed.")
	return 0
}

func (o *Options) inspectEnvironment(ctx context.Context) (groupInfo, []resourceInfo, int) {
	show := o.Az.Capture(ctx, az.AZ("group", "show", flagName, o.Config.RGName, "-o", "json"), false)
	if show.ExitCode != 0 {
		o.Log.Error("Could not read resource group tags; refusing teardown.")
		return groupInfo{}, nil, 1
	}
	var group groupInfo
	if err := json.Unmarshal([]byte(show.Stdout), &group); err != nil {
		o.Log.Error("Could not parse resource group tags; refusing teardown.")
		return groupInfo{}, nil, 1
	}
	if reason := o.classificationProblem(group.Tags); reason != "" {
		o.Log.Error("Refusing teardown: resource group " + o.Config.RGName + " " + reason + ".")
		return groupInfo{}, nil, 1
	}

	list := o.Az.Capture(ctx, az.AZ(
		"resource", "list",
		"--resource-group", o.Config.RGName,
		flagQuery, "[].{name:name,type:type,tags:tags}",
		"-o", "json",
	), false)
	if list.ExitCode != 0 {
		o.Log.Error("Could not inventory resources; refusing teardown.")
		return groupInfo{}, nil, 1
	}
	var resources []resourceInfo
	if strings.TrimSpace(list.Stdout) != "" {
		if err := json.Unmarshal([]byte(list.Stdout), &resources); err != nil {
			o.Log.Error("Could not parse resource inventory; refusing teardown.")
			return groupInfo{}, nil, 1
		}
	}
	if o.resourceInventoryProblem(resources) {
		return groupInfo{}, nil, 1
	}
	return group, resources, 0
}

func (o *Options) resourceInventoryProblem(resources []resourceInfo) bool {
	for _, resource := range resources {
		if persistentIdentityResource(resource) {
			o.Log.Error("Refusing teardown: resource " + resource.Name + " (" + resource.Type +
				") is a persistent identity resource or billing association; keep External ID tenants outside disposable environment resource groups.")
			return true
		}
		if len(resource.Tags) == 0 && !taglessResourceAllowed(resource) {
			o.Log.Error("Refusing teardown: resource " + resource.Name + " (" + resource.Type + ") has no classification tags.")
			return true
		}
		if len(resource.Tags) == 0 {
			continue
		}
		reason := o.classificationProblem(resource.Tags)
		if reason == "" {
			continue
		}
		if o.legacyManagedAppClassificationAllowed(resource) {
			o.Log.Detail("Allowing legacy partial classification tags for " + resource.Name + " (" + resource.Type + ").")
			continue
		}
		o.Log.Error("Refusing teardown: mixed resource " + resource.Name + " (" + resource.Type + ") " + reason + ".")
		return true
	}
	return false
}

func (o *Options) classificationProblem(tags map[string]string) string {
	if len(tags) == 0 {
		return "has no classification tags"
	}
	profile := o.Config.Profile()
	checks := []struct {
		key, want string
	}{
		{tagLifecycle, profile.Lifecycle},
		{tagDataClass, profile.DataClass},
		{tagEnvironment, o.Config.Environment},
		{tagBaseName, o.Config.BaseName},
	}
	for _, check := range checks {
		if tags[check.key] != check.want {
			return fmt.Sprintf("is not classified %s/%s: %s=%q (expected %q)",
				profile.Lifecycle, profile.DataClass, check.key, tags[check.key], check.want)
		}
	}
	return ""
}

// legacyManagedAppClassificationAllowed accepts Container Apps resources
// created before Lifecycle/DataClass tags were added to the templates. The
// resource group is already verified disposable/synthetic, and legacy
// resources must carry matching Environment and BaseName tags with no
// conflicting classification values. Other partial or tagless resources still
// fail closed.
func (o *Options) legacyManagedAppClassificationAllowed(resource resourceInfo) bool {
	if o.Config.Profile().Name != config.EnvironmentDev {
		return false
	}
	switch strings.ToLower(strings.TrimSpace(resource.Type)) {
	case "microsoft.app/managedenvironments", "microsoft.app/containerapps":
	default:
		return false
	}
	tags := resource.Tags
	if len(tags) == 0 {
		return false
	}
	if tags[tagEnvironment] != o.Config.Environment || tags[tagBaseName] != o.Config.BaseName {
		return false
	}
	if _, exists := tags[tagLifecycle]; exists {
		return false
	}
	if _, exists := tags[tagDataClass]; exists {
		return false
	}
	return true
}

// taglessResourceAllowed covers child resources and assignments that Azure
// does not expose tags for, plus the action group Azure creates automatically
// for Application Insights Smart Detection. Persistent data resources are
// deliberately not listed: missing tags on them must fail closed.
// persistentIdentityResource matches Azure resources that represent an Entra
// External ID / CIAM tenant and its MRU billing association. These are never
// disposable even when they appear in an allowlisted environment group.
func persistentIdentityResource(resource resourceInfo) bool {
	resourceType := strings.ToLower(strings.TrimSpace(resource.Type))
	return strings.HasPrefix(resourceType, "microsoft.azureactivedirectory/")
}

func taglessResourceAllowed(resource resourceInfo) bool {
	if taglessTypeAllowed(resource.Type) {
		return true
	}
	return strings.EqualFold(strings.TrimSpace(resource.Type), "microsoft.insights/actiongroups") &&
		strings.EqualFold(strings.TrimSpace(resource.Name), "Application Insights Smart Detection")
}

func taglessTypeAllowed(resourceType string) bool {
	for _, prefix := range []string{
		"Microsoft.Authorization/",
		"Microsoft.KeyVault/vaults/secrets",
		"Microsoft.DocumentDB/databaseAccounts/sqlDatabases",
		"Microsoft.ServiceBus/namespaces/",
		"Microsoft.EventGrid/domains/",
		"Microsoft.Storage/storageAccounts/blobServices",
		"Microsoft.Storage/storageAccounts/queueServices",
		"Microsoft.Network/virtualNetworks/subnets",
		"Microsoft.Network/privateEndpoints/privateDnsZoneGroups",
		"Microsoft.Web/sites/config",
	} {
		if strings.HasPrefix(resourceType, prefix) {
			return true
		}
	}
	return false
}

func formatTags(tags map[string]string) string {
	if len(tags) == 0 {
		return "(none)"
	}
	keys := []string{tagLifecycle, tagDataClass, tagEnvironment, tagBaseName}
	parts := make([]string, 0, len(keys))
	for _, key := range keys {
		if value := tags[key]; value != "" {
			parts = append(parts, key+"="+value)
		}
	}
	return strings.Join(parts, ", ")
}

func contains(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}

func (o *Options) purgeRequestedVault(ctx context.Context, envExisted bool) {
	vaultWasLive := false
	live := o.Az.Capture(ctx, az.AZ("keyvault", "show", flagName, o.Config.VaultName), false)
	if live.ExitCode == 0 {
		vaultWasLive = true
		o.Log.Info(keyVaultLabel + o.Config.VaultName + " live; waiting for soft-deleted.")
	} else {
		o.Log.Info(keyVaultLabel + o.Config.VaultName + " not live before delete.")
	}
	purgeVault(ctx, *o, envExisted, vaultWasLive)
}

func purgeVault(ctx context.Context, opts Options, envExisted, vaultWasLive bool) {
	vault := opts.Config.VaultName
	switch {
	case envExisted && vaultWasLive:
		if !waitForSoftDeleted(ctx, opts) {
			return
		}
		opts.Log.Step("Purging soft-deleted Key Vault " + vault + "...")
		opts.Az.Run(ctx, az.AZ("keyvault", "purge", flagName, vault))
		opts.Log.Success("Environment resource group deleted, vault purged.")
	case opts.Sub.VaultIsSoftDeleted(ctx, vault):
		opts.Log.Step("Purging soft-deleted Key Vault " + vault + "...")
		opts.Az.Run(ctx, az.AZ("keyvault", "purge", flagName, vault))
		opts.Log.Success(keyVaultLabel + vault + " purged.")
	default:
		opts.Log.Success(keyVaultLabel + vault + " is neither live nor soft-deleted; nothing to purge.")
	}
}

func waitForSoftDeleted(ctx context.Context, opts Options) bool {
	maxAttempts := opts.WaitMinutes * 60 / 10
	vault := opts.Config.VaultName
	opts.Log.Step(fmt.Sprintf("Waiting for soft-deleted Key Vault %s (up to ~%d min)...", vault, opts.WaitMinutes))
	opts.Log.Group("Waiting for " + vault + " to become soft-deleted")
	for attempt := 1; !opts.Sub.VaultIsSoftDeleted(ctx, vault); attempt++ {
		if attempt >= maxAttempts {
			opts.Log.EndGroup()
			opts.Log.Error("Vault " + vault + " not soft-deleted in time; purge skipped.")
			return false
		}
		opts.Log.Warn(fmt.Sprintf("Attempt %d/%d: not soft-deleted yet, retrying in 10s...", attempt, maxAttempts))
		opts.Sleep(10 * time.Second)
	}
	opts.Log.EndGroup()
	return true
}

func deleteShared(ctx context.Context, opts Options) {
	opts.Log.Step("Deleting shared resource group " + opts.Config.SharedRGName + "...")
	exists, err := opts.Sub.GroupExists(ctx, opts.Config.SharedRGName)
	if err != nil {
		opts.Log.Error("Could not delete the shared resource group.")
		return
	}
	if exists == "true" {
		opts.Az.Run(ctx, az.AZ("group", "delete", flagName, opts.Config.SharedRGName, "--yes", "--no-wait"))
	} else {
		opts.Log.Info(sharedResourceGroupLabel + opts.Config.SharedRGName + " not found; skipping delete.")
	}
	opts.Log.Success("Teardown complete (environment and shared resource groups deleting).")
}
