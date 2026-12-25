// Package config owns MemoryWell's environment-derived configuration:
// .env loading, Azure resource names and cache locations.
package config

import (
	"bufio"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

const (
	// DefaultEnvironment is used when ENVIRONMENT is unset.
	DefaultEnvironment = "dev"
	// DefaultCosmosDatabase is the Cosmos database name used by every service.
	DefaultCosmosDatabase = "memorywell"
	// PostgresConnectionStringKey is the Key Vault secret holding the DSN.
	PostgresConnectionStringKey = "postgres-connection-string"
	// DefaultCosmosMode keeps serverless hosting unless explicitly changed.
	DefaultCosmosMode         = "serverless"
	DefaultCosmosThroughputRU = 400
)

// Config is an immutable view of the script environment. Derived resource
// names are computed by FromEnv so they can never drift from BaseName or
// Environment.
type Config struct {
	Root string

	BaseName                string
	Environment             string
	Location                string
	SubscriptionID          string
	PostgresAdminPassword   string
	EnablePostgres          bool
	DeveloperObjectID       string
	EnableDevSyntheticUsers bool

	RGName                      string
	SharedRGName                string
	VaultName                   string
	CosmosAccountName           string
	FunctionAppName             string
	CosmosEndpoint              string
	CosmosDatabase              string
	PostgresConnectionStringKey string
	CacheDir                    string

	CosmosMode             string
	CosmosFreeTier         bool
	CosmosSharedThroughput int
}

// Load resolves the repository root, reads .env and merges the process
// environment over it (process values win, mirroring python-dotenv's
// override=False).
func Load() (Config, error) {
	root := ResolveRoot()
	env := map[string]string{}
	dotEnv, err := ReadDotEnv(filepath.Join(root, ".env"))
	if err != nil {
		return Config{}, err
	}
	for key, value := range dotEnv {
		env[key] = value
	}
	for _, entry := range os.Environ() {
		key, value, _ := strings.Cut(entry, "=")
		env[key] = value
	}
	return FromEnv(root, env), nil
}

// FromEnv builds a Config from an environment mapping. Missing values become
// empty strings, matching the Python scripts.
func FromEnv(root string, env map[string]string) Config {
	base := env["BASE_NAME"]
	environment := env["ENVIRONMENT"]
	if environment == "" {
		environment = DefaultEnvironment
	}
	cacheDir := filepath.Join(userCacheHome(), "memorywell")
	cosmosMode := env["COSMOS_MODE"]
	if cosmosMode == "" {
		cosmosMode = DefaultCosmosMode
	}
	throughput := DefaultCosmosThroughputRU
	if raw := env["COSMOS_SHARED_THROUGHPUT"]; raw != "" {
		if parsed, err := strconv.Atoi(raw); err == nil && parsed > 0 {
			throughput = parsed
		} else {
			throughput = -1
		}
	}
	return Config{
		Root:                        root,
		BaseName:                    base,
		Environment:                 environment,
		Location:                    env["LOCATION"],
		SubscriptionID:              env["SUBSCRIPTION_ID"],
		PostgresAdminPassword:       env["POSTGRES_ADMIN_PASSWORD"],
		EnablePostgres:              parseBool(env["ENABLE_POSTGRES"]),
		DeveloperObjectID:           env["DEVELOPER_OBJECT_ID"],
		EnableDevSyntheticUsers:     parseBool(env[EnableDevSyntheticUsersEnv]),
		RGName:                      fmt.Sprintf("rg-%s-%s", base, environment),
		SharedRGName:                fmt.Sprintf("rg-%s-shared", base),
		VaultName:                   fmt.Sprintf("kv-%s-%s", base, environment),
		CosmosAccountName:           fmt.Sprintf("cosmos-%s-%s", base, environment),
		FunctionAppName:             fmt.Sprintf("func-%s-%s", base, environment),
		CosmosEndpoint:              fmt.Sprintf("https://cosmos-%s-%s.documents.azure.com:443/", base, environment),
		CosmosDatabase:              DefaultCosmosDatabase,
		PostgresConnectionStringKey: PostgresConnectionStringKey,
		CacheDir:                    cacheDir,
		CosmosMode:                  cosmosMode,
		CosmosFreeTier:              parseBool(env["COSMOS_FREE_TIER"]),
		CosmosSharedThroughput:      throughput,
	}
}

// baseNamePattern is the Azure-safe naming rule also enforced by
// `generate-env`.
var baseNamePattern = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]*[a-z0-9])?$`)

// ValidateCosmos checks the selected Cosmos hosting mode before deployment.
func (c Config) ValidateCosmos() error {
	mode := c.CosmosMode
	if mode == "" {
		mode = DefaultCosmosMode
	}
	if mode != "serverless" && mode != "provisioned" {
		return fmt.Errorf("invalid COSMOS_MODE %q (expected serverless or provisioned)", mode)
	}
	if c.CosmosFreeTier && mode != "provisioned" {
		return fmt.Errorf("COSMOS_FREE_TIER requires COSMOS_MODE=provisioned (free tier is not supported on serverless)")
	}
	if mode == "provisioned" && c.CosmosSharedThroughput < DefaultCosmosThroughputRU {
		return fmt.Errorf("COSMOS_SHARED_THROUGHPUT must be at least %d RU/s in provisioned mode", DefaultCosmosThroughputRU)
	}
	return nil
}

func parseBool(raw string) bool {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "1", "true", "yes", "on":
		return true
	default:
		return false
	}
}

// PostgresServerName is the derived Flexible Server name used by provisioning
// and backup verification.
func (c Config) PostgresServerName() string {
	return fmt.Sprintf("pg-%s-%s", c.BaseName, c.Environment)
}

// ValidateBaseName checks the name used to build resource names and URLs.
func (c Config) ValidateBaseName() error {
	if err := c.ValidateProfile(); err != nil {
		return err
	}
	if err := c.ValidateDevSyntheticUsers(); err != nil {
		return err
	}
	if c.BaseName == "" {
		return fmt.Errorf("BASE_NAME is not set (copy .env.example to .env and fill it in)")
	}
	if !baseNamePattern.MatchString(c.BaseName) {
		return fmt.Errorf("invalid BASE_NAME %q (lowercase letters, digits and '-' only)", c.BaseName)
	}
	return nil
}

// ValidateResourceGroupNames checks required derived resource group names
// before any deployment is submitted.
func (c Config) ValidateResourceGroupNames() error {
	checks := []struct{ field, value string }{
		{"RG_NAME", c.RGName},
		{"SHARED_RG_NAME", c.SharedRGName},
	}
	for _, check := range checks {
		value := strings.TrimSpace(check.value)
		switch {
		case value == "":
			return fmt.Errorf("%s must not be empty or whitespace (check BASE_NAME and ENVIRONMENT)", check.field)
		case value != check.value:
			return fmt.Errorf("%s must not have leading or trailing whitespace", check.field)
		case !strings.HasPrefix(value, "rg-") || len(value) <= len("rg-"):
			return fmt.Errorf("%s must be a resource group name starting with rg-", check.field)
		}
	}
	return nil
}

// Validate reports the configuration a mutating command cannot run without.
func (c Config) Validate() error {
	var missing []string
	if c.BaseName == "" {
		missing = append(missing, "BASE_NAME")
	}
	if c.SubscriptionID == "" {
		missing = append(missing, "SUBSCRIPTION_ID")
	}
	if len(missing) > 0 {
		return fmt.Errorf(
			"missing required configuration: %s (copy .env.example to .env and fill it in)",
			strings.Join(missing, ", "),
		)
	}
	if err := c.ValidateProfile(); err != nil {
		return err
	}
	if err := c.ValidateBaseName(); err != nil {
		return err
	}
	if err := c.ValidateDerivedNames(); err != nil {
		return err
	}
	return c.ValidateDevSyntheticUsers()
}

// ValidateDerivedNames rejects names that exceed Azure limits before a
// deployment is attempted.
func (c Config) ValidateDerivedNames() error {
	if name := c.SWAName(); len(name) > 63 {
		return fmt.Errorf("Static Web App name %q is %d characters; Azure requires at most 63 (shorten BASE_NAME)", name, len(name))
	}
	if name := c.FunctionAppName; len(name) > 60 {
		return fmt.Errorf("Function App name %q is %d characters; Azure requires at most 60 (shorten BASE_NAME)", name, len(name))
	}
	env := c.Environment
	if env == "" {
		env = DefaultEnvironment
	}
	if name := fmt.Sprintf("kv-%s-%s", c.BaseName, env); len(name) < 3 || len(name) > 24 {
		return fmt.Errorf("Key Vault name %q is %d characters; Azure requires 3-24 (shorten BASE_NAME)", name, len(name))
	}
	return nil
}

// DerivedEnv returns the exported variables the bash scripts relied on, for
// child processes and Bicep parameter files that use readEnvironmentVariable.
func (c Config) DerivedEnv() []string {
	profile := c.Profile()
	pairs := []struct{ name, value string }{
		{"BASE_NAME", c.BaseName},
		{"ENVIRONMENT", c.Environment},
		{"DEPLOYMENT_PROFILE", profile.Name},
		{"LOCATION", c.Location},
		{"SUBSCRIPTION_ID", c.SubscriptionID},
		{"RG_NAME", c.RGName},
		{"SHARED_RG_NAME", c.SharedRGName},
		{"VAULT_NAME", c.VaultName},
		{"COSMOS_ACCOUNT_NAME", c.CosmosAccountName},
		{"COSMOS_DATABASE", c.CosmosDatabase},
		{"COSMOS_ENDPOINT", c.CosmosEndpoint},
		{"COSMOS_MODE", c.CosmosMode},
		{"FUNCTION_APP_NAME", c.FunctionAppName},
		{"ENABLE_POSTGRES", strconv.FormatBool(c.EnablePostgres)},
		{"POSTGRES_CONNECTION_STRING_KEY", c.PostgresConnectionStringKey},
		{EnableDevSyntheticUsersEnv, strconv.FormatBool(c.DevSyntheticUsersEnabled())},
	}
	env := make([]string, 0, len(pairs))
	for _, pair := range pairs {
		env = append(env, pair.name+"="+pair.value)
	}
	return env
}

// ExportDerivedEnv applies DerivedEnv to this process so child processes and
// Bicep parameter files see the same resolved names as the CLI.
func (c Config) ExportDerivedEnv() error {
	for _, entry := range c.DerivedEnv() {
		key, value, ok := strings.Cut(entry, "=")
		if !ok {
			continue
		}
		if err := os.Setenv(key, value); err != nil {
			return fmt.Errorf("export %s: %w", key, err)
		}
	}
	return nil
}

// EnsureCacheDir creates the per-user cache directory with owner-only
// permissions.
func (c Config) EnsureCacheDir() error {
	if err := os.MkdirAll(c.CacheDir, 0o700); err != nil {
		return fmt.Errorf("create cache directory %s: %w", c.CacheDir, err)
	}
	if err := os.Chmod(c.CacheDir, 0o700); err != nil {
		return fmt.Errorf("chmod cache directory %s: %w", c.CacheDir, err)
	}
	return nil
}

// ProvisionCachePath honours PROVISION_CACHE_FILE like the Python scripts.
func (c Config) ProvisionCachePath() string {
	if override := os.Getenv("PROVISION_CACHE_FILE"); override != "" {
		return override
	}
	return filepath.Join(
		c.CacheDir,
		fmt.Sprintf("memorywell-%s-provision-cache.json", c.stateScope()),
	)
}

// DeploymentCachePath is where the last subscription deployment name is kept.
func (c Config) DeploymentCachePath() string {
	return filepath.Join(
		c.CacheDir,
		fmt.Sprintf("memorywell-%s.deployment", c.stateScope()),
	)
}

// SharedDeploymentCachePath is the shared-scope equivalent.
func (c Config) SharedDeploymentCachePath() string {
	return filepath.Join(
		c.CacheDir,
		fmt.Sprintf("memorywell-%s-%s-shared.deployment", safeSegment(c.SubscriptionID), safeSegment(c.BaseName)),
	)
}

// SubscriptionNameCachePath caches `az account show` per subscription.
func (c Config) SubscriptionNameCachePath() string {
	return filepath.Join(c.CacheDir, "memorywell-subscription-name-"+safeSegment(c.SubscriptionID))
}

// stateScope isolates cache entries by subscription, base name and environment.
func (c Config) stateScope() string {
	return fmt.Sprintf(
		"%s-%s-%s",
		safeSegment(c.SubscriptionID),
		safeSegment(c.BaseName),
		safeSegment(c.Environment),
	)
}

func safeSegment(value string) string {
	value = strings.TrimSpace(value)
	if value == "" {
		return "unset"
	}
	var builder strings.Builder
	for _, r := range value {
		switch {
		case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9', r == '.', r == '_', r == '-':
			builder.WriteRune(r)
		default:
			builder.WriteRune('_')
		}
	}
	result := strings.Trim(builder.String(), ".")
	if result == "" || result == "." || result == ".." {
		return "unset"
	}
	return result
}

// stateDir is the isolated directory for this subscription/base/environment.
func (c Config) stateDir() string {
	return filepath.Join(c.Root, ".memwell", safeSegment(c.SubscriptionID), safeSegment(c.BaseName), safeSegment(c.Environment))
}

// OutputsPath is the typed provisioning outputs file isolated by subscription,
// base name and environment. PROVISION_OUTPUTS_FILE overrides the path for
// explicit operator control; provenance is still enforced on load.
func (c Config) OutputsPath() string {
	if override := os.Getenv("PROVISION_OUTPUTS_FILE"); override != "" {
		return override
	}
	return filepath.Join(c.stateDir(), "outputs.json")
}

// IsDefaultOutputsPath reports whether path is the isolated default outputs
// file (i.e. not an explicit override or the legacy repository-global file).
func (c Config) IsDefaultOutputsPath(path string) bool {
	if os.Getenv("PROVISION_OUTPUTS_FILE") != "" {
		return false
	}
	expected := filepath.Join(c.stateDir(), "outputs.json")
	return filepath.Clean(path) == filepath.Clean(expected)
}

// LegacyOutputsPath is the pre-profile repository-global outputs location.
// It is never consumed automatically because it has no provenance.
func (c Config) LegacyOutputsPath() string {
	return filepath.Join(c.Root, ".provision-outputs.json")
}

// PublishCachePath is the isolated publish cache.
func (c Config) PublishCachePath() string {
	if override := os.Getenv("PUBLISH_CACHE_FILE"); override != "" {
		return override
	}
	return filepath.Join(c.stateDir(), "publish-cache.json")
}

// LegacyPublishCachePath is the pre-profile repository-global publish cache.
func (c Config) LegacyPublishCachePath() string {
	return filepath.Join(c.Root, ".publish-cache.json")
}

// ReadDotEnv parses a .env file. A missing file is not an error.
func ReadDotEnv(path string) (map[string]string, error) {
	file, err := os.Open(path)
	if err != nil {
		if os.IsNotExist(err) {
			return map[string]string{}, nil
		}
		return nil, fmt.Errorf("read %s: %w", path, err)
	}
	defer file.Close()
	values, err := ParseDotEnv(file)
	if err != nil {
		return nil, fmt.Errorf("parse %s: %w", path, err)
	}
	return values, nil
}

// ParseDotEnv parses KEY=VALUE lines, ignoring blanks and comments. An
// optional `export ` prefix and matching single/double quotes are supported.
func ParseDotEnv(r io.Reader) (map[string]string, error) {
	values := map[string]string{}
	scanner := bufio.NewScanner(r)
	for scanner.Scan() {
		if key, value, ok := parseDotEnvLine(scanner.Text()); ok {
			values[key] = value
		}
	}
	if err := scanner.Err(); err != nil {
		return nil, err
	}
	return values, nil
}

func parseDotEnvLine(raw string) (key, value string, ok bool) {
	line := strings.TrimSpace(raw)
	if line == "" || strings.HasPrefix(line, "#") {
		return "", "", false
	}
	line = strings.TrimPrefix(line, "export ")
	key, value, found := strings.Cut(line, "=")
	if !found {
		return "", "", false
	}
	key = strings.TrimSpace(key)
	if key == "" {
		return "", "", false
	}
	return key, unquote(strings.TrimSpace(value)), true
}

func unquote(value string) string {
	if len(value) < 2 {
		return value
	}
	first, last := value[0], value[len(value)-1]
	if (first == '"' && last == '"') || (first == '\'' && last == '\'') {
		return value[1 : len(value)-1]
	}
	return value
}

// ResolveRoot finds the repository root from MEMWELL_ROOT, else by walking up
// from the working directory looking for .env, .git or nx.json.
func ResolveRoot() string {
	if root := os.Getenv("MEMWELL_ROOT"); root != "" {
		return root
	}
	dir, err := os.Getwd()
	if err != nil {
		return "."
	}
	start := dir
	for {
		for _, marker := range []string{".env", ".git", "nx.json"} {
			if _, err := os.Stat(filepath.Join(dir, marker)); err == nil {
				return dir
			}
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return start
		}
		dir = parent
	}
}

func userCacheHome() string {
	if dir, err := os.UserCacheDir(); err == nil {
		return dir
	}
	if home, err := os.UserHomeDir(); err == nil {
		return filepath.Join(home, ".cache")
	}
	return ".cache"
}
