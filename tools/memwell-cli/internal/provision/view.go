package provision

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/cache"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/failure"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	phaseShared     = "shared"
	phaseFoundation = "foundation"
	phaseDatabases  = "databases"
	phaseFunctions  = "functions"
	phaseEventGrid  = "eventgrid"
	phaseValidation = "validation"
)

func phaseTitle(id string) string {
	switch id {
	case phaseShared:
		return "Provision shared infrastructure"
	case phaseFoundation:
		return "Provisioning foundation"
	case phaseDatabases:
		return "Provisioning databases"
	case phaseFunctions:
		return "Provisioning functions"
	case phaseEventGrid:
		return "Provisioning eventgrid"
	case phaseValidation:
		return "Validate deployed resources"
	default:
		return id
	}
}

func validationEnabled(opts Options) bool {
	return opts.Action == "create" && !opts.BicepOnly && !opts.SkipVerify && !opts.Log.DryRun() && opts.Validator != nil
}

func envPlan(opts Options) []log.ViewPhaseSpec {
	plan := []log.ViewPhaseSpec{{ID: phaseFoundation, Title: phaseTitle(phaseFoundation)}}
	for _, sub := range envSubsteps(opts) {
		if !sub.applies {
			continue
		}
		if id := phaseIDForSubstep(sub.name); id != "" {
			plan = append(plan, log.ViewPhaseSpec{ID: id, Title: phaseTitle(id)})
		}
	}
	if validationEnabled(opts) {
		plan = append(plan, log.ViewPhaseSpec{ID: phaseValidation, Title: phaseTitle(phaseValidation)})
	}
	return plan
}

func planForTarget(opts Options, target string) []log.ViewPhaseSpec {
	switch target {
	case "shared":
		return []log.ViewPhaseSpec{{ID: phaseShared, Title: phaseTitle(phaseShared)}}
	case "env":
		return envPlan(opts)
	default:
		plan := []log.ViewPhaseSpec{{ID: phaseShared, Title: phaseTitle(phaseShared)}}
		return append(plan, envPlan(opts)...)
	}
}

func viewTitleForTarget(target string) string {
	switch target {
	case "shared":
		return "MemoryWell provisioning - shared"
	case "env":
		return "MemoryWell provisioning - environment"
	default:
		return "MemoryWell provisioning - all"
	}
}

func cacheBehaviour(opts Options) string {
	ignored := cache.Ignored(opts.IgnoreCache)
	if opts.Log.DryRun() {
		if opts.ClearCache {
			return "unchanged in dry-run (--clear-cache not applied)"
		}
		if opts.Action != "create" {
			return "not used (" + opts.Action + ")"
		}
		if ignored {
			return "ignored (--ignore-cache / env; dry-run)"
		}
		return "enabled (dry-run does not write cache)"
	}
	if opts.Action != "create" {
		return "not used (" + opts.Action + ")"
	}
	if opts.ClearCache && ignored {
		return "cleared before run by --clear-cache; ignored for this run (--ignore-cache)"
	}
	if opts.ClearCache {
		return "cleared before run by --clear-cache; then enabled for successful phases"
	}
	if ignored {
		return "ignored (--ignore-cache / env)"
	}
	return "enabled (unchanged phases reused)"
}

func displayOr(value, fallback string) string {
	value = strings.TrimSpace(value)
	if value == "" {
		return fallback
	}
	return value
}

func headerFields(ctx context.Context, opts Options) []log.ViewField {
	cfg := opts.Config
	subscription := ""
	if opts.Sub != nil {
		subscription = opts.Sub.SubscriptionName(ctx, cfg, false)
	}
	if subscription == "" || subscription == "(unknown)" {
		subscription = displayOr(cfg.SubscriptionID, "(not set)")
	}
	fields := []log.ViewField{
		{Label: "Environment", Value: displayOr(cfg.Environment, "(not set)")},
		{Label: "Subscription", Value: subscription},
		{Label: "Region", Value: displayOr(cfg.Location, "(not set)")},
		{Label: "Action", Value: opts.Action + " (requested)"},
		{Label: "Cache", Value: cacheBehaviour(opts)},
	}
	if opts.Log.Verbose() {
		fields = append(fields,
			log.ViewField{Label: "Subscription ID", Value: displayOr(cfg.SubscriptionID, "(not set)")},
			log.ViewField{Label: "Environment RG", Value: displayOr(cfg.RGName, "(not set)")},
			log.ViewField{Label: "Shared RG", Value: displayOr(cfg.SharedRGName, "(not set)")},
			log.ViewField{Label: "Base name", Value: displayOr(cfg.BaseName, "(not set)")},
			log.ViewField{Label: "Deployment mode", Value: displayOr(opts.DeploymentMode, "all")},
		)
		if opts.Only != "" {
			fields = append(fields, log.ViewField{Label: "Only", Value: opts.Only})
		}
		fields = append(fields,
			log.ViewField{Label: "Skip verify", Value: fmt.Sprintf("%t", opts.SkipVerify)},
			log.ViewField{Label: "Bicep only", Value: fmt.Sprintf("%t", opts.BicepOnly)},
		)
	}
	return fields
}

// ensureView creates and starts the shared View for a top-level provisioning
// invocation. Nested calls reuse the active view.
func (o *Options) ensureView(ctx context.Context, target string) {
	if o.view != nil {
		return
	}
	o.target = target
	plan := planForTarget(*o, target)
	o.view = log.NewView(o.Log, viewTitleForTarget(target), headerFields(ctx, *o), o.Log.RunLogPath(), plan)
	o.view.Start()
}

func (o *Options) finishView(rc int) {
	if o.view == nil {
		return
	}
	outputs := provisionOutputLines(*o)
	if rc == 0 {
		o.view.SetOutputs(outputs)
	} else if len(outputs) > 0 {
		o.view.SetUnverifiedOutputs(log.ViewOutputsUnverified, outputs)
	} else {
		o.view.SetUnverifiedOutputs(log.ViewOutputsUnavailable, []string{"Deployment outputs unavailable (not written or unreadable)."})
	}
	o.view.Finish(rc)
}

func (o *Options) retryCommand() string {
	if o.Log == nil || o.Log.DryRun() {
		return ""
	}
	target := o.target
	if target == "" {
		target = "all"
	}
	parts := []string{"./tools/shims/provision", target}
	if o.Only != "" {
		parts = append(parts, "--only", o.Only)
	}
	if o.DeploymentMode != "" && o.DeploymentMode != "all" {
		parts = append(parts, "--deployment-mode", o.DeploymentMode)
	}
	if o.Action == actionWhatIf {
		parts = append(parts, "--action", "what-if")
	}
	if o.BicepOnly {
		parts = append(parts, "--bicep-only")
	}
	return strings.Join(parts, " ")
}

func viewFailureCause(finding failure.Finding) log.ViewFailureCause {
	return log.ViewFailureCause{
		Category:     string(finding.Category),
		Title:        finding.Title,
		Explanation:  finding.Explanation,
		Action:       finding.Action,
		Code:         finding.Code,
		Message:      finding.Message,
		Status:       finding.Status,
		Resource:     finding.Resource,
		ResourceType: finding.ResourceType,
		Path:         finding.Path,
		Line:         finding.Line,
		Column:       finding.Column,
	}
}

func provisionOutputLines(opts Options) []string {
	if opts.Log.DryRun() {
		return []string{"(dry-run) deployment outputs were not written"}
	}
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		return nil
	}
	var lines []string
	seen := map[string]bool{}
	add := func(label, value string) {
		value = strings.TrimSpace(value)
		if value == "" {
			return
		}
		line := label + ": " + value
		if seen[line] {
			return
		}
		seen[line] = true
		lines = append(lines, line)
	}
	add("Web", outputs.GetString("functions.webAppUrl"))
	add("BFF", outputs.GetString("bff.functionAppFqdn"))
	add("Functions", outputs.GetString("functions.functionAppName"))
	return lines
}

const (
	opCheckResourceGroup = "check-resource-group"
	opGrantKeyVault      = "grant-keyvault-access"
	opPrepare            = "prepare"
	opResolveClientIP    = "resolve-client-ip"
	opDeploy             = "deploy"
	opSaveOutputs        = "save-outputs"
	opFinalize           = "finalize"
	opValidateResources  = "validate-resources"
	opPublishFunctions   = "publish-functions"
	opPublishBFF         = "publish-bff"
	opPublishWeb         = "publish-web"
)

func (o *Options) declareOperation(phaseID, parentID, id, description string) {
	if o.view != nil {
		o.view.DeclareOperation(phaseID, parentID, id, description)
	}
}

func (o *Options) startOperation(phaseID, parentID, id, description string) {
	if o.view != nil {
		o.view.StartOperation(phaseID, parentID, id, description)
	}
}

func (o *Options) updateOperation(phaseID, parentID, id, detail string) {
	if o.view != nil {
		o.view.UpdateOperation(phaseID, parentID, id, detail)
	}
}

func (o *Options) succeedOperation(phaseID, parentID, id, detail string) {
	if o.view != nil {
		o.view.SucceedOperation(phaseID, parentID, id, detail)
	}
}

func (o *Options) skipOperation(phaseID, parentID, id, reason string) {
	if o.view != nil {
		o.view.SkipOperation(phaseID, parentID, id, reason)
	}
}

func (o *Options) warnOperation(phaseID, parentID, id, detail string) {
	if o.view != nil {
		o.view.WarnOperation(phaseID, parentID, id, detail)
	}
}

func (o *Options) failOperation(phaseID, parentID, id, reason string) {
	if o.view != nil {
		o.view.FailOperation(phaseID, parentID, id, reason)
	}
}

func (o *Options) setOperationDetails(phaseID, parentID, id string, details []string) {
	if o.view != nil {
		o.view.SetOperationDetails(phaseID, parentID, id, details)
	}
}

func (o *Options) beginPhase(id, detail string) {
	if o.view != nil {
		o.view.BeginPhase(id, detail)
	}
}

func (o *Options) skipPhase(id, reason string) {
	if o.view != nil {
		o.view.SkipPhase(id, reason)
	}
}

func (o *Options) completePhase(id, detail string) {
	if o.view == nil {
		return
	}
	switch o.view.PhaseState(id) {
	case log.ViewPending:
		o.view.BeginPhase(id, detail)
		o.view.FinishPhase(id, detail)
	case log.ViewRunning:
		o.view.FinishPhase(id, detail)
	}
}

func (o *Options) failPhase(id string, rc int, fallback string) {
	if o.view == nil {
		return
	}
	state := o.view.PhaseState(id)
	if state == log.ViewPending {
		o.view.BeginPhase(id, fallback)
		state = log.ViewRunning
	}
	if state != log.ViewRunning {
		return
	}
	o.view.FailPhase(id, fallback)
	if o.view.HasFailure() {
		return
	}
	finding := failure.Analyze(failure.Cause{Message: reasonForFailure(fallback)})
	viewFailure := log.ViewFailure{
		PhaseID:    id,
		PhaseTitle: phaseTitle(id),
		Reason:     fallback,
		Code:       finding.Code,
		Message:    finding.Message,
		Status:     finding.Status,
		Action:     finding.Action,
		NextStep:   finding.Action,
		Causes:     []log.ViewFailureCause{viewFailureCause(finding)},
		ExitCode:   rc,
	}
	if finding.RetryRecommended {
		viewFailure.RetryCommand = o.retryCommand()
	}
	o.view.SetFailure(viewFailure)
}

func reasonForFailure(fallback string) string {
	if strings.TrimSpace(fallback) != "" {
		return fallback
	}
	return "provisioning failed"
}

func (o *Options) viewFailureFromDeploy(phaseID string, df *deploy.DeploymentFailure, rc int) log.ViewFailure {
	if df == nil {
		return log.ViewFailure{PhaseID: phaseID, PhaseTitle: phaseTitle(phaseID), ExitCode: rc}
	}
	viewFailure := log.ViewFailure{
		PhaseID:     phaseID,
		PhaseTitle:  phaseTitle(phaseID),
		Operation:   df.Operation,
		Reason:      df.Reason,
		Code:        df.Code,
		Message:     df.Message,
		Status:      df.Status,
		Diagnostics: append([]string{}, df.Details...),
		NextStep:    df.NextStep,
		Action:      df.NextStep,
		Hints:       append([]string{}, df.Hints...),
		Context:     append([]string{}, df.Context...),
		ExitCode:    df.ExitCode,
		Elapsed:     df.Elapsed,
	}
	if viewFailure.ExitCode == 0 {
		viewFailure.ExitCode = rc
	}
	if viewFailure.Reason == "" {
		viewFailure.Reason = "deployment failed"
	}
	causes := make([]log.ViewFailureCause, 0, len(df.Causes))
	retryRecommended := false
	for _, finding := range df.Causes {
		cause := viewFailureCause(finding)
		causes = append(causes, cause)
		if finding.RetryRecommended {
			retryRecommended = true
		}
	}
	if len(causes) == 0 {
		finding := failure.Analyze(failure.Cause{Code: df.Code, Message: df.Message, Status: df.Status})
		causes = append(causes, viewFailureCause(finding))
		retryRecommended = finding.RetryRecommended
	}
	viewFailure.Causes = causes
	primary := causes[0]
	viewFailure.Title = primary.Title
	viewFailure.Resource = primary.Resource
	viewFailure.ResourceType = primary.ResourceType
	viewFailure.Status = primary.Status
	viewFailure.Explanation = primary.Explanation
	viewFailure.Action = primary.Action
	if viewFailure.Action == "" {
		viewFailure.Action = df.NextStep
	}
	if retryRecommended {
		viewFailure.RetryCommand = o.retryCommand()
	}
	return viewFailure
}

// withDeploymentProgress attaches the View-backed deployment reporter for one
// deployment operation.
func (o *Options) withDeploymentProgress(phaseID, operationID string, fn func() int) int {
	if o.Sub == nil || o.view == nil {
		return fn()
	}
	previous := o.Sub.Progress
	o.Sub.Progress = &viewDeploymentReporter{opts: o, phaseID: phaseID, operationID: operationID}
	rc := fn()
	o.Sub.Progress = previous
	return rc
}

type viewDeploymentReporter struct {
	opts            *Options
	phaseID         string
	operationID     string
	deferFailure    bool
	pendingFailure  *log.ViewFailure
	pendingCanceled bool
}

func (r *viewDeploymentReporter) DeploymentProgress(ev deploy.DeploymentProgress) {
	v := r.opts.view
	if v == nil {
		return
	}
	for _, line := range ev.Verbose {
		v.AddVerboseContext(r.phaseID, line)
	}
	switch ev.Kind {
	case deploy.ProgressPreparing:
		if len(ev.Verbose) > 0 {
			v.SetOperationDetails(r.phaseID, "", r.operationID, ev.Verbose)
		}
		v.UpdateOperation(r.phaseID, "", r.operationID, ev.Stage)
	case deploy.ProgressSubmitting:
		v.UpdateOperation(r.phaseID, "", r.operationID, ev.Stage)
	case deploy.ProgressAccepted:
		stage := ev.Stage
		if stage == "" {
			stage = "Waiting for Azure deployment acceptance"
		}
		stage = withLastCheck(stage, ev.LastCheck)
		v.UpdateOperation(r.phaseID, "", r.operationID, stage)
		r.reconcileResources(ev)
		if ev.Heartbeat && !ev.StateChanged {
			v.WaitOperation(r.phaseID, r.operationID, true)
		}
	case deploy.ProgressStatus:
		stage := ev.Stage
		if stage == "" {
			stage = "Provisioning resources"
			if ev.State != "" {
				stage += " (Azure state: " + ev.State + ")"
			}
		}
		stage = withLastCheck(stage, ev.LastCheck)
		v.UpdateOperation(r.phaseID, "", r.operationID, stage)
		r.reconcileResources(ev)
		if ev.Heartbeat && !ev.StateChanged {
			v.WaitOperation(r.phaseID, r.operationID, true)
		}
	case deploy.ProgressWaiting:
		stage := ev.Stage
		if ev.State != "" && ev.Detail == "" {
			stage += " (state: " + ev.State + ")"
		}
		v.UpdateOperation(r.phaseID, "", r.operationID, stage)
		if ev.Heartbeat {
			v.WaitOperation(r.phaseID, r.operationID, true)
		}
	case deploy.ProgressTerminal:
		if ev.Failure != nil {
			failure := r.opts.viewFailureFromDeploy(r.phaseID, ev.Failure, ev.ExitCode)
			if r.deferFailure {
				r.pendingFailure = &failure
				r.pendingCanceled = ev.Outcome == "canceled"
				v.UpdateOperation(r.phaseID, "", r.operationID, "deployment attempt failed; checking retry eligibility")
				return
			}
			r.recordFailure(failure, ev.Outcome == "canceled")
			return
		}
		r.pendingFailure = nil
		detail := ""
		if ev.DryRun {
			detail = "dry-run"
		}
		v.SucceedOperation(r.phaseID, "", r.operationID, detail)
	}
}

func (r *viewDeploymentReporter) recordFailure(failure log.ViewFailure, canceled bool) {
	v := r.opts.view
	if v == nil {
		return
	}
	if canceled {
		v.CancelOperation(r.phaseID, "", r.operationID, failure.Reason)
	} else {
		v.FailOperation(r.phaseID, "", r.operationID, failure.Reason)
	}
	details := append([]string{}, failure.Context...)
	details = append(details, failure.Details...)
	v.SetOperationDetails(r.phaseID, "", r.operationID, details)
	v.FailPhase(r.phaseID, failure.Reason)
	v.SetFailure(failure)
}

func (r *viewDeploymentReporter) flushDeferredFailure() {
	if r.pendingFailure == nil {
		return
	}
	failure := *r.pendingFailure
	canceled := r.pendingCanceled
	r.pendingFailure = nil
	r.recordFailure(failure, canceled)
}

func (r *viewDeploymentReporter) reconcileResources(ev deploy.DeploymentProgress) {
	v := r.opts.view
	if v == nil {
		return
	}
	if !ev.OperationsAvailable {
		// Preserve previously observed resource operations; do not invent
		// completion states when Azure cannot provide an inventory.
		return
	}
	for _, resource := range ev.Operations {
		id := resourceOperationID(resource)
		if id == "" {
			continue
		}
		description := conciseResourceDescription(resource, ev.Deployment)
		state, known := azureResourceViewState(resource.State)
		current := v.OperationState(r.phaseID, id)
		if current == "" {
			if state == log.ViewPending || !known {
				v.AddOperation(r.phaseID, r.operationID, id, description)
			} else {
				v.DeclareOperation(r.phaseID, r.operationID, id, description)
			}
		}
		v.SetOperationDetails(r.phaseID, r.operationID, id, resourceOperationDetails(resource))
		detail := resourceOperationDetail(resource, state, known)
		switch {
		case operationTerminal(current):
			// Terminal observations are stable; retain completed/failed state.
		case state == log.ViewDone && known:
			v.SucceedOperation(r.phaseID, r.operationID, id, detail)
		case state == log.ViewFailed && known:
			v.FailOperation(r.phaseID, r.operationID, id, detail)
		case state == log.ViewCanceled && known:
			v.CancelOperation(r.phaseID, r.operationID, id, detail)
		case state == log.ViewRunning && known:
			if current == "" || current == log.ViewPending {
				v.StartOperation(r.phaseID, r.operationID, id, description)
			}
			if detail != "" {
				v.UpdateOperation(r.phaseID, r.operationID, id, detail)
			}
		case current == "":
			// Unknown/pending observation: keep pending without claiming success.
			v.UpdateOperation(r.phaseID, r.operationID, id, detail)
		}
	}
}

func withLastCheck(stage string, lastCheck time.Time) string {
	if lastCheck.IsZero() {
		return stage
	}
	return stage + "; last check: " + lastCheck.UTC().Format(time.RFC3339)
}

func operationTerminal(state log.ViewState) bool {
	switch state {
	case log.ViewDone, log.ViewSkipped, log.ViewWarning, log.ViewFailed, log.ViewCanceled:
		return true
	default:
		return false
	}
}

func resourceOperationID(resource deploy.ProgressResource) string {
	key := resource.ID
	if key == "" {
		key = resource.Type + "|" + resource.Name
	}
	if key == "" || key == "|" {
		return ""
	}
	return "az:" + key
}

func conciseResourceDescription(resource deploy.ProgressResource, deploymentName string) string {
	if resource.Type == "Microsoft.Resources/deployments" {
		name := resource.Name
		if deploymentName != "" {
			name = strings.TrimPrefix(name, deploymentName+"-")
		}
		if name == "" {
			name = "nested"
		}
		return "deployment: " + name
	}
	if resource.Name != "" {
		return resource.Name
	}
	if resource.Type != "" {
		parts := strings.Split(resource.Type, "/")
		return parts[len(parts)-1]
	}
	return "resource"
}

func resourceOperationDetails(resource deploy.ProgressResource) []string {
	var details []string
	if resource.Name != "" {
		details = append(details, "resource name: "+resource.Name)
	}
	if resource.Type != "" {
		details = append(details, "resource type: "+resource.Type)
	}
	if resource.ID != "" {
		details = append(details, "resource id: "+resource.ID)
	}
	if resource.State != "" || resource.Status != "" {
		details = append(details, fmt.Sprintf("azure state: %s; status: %s", orUnknown(resource.State), orUnknown(resource.Status)))
	}
	return details
}

func azureResourceViewState(state string) (log.ViewState, bool) {
	switch strings.ToLower(strings.TrimSpace(state)) {
	case "succeeded":
		return log.ViewDone, true
	case "failed":
		return log.ViewFailed, true
	case "canceled", "cancelled":
		return log.ViewCanceled, true
	case "running", "inprogress", "in progress", "updating", "creating", "accepting":
		return log.ViewRunning, true
	case "pending", "notstarted", "not started", "waiting", "accepted":
		return log.ViewPending, true
	case "":
		return log.ViewPending, false
	default:
		return log.ViewPending, false
	}
}

func resourceOperationDetail(resource deploy.ProgressResource, state log.ViewState, known bool) string {
	if !known {
		return "state: unknown"
	}
	switch state {
	case log.ViewDone, log.ViewPending:
		return ""
	case log.ViewFailed, log.ViewCanceled:
		return fmt.Sprintf("state: %s; status: %s", orUnknown(resource.State), orUnknown(resource.Status))
	case log.ViewRunning:
		return ""
	default:
		return ""
	}
}
