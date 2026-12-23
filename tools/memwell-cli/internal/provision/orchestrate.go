package provision

import (
	"context"
	"fmt"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type envSubstep struct {
	name              string
	action            string
	applies           bool
	requiresPublisher bool
	fn                func(context.Context, Options) int
}

func envSubsteps(opts Options) []envSubstep {
	return []envSubstep{
		{
			name:    stepProvisionDatabases,
			action:  "Provision databases",
			applies: (opts.DeploymentMode == "all" || opts.DeploymentMode == "databases") && (opts.Only == "" || opts.Only == "databases"),
			fn:      ProvisionDatabases,
		},
		{
			name:    stepProvisionEventGrid,
			action:  "Provision eventgrid",
			applies: opts.DeploymentMode == "all" && (opts.Only == "" || opts.Only == "eventgrid"),
			fn:      ProvisionEventGrid,
		},
		{
			name:              stepProvisionFunctions,
			action:            "Provision functions",
			applies:           opts.DeploymentMode == "all" && (opts.Only == "" || opts.Only == "functions"),
			requiresPublisher: true,
			fn:                ProvisionFunctions,
		},
	}
}

func phaseIDForSubstep(name string) string {
	switch name {
	case stepProvisionDatabases:
		return phaseDatabases
	case stepProvisionFunctions:
		return phaseFunctions
	case stepProvisionEventGrid:
		return phaseEventGrid
	default:
		return name
	}
}

// ProvisionEnv deploys the environment resource group in logical phases.
func ProvisionEnv(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-env")
	if rc := validateDeploymentNames(opts); rc != 0 {
		opts.setUnattachedFailure("Provisioning environment", rc, "configuration validation failed")
		return rc
	}
	if rc := validateEnvArgs(opts); rc != 0 {
		opts.setUnattachedFailure("Provisioning environment", rc, "configuration validation failed")
		return rc
	}
	ownsView := opts.view == nil
	if ownsView {
		opts.ensureView(ctx, "env")
	}
	opts.runAzAccountSet(ctx)
	rc := provisionEnvironmentPhases(ctx, opts)
	if rc == 0 {
		rc = validateProvisionedResources(ctx, opts)
	}
	if rc == 0 {
		opts.Log.Detail("Provisioning complete. Outputs: " + opts.Config.OutputsPath())
	}
	if ownsView {
		opts.finishView(rc)
	}
	return rc
}

func provisionEnvironmentPhases(ctx context.Context, opts Options) int {
	rc := ProvisionFoundation(ctx, opts)
	if rc != 0 {
		opts.failPhase(phaseFoundation, rc, "foundation deployment failed")
		return rc
	}
	for _, sub := range envSubsteps(opts) {
		if !sub.applies {
			continue
		}
		subOpts := opts
		subOpts.requirePublisher = sub.requiresPublisher
		if rc = sub.fn(ctx, subOpts); rc != 0 {
			opts.failPhase(phaseIDForSubstep(sub.name), rc, "deployment failed")
			return rc
		}
	}
	return 0
}

func validateProvisionedResources(ctx context.Context, opts Options) int {
	if !validationEnabled(opts) {
		return 0
	}
	opts.beginPhase(phaseValidation, "")
	opts.startOperation(phaseValidation, "", opValidateResources, "Inspect deployed resources")
	if rc := opts.Validator.Resources(ctx); rc != 0 {
		opts.failOperation(phaseValidation, "", opValidateResources, "resource validation failed")
		opts.failPhase(phaseValidation, rc, "resource validation failed")
		return rc
	}
	opts.succeedOperation(phaseValidation, "", opValidateResources, "all checks passed")
	opts.completePhase(phaseValidation, "")
	return 0
}

func validateEnvArgs(opts Options) int {
	if opts.Action != "create" && opts.Action != "what-if" {
		opts.Log.Error("Invalid --action: " + opts.Action + " (expected create or what-if)")
		return 1
	}
	if opts.DeploymentMode != "all" && opts.DeploymentMode != "databases" {
		opts.Log.Error("Invalid --deployment-mode: " + opts.DeploymentMode + " (expected all or databases)")
		return 1
	}
	if opts.BicepOnly && opts.Action == "what-if" {
		opts.Log.Error("--bicep-only is not compatible with --action what-if")
		return 1
	}
	if opts.Only != "" && !containsString(EnvSubSteps, opts.Only) {
		opts.Log.Error("Invalid --only: " + opts.Only + " (expected one of foundation, databases, functions, eventgrid)")
		return 1
	}
	return 0
}

func (o *Options) setUnattachedFailure(phase string, rc int, reason string) {
	if o.view == nil {
		reportFailure(*o, rc, nil, "provision-env")
		return
	}
	if !o.view.HasFailure() {
		o.view.SetFailure(log.ViewFailure{
			PhaseTitle: phase,
			Reason:     reason,
			ExitCode:   rc,
			NextStep:   "fix the configuration error shown above, then retry the failed stage.",
		})
	}
}

// ProvisionAll provisions shared resources first, then the environment.
func ProvisionAll(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-all")
	if rc := validateDeploymentNames(opts); rc != 0 {
		reportFailure(opts, rc, nil, "provision-all")
		return rc
	}
	ownsView := opts.view == nil
	if ownsView {
		opts.ensureView(ctx, "all")
	}

	rc := ProvisionShared(ctx, opts)
	if rc != 0 {
		opts.failPhase(phaseShared, rc, "shared deployment failed")
		if opts.view != nil {
			opts.view.AddFailureContext("Shared deployment failed; aborting before environment deployment.")
		}
		if ownsView {
			opts.finishView(rc)
		}
		return rc
	}

	rc = ProvisionEnv(ctx, opts)
	if rc != 0 {
		if opts.view != nil {
			opts.view.AddFailureContext("Environment deployment failed; remaining phases were not run.")
		}
		if ownsView {
			opts.finishView(rc)
		}
		return rc
	}
	opts.Log.Detail("All deployments completed successfully.")
	if ownsView {
		opts.finishView(0)
	}
	return 0
}

// reportFailure emits the legacy Provisioning failure summary. Structured View
// runs handle failures inside the view summary instead.
func reportFailure(opts Options, rc int, completed []string, current string) {
	header := fmt.Sprintf("Provisioning failed (exit code: %d", rc)
	if !opts.started.IsZero() {
		header += "; elapsed: " + logFormatDuration(opts.Now().Sub(opts.started))
	}
	header += ")."
	opts.Log.Error(header)
	opts.Log.Error("Failed step: " + current)
	if len(completed) == 0 {
		opts.Log.Warn("No steps completed successfully before failure.")
	} else {
		opts.Log.Success("Steps completed successfully before failure:")
		for _, step := range completed {
			opts.Log.Success("  - " + step)
		}
	}
	opts.Log.Warn("Next step: inspect the failure details above and the full log, fix the cause, then retry the failed stage.")
	if path := opts.Log.RunLogPath(); path != "" {
		opts.Log.Info("Full log: " + path)
	} else {
		opts.Log.Warn("Full log: unavailable (run logging was not initialized)")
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
