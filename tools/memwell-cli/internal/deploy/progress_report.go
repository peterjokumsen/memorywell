package deploy

import (
	"fmt"
	"strings"
	"time"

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
	failure := &DeploymentFailure{
		Deployment:    run.deploymentName,
		Scope:         run.scope,
		Subscription:  run.subscription,
		ResourceGroup: run.rgName,
		Environment:   run.environment,
		Template:      run.template,
		Action:        run.action,
		Operation:     "Deploy " + run.template,
		Reason:        reason,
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
		Failure:  failure.copy(),
	})
	d.Log.Record("failure", fmt.Sprintf(
		"Deployment %s failed (exit code: %d; elapsed: %s; reason: %s): %s",
		run.deploymentName, code, formatDeploymentElapsed(elapsed), reason, log.Redact(detail),
	))
}

func (d *Deployment) newTerminalFailure(run *deploymentRun, code int, elapsed time.Duration, reason, nextStep, detail string) *DeploymentFailure {
	return &DeploymentFailure{
		Deployment:    run.deploymentName,
		Scope:         run.scope,
		Subscription:  run.subscription,
		ResourceGroup: run.rgName,
		Environment:   run.environment,
		Template:      run.template,
		Action:        run.action,
		Operation:     "Deploy " + run.template,
		Reason:        reason,
		Details:       []string{detail},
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
	failure := &DeploymentFailure{
		Deployment:    run.deploymentName,
		Scope:         run.scope,
		Subscription:  run.subscription,
		ResourceGroup: run.rgName,
		Environment:   run.environment,
		Template:      run.template,
		Action:        run.action,
		Operation:     "Deploy " + run.template,
		Reason:        "deployment failed",
		Details:       diag.Lines(),
		Context:       d.failureContext(run),
		ExitCode:      code,
		Elapsed:       elapsed,
		State:         run.state,
		Accepted:      run.accepted,
		LogPath:       d.Log.RunLogPath(),
	}
	if diag != nil {
		failure.Reason = diag.FailureReason()
		if primary := diag.Primary(); primary != nil {
			failure.Code = primary.Code
			failure.Message = primary.Message
		}
		failure.NextStep = d.nextStep(run, diag)
		failure.Hints = d.investigationHints(run)
	}
	return failure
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
