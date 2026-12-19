package provision

import (
	"context"
	"fmt"
	"path/filepath"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
)

// ProvisionShared deploys the shared resource group and container registry.
func ProvisionShared(ctx context.Context, opts Options) int {
	opts.setDefaults()
	cfg := opts.Config
	opts.Log.InitCommandLog("provision-shared")
	fingerprint := cache.FileFingerprint(
		filepath.Join(cfg.Root, "infra", "shared.bicep"),
		filepath.Join(cfg.Root, "infra", "shared.bicepparam"),
	)
	if opts.Action == "create" && !opts.BicepOnly && opts.shouldSkip(ctx, "shared", fingerprint) {
		return 0
	}
	sharedDeployment := opts.sharedDeploymentName()
	opts.runAzAccountSet(ctx)

	opts.Log.Info("Checking shared resource group " + cfg.SharedRGName + " state...")
	sharedState := opts.Sub.GroupProvisioningState(ctx, cfg.SharedRGName)
	if sharedState != "absent" {
		opts.Log.Success(fmt.Sprintf("Resource group %s exists (provisioningState: %s).", cfg.SharedRGName, sharedState))
		if sharedState == "Deleting" {
			opts.Log.Error("Shared RG " + cfg.SharedRGName + " still deleting (ACR purge can take minutes).")
			opts.Log.Error("Wait until it is gone, then retry.")
			return 1
		}
	} else {
		opts.Log.Info("Resource group " + cfg.SharedRGName + " does not exist (expected on first run).")
	}

	opts.Log.Step(fmt.Sprintf("Starting %s for %s", opts.Action, cfg.SharedRGName))
	opts.Log.LogVars(
		"Action="+opts.Action,
		fmt.Sprintf("Subscription=%s (%s)", opts.SubscriptionName(ctx), cfg.SubscriptionID),
		"Shared resource group="+cfg.SharedRGName,
		"RG state="+sharedState,
		"Registry="+cfg.SharedACRName,
		"Location="+cfg.Location,
		"Deployment="+sharedDeployment,
	)

	rc := opts.Sub.Run(ctx, cfg.SharedRGName, sharedDeployment,
		opts.Action,
		"--location", cfg.Location,
		"--name", sharedDeployment,
		"--template-file", filepath.Join(cfg.Root, "infra", "shared.bicep"),
		"--parameters", filepath.Join(cfg.Root, "infra", "shared.bicepparam"),
	)
	if rc != 0 {
		return rc
	}
	if opts.Action == "what-if" {
		if !opts.promptWhatIf() {
			return 1
		}
		opts.Log.Success("What-if analysis completed. No changes were made.")
		return 0
	}
	if opts.BicepOnly {
		opts.Log.Success("Bicep deployment submitted. Stopping due to --bicep-only flag.")
		return 0
	}

	if rc := waitForSharedDeployment(ctx, opts, sharedDeployment); rc != 0 {
		return rc
	}

	out, err := opts.Sub.FetchOutputs(ctx, sharedDeployment,
		"[properties.outputs.registryName.value, properties.outputs.loginServer.value]", 2)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 2)
	if parts[1] != cfg.SharedACRName+".azurecr.io" {
		opts.Log.Error("Login server mismatch (expected " + cfg.SharedACRName + ".azurecr.io)")
		return 1
	}
	outputs := opts.loadOutputs()
	outputs.SetUnit("shared", map[string]any{"registryName": parts[0], "loginServer": parts[1]})
	opts.saveOutputs(outputs)
	opts.Log.Success("Shared resources deployed.")
	if opts.Action == "create" {
		opts.recordSuccess("shared", fingerprint)
		if !opts.SkipVerify && !opts.Log.DryRun() && opts.Validator != nil {
			if rc := opts.Validator.Resources(ctx); rc != 0 {
				return rc
			}
		}
	}
	return 0
}

func waitForSharedDeployment(ctx context.Context, opts Options, sharedDeployment string) int {
	if opts.Log.DryRun() {
		return 0
	}
	const maxAttempts = 60
	opts.Log.Info("Waiting for shared deployment " + sharedDeployment + " to succeed...")
	for attempt := 1; ; attempt++ {
		result := opts.Az.Capture(ctx, az.AZ(
			"deployment", "sub", "show", "--name", sharedDeployment,
			"--query", "properties.provisioningState", "-o", "tsv",
		), false)
		state := trim(result.Stdout)
		switch state {
		case "Succeeded":
			return 0
		case "Failed", "Canceled":
			opts.Log.Error("Shared deployment " + sharedDeployment + " ended with state: " + state + ".")
			opts.Az.Capture(ctx, az.AZ(
				"deployment", "sub", "show", "--name", sharedDeployment,
				"--query", "properties.error", "-o", "json",
			), true)
			return 1
		}
		if attempt >= maxAttempts {
			opts.Log.Error(fmt.Sprintf("Shared deployment not Succeeded after checks: %d", maxAttempts))
			return 1
		}
		opts.Log.Warn(fmt.Sprintf("Attempt %d/%d: state is %s, retrying in 15s...", attempt, maxAttempts, orUnknown(state)))
		opts.Sleep(15 * time.Second)
	}
}

// SubscriptionName returns the cached subscription display name.
func (o *Options) SubscriptionName(ctx context.Context) string {
	if o.Sub == nil {
		return "(unknown)"
	}
	return o.Sub.SubscriptionName(ctx, o.Config, false)
}

func splitFields(out string, expected int) []string {
	fields := make([]string, expected)
	copy(fields, splitTSV(out))
	return fields
}

func splitTSV(out string) []string {
	var fields []string
	start := 0
	for i := 0; i <= len(out); i++ {
		if i == len(out) || out[i] == '\t' {
			fields = append(fields, out[start:i])
			start = i + 1
		}
	}
	return fields
}

func orUnknown(value string) string {
	if value == "" {
		return "unknown"
	}
	return value
}
