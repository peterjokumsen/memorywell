package provision

import (
	"context"
	"fmt"
	"strings"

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
			name:              stepProvisionFunctions,
			action:            "Provision functions",
			applies:           opts.DeploymentMode == "all" && (opts.Only == "" || opts.Only == "functions"),
			requiresPublisher: true,
			fn:                ProvisionFunctions,
		},
		{
			name:    stepProvisionOwner,
			action:  "Bootstrap initial owner",
			applies: opts.DeploymentMode == "all" && opts.Only == "" && ownerRequested(opts),
			fn:      ProvisionOwner,
		},
	}
}

func ownerRequested(opts Options) bool {
	return strings.TrimSpace(opts.OwnerProvider) != "" || strings.TrimSpace(opts.OwnerUserID) != ""
}

func phaseIDForSubstep(name string) string {
	switch name {
	case stepProvisionDatabases:
		return phaseDatabases
	case stepProvisionFunctions:
		return phaseFunctions
	case stepProvisionOwner:
		return phaseOwner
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
	if err := opts.validateWebPublishPrerequisites(); err != nil {
		opts.reportWebPublishPrerequisiteFailure(err)
		if ownsView {
			opts.finishView(1)
		}
		return 1
	}
	opts.runAzAccountSet(ctx)
	rc := provisionEnvironmentPhases(ctx, opts)
	if rc == 0 {
		rc = opts.reconcileIdentityAfterProvision(ctx)
	}
	if rc == 0 {
		rc = validateProvisionedResources(ctx, opts)
	}
	if rc == 0 && !ownerRequested(opts) && opts.Action == "create" && !opts.BicepOnly && !opts.Log.DryRun() {
		opts.Log.Warn("Initial owner is not configured. Run `memwell owner bootstrap --identity-provider <provider> --user-id <swa-user-id>` (or re-run provisioning with --initial-owner-provider and --initial-owner-user-id).")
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

// reconcileIdentityAfterProvision explicitly opts in to reconciling SPA
// redirect/logout URLs after SWA outputs are available. Routine provisioning
// remains free of privileged Microsoft Graph mutations unless this owner flag
// is set.
func (o *Options) reconcileIdentityAfterProvision(ctx context.Context) int {
	if !o.ReconcileIdentity || o.Action != "create" || o.BicepOnly || o.Log.DryRun() {
		return 0
	}
	if o.IdentityReconciler == nil {
		o.Log.Error("identity reconciliation requested but no reconciler is configured")
		return 1
	}
	outputs := o.loadOutputs()
	webOrigin := strings.TrimSpace(outputs.GetString("functions.webAppUrl"))
	o.Log.Step("Reconciling Entra External ID SPA redirect/logout URLs...")
	rc := o.IdentityReconciler(ctx, o.Config, o.Log, webOrigin)
	if rc != 0 {
		o.Log.Error("Entra External ID SPA redirect/logout reconciliation failed")
		return rc
	}
	o.Log.Success("Entra External ID SPA redirect/logout URLs reconciled.")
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
		opts.Log.Error("Invalid --only: " + opts.Only + " (expected one of foundation, databases, functions)")
		return 1
	}
	provider := strings.TrimSpace(opts.OwnerProvider)
	userID := strings.TrimSpace(opts.OwnerUserID)
	if (provider == "") != (userID == "") {
		opts.Log.Error("Both --initial-owner-provider and --initial-owner-user-id are required for initial-owner bootstrap.")
		return 1
	}
	if ownerRequested(opts) && (opts.DeploymentMode != "all" || opts.Only != "") {
		opts.Log.Error("Initial-owner bootstrap requires a full environment deployment (--deployment-mode all and no --only); run `memwell owner bootstrap` separately for partial runs.")
		return 1
	}
	return 0
}

// ProvisionOwner records the operator-authorized initial-owner bootstrap in
// Cosmos after the environment has been deployed and published.
func ProvisionOwner(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-owner")
	opts.beginPhase(phaseOwner, "")
	opts.startOperation(phaseOwner, "", opBootstrapOwner, "Bootstrap initial owner")
	if reason := ownerSkipReason(opts); reason != "" {
		opts.Log.Info("Skipping initial-owner bootstrap: " + reason)
		opts.skipOperation(phaseOwner, "", opBootstrapOwner, reason)
		opts.skipPhase(phaseOwner, reason)
		return 0
	}
	if opts.OwnerRunner == nil {
		opts.failOperation(phaseOwner, "", opBootstrapOwner, "owner bootstrap runner is not configured")
		opts.failPhase(phaseOwner, 1, "owner bootstrap runner is not configured")
		return 1
	}
	rc := opts.OwnerRunner(
		ctx,
		opts.Config,
		opts.Log,
		strings.TrimSpace(opts.OwnerProvider),
		strings.TrimSpace(opts.OwnerUserID),
	)
	if rc != 0 {
		opts.failOperation(phaseOwner, "", opBootstrapOwner, "owner bootstrap failed")
		opts.failPhase(phaseOwner, rc, "owner bootstrap failed")
		return rc
	}
	opts.succeedOperation(phaseOwner, "", opBootstrapOwner, "owner bootstrap recorded")
	opts.completePhase(phaseOwner, "")
	return 0
}

func ownerSkipReason(opts Options) string {
	if opts.Action == actionWhatIf {
		return "what-if does not mutate owner state"
	}
	if opts.BicepOnly {
		return "bicep-only run does not bootstrap the owner"
	}
	if opts.Log != nil && opts.Log.DryRun() {
		return "dry-run does not write owner state; run `memwell owner bootstrap --dry-run` to inspect"
	}
	return ""
}

func (o *Options) setUnattachedFailure(phase string, rc int, reason string) {
	o.setUnattachedFailureWithNextStep(phase, rc, reason, "fix the configuration error shown above, then retry the failed stage.")
}

func (o *Options) setUnattachedFailureWithNextStep(phase string, rc int, reason, nextStep string) {
	if o.view == nil {
		reportFailure(*o, rc, nil, "provision-env")
		return
	}
	if !o.view.HasFailure() {
		o.view.SetFailure(log.ViewFailure{
			PhaseTitle: phase,
			Reason:     reason,
			ExitCode:   rc,
			NextStep:   nextStep,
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
	if err := opts.validateWebPublishPrerequisites(); err != nil {
		opts.reportWebPublishPrerequisiteFailure(err)
		if opts.view != nil {
			opts.view.AddFailureContext("Shared deployment was not started because the environment cannot publish web.")
		}
		if ownsView {
			opts.finishView(1)
		}
		return 1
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
