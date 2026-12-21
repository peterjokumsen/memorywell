package publish

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
)

// PublishContainers builds and pushes container images and optionally updates
// the Container Apps.
func PublishContainers(ctx context.Context, opts Options) int {
	opts.setDefaults()
	if err := opts.Config.ValidateRegistry(); err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	if opts.Config.IsGHCR() && strings.TrimSpace(opts.Config.GHCRToken) == "" {
		opts.Log.Error("GHCR_TOKEN or GITHUB_TOKEN is required when REGISTRY=ghcr.")
		return 1
	}
	opts.Log.InitCommandLog("publish-containers")
	set, ok := collectContainers(opts, opts.Only)
	if !ok {
		return 1
	}
	opts.Log.Success(fmt.Sprintf("Discovered %d container(s): %s", len(set.Entries), strings.Join(set.dirs(), " ")))
	if opts.ListOnly {
		printContainerList(opts, *set)
		return 0
	}

	imageTag := fmt.Sprintf("%s-%s-publish", opts.Config.Environment, opts.Now().UTC().Format("20060102-150405"))
	if opts.Log.DryRun() {
		printDryRunContainers(opts, *set, opts.Tag, imageTag)
		return 0
	}

	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))
	if opts.Config.IsGHCR() {
		if code := publishGHCR(ctx, opts, *set, imageTag); code != 0 {
			return code
		}
	} else if code := publishACR(ctx, opts, *set, imageTag); code != 0 {
		return code
	}

	if !opts.UpdateApps {
		opts.Log.Success("Container images built and pushed with tags: " + opts.Tag + ", " + imageTag)
		opts.Log.Success("Run with --update-apps to update Container Apps and run health checks.")
		return 0
	}
	updateContainerApps(ctx, opts, *set, imageTag)
	return 0
}

func publishACR(ctx context.Context, opts Options, set containerSet, imageTag string) int {
	for _, entry := range set.Entries {
		opts.Log.Step("Building and pushing " + entry.Image + " image to ACR...")
		result := opts.Az.Run(ctx, az.AZ(
			"acr", "build", "-r", opts.Config.SharedACRName,
			"--file", entry.Dockerfile,
			"-t", entry.Image+":"+opts.Tag,
			"-t", entry.Image+":"+imageTag,
			".",
		).WithDir(entry.Context))
		if result.ExitCode != 0 {
			return result.ExitCode
		}
	}
	return 0
}

func publishGHCR(ctx context.Context, opts Options, set containerSet, imageTag string) int {
	opts.Log.Step("Logging in to ghcr.io...")
	login := az.Cmd("docker", "login", "ghcr.io", "--username", opts.Config.GitHubOwner, "--password-stdin").
		WithStdin(opts.Config.GHCRToken)
	if result := opts.Az.Run(ctx, login); result.ExitCode != 0 {
		return result.ExitCode
	}
	prefix := opts.Config.RegistryImagePrefix()
	for _, entry := range set.Entries {
		opts.Log.Step("Building and pushing " + entry.Image + " image to GHCR...")
		base := prefix + "/" + entry.Image
		tags := []string{base + ":" + opts.Tag, base + ":" + imageTag}
		buildArgs := []string{"build", "--file", entry.Dockerfile}
		for _, tag := range tags {
			buildArgs = append(buildArgs, "-t", tag)
		}
		buildArgs = append(buildArgs, ".")
		if result := opts.Az.Run(ctx, az.Cmd("docker", buildArgs...).WithDir(entry.Context)); result.ExitCode != 0 {
			return result.ExitCode
		}
		for _, tag := range tags {
			if result := opts.Az.Run(ctx, az.Cmd("docker", "push", tag)); result.ExitCode != 0 {
				return result.ExitCode
			}
		}
	}
	return 0
}

func updateContainerApps(ctx context.Context, opts Options, set containerSet, imageTag string) {
	result := opts.Az.Capture(ctx, az.AZ(
		"group", "show", flagName, opts.Config.RGName,
		flagQuery, "properties.provisioningState", "-o", "tsv",
	), true)
	if result.ExitCode != 0 {
		opts.Log.Error("Resource group " + opts.Config.RGName + " does not exist. Run provision first.")
		return
	}
	if strings.TrimSpace(result.Stdout) == "Deleting" {
		opts.Log.Error("Resource group is still deleting.")
		return
	}
	loginServer, ok := fetchDeploymentInfo(ctx, opts)
	if !ok {
		return
	}

	brunoDevEnv := filepath.Join(opts.Config.Root, "bruno", "environments", "dev.yml")
	brunoUpdated := false
	for _, entry := range set.Entries {
		if updateOneApp(ctx, opts, entry, imageTag, loginServer, brunoDevEnv) {
			brunoUpdated = true
		}
	}
	if brunoUpdated {
		opts.Log.Success("Bruno dev environment updated.")
	}
	opts.Log.Success("Container deployment completed successfully.")
}

func fetchDeploymentInfo(ctx context.Context, opts Options) (string, bool) {
	if opts.Config.IsGHCR() {
		prefix := opts.Config.RegistryImagePrefix()
		if opts.Config.GitHubOwner == "" || !strings.HasPrefix(prefix, "ghcr.io/") {
			opts.Log.Error("Could not resolve the GHCR owner for image references.")
			return "", false
		}
		opts.Log.LogVars("REGISTRY=ghcr", "LOGIN_SERVER=ghcr.io")
		return prefix, true
	}
	outputs := loadOutputs(opts, opts.Config.OutputsPath())
	registry := outputs.GetString("shared.registryName")
	if registry == "" {
		registry = opts.Config.SharedACRName
	}
	loginServer := outputs.GetString("shared.loginServer")
	if loginServer == "" {
		result := opts.Az.Capture(ctx, az.AZ(
			"acr", "show", flagName, registry, flagQuery, "loginServer", "-o", "tsv",
		), false)
		if result.ExitCode == 0 {
			loginServer = strings.TrimSpace(result.Stdout)
		}
	}
	if loginServer == "" {
		opts.Log.Error("Could not resolve the ACR login server for " + registry + ".")
		return "", false
	}
	opts.Log.LogVars("REGISTRY="+registry, "LOGIN_SERVER="+loginServer)
	if loginServer != opts.Config.SharedACRName+".azurecr.io" {
		opts.Log.Error("Login server mismatch")
		return "", false
	}
	return loginServer, true
}

func updateOneApp(ctx context.Context, opts Options, entry containerEntry, imageTag, loginServer, brunoDevEnv string) bool {
	if entry.AppRole == "-" {
		return false
	}
	appName := opts.appNameForRole(entry.AppRole)
	result := opts.Az.Capture(ctx, az.AZ(
		"containerapp", "show", flagName, appName, "--resource-group", opts.Config.RGName,
		flagQuery, "properties.configuration.ingress.fqdn", "-o", "tsv",
	), true)
	fqdn := strings.TrimSpace(result.Stdout)
	if result.ExitCode != 0 || fqdn == "" {
		opts.Log.Warn(fmt.Sprintf("  Container App %s not found or has no ingress; skipping %s", appName, entry.Image))
		return false
	}
	opts.Log.Step(fmt.Sprintf("Deploying %s (%s/%s:%s)...", appName, loginServer, entry.Image, imageTag))
	imageRef := fmt.Sprintf("%s/%s:%s", loginServer, entry.Image, imageTag)
	if opts.Config.IsGHCR() {
		// Registry credentials are redacted by the logger (--password value);
		// Bicep also stores the pull secret in Key Vault for new revisions.
		opts.Az.Run(ctx, az.AZ(
			"containerapp", "registry", "set",
			flagName, appName,
			"--resource-group", opts.Config.RGName,
			"--server", "ghcr.io",
			"--username", opts.Config.GitHubOwner,
			"--password", opts.Config.GHCRToken,
		))
	}
	opts.Az.Run(ctx, az.AZ(
		"containerapp", "update", flagName, appName, "--resource-group", opts.Config.RGName,
		"--image", imageRef,
	))
	if entry.HealthPath != "" {
		waitForHealth(ctx, opts, "https://"+fqdn+entry.HealthPath, 12)
	}
	if entry.BrunoVar == "" {
		return false
	}
	if opts.Log.DryRun() {
		opts.Log.Info("  (dry-run) Bruno " + entry.BrunoVar + " -> https://" + fqdn)
		return false
	}
	if !fileExists(brunoDevEnv) {
		opts.Log.Warn("  Bruno dev environment not found")
		return false
	}
	if brunoSetVar(brunoDevEnv, entry.BrunoVar, "https://"+fqdn) {
		opts.Log.Success("  Bruno " + entry.BrunoVar + " -> https://" + fqdn)
		return true
	}
	opts.Log.Warn("  Bruno variable '" + entry.BrunoVar + "' not found")
	return false
}

func fileExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

func trim(value string) string { return strings.TrimSpace(value) }
