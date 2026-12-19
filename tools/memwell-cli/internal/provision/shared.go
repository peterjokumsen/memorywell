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

	sharedState, code := opts.sharedGroupState(ctx)
	if code != 0 {
		return code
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
		return opts.finishWhatIf("What-if analysis completed. No changes were made.")
	}
	if opts.BicepOnly {
		opts.Log.Success("Bicep deployment submitted. Stopping due to --bicep-only flag.")
		return 0
	}
	return opts.finalizeShared(ctx, sharedDeployment, fingerprint)
}

// sharedGroupState reports the shared resource group provisioning state.
func (o *Options) sharedGroupState(ctx context.Context) (string, int) {
	o.Log.Info("Checking shared resource group " + o.Config.SharedRGName + " state...")
	state := o.Sub.GroupProvisioningState(ctx, o.Config.SharedRGName)
	if state == "absent" {
		o.Log.Info("Resource group " + o.Config.SharedRGName + " does not exist (expected on first run).")
		return state, 0
	}
	o.Log.Success(fmt.Sprintf("Resource group %s exists (provisioningState: %s).", o.Config.SharedRGName, state))
	if state == "Deleting" {
		o.Log.Error("Shared RG " + o.Config.SharedRGName + " still deleting (ACR purge can take minutes).")
		o.Log.Error("Wait until it is gone, then retry.")
		return state, 1
	}
	return state, 0
}

// finishWhatIf prompts on destructive drift and reports the outcome.
func (o *Options) finishWhatIf(successMessage string) int {
	if !o.promptWhatIf() {
		return 1
	}
	o.Log.Success(successMessage)
	return 0
}

func (o *Options) finalizeShared(ctx context.Context, sharedDeployment, fingerprint string) int {
	if rc := waitForSharedDeployment(ctx, *o, sharedDeployment); rc != 0 {
		return rc
	}
	out, err := o.Sub.FetchOutputs(ctx, sharedDeployment,
		"[properties.outputs.registryName.value, properties.outputs.loginServer.value]", 2)
	if err != nil {
		return 1
	}
	parts := splitFields(out, 2)
	expectedLogin := o.Config.SharedACRName + ".azurecr.io"
	if parts[1] != expectedLogin {
		o.Log.Error("Login server mismatch (expected " + expectedLogin + ")")
		return 1
	}
	outputs := o.loadOutputs()
	outputs.SetUnit("shared", map[string]any{"registryName": parts[0], "loginServer": parts[1]})
	o.saveOutputs(outputs)
	o.Log.Success("Shared resources deployed.")
	if o.Action != "create" {
		return 0
	}
	o.recordSuccess("shared", fingerprint)
	return o.verifyShared(ctx)
}

func (o *Options) verifyShared(ctx context.Context) int {
	if o.SkipVerify || o.Log.DryRun() || o.Validator == nil {
		return 0
	}
	return o.Validator.Resources(ctx)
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
