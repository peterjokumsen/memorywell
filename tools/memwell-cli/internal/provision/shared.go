package provision

import (
	"context"
	"fmt"
	"path/filepath"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
)

// ProvisionShared deploys the shared resource group and budget.
func ProvisionShared(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-shared")
	if rc := validateDeploymentNames(opts); rc != 0 {
		if opts.view == nil {
			reportFailure(opts, rc, nil, "provision-shared")
		}
		return rc
	}
	fingerprint := opts.infraFingerprint()
	ownsView := opts.view == nil
	if ownsView {
		opts.ensureView(ctx, "shared")
	}
	rc := provisionShared(ctx, opts, fingerprint)
	if ownsView {
		opts.finishView(rc)
	}
	return rc
}

func provisionShared(ctx context.Context, opts Options, fingerprint string) int {
	cfg := opts.Config
	opts.beginPhase(phaseShared, "")
	opts.addVerboseContext(phaseShared, "shared resource group "+cfg.SharedRGName)
	opts.startOperation(phaseShared, "", opCheckResourceGroup, "Check shared resource group state")
	if opts.Action == "create" && !opts.BicepOnly && opts.shouldSkip(ctx, "shared", fingerprint) &&
		opts.refreshCachedOutputs(ctx, "shared", opts.saveSharedOutputs) {
		if opts.state != nil {
			opts.state.sharedSkipped = true
		}
		opts.skipOperation(phaseShared, "", opCheckResourceGroup, "cache-hit")
		opts.skipPhase(phaseShared, "cache-hit")
		return 0
	}
	sharedDeployment := opts.sharedDeploymentName()
	opts.runAzAccountSet(ctx)

	sharedState, code := opts.sharedGroupState(ctx)
	if code != 0 {
		opts.failOperation(phaseShared, "", opCheckResourceGroup, "shared resource group is still deleting")
		opts.failPhase(phaseShared, code, "shared resource group is still deleting")
		return code
	}
	opts.addVerboseContext(phaseShared, fmt.Sprintf(
		"existing shared resource group state: %s; deployment name: %s; requested action: %s",
		sharedState, sharedDeployment, opts.Action,
	))
	opts.Log.Step(fmt.Sprintf("Starting %s for %s", opts.Action, cfg.SharedRGName))
	opts.Log.LogVars(
		"Action="+opts.Action,
		fmt.Sprintf("Subscription=%s (%s)", opts.SubscriptionName(ctx), cfg.SubscriptionID),
		"Shared resource group="+cfg.SharedRGName,
		"RG state="+sharedState,
		"Location="+cfg.Location,
		"Deployment="+sharedDeployment,
	)
	opts.succeedOperation(phaseShared, "", opCheckResourceGroup, "existing state: "+sharedState+"; requested action: "+opts.Action)

	opts.startOperation(phaseShared, "", opDeploy, "Deploy shared.bicep")
	opts.Sub.Env = cfg.DerivedEnv()
	rc := opts.withDeploymentProgress(phaseShared, opDeploy, func() int {
		return opts.Sub.Run(ctx, cfg.SharedRGName, sharedDeployment,
			opts.Action,
			"--location", cfg.Location,
			flagName, sharedDeployment,
			"--template-file", filepath.Join(cfg.Root, "infra", "shared.bicep"),
			"--parameters", filepath.Join(cfg.Root, "infra", "shared.bicepparam"),
		)
	})
	if rc != 0 {
		opts.failPhase(phaseShared, rc, "shared deployment failed")
		return rc
	}
	if opts.Action == "what-if" {
		if rc := opts.finishWhatIf("What-if analysis completed. No changes were made."); rc != 0 {
			opts.failPhase(phaseShared, rc, "what-if confirmation declined")
			return rc
		}
		opts.completePhase(phaseShared, "What-if analysis completed")
		return 0
	}
	if opts.BicepOnly {
		opts.Log.Detail("Bicep deployment submitted. Stopping due to --bicep-only flag.")
		opts.completePhase(phaseShared, "Stopping due to --bicep-only flag")
		return 0
	}
	if rc := opts.finalizeShared(ctx, sharedDeployment, fingerprint); rc != 0 {
		opts.failPhase(phaseShared, rc, "shared deployment finalization failed")
		return rc
	}
	opts.completePhase(phaseShared, "")
	return 0
}

func (o *Options) addVerboseContext(phaseID, line string) {
	if o.view != nil {
		o.view.AddVerboseContext(phaseID, line)
	}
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
		o.Log.Error("Shared RG " + o.Config.SharedRGName + " still deleting.")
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
	o.startOperation(phaseShared, "", opFinalize, "Wait for shared deployment")
	if rc := waitForSharedDeployment(ctx, *o, sharedDeployment); rc != 0 {
		o.failOperation(phaseShared, "", opFinalize, "shared deployment did not reach Succeeded")
		return rc
	}
	o.succeedOperation(phaseShared, "", opFinalize, "")

	o.startOperation(phaseShared, "", opSaveOutputs, "Save shared deployment outputs")
	if rc := o.saveSharedOutputs(ctx, sharedDeployment, false); rc != 0 {
		o.failOperation(phaseShared, "", opSaveOutputs, "could not save shared outputs")
		return rc
	}
	o.succeedOperation(phaseShared, "", opSaveOutputs, "")
	o.Log.Detail("Shared resources deployed.")
	if o.Action != "create" {
		return 0
	}
	o.recordSuccess("shared", fingerprint)

	o.declareOperation(phaseShared, "", opValidateResources, "Validate deployed resources")
	if o.SkipVerify || o.Log.DryRun() || o.Validator == nil {
		reason := "validation not available"
		if o.SkipVerify {
			reason = "skipped (--skip-verify)"
		} else if o.Log.DryRun() {
			reason = "skipped (dry-run)"
		}
		o.skipOperation(phaseShared, "", opValidateResources, reason)
		return 0
	}
	o.startOperation(phaseShared, "", opValidateResources, "Validate deployed resources")
	if rc := o.Validator.Resources(ctx); rc != 0 {
		o.failOperation(phaseShared, "", opValidateResources, "resource validation failed")
		return rc
	}
	o.succeedOperation(phaseShared, "", opValidateResources, "all checks passed")
	return 0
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
	opts.Log.Detail("Waiting for shared deployment " + sharedDeployment + " to succeed...")
	for attempt := 1; ; attempt++ {
		result := opts.Az.Capture(ctx, az.AZ(
			"deployment", "sub", "show", flagName, sharedDeployment,
			"--query", "properties.provisioningState", "-o", "tsv",
		), false)
		state := trim(result.Stdout)
		switch state {
		case "Succeeded":
			return 0
		case "Failed", "Canceled":
			opts.Log.Error("Shared deployment " + sharedDeployment + " ended with state: " + state + ".")
			opts.Az.Capture(ctx, az.AZ(
				"deployment", "sub", "show", flagName, sharedDeployment,
				"--query", "properties.error", "-o", "json",
			), true)
			return 1
		}
		if attempt >= maxAttempts {
			opts.Log.Error(fmt.Sprintf("Shared deployment not Succeeded after checks: %d", maxAttempts))
			return 1
		}
		opts.updateOperation(phaseShared, "", opFinalize, fmt.Sprintf("Waiting for shared deployment (state: %s)", orUnknown(state)))
		opts.Log.Detail(fmt.Sprintf("Attempt %d/%d: state is %s; retrying in 15s", attempt, maxAttempts, orUnknown(state)))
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
