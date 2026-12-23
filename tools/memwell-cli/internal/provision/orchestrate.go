package provision

import (
	"context"
	"fmt"
)

// ProvisionEnv deploys the environment resource group in sub-steps.
func ProvisionEnv(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-env")
	if rc := validateDeploymentNames(opts); rc != 0 {
		return rc
	}
	if rc := validateEnvArgs(opts); rc != 0 {
		return rc
	}
	opts.runAzAccountSet(ctx)

	if rc := ProvisionFoundation(ctx, opts); rc != 0 {
		return rc
	}
	completed := []string{"provision-foundation"}

	for _, stepFn := range []func(context.Context, Options, *[]string) int{
		stepDatabases, stepEventGrid, stepFunctions, stepContainerApp,
	} {
		if rc := stepFn(ctx, opts, &completed); rc != Skipped && rc != 0 {
			return rc
		}
	}

	if opts.Action == "create" && !opts.BicepOnly && !opts.SkipVerify && !opts.Log.DryRun() && opts.Validator != nil {
		if rc := opts.Validator.Resources(ctx); rc != 0 {
			return rc
		}
	}
	opts.Log.Success("Provisioning complete. Outputs: " + opts.Config.OutputsPath())
	return 0
}

func validateEnvArgs(opts Options) int {
	if opts.Action != "create" && opts.Action != "what-if" {
		opts.Log.Error("Invalid --action: " + opts.Action + " (expected create or what-if)")
		return 1
	}
	switch opts.DeploymentMode {
	case "all", deploymentModeContainerApps, "databases":
	default:
		opts.Log.Error("Invalid --deployment-mode: " + opts.DeploymentMode)
		return 1
	}
	if opts.BicepOnly && opts.Action == "what-if" {
		opts.Log.Error("--bicep-only is not compatible with --action what-if")
		return 1
	}
	if opts.Only != "" && !containsString(EnvSubSteps, opts.Only) {
		opts.Log.Error("Invalid --only: " + opts.Only + " (expected one of foundation, databases, functions, eventgrid, containerapp)")
		return 1
	}
	return 0
}

func stepDatabases(ctx context.Context, opts Options, completed *[]string) int {
	if !(opts.DeploymentMode == "all" || opts.DeploymentMode == "databases") {
		return Skipped
	}
	if opts.Only != "" && opts.Only != "databases" {
		return Skipped
	}
	rc := 0
	_ = opts.Log.Action(stepProvisionDatabases, func() error {
		rc = ProvisionDatabases(ctx, opts)
		return nil
	})
	if rc != 0 {
		reportFailure(opts, rc, *completed, stepProvisionDatabases)
		return rc
	}
	*completed = append(*completed, stepProvisionDatabases)
	return 0
}

func stepFunctions(ctx context.Context, opts Options, completed *[]string) int {
	if !(opts.DeploymentMode == "all" || opts.DeploymentMode == deploymentModeContainerApps) {
		return Skipped
	}
	if opts.Only != "" && opts.Only != "functions" {
		return Skipped
	}
	rc := 0
	_ = opts.Log.Action(stepProvisionFunctions, func() error {
		rc = ProvisionFunctions(ctx, opts)
		return nil
	})
	if rc != 0 {
		reportFailure(opts, rc, *completed, stepProvisionFunctions)
		return rc
	}
	if opts.Action != "create" || opts.BicepOnly {
		*completed = append(*completed, stepProvisionFunctions)
		return 0
	}
	if opts.Publisher == nil {
		opts.Log.Error("Publisher is not configured.")
		return 1
	}
	if rc := opts.invokePublish("publish-functions", func() int {
		return opts.Publisher.Functions(ctx, opts.IgnoreCache)
	}); rc != 0 {
		reportFailure(opts, rc, *completed, "publish-functions")
		return rc
	}
	if rc := opts.invokePublish("publish-bff", func() int {
		return opts.Publisher.BFF(ctx, opts.IgnoreCache)
	}); rc != 0 {
		reportFailure(opts, rc, *completed, "publish-bff")
		return rc
	}
	*completed = append(*completed, "provision-functions + publish-functions")
	return 0
}

func stepEventGrid(ctx context.Context, opts Options, completed *[]string) int {
	if !(opts.DeploymentMode == "all" || opts.DeploymentMode == deploymentModeContainerApps) {
		return Skipped
	}
	if opts.Only != "" && opts.Only != "eventgrid" {
		return Skipped
	}
	rc := 0
	_ = opts.Log.Action(stepProvisionEventGrid, func() error {
		rc = ProvisionEventGrid(ctx, opts)
		return nil
	})
	if rc != 0 {
		reportFailure(opts, rc, *completed, stepProvisionEventGrid)
		return rc
	}
	*completed = append(*completed, stepProvisionEventGrid)
	return 0
}

func stepContainerApp(ctx context.Context, opts Options, completed *[]string) int {
	if !(opts.DeploymentMode == "all" || opts.DeploymentMode == deploymentModeContainerApps) {
		return Skipped
	}
	if opts.Only != "" && opts.Only != "containerapp" {
		return Skipped
	}
	rc := 0
	_ = opts.Log.Action(stepProvisionContainerApp, func() error {
		rc = ProvisionContainerApp(ctx, opts)
		return nil
	})
	if rc != 0 {
		reportFailure(opts, rc, *completed, stepProvisionContainerApp)
		return rc
	}
	if opts.Action != "create" || opts.BicepOnly {
		*completed = append(*completed, stepProvisionContainerApp)
		return 0
	}
	if opts.Publisher == nil {
		opts.Log.Error("Publisher is not configured.")
		return 1
	}
	if rc := opts.invokePublish("publish-containers", func() int {
		return opts.Publisher.Containers(ctx, "latest", true)
	}); rc != 0 {
		reportFailure(opts, rc, *completed, "publish-containers")
		return rc
	}
	if rc := opts.invokePublish("publish-web", func() int {
		return opts.Publisher.Web(ctx)
	}); rc != 0 {
		reportFailure(opts, rc, *completed, "publish-web")
		return rc
	}
	*completed = append(*completed, "provision-containerapp + publish-web")
	return 0
}

// ProvisionAll provisions shared resources first, then the environment.
func ProvisionAll(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-all")
	rc := 0
	_ = opts.Log.Action("Provisioning shared resources...", func() error {
		rc = ProvisionShared(ctx, opts)
		return nil
	})
	if rc != 0 {
		opts.Log.Error("Shared deployment failed; aborting before environment deployment.")
		return rc
	}
	_ = opts.Log.Action("Provisioning environment resources...", func() error {
		rc = ProvisionEnv(ctx, opts)
		return nil
	})
	if rc != 0 {
		return rc
	}
	opts.Log.Success("All deployments completed successfully.")
	return 0
}

func reportFailure(opts Options, rc int, completed []string, current string) {
	opts.Log.Error(fmt.Sprintf("Provisioning failed (exit %d).", rc))
	opts.Log.Error("Failed step: " + current)
	if len(completed) == 0 {
		opts.Log.Warn("No steps completed successfully before failure.")
		return
	}
	opts.Log.Success("Steps completed successfully before failure:")
	for _, step := range completed {
		opts.Log.Success("  - " + step)
	}
}

func containsString(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}
