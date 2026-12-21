// Package deploy wraps `az deployment sub` and the lookup helpers shared by
// provisioning, publishing and teardown.
package deploy

import (
	"bufio"
	"bytes"
	"context"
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
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	flagName  = "--name"
	flagQuery = "--query"
)

// Deployment runs Azure subscription deployments and related lookups.
type Deployment struct {
	Az             az.Runner
	Log            *log.Logger
	PollEvery      time.Duration
	Sleep          func(time.Duration)
	OutputAttempts int
	OutputDelay    time.Duration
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

// New builds a Deployment with production defaults.
func New(azRunner az.Runner, logger *log.Logger) *Deployment {
	return &Deployment{
		Az:             azRunner,
		Log:            logger,
		PollEvery:      15 * time.Second,
		Sleep:          time.Sleep,
		OutputAttempts: 10,
		OutputDelay:    10 * time.Second,
	}
}

// Run executes a subscription deployment with heartbeats and returns its exit
// code. rgName must be the environment resource group (safety guard).
func (d *Deployment) Run(ctx context.Context, rgName, deploymentName string, azArgs ...string) int {
	if !strings.HasPrefix(rgName, "rg-") {
		d.Log.Error("Expected a resource group name (rg-...) as the first argument, got: " + rgName)
		d.Log.Error("The deployment name is the second argument: " + deploymentName)
		return 64
	}
	isWhatIf := containsWhatIf(azArgs)
	cmd := az.AZ(append([]string{"deployment", "sub"}, azArgs...)...).WithEnv(d.Env...)

	if d.Log.DryRun() {
		return d.Az.Run(ctx, cmd).ExitCode
	}

	d.Log.TraceCommand(cmd.Name, cmd.Args)
	process, err := d.start(ctx, cmd)
	if err != nil {
		d.Log.Error("Could not start " + cmd.String() + ": " + err.Error())
		return 127
	}
	d.logDeploymentStart(isWhatIf, deploymentName, rgName)

	done := make(chan error, 1)
	go func() { done <- process.Wait() }()
	return d.poll(ctx, process, done, deploymentName, isWhatIf)
}

func containsWhatIf(args []string) bool {
	for _, arg := range args {
		if arg == "what-if" || strings.HasSuffix(arg, ":what-if") {
			return true
		}
	}
	return false
}

func (d *Deployment) logDeploymentStart(isWhatIf bool, deploymentName, rgName string) {
	if isWhatIf {
		d.Log.Info("What-if submitted; no resources are created, so reporting elapsed time only.")
		return
	}
	d.Log.Info(fmt.Sprintf("Deployment %s submitted; polling %s every %s.", deploymentName, rgName, d.PollEvery))
}

// poll waits for the deployment while emitting heartbeats.
func (d *Deployment) poll(ctx context.Context, process Process, done <-chan error, deploymentName string, isWhatIf bool) int {
	ticker := time.NewTicker(d.PollEvery)
	defer ticker.Stop()
	elapsed := 0
	for {
		select {
		case err := <-done:
			return d.finish(process, err, deploymentName)
		case <-ticker.C:
			elapsed += int(d.PollEvery.Seconds())
			d.heartbeat(ctx, elapsed, isWhatIf, deploymentName)
		case <-ctx.Done():
			return 130
		}
	}
}

func (d *Deployment) heartbeat(ctx context.Context, elapsed int, isWhatIf bool, deploymentName string) {
	if isWhatIf {
		d.Log.Info(fmt.Sprintf("  still running after ~%s...", elapsedLabel(elapsed)))
		return
	}
	state := d.deploymentState(ctx, deploymentName)
	d.Log.Info(fmt.Sprintf("  still running after ~%s (deployment state: %s).", elapsedLabel(elapsed), state))
}

func (d *Deployment) finish(process Process, err error, deploymentName string) int {
	stdout, stderr := process.Output()
	d.LastOutput = stdout + "\n" + stderr
	d.flushOutput(stdout, stderr)
	code := exitCode(err)
	if code != 0 {
		d.Log.Error(fmt.Sprintf("az deployment sub %s exited %d; see its output above.", deploymentName, code))
	}
	return code
}

func (d *Deployment) flushOutput(stdout, stderr string) {
	if stdout != "" {
		d.Log.AppendRunLog("deployment stdout", stdout)
		if d.Log.Verbose() {
			fmt.Fprint(d.Log.Data(), stdout)
		}
	}
	if stderr != "" {
		d.Log.AppendRunLog("deployment stderr", stderr)
		if d.Log.Verbose() {
			fmt.Fprint(d.Log.Out(), stderr)
		}
	}
}

// FetchExistingOutputs reads outputs from an existing deployment without
// waiting for in-progress resources.
func (d *Deployment) FetchExistingOutputs(ctx context.Context, deploymentName, query string, expectedFields int) (string, error) {
	if d.Log.DryRun() {
		return d.FetchOutputs(ctx, deploymentName, query, expectedFields)
	}
	result := d.Az.Capture(ctx, az.AZ(
		"deployment", "sub", "show", flagName, deploymentName,
		flagQuery, query, "-o", "tsv",
	), false)
	out := normalizeOutput(result.Stdout)
	if OutputsReady(out, expectedFields) {
		return out, nil
	}
	return "", fmt.Errorf("deployment outputs unavailable: %s", deploymentName)
}

// FetchOutputs polls a deployment until every expected TSV field is present.
func (d *Deployment) FetchOutputs(ctx context.Context, deploymentName, query string, expectedFields int) (string, error) {
	if d.Log.DryRun() {
		if strings.Contains(query, "registryName") || strings.Contains(query, "loginServer") {
			return "acrmemwell\tacrmemwell.azurecr.io", nil
		}
		fields := make([]string, expectedFields)
		for i := range fields {
			fields[i] = "mock"
		}
		return strings.Join(fields, "\t"), nil
	}
	for attempt := 1; ; attempt++ {
		result := d.Az.Capture(ctx, az.AZ(
			"deployment", "sub", "show", flagName, deploymentName,
			flagQuery, query, "-o", "tsv",
		), true)
		out := normalizeOutput(result.Stdout)
		if OutputsReady(out, expectedFields) {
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
		"account", "show", "--subscription", cfg.SubscriptionID, flagQuery, "name", "-o", "tsv",
	), true)
	name := strings.TrimSpace(result.Stdout)
	if name == "" {
		name = "(unknown)"
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err == nil {
		_ = os.WriteFile(path, []byte(name), 0o644)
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
		"group", "show", flagName, rg, flagQuery, "properties.provisioningState", "-o", "tsv",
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
		flagQuery, "properties.provisioningState", "-o", "tsv",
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

// OutputsReady validates a TSV output row.
func OutputsReady(out string, expectedFields int) bool {
	if out == "" {
		return false
	}
	fields := strings.Split(out, "\t")
	if len(fields) != expectedFields {
		return false
	}
	for _, field := range fields {
		if field == "" {
			return false
		}
	}
	return true
}

func normalizeOutput(raw string) string {
	out := strings.ReplaceAll(raw, "\r", "")
	out = strings.TrimRight(out, "\n")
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
	if err != nil && line == "" {
		return false
	}
	answer := strings.ToLower(strings.TrimSpace(line))
	return answer == "y" || answer == "yes"
}
