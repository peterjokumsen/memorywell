package deploy

import (
	"fmt"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/failure"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func (d *Deployment) emitProgress(run *deploymentRun, event DeploymentProgress) {
	if d.Progress == nil {
		return
	}
	if event.Deployment == "" {
		event.Deployment = run.deploymentName
	}
	if event.Scope == "" {
		event.Scope = run.scope
	}
	if event.Subscription == "" {
		event.Subscription = run.subscription
	}
	if event.ResourceGroup == "" {
		event.ResourceGroup = run.rgName
	}
	if event.Environment == "" {
		event.Environment = run.environment
	}
	if event.Template == "" {
		event.Template = run.template
	}
	if event.Action == "" {
		event.Action = run.action
	}
	for _, line := range event.Verbose {
		d.Log.Record("progress-detail", line)
	}
	d.recordProgressEvent(event)
	d.Progress.DeploymentProgress(event)
}

func (d *Deployment) finishSimpleFailure(run *deploymentRun, code int, elapsed time.Duration, reason, nextStep, detail string) {
	causes := []failure.Finding{simpleFinding(reason, detail, nextStep, failedOperationStatus(run))}
	fail := &DeploymentFailure{
		Deployment:    run.deploymentName,
		Scope:         run.scope,
		Subscription:  run.subscription,
		ResourceGroup: run.rgName,
		Environment:   run.environment,
		Template:      run.template,
		Action:        run.action,
		Operation:     deployOperationPrefix + run.template,
		Reason:        reason,
		Code:          causes[0].Code,
		Message:       causes[0].Message,
		Status:        causes[0].Status,
		Causes:        causes,
		Details:       []string{log.Redact(detail)},
		NextStep:      nextStep,
		Context:       d.failureContext(run),
		ExitCode:      code,
		Elapsed:       elapsed,
		State:         run.state,
		Accepted:      run.accepted,
		LogPath:       d.Log.RunLogPath(),
	}
	d.emitProgress(run, DeploymentProgress{
		Kind:     ProgressTerminal,
		Stage:    "Deployment failed — " + reason,
		Outcome:  "failed",
		ExitCode: code,
		Elapsed:  elapsed,
		State:    run.state,
		Accepted: run.accepted,
		Failure:  fail.copy(),
	})
	d.Log.Record("failure", fmt.Sprintf(
		"Deployment %s failed (exit code: %d; elapsed: %s; reason: %s): %s",
		run.deploymentName, code, formatDeploymentElapsed(elapsed), reason, log.Redact(detail),
	))
}

const deployOperationPrefix = "Deploy "

func (d *Deployment) newTerminalFailure(run *deploymentRun, code int, elapsed time.Duration, reason, nextStep, detail string) *DeploymentFailure {
	causes := []failure.Finding{simpleFinding(reason, detail, nextStep, failedOperationStatus(run))}
	return &DeploymentFailure{
		Deployment:    run.deploymentName,
		Scope:         run.scope,
		Subscription:  run.subscription,
		ResourceGroup: run.rgName,
		Environment:   run.environment,
		Template:      run.template,
		Action:        run.action,
		Operation:     deployOperationPrefix + run.template,
		Reason:        reason,
		Code:          causes[0].Code,
		Message:       causes[0].Message,
		Status:        causes[0].Status,
		Causes:        causes,
		Details:       []string{log.Redact(detail)},
		NextStep:      nextStep,
		Hints:         d.investigationHints(run),
		Context:       d.failureContext(run),
		ExitCode:      code,
		Elapsed:       elapsed,
		State:         run.state,
		Accepted:      run.accepted,
		LogPath:       d.Log.RunLogPath(),
	}
}

func (d *Deployment) buildFailure(run *deploymentRun, diag *DeploymentDiagnostic, code int, elapsed time.Duration) *DeploymentFailure {
	fail := &DeploymentFailure{
		Deployment:    run.deploymentName,
		Scope:         run.scope,
		Subscription:  run.subscription,
		ResourceGroup: run.rgName,
		Environment:   run.environment,
		Template:      run.template,
		Action:        run.action,
		Operation:     deployOperationPrefix + run.template,
		Reason:        defaultFailureReason,
		Context:       d.failureContext(run),
		ExitCode:      code,
		Elapsed:       elapsed,
		State:         run.state,
		Accepted:      run.accepted,
		LogPath:       d.Log.RunLogPath(),
	}
	if diag == nil {
		return fail
	}
	fail.Details = diag.Lines()
	fail.Reason = diag.FailureReason()
	fail.Causes = d.diagnosticCauses(run, diag)
	if len(fail.Causes) == 0 {
		fail.Causes = []failure.Finding{failure.Analyze(failure.Cause{})}
	}
	applyPrimaryFailureCause(fail, run, d)
	return fail
}

func (d *Deployment) diagnosticCauses(run *deploymentRun, diag *DeploymentDiagnostic) []failure.Finding {
	status, failedOp := diagnosticOperationContext(run)
	var causes []failure.Finding
	for _, root := range diag.RootErrors() {
		finding := failure.Analyze(failure.Cause{
			Code: root.Code, Message: root.Message, Resource: root.Resource,
			ResourceType: root.ResourceType, Status: root.Status,
			Path: root.Path, Line: root.Line, Column: root.Column,
		})
		if status != "" {
			finding.Status = status
		}
		applyFailedOperationResource(&finding, failedOp)
		causes = append(causes, finding)
	}
	return causes
}

func diagnosticOperationContext(run *deploymentRun) (string, *ResourceOperation) {
	status := failedOperationStatus(run)
	if len(run.operations.FailedOps) == 0 {
		return status, nil
	}
	return status, &run.operations.FailedOps[0]
}

func applyFailedOperationResource(finding *failure.Finding, failedOp *ResourceOperation) {
	if failedOp == nil || finding.Resource != "" {
		return
	}
	finding.Resource = failedOp.ResourceName
	if finding.ResourceType == "" {
		finding.ResourceType = failedOp.ResourceType
	}
}

func applyPrimaryFailureCause(fail *DeploymentFailure, run *deploymentRun, d *Deployment) {
	primary := fail.Causes[0]
	fail.Code = primary.Code
	fail.Message = primary.Message
	fail.Status = primary.Status
	fail.NextStep = primary.Action
	fail.Hints = d.investigationHints(run)
}

func simpleFinding(reason, detail, nextStep, status string) failure.Finding {
	text := strings.TrimSpace(detail)
	if text == "" {
		text = strings.TrimSpace(reason)
	}
	finding := failure.Analyze(failure.Cause{Message: text})
	if nextStep != "" {
		finding.Action = nextStep
	}
	if status != "" {
		finding.Status = status
	}
	return finding
}

func failedOperationStatus(run *deploymentRun) string {
	if run == nil {
		return ""
	}
	for _, op := range run.operations.FailedOps {
		if status := strings.TrimSpace(op.Status); status != "" {
			return status
		}
	}
	return ""
}

func (d *Deployment) failureContext(run *deploymentRun) []string {
	contextLines := []string{
		fmt.Sprintf("deployment: %s (%s deployment)", run.deploymentName, run.scope),
		fmt.Sprintf("subscription: %s", run.subscription),
		fmt.Sprintf("resource group: %s", run.rgName),
	}
	if run.environment != "" {
		contextLines = append(contextLines, "environment: "+run.environment)
	}
	contextLines = append(contextLines, fmt.Sprintf("template: %s; requested action: %s", run.template, run.action))
	state := orUnknown(run.state)
	accepted := "not accepted"
	if run.accepted {
		accepted = "accepted"
	}
	contextLines = append(contextLines, fmt.Sprintf("existing resource state: %s; deployment outcome: failed; request %s", state, accepted))
	return contextLines
}

func operationProgressResources(ops operationSummary) []ProgressResource {
	var resources []ProgressResource
	for _, op := range ops.Operations {
		resources = append(resources, ProgressResource{
			ID: op.ID, Name: op.ResourceName, Type: op.ResourceType, State: op.State, Status: op.Status,
		})
	}
	return resources
}

func applyOperationProgress(event *DeploymentProgress, ops operationSummary) {
	event.OperationsAvailable = ops.Available
	event.OperationsTotal = ops.Total
	event.OperationsSucceeded = ops.Succeeded
	event.OperationsRunning = ops.Running
	event.OperationsFailed = ops.Failed
	event.OperationsPending = ops.Pending
	event.OperationsUnknown = ops.Unknown
	event.OperationsUnavailableText = ops.Error
	event.Operations = operationProgressResources(ops)
}

func (d *Deployment) formatVerboseFailure(failure *DeploymentFailure) []string {
	if failure == nil {
		return nil
	}
	lines := []string{fmt.Sprintf(
		"deployment %s failed (exit code: %d; elapsed: %s; accepted: %t; state: %s)",
		failure.Deployment, failure.ExitCode, formatDeploymentElapsed(failure.Elapsed), failure.Accepted, orUnknown(failure.State),
	)}
	lines = append(lines, failure.Context...)
	if failure.Code != "" || failure.Message != "" {
		lines = append(lines, fmt.Sprintf("error: %s — %s", failure.Code, failure.Message))
	}
	for _, cause := range failure.Causes {
		lines = append(lines, fmt.Sprintf("root cause [%s]: %s — %s", cause.Category, cause.Title, cause.Action))
	}
	return lines
}

func (d *Deployment) recordFailure(failure *DeploymentFailure) {
	if failure == nil {
		return
	}
	var lines []string
	lines = append(lines, d.formatVerboseFailure(failure)...)
	lines = append(lines, failure.Details...)
	if failure.NextStep != "" {
		lines = append(lines, "next step: "+failure.NextStep)
	}
	for _, hint := range failure.Hints {
		lines = append(lines, "investigate: "+hint)
	}
	if failure.LogPath != "" {
		lines = append(lines, "full log: "+failure.LogPath)
	}
	d.Log.Record("failure", strings.Join(lines, "\n"))
}

func (d *Deployment) recordProgressEvent(event DeploymentProgress) {
	var parts []string
	if event.Stage != "" {
		parts = append(parts, event.Stage)
	}
	if event.State != "" {
		parts = append(parts, "state: "+event.State)
	}
	if event.Outcome != "" {
		parts = append(parts, "outcome: "+event.Outcome)
	}
	if len(parts) == 0 {
		return
	}
	line := fmt.Sprintf("deployment %s [%s] %s", event.Deployment, event.Kind, strings.Join(parts, "; "))
	d.Log.Record("progress", line)
}

func (d *Deployment) emitTerminalProgress(run *deploymentRun, outcome, stage string, exitCode int, elapsed time.Duration, failure *DeploymentFailure) {
	event := DeploymentProgress{
		Kind:     ProgressTerminal,
		Stage:    stage,
		Outcome:  outcome,
		ExitCode: exitCode,
		Elapsed:  elapsed,
		State:    run.state,
		Accepted: run.accepted,
		Failure:  failure.copy(),
		Verbose:  d.formatVerboseFailure(failure),
	}
	if failure == nil {
		event.Verbose = []string{fmt.Sprintf(
			"deployment %s %s (exit code: %d; elapsed: %s; state: %s; scope: %s; subscription: %s; resource group: %s; template: %s)",
			run.deploymentName, outcome, exitCode, formatDeploymentElapsed(elapsed), orUnknown(run.state), run.scope, run.subscription, run.rgName, run.template,
		)}
	}
	d.emitProgress(run, event)
}
