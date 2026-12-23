// Package az wraps the Azure CLI. The Runner interface is consumer-defined so
// commands can be exercised against a fake in tests.
package az

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const succeededOutput = "Succeeded\n"

// Result is the outcome of one command.
type Result struct {
	Stdout   string
	Stderr   string
	ExitCode int
}

// OK reports a zero exit code.
func (r Result) OK() bool { return r.ExitCode == 0 }

// Command describes an executable invocation.
type Command struct {
	Name  string
	Args  []string
	Dir   string
	Env   []string
	Stdin string
}

// AZ builds an `az` command.
func AZ(args ...string) Command { return Command{Name: "az", Args: args} }

// Cmd builds an arbitrary command.
func Cmd(name string, args ...string) Command { return Command{Name: name, Args: args} }

// WithDir returns a copy running in dir.
func (c Command) WithDir(dir string) Command {
	c.Dir = dir
	return c
}

// WithEnv returns a copy with extra environment entries.
func (c Command) WithEnv(env ...string) Command {
	c.Env = append(append([]string{}, c.Env...), env...)
	return c
}

// Argv is the full argument vector including the executable.
// WithStdin returns a copy whose process stdin is fed value. Secrets passed
// this way never appear in argv or command logs.
func (c Command) WithStdin(value string) Command {
	c.Stdin = value
	return c
}

func (c Command) Argv() []string { return append([]string{c.Name}, c.Args...) }

// String renders the command for logs.
func (c Command) String() string { return log.FormatCommand(c.Argv()) }

// Runner executes commands. Run streams through the console, Capture returns
// output to the caller.
type Runner interface {
	Run(ctx context.Context, cmd Command) Result
	Capture(ctx context.Context, cmd Command, reportFailure bool) Result
}

// CommandError wraps a non-zero exit with its command context.
type CommandError struct {
	Command  Command
	ExitCode int
	Stderr   string
}

// Error implements error.
func (e *CommandError) Error() string {
	detail := strings.TrimSpace(e.Stderr)
	if detail == "" {
		return fmt.Sprintf("%s exited %d", e.Command.String(), e.ExitCode)
	}
	return fmt.Sprintf("%s exited %d: %s", e.Command.String(), e.ExitCode, detail)
}

// Err returns nil for success, otherwise a *CommandError.
func (r Result) Err(cmd Command) error {
	if r.ExitCode == 0 {
		return nil
	}
	return &CommandError{Command: cmd, ExitCode: r.ExitCode, Stderr: r.Stderr}
}

// CLI is the os/exec-backed Runner.
type CLI struct {
	log         *log.Logger
	mocks       *log.MockRegistry
	dryRunDelay time.Duration
	exec        func(ctx context.Context, cmd Command) Result
}

var _ Runner = (*CLI)(nil)

// NewCLI builds a CLI runner and registers the default dry-run responders.
func NewCLI(l *log.Logger) *CLI {
	cli := &CLI{log: l, mocks: l.Mocks(), dryRunDelay: l.DryRunDelay()}
	cli.exec = cli.execReal
	if cli.mocks.Len() == 0 {
		registerDefaultMocks(cli.mocks)
	}
	return cli
}

// Run executes cmd, reports failures, and honours dry-run.
func (c *CLI) Run(ctx context.Context, cmd Command) Result {
	c.log.TraceCommand(cmd.Name, cmd.Args)
	if c.log.DryRun() {
		return c.mock(cmd)
	}
	result := c.exec(ctx, cmd)
	c.logOutput(result)
	if result.ExitCode != 0 {
		if result.Stderr != "" {
			c.log.FailureExcerpt(result.Stderr, 20)
		}
		c.log.NextStep("Re-run with VERBOSE=1 for full traces, or inspect the run log.")
	}
	return result
}

// Capture executes cmd and returns its output without failure reporting when
// reportFailure is false.
func (c *CLI) Capture(ctx context.Context, cmd Command, reportFailure bool) Result {
	c.log.TraceCommand(cmd.Name, cmd.Args)
	if c.log.DryRun() {
		return c.mock(cmd)
	}
	result := c.exec(ctx, cmd)
	c.logOutput(result)
	if result.ExitCode != 0 && reportFailure {
		if result.Stderr != "" {
			c.log.FailureExcerpt(result.Stderr, 20)
		}
		c.log.NextStep("Re-run with VERBOSE=1 for full traces, or inspect the run log.")
	}
	return result
}

func (c *CLI) logOutput(result Result) {
	if !c.log.Verbose() {
		return
	}
	if result.Stdout != "" {
		c.log.StreamData(result.Stdout)
	}
	if result.Stderr != "" {
		c.log.StreamOut(result.Stderr)
	}
}

func (c *CLI) mock(cmd Command) Result {
	c.log.Info("mocked " + cmd.String())
	if c.dryRunDelay > 0 {
		time.Sleep(c.dryRunDelay)
	}
	return Result{Stdout: c.mocks.Respond(cmd.Argv())}
}

func (c *CLI) execReal(ctx context.Context, cmd Command) Result {
	process := exec.CommandContext(ctx, cmd.Name, cmd.Args...)
	process.Dir = cmd.Dir
	process.Env = append(os.Environ(), cmd.Env...)
	if cmd.Stdin != "" {
		process.Stdin = strings.NewReader(cmd.Stdin)
	}
	var stdout, stderr bytes.Buffer
	process.Stdout = &stdout
	process.Stderr = &stderr
	err := process.Run()
	result := Result{Stdout: stdout.String(), Stderr: stderr.String()}
	if err == nil {
		return result
	}
	var exitErr *exec.ExitError
	switch {
	case errors.As(err, &exitErr):
		result.ExitCode = exitErr.ExitCode()
	case errors.Is(err, exec.ErrNotFound):
		result.ExitCode = 127
		result.Stderr = err.Error()
	default:
		result.ExitCode = 1
		result.Stderr = err.Error()
	}
	return result
}

// Which reports whether an executable is on PATH.
func Which(name string) bool {
	_, err := exec.LookPath(name)
	return err == nil
}

func flagValue(argv []string, flag string) string {
	for i, arg := range argv {
		if arg == flag && i+1 < len(argv) {
			return argv[i+1]
		}
	}
	return ""
}

func argText(argv []string) string { return strings.Join(argv, " ") }

func registerDefaultMocks(registry *log.MockRegistry) {
	registerWhichMock(registry)
	registerGroupMock(registry)
	registerFunctionAppMock(registry)
	registerDeploymentMock(registry)
	registerSignedInUserMock(registry)
	registerDryRunResourceMocks(registry)
}

func registerDryRunResourceMocks(registry *log.MockRegistry) {
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "acr") && hasArg(argv, "show") },
		func(argv []string) string {
			if name := flagValue(argv, "--name"); name != "" {
				return name + ".azurecr.io\n"
			}
			return "acrmock.azurecr.io\n"
		},
	)
	registry.Register(
		func(argv []string) bool {
			return hasArg(argv, "functionapp") && hasArg(argv, "keys") && hasArg(argv, "list")
		},
		func([]string) string { return "fn-key-mock\n" },
	)
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "containerapp") && hasArg(argv, "show") },
		func([]string) string { return "ca-mock.azurewebsites.net\n" },
	)
	registry.Register(
		func(argv []string) bool {
			return hasArg(argv, "storage") && hasArg(argv, "account") && hasArg(argv, "show")
		},
		func([]string) string { return "https://mock.blob.core.windows.net/\n" },
	)
	registry.Register(
		func(argv []string) bool {
			return hasArg(argv, "staticwebapp") && hasArg(argv, "secrets") && hasArg(argv, "list")
		},
		func([]string) string { return "swa-token-mock\n" },
	)
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "staticwebapp") && hasArg(argv, "show") },
		func([]string) string { return "westeurope\n" },
	)
	registry.Register(
		func(argv []string) bool {
			return hasArg(argv, "deployment") && hasArg(argv, "operation") && hasArg(argv, "list")
		},
		func([]string) string { return "[]\n" },
	)
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "deployment") && hasArg(argv, "list") },
		func([]string) string { return "[]\n" },
	)
}

func registerWhichMock(registry *log.MockRegistry) {
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "which") },
		func([]string) string { return "/usr/bin/func\n" },
	)
}

func registerGroupMock(registry *log.MockRegistry) {
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "group") && hasArg(argv, "show") },
		mockGroupShow,
	)
}

func hasArg(argv []string, want string) bool {
	for _, arg := range argv {
		if arg == want {
			return true
		}
	}
	return false
}

func mockGroupShow(argv []string) string {
	text := argText(argv)
	if strings.Contains(text, "provisioningState") {
		return succeededOutput
	}
	if hasArg(argv, "--query") && strings.Contains(text, "name") {
		if name := flagValue(argv, "--name"); name != "" {
			return name + "\n"
		}
		return "rg-mock\n"
	}
	return succeededOutput
}

func registerFunctionAppMock(registry *log.MockRegistry) {
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "functionapp") && hasArg(argv, "show") },
		mockFunctionAppShow,
	)
}

func mockFunctionAppShow(argv []string) string {
	if strings.Contains(argText(argv), "defaultHostName") {
		return "func-mock.azurewebsites.net\n"
	}
	return "Running\n"
}

func registerDeploymentMock(registry *log.MockRegistry) {
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "deployment") && hasArg(argv, "show") },
		mockDeploymentShow,
	)
}

func mockDeploymentShow(argv []string) string {
	text := argText(argv)
	switch {
	case strings.Contains(text, "outputs"):
		return "mock\tmock\n"
	case strings.Contains(text, "properties.error"):
		return "{}\n"
	default:
		return succeededOutput
	}
}

func registerSignedInUserMock(registry *log.MockRegistry) {
	registry.Register(
		func(argv []string) bool { return hasArg(argv, "ad") && hasArg(argv, "signed-in-user") },
		func([]string) string { return "00000000-0000-0000-0000-000000000000\n" },
	)
}
