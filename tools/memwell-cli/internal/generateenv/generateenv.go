// Package generateenv creates .env from .env.example, filling in the
// subscription, developer principal and a generated Postgres password.
package generateenv

import (
	"context"
	"crypto/rand"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// RequiredKeys must exist in .env.example.
var RequiredKeys = []string{
	"BASE_NAME", "ENVIRONMENT", "LOCATION", "SUBSCRIPTION_ID",
	"ENABLE_POSTGRES", "POSTGRES_ADMIN_PASSWORD", "DEVELOPER_OBJECT_ID",
}

var baseNamePattern = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]*[a-z0-9])?$`)
var locationPattern = regexp.MustCompile(`^[a-z0-9]+$`)

const passwordAlphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

// Options are the dependencies for one run.
type Options struct {
	Config   config.Config
	Log      *log.Logger
	Az       az.Runner
	LookPath func(string) bool
	Now      func() time.Time
}

// Params are the command-line inputs; empty strings fall back to .env.example.
type Params struct {
	BaseName    string
	Environment string
	Location    string
	Force       bool
}

// resolvedValues are the inputs written into .env.
type resolvedValues struct {
	baseName       string
	environment    string
	location       string
	subscriptionID string
	password       string
	developerOID   string
}

// Run generates .env and returns an exit code.
func Run(ctx context.Context, opts Options, params Params) int {
	if opts.LookPath == nil {
		opts.LookPath = az.Which
	}
	if opts.Now == nil {
		opts.Now = time.Now
	}
	root := opts.Config.Root
	examplePath := filepath.Join(root, ".env.example")
	targetPath := filepath.Join(root, ".env")

	example, ok := readExample(opts, examplePath)
	if !ok {
		return 1
	}
	if code := checkTarget(opts, targetPath, params.Force); code != 0 {
		return code
	}
	values, ok := resolveValues(opts, example, params)
	if !ok {
		return 1
	}
	if !opts.LookPath("az") {
		opts.Log.Error("az CLI not found. Install it and run 'az login' first.")
		return 1
	}
	subscriptionID, ok := resolveSubscription(ctx, opts)
	if !ok {
		return 1
	}
	values.subscriptionID = subscriptionID
	password, ok := generateLoggedPassword(opts)
	if !ok {
		return 1
	}
	values.password = password
	values.developerOID = resolveDeveloperOID(ctx, opts)
	if code := writeDotEnv(opts, root, targetPath, example, values); code != 0 {
		return code
	}
	reportCreated(opts, values)
	return 0
}

func readExample(opts Options, path string) (string, bool) {
	data, err := os.ReadFile(path)
	if err != nil {
		opts.Log.Error("Missing " + path)
		return "", false
	}
	if missing := missingKeys(string(data)); len(missing) > 0 {
		opts.Log.Error(fmt.Sprintf("%s is missing %s=; update the template first.", path, missing[0]))
		return "", false
	}
	return string(data), true
}

func checkTarget(opts Options, target string, force bool) int {
	if _, err := os.Stat(target); err == nil && !force {
		opts.Log.Error(target + " already exists. Re-run with --force to replace it.")
		return 1
	}
	return 0
}

func resolveValues(opts Options, example string, params Params) (resolvedValues, bool) {
	values := resolvedValues{
		baseName:    firstNonEmpty(params.BaseName, exampleValue(example, "BASE_NAME")),
		environment: firstNonEmpty(params.Environment, exampleValue(example, "ENVIRONMENT")),
		location:    firstNonEmpty(params.Location, exampleValue(example, "LOCATION")),
	}
	switch {
	case values.baseName == "":
		opts.Log.Error("--base-name is required (no default in .env.example)")
		return values, false
	case !baseNamePattern.MatchString(values.baseName):
		opts.Log.Error(fmt.Sprintf("Invalid --base-name '%s' (lowercase letters, digits and '-' only)", values.baseName))
		return values, false
	case values.environment != "dev" && values.environment != "staging" && values.environment != "test" && values.environment != "prod":
		opts.Log.Error(fmt.Sprintf("Invalid --environment '%s' (expected dev, staging, prod or legacy test)", values.environment))
		return values, false
	case values.location == "":
		opts.Log.Error("--location is required (no default in .env.example)")
		return values, false
	case !locationPattern.MatchString(values.location):
		opts.Log.Error(fmt.Sprintf("Invalid --location '%s' (lowercase letters and digits only)", values.location))
		return values, false
	}
	return values, true
}

func resolveSubscription(ctx context.Context, opts Options) (string, bool) {
	opts.Log.Step("Resolving subscription...")
	result := opts.Az.Capture(ctx, az.AZ("account", "show", "--query", "id", "-o", "tsv"), false)
	subscriptionID := strings.TrimSpace(result.Stdout)
	if result.ExitCode != 0 || subscriptionID == "" {
		opts.Log.Error("Could not read the current subscription. Run 'az login' first.")
		return "", false
	}
	opts.Log.Success("  Subscription: " + subscriptionID)
	return subscriptionID, true
}

func generateLoggedPassword(opts Options) (string, bool) {
	opts.Log.Step("Generating Postgres admin password...")
	password, err := generatePassword(32)
	if err != nil {
		opts.Log.Error("Password generation failed: " + err.Error())
		return "", false
	}
	opts.Log.Success("  Generated 32-character password (not shown).")
	return password, true
}

func resolveDeveloperOID(ctx context.Context, opts Options) string {
	opts.Log.Step("Resolving signed-in user for Cosmos data-plane access...")
	oid := ""
	result := opts.Az.Capture(ctx, az.AZ("ad", "signed-in-user", "show", "--query", "id", "-o", "tsv"), false)
	if result.ExitCode == 0 {
		oid = strings.TrimSpace(result.Stdout)
	}
	if oid == "" {
		opts.Log.Warn("  No signed-in user (service principal?); DEVELOPER_OBJECT_ID left empty.")
		return ""
	}
	opts.Log.Success("  Cosmos principal: " + oid)
	return oid
}

func writeDotEnv(opts Options, root, target, example string, values resolvedValues) int {
	opts.Log.Step("Writing .env...")
	backup, err := backupExisting(root, target, opts.Now)
	if err != nil {
		opts.Log.Error("Could not back up .env: " + err.Error())
		return 1
	}
	if backup != "" {
		opts.Log.Warn("  Backed up existing .env to " + backup)
	}
	lines := buildLines(example, map[string]string{
		"BASE_NAME":               values.baseName,
		"ENVIRONMENT":             values.environment,
		"LOCATION":                values.location,
		"SUBSCRIPTION_ID":         values.subscriptionID,
		"POSTGRES_ADMIN_PASSWORD": values.password,
		"DEVELOPER_OBJECT_ID":     values.developerOID,
	})
	if err := config.WriteFileAtomic(target, []byte(strings.Join(lines, "\n")+"\n"), 0o600); err != nil {
		opts.Log.Error("Could not write .env: " + err.Error())
		return 1
	}
	opts.Log.Success("Created .env (mode 600).")
	return 0
}

func reportCreated(opts Options, values resolvedValues) {
	opts.Log.Info("  BASE_NAME=" + values.baseName)
	opts.Log.Info("  ENVIRONMENT=" + values.environment)
	opts.Log.Info("  LOCATION=" + values.location)
	opts.Log.Info("  SUBSCRIPTION_ID=" + values.subscriptionID)
	opts.Log.Info("  POSTGRES_ADMIN_PASSWORD=<generated>")
	if values.developerOID == "" {
		opts.Log.Info("  DEVELOPER_OBJECT_ID=<empty>")
	} else {
		opts.Log.Info("  DEVELOPER_OBJECT_ID=" + values.developerOID)
	}
	opts.Log.Info("Next: ./tools/shims/memwell provision")
}

func missingKeys(example string) []string {
	var missing []string
	for _, key := range RequiredKeys {
		found := false
		for _, line := range strings.Split(example, "\n") {
			if strings.HasPrefix(strings.TrimSpace(line), key+"=") {
				found = true
				break
			}
		}
		if !found {
			missing = append(missing, key)
		}
	}
	return missing
}

func exampleValue(example, key string) string {
	for _, line := range strings.Split(example, "\n") {
		if strings.HasPrefix(line, key+"=") {
			return strings.TrimPrefix(line, key+"=")
		}
	}
	return ""
}

func firstNonEmpty(values ...string) string {
	for _, value := range values {
		if value != "" {
			return value
		}
	}
	return ""
}

// generatePassword returns n characters from passwordAlphabet using
// crypto/rand with rejection sampling to avoid modulo bias.
func generatePassword(n int) (string, error) {
	out := make([]byte, 0, n)
	buffer := make([]byte, n*2)
	limit := byte(256 - (256 % len(passwordAlphabet)))
	for len(out) < n {
		if _, err := rand.Read(buffer); err != nil {
			return "", err
		}
		for _, b := range buffer {
			if b >= limit {
				continue
			}
			out = append(out, passwordAlphabet[int(b)%len(passwordAlphabet)])
			if len(out) == n {
				break
			}
		}
	}
	return string(out), nil
}

func backupExisting(root, target string, now func() time.Time) (string, error) {
	data, err := os.ReadFile(target)
	if err != nil {
		if os.IsNotExist(err) {
			return "", nil
		}
		return "", err
	}
	backup := target + ".bak." + now().UTC().Format("20060102-150405")
	if err := os.WriteFile(backup, data, 0o600); err != nil {
		return "", err
	}
	rel, relErr := filepath.Rel(root, backup)
	if relErr != nil {
		rel = backup
	}
	return rel, nil
}

func buildLines(example string, values map[string]string) []string {
	var out []string
	for _, line := range strings.Split(example, "\n") {
		replaced := false
		for key, value := range values {
			if strings.HasPrefix(line, key+"=") {
				out = append(out, key+"="+value)
				replaced = true
				break
			}
		}
		if !replaced {
			out = append(out, line)
		}
	}
	return out
}
