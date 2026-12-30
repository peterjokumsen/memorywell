package provision

import (
	"context"
	"fmt"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	configValidationFailedReason = "configuration validation failed"
	provisionAllCommand          = "provision-all"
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

// prepareIdentityAndConfig validates identity prerequisites and, only when
// explicitly requested, runs the authorized bootstrap phase before any Azure
// mutation. It runs exactly once per invocation even for provision all.
func prepareIdentityAndConfig(ctx context.Context, opts *Options) int {
	if opts.state != nil && opts.state.prepared {
		return 0
	}
	if opts.BootstrapIdentity {
		if opts.IdentityBootstrapper == nil {
			opts.Log.Error("identity bootstrap requested but no bootstrapper is configured")
			opts.setUnattachedFailureWithNextStep("Identity bootstrap", 1, "identity bootstrapper is not configured", "configure identity bootstrap or remove --bootstrap-identity.")
			return 1
		}
		opts.Log.Step("Bootstrapping Entra External ID identity...")
		rc := opts.IdentityBootstrapper(ctx, opts.Config, opts.Log, IdentityAction{
			WebOrigin:                 strings.TrimSpace(opts.lookup("MEMORYWELL_WEB_ORIGIN")),
			AdminConsent:              opts.AdminConsent,
			RotateOperatorCertificate: opts.RotateOperatorCertificate,
		})
		if rc != 0 {
			opts.Log.Error("Entra External ID identity bootstrap failed")
			opts.setUnattachedFailureWithNextStep("Identity bootstrap", rc, "identity bootstrap failed", "fix the identity bootstrap failure shown above, then retry provisioning.")
			return rc
		}
		opts.Log.Success("Entra External ID identity bootstrap completed; reloading verified identity outputs.")
	}
	if err := opts.validateWebPublishPrerequisites(); err != nil {
		opts.reportWebPublishPrerequisiteFailure(err)
		return 1
	}
	if opts.ReconcileIdentity && opts.webPublishRequested() && opts.Action == "create" &&
		!opts.BicepOnly && !opts.Log.DryRun() && opts.IdentityReconciler == nil {
		opts.Log.Error("identity reconciliation requested but no reconciler is configured")
		opts.setUnattachedFailureWithNextStep("Identity reconciliation", 1, "identity reconciler is not configured", "configure identity reconciliation or remove --reconcile-identity.")
		return 1
	}
	if opts.state != nil {
		opts.state.prepared = true
	}
	return 0
}

// ProvisionEnv deploys the environment resource group in logical phases.
func ProvisionEnv(ctx context.Context, opts Options) int {
	opts.setDefaults()
	opts.Log.InitCommandLog("provision-env")
	if rc := validateDeploymentNames(opts); rc != 0 {
		opts.setUnattachedFailure("Provisioning environment", rc, configValidationFailedReason)
		return rc
	}
	if rc := validateEnvArgs(opts); rc != 0 {
		opts.setUnattachedFailure("Provisioning environment", rc, configValidationFailedReason)
		return rc
	}
	ownsView := opts.view == nil
	if ownsView {
		opts.ensureView(ctx, "env")
	}
	if rc := prepareIdentityAndConfig(ctx, &opts); rc != 0 {
		if ownsView {
			opts.finishView(rc)
		}
		return rc
	}
	rc := runEnvironmentProvision(ctx, opts)
	if ownsView {
		opts.finishView(rc)
	}
	return rc
}

func runEnvironmentProvision(ctx context.Context, opts Options) int {
	rc := provisionEnvironmentPhases(ctx, opts)
	if rc == 0 {
		rc = validateProvisionedResources(ctx, opts)
	}
	if rc == 0 && !ownerRequested(opts) && opts.Action == "create" && !opts.BicepOnly && !opts.Log.DryRun() {
		opts.Log.Warn("Initial owner is not configured. Run `memwell owner bootstrap --identity-provider <provider> --user-id <swa-user-id>` (or re-run provisioning with --initial-owner-provider and --initial-owner-user-id).")
	}
	if rc == 0 {
		opts.Log.Detail("Provisioning complete. Outputs: " + opts.Config.OutputsPath())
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
	if rc := validateEnvDeploymentArgs(opts); rc != 0 {
		return rc
	}
	if rc := validateEnvOwnerArgs(opts); rc != 0 {
		return rc
	}
	return validateEnvIdentityArgs(opts)
}

func validateEnvDeploymentArgs(opts Options) int {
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
	return 0
}

func validateEnvOwnerArgs(opts Options) int {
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

func validateEnvIdentityArgs(opts Options) int {
	if opts.AdminConsent && !opts.BootstrapIdentity {
		opts.Log.Error("--admin-consent requires --bootstrap-identity; administrator consent is never implied by --yes.")
		return 1
	}
	if opts.RotateOperatorCertificate && !opts.BootstrapIdentity {
		opts.Log.Error("--rotate-operator-certificate requires --bootstrap-identity.")
		return 1
	}
	if !opts.BootstrapIdentity {
		return 0
	}
	if !opts.AdminConsent {
		opts.Log.Error("administrator consent is a privileged change; pass --admin-consent explicitly together with --bootstrap-identity")
		return 1
	}
	if !fullCreateProvisioning(opts) {
		opts.Log.Error("identity bootstrap requires a full create provisioning run (--action create without --dry-run, --bicep-only, --only or partial --deployment-mode).")
		return 1
	}
	if opts.webPublishRequested() && !opts.ReconcileIdentity {
		opts.Log.Error("identity bootstrap during provisioning requires --reconcile-identity so the discovered SWA origin is reconciled before publish.")
		return 1
	}
	return 0
}

func fullCreateProvisioning(opts Options) bool {
	return opts.Action == "create" && !opts.BicepOnly &&
		(opts.Log == nil || !opts.Log.DryRun()) &&
		opts.DeploymentMode == "all" && opts.Only == ""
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
	opts.Log.InitCommandLog(provisionAllCommand)
	if rc := validateProvisionAllArgs(opts); rc != 0 {
		reportFailure(opts, rc, nil, provisionAllCommand)
		return rc
	}
	ownsView := opts.view == nil
	if ownsView {
		opts.ensureView(ctx, "all")
	}
	if rc := prepareIdentityAndConfig(ctx, &opts); rc != 0 {
		return finishProvisionAllFailure(opts, rc, ownsView, "Shared deployment was not started because identity preparation or web prerequisites failed.")
	}
	rc := ProvisionShared(ctx, opts)
	if rc != 0 {
		opts.failPhase(phaseShared, rc, "shared deployment failed")
		return finishProvisionAllFailure(opts, rc, ownsView, "Shared deployment failed; aborting before environment deployment.")
	}
	rc = runEnvironmentProvision(ctx, opts)
	if rc != 0 {
		return finishProvisionAllFailure(opts, rc, ownsView, "Environment deployment failed; remaining phases were not run.")
	}
	opts.Log.Detail("All deployments completed successfully.")
	if ownsView {
		opts.finishView(0)
	}
	return 0
}

func validateProvisionAllArgs(opts Options) int {
	if rc := validateDeploymentNames(opts); rc != 0 {
		return rc
	}
	return validateEnvArgs(opts)
}

func finishProvisionAllFailure(opts Options, rc int, ownsView bool, context string) int {
	if opts.view != nil && rc > 0 && !opts.view.HasFailure() {
		opts.setUnattachedFailure("Identity preparation", rc, configValidationFailedReason)
	}
	if opts.view != nil {
		opts.view.AddFailureContext(context)
	}
	if ownsView {
		opts.finishView(rc)
	}
	return rc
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
