// Package deploy wraps `az deployment sub` and the lookup helpers shared by
// provisioning, publishing and teardown.
package deploy

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/failure"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	flagName                  = "--name"
	flagQuery                 = "--query"
	flagResourceGroup         = "--resource-group"
	flagSubscription          = "--subscription"
	currentSubscriptionLabel  = "(current)"
	provisioningStateProperty = "properties.provisioningState"
)

// Deployment runs Azure subscription deployments and related lookups.
type Deployment struct {
	Az             az.Runner
	Log            *log.Logger
	PollEvery      time.Duration
	Sleep          func(time.Duration)
	OutputAttempts int
	OutputDelay    time.Duration
	// Now supplies the current time; nil defaults to time.Now.
	Now func() time.Time
	// Timeout bounds deployment polling; zero defaults to 30 minutes.
	Timeout time.Duration
	// HeartbeatEvery bounds unchanged-state heartbeat output; zero derives
	// three poll intervals.
	HeartbeatEvery time.Duration
	// PollTicks optionally overrides the polling ticker (tests).
	PollTicks <-chan time.Time
	// SubscriptionID and Environment enrich safe deployment context lines.
	SubscriptionID string
	Environment    string
	// LastDiagnostic holds the parsed failure details of the latest failed run.
	LastDiagnostic *DeploymentDiagnostic
	// Progress receives structured progression events when non-nil.
	Progress ProgressReporter
	// LastOutput is the combined stdout/stderr of the most recent
	// deployment, used for what-if drift analysis.
	LastOutput string
	// Start launches the deployment process; tests inject a fake.
	Start StartProcess
	// Env holds extra environment variables for deployment commands.
	Env []string
}

// Process is a running deployment command.
type Process interface {
	Wait() error
	Output() (stdout, stderr string)
}

// StartProcess launches a command and returns its process handle.
type StartProcess func(ctx context.Context, cmd az.Command) (Process, error)

type osProcess struct {
	cmd    *exec.Cmd
	stdout bytes.Buffer
	stderr bytes.Buffer
}

func (p *osProcess) Wait() error { return p.cmd.Wait() }

func (p *osProcess) Output() (string, string) { return p.stdout.String(), p.stderr.String() }

func startOSProcess(ctx context.Context, cmd az.Command) (Process, error) {
	process := exec.CommandContext(ctx, cmd.Name, cmd.Args...)
	process.Dir = cmd.Dir
	process.Env = append(os.Environ(), cmd.Env...)
	handle := &osProcess{cmd: process}
	process.Stdout = &handle.stdout
	process.Stderr = &handle.stderr
	if err := process.Start(); err != nil {
		return nil, err
	}
	return handle, nil
}

func (d *Deployment) start(ctx context.Context, cmd az.Command) (Process, error) {
	if d.Start != nil {
		return d.Start(ctx, cmd)
	}
	return startOSProcess(ctx, cmd)
}

func (d *Deployment) ensureDefaults() {
	if d.Now == nil {
		d.Now = time.Now
	}
	if d.PollEvery <= 0 {
		d.PollEvery = 15 * time.Second
	}
	if d.Sleep == nil {
		d.Sleep = time.Sleep
	}
	if d.Timeout <= 0 {
		d.Timeout = 30 * time.Minute
	}
	if d.OutputAttempts <= 0 {
		d.OutputAttempts = 20
	}
	if d.OutputDelay <= 0 {
		d.OutputDelay = 10 * time.Second
	}
}

func (d *Deployment) now() time.Time {
	if d.Now != nil {
		return d.Now()
	}
	return time.Now()
}

// New builds a Deployment with production defaults.
func New(azRunner az.Runner, logger *log.Logger) *Deployment {
	return &Deployment{
		Az:             azRunner,
		Log:            logger,
		PollEvery:      15 * time.Second,
		Sleep:          time.Sleep,
		OutputAttempts: 20,
		OutputDelay:    10 * time.Second,
		Timeout:        30 * time.Minute,
		Now:            time.Now,
	}
}

type deploymentRun struct {
	cmd            az.Command
	scope          string
	action         string
	rgName         string
	deploymentName string
	subscription   string
	environment    string
	template       string
	start          time.Time
	accepted       bool
	state          string
	lastCheck      time.Time
	statusError    string
	operations     operationSummary
	lastHeartbeat  time.Time
	processErr     error
}

// Run executes a subscription deployment with heartbeats and returns its exit
// code. rgName must be the environment resource group (safety guard).
func (d *Deployment) Run(ctx context.Context, rgName, deploymentName string, azArgs ...string) int {
	d.ensureDefaults()
	if !strings.HasPrefix(rgName, "rg-") {
		d.Log.Error("Expected a resource group name (rg-...) as the first argument, got: " + rgName)
		d.Log.Error("The deployment name is the second argument: " + deploymentName)
		return 64
	}
	isWhatIf := containsWhatIf(azArgs)
	cmd := az.AZ(append([]string{"deployment", "sub"}, azArgs...)...).WithEnv(d.Env...)
	run := d.newDeploymentRun(cmd, rgName, deploymentName, azArgs, isWhatIf)
	d.LastDiagnostic = nil
	if d.Log.DryRun() {
		return d.runDryRun(ctx, cmd, run)
	}
	return d.runDeployment(ctx, cmd, run, azArgs, isWhatIf)
}

func (d *Deployment) runDryRun(ctx context.Context, cmd az.Command, run *deploymentRun) int {
	d.reportPreparing(run)
	if d.Progress != nil {
		d.emitProgress(run, DeploymentProgress{
			Kind: ProgressSubmitting, Stage: "Simulating deployment (dry-run)", DryRun: true,
			Elapsed: d.now().Sub(run.start),
		})
	}
	code := d.Az.Run(ctx, cmd).ExitCode
	elapsed := d.now().Sub(run.start)
	if code != 0 {
		message := fmt.Sprintf("Deployment %s failed in dry-run with exit code %d.", run.deploymentName, code)
		if d.Progress != nil {
			d.finishSimpleFailure(run, code, elapsed, "dry-run deployment command failed", "Fix the local configuration or mocked command failure, then retry.", message)
		} else {
			d.Log.Error(message)
		}
		return code
	}
	d.reportDryRunSuccess(run, elapsed)
	return code
}

func (d *Deployment) reportDryRunSuccess(run *deploymentRun, elapsed time.Duration) {
	elapsedLabel := formatDeploymentElapsed(elapsed)
	message := fmt.Sprintf("Deployment %s: succeeded (dry-run; elapsed: %s).", run.deploymentName, elapsedLabel)
	if d.Progress != nil {
		d.emitProgress(run, DeploymentProgress{
			Kind: ProgressTerminal, Stage: "Deployment succeeded (dry-run)", Outcome: "succeeded", ExitCode: 0,
			Elapsed: elapsed, DryRun: true, State: "Succeeded",
			Verbose: []string{fmt.Sprintf("deployment %s succeeded in dry-run (elapsed %s)", run.deploymentName, elapsedLabel)},
		})
		d.Log.Record("progress", message)
		return
	}
	d.Log.Success(message)
}

func (d *Deployment) runDeployment(ctx context.Context, cmd az.Command, run *deploymentRun, azArgs []string, isWhatIf bool) int {
	d.reportPreparing(run)
	d.Log.TraceCommand(cmd.Name, cmd.Args)
	runCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	process, err := d.start(runCtx, cmd)
	if err != nil {
		d.reportStartFailure(cmd, run, err)
		return 127
	}
	run.action = actionFromArgs(azArgs)
	d.reportSubmitted(run, isWhatIf)
	done := make(chan error, 1)
	go func() { done <- process.Wait() }()
	return d.poll(runCtx, cancel, process, done, run, isWhatIf)
}

func (d *Deployment) reportStartFailure(cmd az.Command, run *deploymentRun, err error) {
	if d.Progress != nil {
		d.finishSimpleFailure(run, 127, d.now().Sub(run.start), "could not start deployment command", "Verify the Azure CLI is installed and run `az login`, then retry.", "Could not start "+cmd.String()+": "+err.Error())
		return
	}
	d.Log.Error("Could not start " + cmd.String() + ": " + err.Error())
	d.reportUnavailableLog()
}

func (d *Deployment) reportSubmitted(run *deploymentRun, isWhatIf bool) {
	if d.Progress != nil {
		d.emitProgress(run, DeploymentProgress{
			Kind: ProgressSubmitting, Stage: "Submitting deployment request", Elapsed: d.now().Sub(run.start),
		})
		if isWhatIf {
			d.Log.Record("progress", "What-if submitted; no resources are created, so reporting elapsed time only.")
		}
		return
	}
	d.Log.Info(fmt.Sprintf("Deployment %s: submitting.", run.deploymentName))
	if isWhatIf {
		d.Log.Info("What-if submitted; no resources are created, so reporting elapsed time only.")
	}
}

func (d *Deployment) newDeploymentRun(cmd az.Command, rgName, deploymentName string, azArgs []string, isWhatIf bool) *deploymentRun {
	scope := "sub"
	action := actionFromArgs(azArgs)
	if len(cmd.Args) > 1 && cmd.Args[1] == "group" {
		scope = "group"
	}
	if flagValueIn(azArgs, flagResourceGroup) != "" && scope == "sub" {
		scope = "group"
	}
	subscription := d.SubscriptionID
	if subscription == "" {
		subscription = flagValueIn(azArgs, flagSubscription)
	}
	if subscription == "" {
		subscription = os.Getenv("AZURE_SUBSCRIPTION_ID")
	}
	if subscription == "" {
		subscription = currentSubscriptionLabel
	}
	environment := d.Environment
	template := filepath.Base(flagValueIn(azArgs, "--template-file"))
	if template == "." || template == "" {
		template = "(inline/unknown)"
	}
	if isWhatIf {
		action = "what-if"
	}
	return &deploymentRun{
		cmd:            cmd,
		scope:          scope,
		action:         action,
		rgName:         rgName,
		deploymentName: deploymentName,
		subscription:   subscription,
		environment:    environment,
		template:       template,
		start:          d.now(),
	}
}

func actionFromArgs(args []string) string {
	if len(args) > 0 && args[0] != "" && !strings.HasPrefix(args[0], "-") {
		return args[0]
	}
	return "create"
}

func flagValueIn(args []string, flag string) string {
	for i, arg := range args {
		if arg == flag && i+1 < len(args) {
			return args[i+1]
		}
		if strings.HasPrefix(arg, flag+"=") {
			return strings.TrimPrefix(arg, flag+"=")
		}
	}
	return ""
}

func (d *Deployment) reportPreparing(run *deploymentRun) {
	scopeLine := fmt.Sprintf("scope: %s deployment; subscription: %s; resource group: %s", run.scope, run.subscription, run.rgName)
	if run.environment != "" {
		scopeLine += "; environment: " + run.environment
	}
	scopeLine += "; template: " + run.template + "; action: " + run.action
	message := fmt.Sprintf("Deployment %s: preparing/validating (%s).", run.deploymentName, scopeLine)
	if d.Progress != nil {
		d.emitProgress(run, DeploymentProgress{
			Kind: ProgressPreparing, Stage: "Preparing/validating template " + run.template,
			Elapsed: d.now().Sub(run.start),
			Verbose: []string{
				fmt.Sprintf("deployment %s (scope: %s, action: %s, template: %s)", run.deploymentName, run.scope, run.action, run.template),
				fmt.Sprintf("subscription %s; resource group %s; environment %s", run.subscription, run.rgName, orUnknown(run.environment)),
			},
		})
		d.Log.Record("progress", message)
		return
	}
	d.Log.Info(message)
}

func (d *Deployment) reportUnavailableLog() {
	if path := d.Log.RunLogPath(); path != "" {
		d.Log.Info("Full log: " + path)
		return
	}
	d.Log.Warn("Full log: unavailable (run logging was not initialized)")
}

func (d *Deployment) reportUnavailableDetails(run *deploymentRun) {
	d.Log.Warn(fmt.Sprintf("Deployment %s: resource operation details unavailable or stale (deployment result unchanged).", run.deploymentName))
}

func containsWhatIf(args []string) bool {
	for _, arg := range args {
		if arg == "what-if" || strings.HasSuffix(arg, ":what-if") {
			return true
		}
	}
	return false
}

func (d *Deployment) poll(ctx context.Context, cancel context.CancelFunc, process Process, done <-chan error, run *deploymentRun, isWhatIf bool) int {
	var ticks <-chan time.Time
	if d.PollTicks != nil {
		ticks = d.PollTicks
	} else {
		ticker := time.NewTicker(d.PollEvery)
		defer ticker.Stop()
		ticks = ticker.C
	}
	for {
		select {
		case err := <-done:
			return d.finish(ctx, process, err, run)
		case <-ticks:
			now := d.now()
			if d.timeoutDue(run, now) {
				return d.handleTimeout(run, cancel, now)
			}
			d.tick(ctx, run, isWhatIf)
		case <-ctx.Done():
			cancel()
			return d.handleCanceled(run)
		}
	}
}

func (d *Deployment) timeoutDue(run *deploymentRun, now time.Time) bool {
	return d.Timeout > 0 && now.Sub(run.start) >= d.Timeout
}

func (d *Deployment) handleTimeout(run *deploymentRun, cancel context.CancelFunc, now time.Time) int {
	cancel()
	elapsedDuration := now.Sub(run.start)
	message := fmt.Sprintf(
		"Deployment %s: timed out after %s (state: %s; last check: %s); no automatic retry was attempted.",
		run.deploymentName, formatDeploymentElapsed(elapsedDuration), orUnknown(run.state), formatLastCheck(run.lastCheck),
	)
	if d.Progress == nil {
		d.Log.Error(message)
		d.reportUnavailableLog()
		return 124
	}
	next := "inspect local configuration, then retry; the deployment request was not accepted before timeout."
	if run.accepted {
		next = "inspect the deployment state with the read-only command below and the full run log; no automatic retry was attempted."
	}
	failure := d.newTerminalFailure(run, 124, elapsedDuration, "deployment timed out", next, message)
	d.emitTerminalProgress(run, "timed_out", "Deployment timed out", 124, elapsedDuration, failure)
	d.recordFailure(failure)
	return 124
}

func (d *Deployment) handleCanceled(run *deploymentRun) int {
	elapsedDuration := d.now().Sub(run.start)
	message := fmt.Sprintf(
		"Deployment %s: canceled after %s (state: %s); no automatic retry was attempted.",
		run.deploymentName, formatDeploymentElapsed(elapsedDuration), orUnknown(run.state),
	)
	if d.Progress == nil {
		d.Log.Error(message)
		d.reportUnavailableLog()
		return 130
	}
	failure := d.newTerminalFailure(run, 130, elapsedDuration, "deployment canceled",
		"rerun the deployment only when ready; no automatic retry was attempted.", message)
	d.emitTerminalProgress(run, "canceled", "Deployment canceled", 130, elapsedDuration, failure)
	d.recordFailure(failure)
	return 130
}

func (d *Deployment) takeHeartbeat(run *deploymentRun, now time.Time) bool {
	interval := d.HeartbeatEvery
	if interval <= 0 {
		interval = 3 * d.PollEvery
	}
	if run.lastHeartbeat.IsZero() || now.Sub(run.lastHeartbeat) >= interval {
		run.lastHeartbeat = now
		return true
	}
	return false
}

func (d *Deployment) tick(ctx context.Context, run *deploymentRun, isWhatIf bool) {
	now := d.now()
	elapsedDuration := now.Sub(run.start)
	elapsed := formatDeploymentElapsed(elapsedDuration)
	due := d.takeHeartbeat(run, now)
	if isWhatIf {
		d.tickWhatIf(run, now, elapsedDuration, elapsed, due)
		return
	}
	state, result, ok := d.queryDeploymentState(ctx, run)
	if !ok {
		d.tickStatusUnavailable(run, result, now, elapsedDuration, elapsed, due)
		return
	}
	d.tickStatusAvailable(ctx, run, state, now, elapsedDuration, elapsed, due)
}

func (d *Deployment) tickWhatIf(run *deploymentRun, now time.Time, elapsedDuration time.Duration, elapsed string, due bool) {
	if d.Progress != nil {
		d.emitProgress(run, DeploymentProgress{
			Kind: ProgressWaiting, Stage: "What-if analysis in progress",
			Elapsed: elapsedDuration, LastCheck: now, Heartbeat: due, State: "Submitting",
		})
		return
	}
	if due {
		d.Log.Info(fmt.Sprintf("  still running after ~%s (what-if analysis in progress).", elapsed))
	}
}

func (d *Deployment) tickStatusUnavailable(run *deploymentRun, result az.Result, now time.Time, elapsedDuration time.Duration, elapsed string, due bool) {
	if !run.accepted {
		d.waitingForAcceptance(run, now, elapsedDuration, elapsed, due)
		return
	}
	newError := firstNonEmpty(trimmed(result.Stderr), trimmed(result.Stdout), fmt.Sprintf("exit %d", result.ExitCode))
	isNewError := run.statusError != newError
	run.statusError = newError
	d.reportStatusCheckFailure(run, now, elapsedDuration, elapsed, due || isNewError, isNewError)
}

func (d *Deployment) waitingForAcceptance(run *deploymentRun, now time.Time, elapsedDuration time.Duration, elapsed string, due bool) {
	if d.Progress != nil {
		d.emitProgress(run, DeploymentProgress{
			Kind: ProgressWaiting, Stage: "Waiting for Azure to accept deployment",
			Elapsed: elapsedDuration, LastCheck: now, Heartbeat: due,
		})
		return
	}
	if due {
		d.Log.Info(fmt.Sprintf(
			"  still running after ~%s (deployment %s not yet observed as accepted; last check: %s).",
			elapsed, run.deploymentName, formatLastCheck(now),
		))
	}
}

func (d *Deployment) reportStatusCheckFailure(run *deploymentRun, now time.Time, elapsedDuration time.Duration, elapsed string, heartbeat, isNewError bool) {
	if d.Progress != nil {
		d.emitProgress(run, DeploymentProgress{
			Kind: ProgressWaiting, Stage: "Waiting for Azure status; keeping last known state",
			Detail: log.Redact(run.statusError), State: run.state, Accepted: true,
			Elapsed: elapsedDuration, LastCheck: run.lastCheck, Heartbeat: heartbeat,
			OperationsAvailable: run.operations.Available,
			Verbose:             []string{"status check failed: " + log.Redact(run.statusError)},
		})
		return
	}
	if heartbeat || isNewError {
		d.Log.Warn(fmt.Sprintf(
			"  still running after ~%s (deployment state: %s; status check failed: %s; details may be stale; deployment result is unchanged).",
			elapsed, orUnknown(run.state), log.Redact(run.statusError),
		))
	}
}

func (d *Deployment) tickStatusAvailable(ctx context.Context, run *deploymentRun, state string, now time.Time, elapsedDuration time.Duration, elapsed string, due bool) {
	run.statusError = ""
	run.lastCheck = now
	stateChanged := state != run.state
	run.state = state
	ops := d.queryOperations(ctx, run)
	run.operations = ops
	if !run.accepted {
		run.accepted = true
		d.reportAcceptedState(run, state, now, elapsed, due, stateChanged, ops)
		return
	}
	if d.Progress != nil {
		d.emitStatusProgress(run, state, now, elapsed, due, stateChanged, ops)
		return
	}
	d.reportStatusLog(run, state, elapsed, due, stateChanged, ops)
}

func (d *Deployment) reportAcceptedState(run *deploymentRun, state string, now time.Time, elapsed string, due, stateChanged bool, ops operationSummary) {
	elapsedDuration := now.Sub(run.start)
	if d.Progress != nil {
		event := DeploymentProgress{
			Kind: ProgressAccepted, Stage: "Waiting for Azure deployment acceptance (Azure state: " + state + ")",
			State: state, Accepted: true, Elapsed: elapsedDuration, LastCheck: now,
			Heartbeat: due, StateChanged: stateChanged,
			Verbose: []string{fmt.Sprintf(
				"deployment %s accepted; Azure state %s; last check %s; %s",
				run.deploymentName, state, formatLastCheck(now), ops.describe(),
			)},
		}
		applyOperationProgress(&event, ops)
		d.emitProgress(run, event)
		return
	}
	d.Log.Info(fmt.Sprintf(
		"Deployment %s: accepted/waiting (still running after ~%s; state: %s; elapsed: %s; last check: %s; %s).",
		run.deploymentName, elapsed, state, elapsed, formatLastCheck(now), ops.describe(),
	))
	if ops.Available {
		d.logOperationDetails(ops)
	}
}

func (d *Deployment) emitStatusProgress(run *deploymentRun, state string, now time.Time, elapsed string, due, stateChanged bool, ops operationSummary) {
	elapsedDuration := now.Sub(run.start)
	event := DeploymentProgress{
		Kind: ProgressStatus, Stage: statusProgressStage(state), State: state, Accepted: true,
		Elapsed: elapsedDuration, LastCheck: now, Heartbeat: due, StateChanged: stateChanged,
	}
	applyOperationProgress(&event, ops)
	verbose := []string{fmt.Sprintf(
		"deployment %s state %s; last check %s; elapsed %s",
		run.deploymentName, state, formatLastCheck(now), elapsed,
	)}
	event.Verbose = append(verbose, d.verboseOperationLines(ops)...)
	d.emitProgress(run, event)
}

func statusProgressStage(state string) string {
	switch state {
	case "Succeeded":
		return "Azure state Succeeded; waiting for command exit"
	case "Failed":
		return "Azure state Failed; collecting diagnostics"
	case "Canceled":
		return "Azure state Canceled; collecting diagnostics"
	default:
		return "Provisioning resources (Azure state: " + state + ")"
	}
}

func (d *Deployment) reportStatusLog(run *deploymentRun, state, elapsed string, due, stateChanged bool, ops operationSummary) {
	if !stateChanged && !due {
		return
	}
	unchanged := ""
	if !stateChanged {
		unchanged = "; state unchanged"
	}
	d.Log.Info(fmt.Sprintf(
		"  still running after ~%s (deployment state: %s; phase: %s%s; elapsed: %s; last check: %s; %s).",
		elapsed, state, "resource provisioning", unchanged, elapsed, formatLastCheck(run.lastCheck), ops.describe(),
	))
	if stateChanged && ops.Available {
		d.logOperationDetails(ops)
	}
}

func (d *Deployment) verboseOperationLines(ops operationSummary) []string {
	if !ops.Available {
		if ops.Error != "" {
			return []string{"resource operations unavailable: " + ops.Error}
		}
		return []string{"resource operations unavailable"}
	}
	if ops.Total == 0 {
		return []string{"resource inventory incomplete (no operations reported)"}
	}
	var lines []string
	for _, op := range ops.Operations {
		label := op.ResourceName
		if op.ResourceType != "" {
			label += " (" + op.ResourceType + ")"
		}
		lines = append(lines, fmt.Sprintf("%s — %s/%s", label, orUnknown(op.State), orUnknown(op.Status)))
	}
	return lines
}

func (d *Deployment) queryDeploymentState(ctx context.Context, run *deploymentRun) (string, az.Result, bool) {
	result := d.Az.Capture(ctx, d.showCommand(run, provisioningStateProperty, "tsv"), false)
	state := strings.TrimSpace(result.Stdout)
	if result.ExitCode != 0 || state == "" {
		return "", result, false
	}
	return state, result, true
}

func (d *Deployment) showCommand(run *deploymentRun, query, output string) az.Command {
	if run.scope == "group" {
		args := []string{"deployment", "group", "show", flagResourceGroup, run.rgName, flagName, run.deploymentName}
		if run.subscription != "" && run.subscription != currentSubscriptionLabel {
			args = append(args, flagSubscription, run.subscription)
		}
		args = append(args, flagQuery, query, "-o", output)
		return az.AZ(args...)
	}
	args := []string{"deployment", "sub", "show", flagName, run.deploymentName}
	if run.subscription != "" && run.subscription != currentSubscriptionLabel {
		args = append(args, flagSubscription, run.subscription)
	}
	args = append(args, flagQuery, query, "-o", output)
	return az.AZ(args...)
}

func (d *Deployment) operationListCommand(run *deploymentRun) az.Command {
	const query = "[].{id:properties.targetResource.id,resource:properties.targetResource.resourceName,type:properties.targetResource.resourceType,state:properties.provisioningState,status:properties.statusCode}"
	if run.scope == "group" {
		args := []string{"deployment", "operation", "group", "list", flagResourceGroup, run.rgName, flagName, run.deploymentName}
		if run.subscription != "" && run.subscription != currentSubscriptionLabel {
			args = append(args, flagSubscription, run.subscription)
		}
		args = append(args, flagQuery, query, "-o", "json")
		return az.AZ(args...)
	}
	args := []string{"deployment", "operation", "sub", "list", flagName, run.deploymentName}
	if run.subscription != "" && run.subscription != currentSubscriptionLabel {
		args = append(args, flagSubscription, run.subscription)
	}
	args = append(args, flagQuery, query, "-o", "json")
	return az.AZ(args...)
}

func (d *Deployment) finish(ctx context.Context, process Process, err error, run *deploymentRun) int {
	stdout, stderr := process.Output()
	d.LastOutput = stdout + "\n" + stderr
	d.flushOutput(stdout, stderr)
	code := exitCode(err)
	elapsedDuration := d.now().Sub(run.start)
	elapsed := formatDeploymentElapsed(elapsedDuration)
	if code == 0 && (run.state == "Failed" || run.state == "Canceled") {
		code = 1
	}
	if code == 0 {
		state := orUnknown(run.state)
		if run.state == "" {
			state = "Succeeded"
		}
		message := fmt.Sprintf(
			"Deployment %s: succeeded (state: %s; exit code: 0; elapsed: %s; scope: %s; subscription: %s; resource group: %s).",
			run.deploymentName, state, elapsed, run.scope, run.subscription, run.rgName,
		)
		if d.Progress != nil {
			d.emitTerminalProgress(run, "succeeded", "Deployment succeeded", 0, elapsedDuration, nil)
			d.Log.Record("progress", message)
		} else {
			d.Log.Success(message)
		}
		return 0
	}
	combined := stdout + "\n" + stderr
	diag := ParseDeploymentDiagnostic(combined, code)
	if run.accepted {
		d.enrichAcceptedFailure(ctx, run, diag)
	}
	d.LastDiagnostic = diag
	fail := d.buildFailure(run, diag, code, elapsedDuration)
	if d.Progress != nil {
		d.emitTerminalProgress(run, "failed", "Deployment failed", code, elapsedDuration, fail)
	}
	d.recordFailure(fail)
	if d.Progress == nil {
		d.reportFailure(run, fail, code, elapsed)
	}
	return code
}

func (d *Deployment) enrichAcceptedFailure(ctx context.Context, run *deploymentRun, diag *DeploymentDiagnostic) {
	if run.scope == "sub" || run.scope == "group" {
		result := d.Az.Capture(ctx, d.showCommand(run, "properties.error", "json"), false)
		if result.ExitCode == 0 {
			for _, object := range extractJSONObjects(result.Stdout) {
				parseObjectErrors(object, &diag.Errors, 0)
			}
			diag.Errors = dedupeARMErrors(diag.Errors)
		} else {
			diag.Notes = append(diag.Notes, "Deployment error details unavailable or stale (status query failed); original deployment error retained.")
		}
	}
	ops := d.queryOperations(ctx, run)
	run.operations = ops
	if !ops.Available {
		diag.Notes = append(diag.Notes, "Resource operation details unavailable (permission or query failure); deployment result unchanged.")
	} else if ops.Total == 0 {
		diag.Notes = append(diag.Notes, "Resource operation inventory incomplete (no operations reported).")
	}
	for _, op := range ops.FailedOps {
		diag.Notes = append(diag.Notes, fmt.Sprintf(
			"Failed resource: %s%s (state: %s; status: %s)",
			op.ResourceName, resourceTypeSuffix(op.ResourceType), orUnknown(op.State), orUnknown(op.Status),
		))
	}
}

func (d *Deployment) reportFailure(run *deploymentRun, fail *DeploymentFailure, code int, elapsed string) {
	if fail == nil || len(fail.Causes) == 0 {
		d.Log.Error(fmt.Sprintf("Deployment %s failed (exit code: %d; elapsed: %s).", run.deploymentName, code, elapsed))
		d.Log.Warn("  Root cause: could not be determined from Azure's response.")
	} else {
		for i, cause := range fail.Causes {
			d.reportFailureCause(run, cause, i)
		}
	}
	if d.Log.Verbose() {
		d.reportFailureVerbose(run, fail, elapsed)
	}
	d.reportFailureLog(code)
}

func (d *Deployment) reportFailureCause(run *deploymentRun, cause failure.Finding, index int) {
	if index == 0 {
		d.Log.Error(fmt.Sprintf("Deployment %s failed: %s", run.deploymentName, cause.Title))
	} else {
		d.Log.Error(fmt.Sprintf("Deployment %s also failed: %s", run.deploymentName, cause.Title))
	}
	if resource := failureResource(cause); resource != "" {
		d.Log.Info("  Resource: " + resource)
	}
	if path := failureTemplatePath(cause); path != "" {
		d.Log.Info("  Template path: " + path)
	}
	if line := failureCodeStatus(cause); line != "" {
		d.Log.Info("  " + line)
	}
	if cause.Explanation != "" {
		d.Log.Info("  " + cause.Explanation)
	}
	if cause.Action != "" {
		d.Log.Warn("  Recommended action: " + cause.Action)
	}
}

func failureResource(cause failure.Finding) string {
	if cause.Resource != "" {
		return cause.Resource
	}
	return cause.ResourceType
}

func failureTemplatePath(cause failure.Finding) string {
	if cause.Path == "" && cause.Line == 0 && cause.Column == 0 {
		return ""
	}
	path := cause.Path
	if path == "" {
		path = "<template>"
	}
	if cause.Line > 0 || cause.Column > 0 {
		path += fmt.Sprintf(" (line %d, column %d)", cause.Line, cause.Column)
	}
	return path
}

func failureCodeStatus(cause failure.Finding) string {
	line := ""
	if cause.Code != "" {
		line = "Code: " + cause.Code
	}
	if cause.Status != "" {
		if line != "" {
			line += "  "
		}
		line += "Status: " + cause.Status
	}
	return line
}

func (d *Deployment) reportFailureVerbose(run *deploymentRun, fail *DeploymentFailure, elapsed string) {
	d.Log.Info("  Deployment: " + fmt.Sprintf("%s (%s deployment; subscription: %s; resource group: %s; template: %s; action: %s; elapsed: %s)",
		run.deploymentName, run.scope, run.subscription, run.rgName, run.template, run.action, elapsed))
	if fail == nil {
		return
	}
	for _, line := range fail.Details {
		d.Log.Error("  " + line)
	}
	for _, hint := range fail.Hints {
		d.Log.Info("  Investigate: " + hint)
	}
}

func (d *Deployment) reportFailureLog(code int) {
	if path := d.Log.ConciseRunLogPath(); path != "" {
		d.Log.Info("  Log: " + path)
	} else {
		d.Log.Warn("  Log: unavailable (run logging was not initialized)")
	}
	d.Log.Info(fmt.Sprintf("  Exit code: %d", code))
}

func (d *Deployment) nextStep(run *deploymentRun, diag *DeploymentDiagnostic) string {
	primary := diag.Primary()
	reason := strings.ToLower(diag.FailureReason())
	switch {
	case !run.accepted && strings.Contains(reason, "template validation failed"):
		return "inspect the required resource-group name and template parameter mapping, then fix the template/configuration and retry."
	case !run.accepted:
		return "fix the local configuration or template error shown above, then re-run the deployment; no deployment was accepted."
	case strings.Contains(reason, "timed out"):
		return "inspect the deployment state with the read-only command below and the full run log; no automatic retry was attempted."
	case primary != nil && strings.Contains(primary.Code, "InvalidTemplate"):
		return "inspect the template and required parameter mapping shown above, then retry the deployment."
	default:
		return "inspect the deployment and resource operation details below and the full run log, fix the root cause, then retry manually."
	}
}

func (d *Deployment) investigationHints(run *deploymentRun) []string {
	if !run.accepted {
		return nil
	}
	var hints []string
	var showArgs []string
	if run.scope == "group" {
		showArgs = []string{"az", "deployment", "group", "show", flagResourceGroup, run.rgName, flagName, run.deploymentName}
	} else {
		showArgs = []string{"az", "deployment", "sub", "show", flagName, run.deploymentName}
	}
	if run.subscription != "" && run.subscription != currentSubscriptionLabel {
		showArgs = append(showArgs, flagSubscription, run.subscription)
	}
	showArgs = append(showArgs, flagQuery, provisioningStateProperty)
	hints = append(hints, log.FormatCommand(showArgs))

	var opArgs []string
	if run.scope == "group" {
		opArgs = []string{"az", "deployment", "operation", "group", "list", flagResourceGroup, run.rgName, flagName, run.deploymentName}
	} else {
		opArgs = []string{"az", "deployment", "operation", "sub", "list", flagName, run.deploymentName}
	}
	if run.subscription != "" && run.subscription != currentSubscriptionLabel {
		opArgs = append(opArgs, flagSubscription, run.subscription)
	}
	opArgs = append(opArgs, flagQuery, "[].{resource:properties.targetResource.resourceName,type:properties.targetResource.resourceType,state:properties.provisioningState,status:properties.statusCode}", "-o", "json")
	hints = append(hints, log.FormatCommand(opArgs))
	return hints
}

func (d *Deployment) queryOperations(ctx context.Context, run *deploymentRun) operationSummary {
	result := d.Az.Capture(ctx, d.operationListCommand(run), false)
	if result.ExitCode != 0 {
		reason := firstNonEmpty(trimmed(result.Stderr), trimmed(result.Stdout), fmt.Sprintf("exit %d", result.ExitCode))
		return operationSummary{Available: false, Error: log.Redact(sanitizeSingleLine(reason))}
	}
	raw := strings.TrimSpace(result.Stdout)
	if raw == "" {
		return operationSummary{Available: false, Error: "empty operation inventory"}
	}
	var entries []struct {
		ID       string `json:"id"`
		Resource string `json:"resource"`
		Type     string `json:"type"`
		State    string `json:"state"`
		Status   string `json:"status"`
	}
	if err := json.Unmarshal([]byte(raw), &entries); err != nil {
		return operationSummary{Available: false, Error: "invalid operation inventory response"}
	}
	summary := operationSummary{Available: true, Total: len(entries)}
	for _, entry := range entries {
		op := ResourceOperation{
			ID:           log.Redact(entry.ID),
			ResourceName: log.Redact(entry.Resource),
			ResourceType: log.Redact(entry.Type),
			State:        entry.State,
			Status:       entry.Status,
		}
		summary.Operations = append(summary.Operations, op)
		switch strings.ToLower(strings.TrimSpace(entry.State)) {
		case "succeeded":
			summary.Succeeded++
		case "running", "inprogress", "in progress", "updating", "creating", "accepting":
			summary.Running++
			summary.ActiveOps = append(summary.ActiveOps, op)
		case "failed", "canceled", "cancelled":
			summary.Failed++
			summary.FailedOps = append(summary.FailedOps, op)
		case "pending", "notstarted", "not started", "waiting", "accepted":
			summary.Pending++
		default:
			summary.Unknown++
		}
	}
	return summary
}

func (d *Deployment) logOperationDetails(ops operationSummary) {
	if !ops.Available {
		return
	}
	shown := 0
	for _, op := range append(append([]ResourceOperation{}, ops.ActiveOps...), ops.FailedOps...) {
		if shown >= 3 {
			break
		}
		d.Log.Info(fmt.Sprintf(
			"  Resource operation: %s%s — state: %s; status: %s",
			op.ResourceName, resourceTypeSuffix(op.ResourceType), orUnknown(op.State), orUnknown(op.Status),
		))
		shown++
	}
	if ops.Total > shown {
		d.Log.Info(fmt.Sprintf("  … %d additional resource operation(s) not shown.", ops.Total-shown))
	}
}

type ResourceOperation struct {
	ID           string
	ResourceName string
	ResourceType string
	State        string
	Status       string
}

type operationSummary struct {
	Available  bool
	Total      int
	Succeeded  int
	Running    int
	Failed     int
	Pending    int
	Unknown    int
	Error      string
	Operations []ResourceOperation
	ActiveOps  []ResourceOperation
	FailedOps  []ResourceOperation
}

func (s operationSummary) describe() string {
	if !s.Available {
		if s.Error != "" {
			return "resources: unavailable (" + s.Error + ")"
		}
		return "resources: unavailable"
	}
	if s.Total == 0 {
		return "resources: none reported yet (inventory incomplete)"
	}
	desc := fmt.Sprintf("resources: %d succeeded, %d running, %d failed, %d pending", s.Succeeded, s.Running, s.Failed, s.Pending)
	if s.Unknown > 0 {
		desc += fmt.Sprintf(", %d unknown", s.Unknown)
	}
	return desc
}

func resourceTypeSuffix(resourceType string) string {
	if resourceType == "" {
		return ""
	}
	return " (" + resourceType + ")"
}

func formatDeploymentElapsed(d time.Duration) string {
	if d < 0 {
		d = 0
	}
	if d < time.Second {
		return d.Round(time.Millisecond).String()
	}
	return d.Round(time.Second).String()
}

func formatLastCheck(t time.Time) string {
	if t.IsZero() {
		return "not yet checked"
	}
	return t.UTC().Format(time.RFC3339)
}

func trimmed(value string) string { return strings.TrimSpace(value) }

func orUnknown(value string) string {
	if strings.TrimSpace(value) == "" {
		return "unknown"
	}
	return value
}

func firstNonEmpty(values ...string) string {
	for _, value := range values {
		if strings.TrimSpace(value) != "" {
			return strings.TrimSpace(value)
		}
	}
	return ""
}

func sanitizeSingleLine(value string) string {
	value = strings.TrimSpace(value)
	if idx := strings.IndexAny(value, "\r\n"); idx >= 0 {
		value = value[:idx]
	}
	if len(value) > 200 {
		value = value[:200] + "…"
	}
	return value
}

func (d *Deployment) flushOutput(stdout, stderr string) {
	if stdout != "" {
		clean := log.Redact(stdout)
		d.Log.AppendRunLog("deployment stdout", clean)
		if d.Log.Verbose() && d.Progress == nil {
			d.Log.StreamData(clean)
		}
	}
	if stderr != "" {
		clean := log.Redact(stderr)
		d.Log.AppendRunLog("deployment stderr", clean)
		if d.Log.Verbose() && d.Progress == nil {
			d.Log.StreamOut(clean)
		}
	}
}

// FetchExistingOutputs reads outputs from an existing deployment without
// waiting for in-progress resources.
func (d *Deployment) FetchExistingOutputs(ctx context.Context, deploymentName, query string, expectedFields int, optionalFields ...int) (string, error) {
	if d.Log.DryRun() {
		return d.FetchOutputs(ctx, deploymentName, query, expectedFields, optionalFields...)
	}
	result := d.Az.Capture(ctx, az.AZ(
		"deployment", "sub", "show", flagName, deploymentName,
		flagQuery, query, "-o", "tsv",
	), false)
	out := normalizeOutput(result.Stdout)
	if OutputsReady(out, expectedFields, optionalFields...) {
		return out, nil
	}
	return "", fmt.Errorf("deployment outputs unavailable: %s", deploymentName)
}

// FetchOutputs polls a deployment until every expected TSV field is present.
func (d *Deployment) FetchOutputs(ctx context.Context, deploymentName, query string, expectedFields int, optionalFields ...int) (string, error) {
	if d.Log.DryRun() {
		fields := make([]string, expectedFields)
		for i := range fields {
			fields[i] = "mock"
		}
		return strings.Join(fields, "\t"), nil
	}
	// Allow Azure to settle before the first output query.
	d.Sleep(5 * time.Second)
	for attempt := 1; ; attempt++ {
		result := d.Az.Capture(ctx, az.AZ(
			"deployment", "sub", "show", flagName, deploymentName,
			flagQuery, query, "-o", "tsv",
		), true)
		out := normalizeOutput(result.Stdout)
		if OutputsReady(out, expectedFields, optionalFields...) {
			return out, nil
		}
		if attempt >= d.OutputAttempts {
			d.Log.Error("Deployment missing expected outputs: " + deploymentName)
			d.reportMissingOutputs(ctx, deploymentName)
			return "", fmt.Errorf("deployment outputs missing: %s", deploymentName)
		}
		d.Log.Warn(fmt.Sprintf(
			"Attempt %d/%d: outputs not yet available, retrying in %s...",
			attempt, d.OutputAttempts, d.OutputDelay,
		))
		d.Sleep(d.OutputDelay)
	}
}

// SubscriptionName resolves and caches the subscription display name.
func (d *Deployment) SubscriptionName(ctx context.Context, cfg config.Config, refresh bool) string {
	if name := os.Getenv("SUBSCRIPTION_NAME"); name != "" && !refresh {
		return name
	}
	path := cfg.SubscriptionNameCachePath()
	if !refresh {
		if data, err := os.ReadFile(path); err == nil {
			if name := strings.TrimSpace(string(data)); name != "" {
				return name
			}
		}
	}
	result := d.Az.Capture(ctx, az.AZ(
		"account", "show", flagSubscription, cfg.SubscriptionID, flagQuery, "name", "-o", "tsv",
	), true)
	name := strings.TrimSpace(result.Stdout)
	if name == "" {
		name = "(unknown)"
	}
	if !d.Log.DryRun() {
		if err := os.MkdirAll(filepath.Dir(path), 0o700); err == nil {
			_ = os.WriteFile(path, []byte(name), 0o644)
		}
	}
	return name
}

// GroupExists returns "true" or "false", erroring on an az failure or
// unexpected output.
func (d *Deployment) GroupExists(ctx context.Context, rg string) (string, error) {
	result := d.Az.Capture(ctx, az.AZ("group", "exists", flagName, rg, "-o", "tsv"), true)
	out := strings.TrimSpace(result.Stdout)
	if result.ExitCode != 0 {
		d.Log.Error("Could not check whether resource group " + rg + " exists (see above).")
		return "", result.Err(az.AZ("group", "exists", flagName, rg))
	}
	if out != "true" && out != "false" {
		d.Log.Error("Unexpected 'az group exists' output for " + rg + ": " + out)
		return "", fmt.Errorf("unexpected az group exists output for %s: %q", rg, out)
	}
	return out, nil
}

// VaultIsSoftDeleted reports whether the Key Vault is in the soft-deleted list.
func (d *Deployment) VaultIsSoftDeleted(ctx context.Context, vaultName string) bool {
	result := d.Az.Capture(ctx, az.AZ(
		"keyvault", "list-deleted", flagQuery, fmt.Sprintf("[?name=='%s'].name", vaultName), "-o", "tsv",
	), false)
	return strings.Contains(result.Stdout, vaultName)
}

// GroupProvisioningState returns the resource group state, or "absent".
func (d *Deployment) GroupProvisioningState(ctx context.Context, rg string) string {
	result := d.Az.Capture(ctx, az.AZ(
		"group", "show", flagName, rg, flagQuery, provisioningStateProperty, "-o", "tsv",
	), false)
	if result.ExitCode != 0 {
		return "absent"
	}
	if state := strings.TrimSpace(result.Stdout); state != "" {
		return state
	}
	return "absent"
}

func (d *Deployment) deploymentState(ctx context.Context, deploymentName string) string {
	result := d.Az.Capture(ctx, az.AZ(
		"deployment", "sub", "show", flagName, deploymentName,
		flagQuery, provisioningStateProperty, "-o", "tsv",
	), false)
	if state := strings.TrimSpace(result.Stdout); state != "" {
		return state
	}
	return "unknown"
}

func (d *Deployment) reportMissingOutputs(ctx context.Context, deploymentName string) {
	d.Az.Capture(ctx, az.AZ(
		"deployment", "sub", "show", flagName, deploymentName,
		flagQuery, "properties.outputs", "-o", "json",
	), false)
}

// OutputsReady validates a TSV output row. Indices listed in optionalFields may
// contain an empty value, while all other fields must be populated.
func OutputsReady(out string, expectedFields int, optionalFields ...int) bool {
	if out == "" {
		return false
	}
	fields := strings.Split(out, "\t")
	if len(fields) != expectedFields {
		return false
	}
	for i, field := range fields {
		if field == "" && !isOptionalOutputField(i, optionalFields) {
			return false
		}
	}
	return true
}

func isOptionalOutputField(index int, optionalFields []int) bool {
	for _, optional := range optionalFields {
		if optional == index {
			return true
		}
	}
	return false
}

func normalizeOutput(raw string) string {
	out := strings.ReplaceAll(raw, "\r", "")
	// Azure CLI prints each TSV query value on its own line. Remove only the
	// final line terminator so trailing empty outputs remain distinct fields.
	out = strings.TrimSuffix(out, "\n")
	return strings.ReplaceAll(out, "\n", "\t")
}

func exitCode(err error) int {
	if err == nil {
		return 0
	}
	var exitErr *exec.ExitError
	if errors.As(err, &exitErr) {
		return exitErr.ExitCode()
	}
	return 1
}

func elapsedLabel(seconds int) string {
	switch {
	case seconds < 60:
		return fmt.Sprintf("%ds", seconds)
	case seconds%60 == 0:
		return fmt.Sprintf("%dm", seconds/60)
	default:
		return fmt.Sprintf("%dm%ds", seconds/60, seconds%60)
	}
}

// IsTTY reports whether r is a terminal.
func IsTTY(r io.Reader) bool {
	file, ok := r.(*os.File)
	if !ok {
		return false
	}
	info, err := file.Stat()
	return err == nil && info.Mode()&os.ModeCharDevice != 0
}

// ConfirmDestructive asks before destructive changes unless yes, CI or a
// non-interactive stdin says otherwise.
func ConfirmDestructive(stdin io.Reader, yes bool) bool {
	if yes || os.Getenv("CI") == "true" || !IsTTY(stdin) {
		return true
	}
	fmt.Fprint(os.Stderr, "Proceed with destructive changes? [y/N] ")
	line, err := bufio.NewReader(stdin).ReadString('\n')
	return parseConfirmAnswer(line, err)
}

func parseConfirmAnswer(line string, err error) bool {
	if err != nil && line == "" {
		return false
	}
	answer := strings.ToLower(strings.TrimSpace(line))
	return answer == "y" || answer == "yes"
}
