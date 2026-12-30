// Package provision deploys MemoryWell's shared and environment Azure
// infrastructure, reusing the publish and validate flows where the Python
// scripts did.
package provision

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"io"
	"net"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// Publisher is implemented by the publish command.
type Publisher interface {
	BFF(ctx context.Context, ignoreCache bool) int
	Web(ctx context.Context) int
}

// Validator is implemented by the validate command.
type Validator interface {
	Resources(ctx context.Context) int
}

// IdentityAction describes one explicitly authorized identity operation.
type IdentityAction struct {
	WebOrigin                 string
	AdminConsent              bool
	DryRun                    bool
	RotateOperatorCertificate bool
}

// Sub-step names accepted by --only.
var EnvSubSteps = []string{"foundation", "databases", "functions"}

const (
	// Skipped marks a sub-step excluded by --only/--deployment-mode.
	Skipped = -1
	// ExitUsage is the usage exit code.
	ExitUsage = 64
)

const (
	flagName                                    = "--name"
	flagQuery                                   = "--query"
	flagLocation                                = "--location"
	flagTemplateFile                            = "--template-file"
	flagParameters                              = "--parameters"
	paramLocation                               = "location="
	paramBaseName                               = "baseName="
	paramEnvironment                            = "environment="
	paramResourceGroupName                      = "resourceGroupName="
	paramCosmosDatabase                         = "cosmosDatabase="
	actionWhatIf                                = "what-if"
	outputFoundationIdentityID                  = "foundation.identityId"
	outputFoundationIdentityClientID            = "foundation.identityClientId"
	outputFoundationIdentityPrincipalID         = "foundation.identityPrincipalId"
	outputFoundationAppInsightsConnectionString = "foundation.appInsightsConnectionString"
	outputDatabasesCosmosAccountEndpoint        = "databases.cosmosAccountEndpoint"
	outputDatabasesCosmosDatabaseName           = "databases.cosmosDatabaseName"
	outputDatabasesKeyVaultUri                  = "databases.keyVaultUri"
	outputFoundationStorageAccountName          = "foundation.storageAccountName"
	stepProvisionDatabases                      = "provision-databases"
	stepProvisionFunctions                      = "provision-functions"
	stepProvisionOwner                          = "provision-owner"
)

type deploymentState struct {
	name              string
	latestDeployments map[string]string
	latestLoaded      bool
}

// Options are the dependencies and flags for one provision invocation.
type Options struct {
	Config    config.Config
	Log       *log.Logger
	Az        az.Runner
	Sub       *deploy.Deployment
	Publisher Publisher
	Validator Validator
	Stdin     io.Reader

	Yes                       bool
	Action                    string
	BicepOnly                 bool
	DeploymentMode            string
	Only                      string
	IgnoreCache               bool
	SkipVerify                bool
	SkipPreflight             bool
	ClearCache                bool
	OwnerProvider             string
	OwnerUserID               string
	BootstrapIdentity         bool
	AdminConsent              bool
	ReconcileIdentity         bool
	RotateOperatorCertificate bool
	OwnerRunner               func(ctx context.Context, cfg config.Config, logger *log.Logger, provider, userID string) int
	IdentityBootstrapper      func(ctx context.Context, cfg config.Config, logger *log.Logger, action IdentityAction) int
	IdentityReconciler        func(ctx context.Context, cfg config.Config, logger *log.Logger, action IdentityAction) int

	Sleep    func(time.Duration)
	Now      func() time.Time
	LookPath func(string) bool
	Lookup   func(string) string

	deployment       *deploymentState
	started          time.Time
	requirePublisher bool
	target           string
	state            *runState
	view             *log.View
}

type runState struct {
	sharedSkipped bool
	prepared      bool
}

func (o *Options) setDefaults() {
	if o.Action == "" {
		o.Action = "create"
	}
	if o.DeploymentMode == "" {
		o.DeploymentMode = "all"
	}
	if o.Sleep == nil {
		o.Sleep = time.Sleep
	}
	if o.Now == nil {
		o.Now = time.Now
	}
	if o.LookPath == nil {
		o.LookPath = az.Which
	}
	if o.Lookup == nil {
		o.Lookup = os.Getenv
	}
	if o.Stdin == nil {
		o.Stdin = os.Stdin
	}
	if o.deployment == nil {
		o.deployment = &deploymentState{}
	}
	if o.state == nil {
		o.state = &runState{}
	}
	if o.started.IsZero() {
		o.started = o.Now()
	}
	if o.Sub != nil {
		o.Sub.SubscriptionID = o.Config.SubscriptionID
		o.Sub.Environment = o.Config.Environment
	}
}

// Run dispatches a provision target.
func Run(ctx context.Context, opts Options, target string) int {
	opts.setDefaults()
	switch target {
	case "shared", "env", "all", "":
	default:
		opts.Log.Error("Unknown provision target: " + target)
		return 2
	}
	if !opts.SkipPreflight {
		rc := 0
		func() {
			opts.Log.SetQuiet(true)
			defer opts.Log.SetQuiet(false)
			rc = Preflight(ctx, &opts, target)
		}()
		if rc != 0 {
			return rc
		}
	}
	switch target {
	case "shared":
		return ProvisionShared(ctx, opts)
	case "env":
		return ProvisionEnv(ctx, opts)
	default:
		return ProvisionAll(ctx, opts)
	}
}

// Preflight checks the toolchain and configuration before mutating resources.
func Preflight(ctx context.Context, opts *Options, _ string) int {
	opts.setDefaults()
	cfg := opts.Config
	if rc := validateDeploymentNames(*opts); rc != 0 {
		return rc
	}
	if strings.TrimSpace(cfg.SubscriptionID) == "" {
		opts.Log.Error("SUBSCRIPTION_ID is not set.")
		return 1
	}
	if cfg.Location == "" {
		opts.Log.Warn("LOCATION is not set; some deployments may fail.")
	}
	if !opts.LookPath("az") {
		opts.Log.Error("Required tool not found on PATH: az")
		return 1
	}
	result := opts.Az.Capture(ctx, az.AZ("account", "show", flagQuery, "id", "-o", "tsv"), false)
	if result.ExitCode != 0 {
		opts.Log.Error("Azure CLI is not logged in. Run `az login` and retry.")
		return 1
	}
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", cfg.SubscriptionID))
	return 0
}

// validateDeploymentNames ensures required names are resolved before any
// Azure command can mutate resources.
func validateDeploymentNames(opts Options) int {
	cfg := opts.Config
	if err := cfg.ValidateProfile(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if err := cfg.ValidateDevSyntheticUsers(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if strings.TrimSpace(cfg.BaseName) == "" {
		opts.Log.Error("BASE_NAME is not set. Copy .env.example to .env and fill it in.")
		return 1
	}
	if err := cfg.ValidateBaseName(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if err := cfg.ValidateResourceGroupNames(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if err := cfg.ValidateDerivedNames(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if err := opts.validateProfileOverrides(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	return 0
}

func (o *Options) runAzAccountSet(ctx context.Context) {
	o.Az.Run(ctx, az.AZ("account", "set", "--subscription", o.Config.SubscriptionID))
}

// deploymentName mints or reuses the subscription deployment name.
func (o *Options) deploymentName(ctx context.Context) string {
	state := o.deployment
	if state == nil {
		state = &deploymentState{}
		o.deployment = state
	}
	if state.name != "" {
		return state.name
	}
	cachePath := o.Config.DeploymentCachePath()
	if o.Lookup("REUSE_DEPLOYMENT") != "" && fileExists(cachePath) {
		if data, err := os.ReadFile(cachePath); err == nil {
			state.name = strings.TrimSpace(string(data))
		}
	}
	if state.name == "" {
		var random [3]byte
		if _, err := rand.Read(random[:]); err != nil {
			o.Log.Error("Could not generate a deployment name: " + err.Error())
			return ""
		}
		state.name = "mw-d-" + hex.EncodeToString(random[:])
		if !o.Log.DryRun() {
			if err := os.MkdirAll(filepath.Dir(cachePath), 0o700); err != nil {
				o.Log.Warn("Could not create the deployment cache directory: " + err.Error())
			}
			_ = os.WriteFile(cachePath, []byte(state.name), 0o600)
		}
	}
	_ = os.Setenv("DEPLOYMENT_NAME", state.name)
	return state.name
}

func (o *Options) sharedDeploymentName() string {
	cachePath := o.Config.SharedDeploymentCachePath()
	if o.Lookup("REUSE_DEPLOYMENT") != "" && fileExists(cachePath) {
		if data, err := os.ReadFile(cachePath); err == nil {
			return strings.TrimSpace(string(data))
		}
	}
	name := fmt.Sprintf("%s-shared-%s", o.Config.BaseName, o.Now().UTC().Format("20060102-150405"))
	if !o.Log.DryRun() {
		_ = os.MkdirAll(filepath.Dir(cachePath), 0o700)
		_ = os.WriteFile(cachePath, []byte(name), 0o644)
	}
	return name
}

func (o *Options) loadOutputs() *config.Outputs {
	path := o.Config.OutputsPath()
	outputs, err := config.LoadOutputs(path)
	if err != nil {
		o.Log.Error("Malformed outputs file " + path + ": " + err.Error())
		if !o.Log.DryRun() {
			corrupt := fmt.Sprintf("%s.corrupt-%s", path, o.Now().UTC().Format("20060102-150405"))
			if renameErr := os.Rename(path, corrupt); renameErr == nil {
				o.Log.Warn("Moved the unreadable file to " + corrupt + "; starting with empty outputs.")
			}
		}
		return &config.Outputs{}
	}
	if err := outputs.ValidateProvenance(o.Config, path); err != nil {
		o.Log.Error("Rejected outputs file " + path + ": " + err.Error())
		if legacy := o.Config.LegacyOutputsPath(); legacy != path && fileExists(legacy) && o.Config.Environment == config.EnvironmentDev {
			o.Log.Warn("Legacy outputs file " + legacy + " exists but has no profile provenance and is not consumed automatically.")
		}
		return &config.Outputs{}
	}
	return outputs
}

func (o *Options) saveOutputs(outputs *config.Outputs) error {
	if o.Log.DryRun() {
		return nil
	}
	outputs.SetProvenance(o.Config)
	if err := outputs.Save(o.Config.OutputsPath()); err != nil {
		o.Log.Error("Could not save outputs: " + err.Error())
		return err
	}
	return nil
}

// shouldSkip reports a cache hit after confirming the resource group still
// exists.
func (o *Options) shouldSkip(ctx context.Context, unit, fingerprint string) bool {
	if cache.Ignored(o.IgnoreCache) {
		return false
	}
	path := o.Config.ProvisionCachePath()
	entries := cache.Load(path)
	if !cache.Skip(entries, unit, fingerprint, false) {
		return false
	}
	rg := o.Config.RGName
	if unit == "shared" {
		rg = o.Config.SharedRGName
	}
	result := o.Az.Capture(ctx, az.AZ("group", "show", "--name", rg, flagQuery, "name", "-o", "tsv"), false)
	if result.ExitCode != 0 {
		o.cacheWarning("Cache hit for " + unit + " but resource group " + rg + " is missing; ignoring cache.")
		o.invalidateStaleCacheEntries(entries, unit)
		if !o.Log.DryRun() {
			_ = cache.Save(path, entries)
		}
		return false
	}
	o.Log.Success(fmt.Sprintf("Skipping %s: previous provision succeeded [cache-hit] (use --ignore-cache to force).", unit))
	return true
}

// invalidateStaleCacheEntries removes the rejected unit and every dependent
// environment phase. A recreated resource group has none of the resources those
// cached phases described, so skipping them would recreate stale-state holes.
func (o *Options) invalidateStaleCacheEntries(entries map[string]cache.Entry, unit string) {
	if strings.HasPrefix(unit, "env:") {
		for key := range entries {
			if strings.HasPrefix(key, "env:") {
				delete(entries, key)
			}
		}
		return
	}
	delete(entries, unit)
}

// clearEnvironmentCache forgets all environment phase cache entries, used
// before a real foundation deployment so dependent phases cannot hit entries
// from a previous resource group instance. Dry-run and what-if are read-only.
func (o *Options) clearEnvironmentCache() {
	if o.Log.DryRun() {
		return
	}
	path := o.Config.ProvisionCachePath()
	entries := cache.Load(path)
	removed := false
	for key := range entries {
		if strings.HasPrefix(key, "env:") {
			delete(entries, key)
			removed = true
		}
	}
	if !removed {
		return
	}
	if err := cache.Save(path, entries); err != nil {
		o.Log.Warn("Could not clear stale environment provision cache entries: " + err.Error())
	}
}

func (o *Options) recordSuccess(unit, fingerprint string) {
	if o.Log.DryRun() {
		return
	}
	path := o.Config.ProvisionCachePath()
	entries := cache.Load(path)
	cache.Record(entries, unit, fingerprint, o.Now().UTC().Format("2006-01-02T15:04:05Z"))
	if err := cache.Save(path, entries); err != nil {
		o.Log.Warn("Could not save provision cache; success was not recorded: " + err.Error())
	}
}

func (o *Options) missingWhatIfOutputs(outputs *config.Outputs, required []string) []string {
	var missing []string
	for _, path := range required {
		value := outputs.Get(path)
		if value == nil || value == "" {
			missing = append(missing, path)
		}
	}
	return missing
}

func (o *Options) reportMissingDependencies(missing []string) int {
	o.Log.Error("Missing dependent outputs for what-if: " + strings.Join(missing, ", "))
	o.Log.Error("Run a create deployment first or supply .provision-outputs.json.")
	return 1
}

func (o *Options) promptWhatIf() bool {
	return deploy.PromptDestructiveConfirmation(o.Log, o.Stdin, o.Sub.LastOutput, o.Yes)
}

func (o *Options) curlClientIP(ctx context.Context) string {
	if ip := o.Lookup("CLIENT_IP"); ip != "" {
		return ip
	}
	requestCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	result := o.Az.Capture(requestCtx, az.Cmd("curl", "-s", "https://ifconfig.me"), false)
	ip := strings.TrimSpace(result.Stdout)
	if net.ParseIP(ip) == nil {
		o.Log.Warn("Could not determine a valid client IP; the Postgres firewall rule will be empty.")
		return ""
	}
	return ip
}

func (o *Options) grantKVWriteAccess(ctx context.Context, rgScope string) {
	const kvWriter = "Key Vault Secrets Officer"
	if spOID := o.Lookup("DEPLOYMENT_SP_OBJECT_ID"); spOID != "" {
		o.Az.Run(ctx, az.AZ(
			"role", "assignment", "create", "--role", kvWriter,
			"--assignee-object-id", spOID, "--assignee-principal-type", "ServicePrincipal",
			"--scope", rgScope,
		))
	} else {
		o.Log.Debug("DEPLOYMENT_SP_OBJECT_ID not set; skipping the pipeline principal grant.")
	}
	signedIn := o.Az.Capture(ctx, az.AZ("ad", "signed-in-user", "show", flagQuery, "id", "-o", "tsv"), true)
	humanOID := ""
	if signedIn.ExitCode == 0 {
		humanOID = strings.TrimSpace(signedIn.Stdout)
	}
	if humanOID != "" {
		o.Az.Run(ctx, az.AZ(
			"role", "assignment", "create", "--role", kvWriter,
			"--assignee-object-id", humanOID, "--assignee-principal-type", "User",
			"--scope", rgScope,
		))
	} else {
		o.Log.Warn("  No signed-in user found; skipping the interactive principal grant.")
	}
}

func (o *Options) invokePublish(label string, producer func() int) int {
	rc := producer()
	if rc != 0 {
		o.Log.Error(fmt.Sprintf("%s failed: exit %d", label, rc))
	}
	return rc
}

func logFormatDuration(d time.Duration) string {
	if d < 0 {
		d = 0
	}
	return d.Round(time.Millisecond).String()
}

func fileExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

func trim(value string) string { return strings.TrimSpace(value) }
