package az

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newDryLogger(t *testing.T) (*log.Logger, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal, DryRunDelay: 0})
	logger.SetDryRun(true)
	return logger, buf
}

func TestCLIDryRunUsesMockRegistry(t *testing.T) {
	logger, buf := newDryLogger(t)
	runner := NewCLI(logger)
	result := runner.Run(context.Background(), AZ(
		"group", "show", "--name", "rg-mw-dev", "--query", "properties.provisioningState", "-o", "tsv",
	))
	if !result.OK() {
		t.Fatalf("exit = %d", result.ExitCode)
	}
	if result.Stdout != "Succeeded\n" {
		t.Fatalf("stdout = %q", result.Stdout)
	}
	if !strings.Contains(buf.String(), "mocked az group show") {
		t.Fatalf("no mock trace: %q", buf.String())
	}
}

func TestCLIDryRunDeploymentOutputs(t *testing.T) {
	logger, _ := newDryLogger(t)
	runner := NewCLI(logger)
	result := runner.Capture(context.Background(), AZ(
		"deployment", "sub", "show", "--name", "dep", "--query", "properties.outputs.x.value", "-o", "tsv",
	), false)
	if result.Stdout != "mock\tmock\n" {
		t.Fatalf("stdout = %q", result.Stdout)
	}
}

func TestCLIRunReportsFailure(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	runner := NewCLI(logger)
	runner.exec = func(context.Context, Command) Result {
		return Result{Stderr: "boom happened", ExitCode: 3}
	}
	result := runner.Run(context.Background(), AZ("group", "show"))
	if result.ExitCode != 3 {
		t.Fatalf("exit = %d", result.ExitCode)
	}
	out := buf.String()
	if !strings.Contains(out, "Relevant stderr") || !strings.Contains(out, "boom happened") {
		t.Fatalf("failure not reported: %q", out)
	}
	if !strings.Contains(out, "Next step:") {
		t.Fatalf("next step not reported: %q", out)
	}
}

func TestCLICaptureQuiet(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	runner := NewCLI(logger)
	runner.exec = func(context.Context, Command) Result {
		return Result{Stderr: "quiet failure", ExitCode: 1}
	}
	result := runner.Capture(context.Background(), AZ("account", "show"), false)
	if result.ExitCode != 1 {
		t.Fatalf("exit = %d", result.ExitCode)
	}
	if strings.Contains(buf.String(), "Relevant stderr") {
		t.Fatalf("quiet capture reported failure: %q", buf.String())
	}
}

func TestCommandError(t *testing.T) {
	cmd := AZ("group", "show", "--name", "rg")
	err := Result{ExitCode: 1}.Err(cmd)
	if err == nil {
		t.Fatal("expected error")
	}
	if !strings.Contains(err.Error(), "az group show --name rg exited 1") {
		t.Fatalf("error = %q", err)
	}
	err = Result{ExitCode: 2, Stderr: "bad"}.Err(cmd)
	if !strings.Contains(err.Error(), "exited 2: bad") {
		t.Fatalf("error = %q", err)
	}
	if (Result{}).Err(cmd) != nil {
		t.Fatal("success should not produce an error")
	}
}

func TestCommandHelpers(t *testing.T) {
	cmd := AZ("group", "show").WithDir("/tmp").WithEnv("A=1")
	if cmd.String() != "az group show" {
		t.Fatalf("String = %q", cmd.String())
	}
	if len(cmd.Argv()) != 3 || cmd.Argv()[0] != "az" {
		t.Fatalf("Argv = %v", cmd.Argv())
	}
	if cmd.Dir != "/tmp" || len(cmd.Env) != 1 {
		t.Fatalf("command copy not applied: %+v", cmd)
	}
}

func TestFakeRecordsCalls(t *testing.T) {
	fake := &Fake{Handler: func(cmd Command) Result { return Result{Stdout: cmd.Name} }}
	_ = fake.Run(context.Background(), AZ("one"))
	_ = fake.Capture(context.Background(), AZ("two"), true)
	if got := fake.Ran(); len(got) != 1 || got[0].Args[0] != "one" {
		t.Fatalf("Ran = %v", got)
	}
	if got := fake.Captured(); len(got) != 1 || got[0].Args[0] != "two" {
		t.Fatalf("Captured = %v", got)
	}
	result := fake.Run(context.Background(), AZ("three"))
	if result.Stdout != "az" {
		t.Fatalf("handler not used: %+v", result)
	}
}

func TestExecReal(t *testing.T) {
	logger := log.New(log.Options{Out: &bytes.Buffer{}, Format: log.FormatLocal})
	runner := NewCLI(logger)

	result := runner.Run(context.Background(), Command{Name: "sh", Args: []string{"-c", "printf hello"}})
	if result.ExitCode != 0 || result.Stdout != "hello" {
		t.Fatalf("result = %+v", result)
	}

	failing := runner.Capture(context.Background(), Command{Name: "sh", Args: []string{"-c", "echo oops >&2; exit 4"}}, false)
	if failing.ExitCode != 4 || !strings.Contains(failing.Stderr, "oops") {
		t.Fatalf("result = %+v", failing)
	}

	missing := runner.Run(context.Background(), Command{Name: "definitely-not-a-real-binary-xyz"})
	if missing.ExitCode != 127 {
		t.Fatalf("exit = %d, want 127", missing.ExitCode)
	}
}

func TestWhich(t *testing.T) {
	if !Which("sh") {
		t.Fatal("sh should be on PATH")
	}
	if Which("definitely-not-a-real-binary-xyz") {
		t.Fatal("unexpected binary on PATH")
	}
}

func TestHasArgAndFlagValue(t *testing.T) {
	argv := []string{"az", "group", "show", "--name", "rg-x", "--query", "properties"}
	if !hasArg(argv, "group") || hasArg(argv, "missing") || hasArg(argv, "--query=properties") {
		t.Fatalf("hasArg misbehaved for %v", argv)
	}
	if got := flagValue(argv, "--name"); got != "rg-x" {
		t.Fatalf("flagValue = %q", got)
	}
	if got := flagValue(argv, "--absent"); got != "" {
		t.Fatalf("flagValue = %q", got)
	}
}

func TestCmd(t *testing.T) {
	cmd := Cmd("tool", "a", "b")
	if cmd.Name != "tool" || len(cmd.Args) != 2 || cmd.Args[1] != "b" {
		t.Fatalf("cmd = %+v", cmd)
	}
}

func TestDryRunMocksMatchExactCommandTokens(t *testing.T) {
	logger, _ := newDryLogger(t)
	runner := NewCLI(logger)
	functionApp := runner.Capture(context.Background(), AZ(
		"functionapp", "show", "--name", "func-mw-dev", "--resource-group", "rg-mw-dev",
		"--query", "properties.state", "-o", "tsv",
	), false)
	if strings.TrimSpace(functionApp.Stdout) != "Running" {
		t.Fatalf("functionapp show matched wrong mock: %q", functionApp.Stdout)
	}
	group := runner.Capture(context.Background(), AZ(
		"group", "show", "--name", "rg-mw-dev", "--query", "properties.provisioningState", "-o", "tsv",
	), false)
	if strings.TrimSpace(group.Stdout) != "Succeeded" {
		t.Fatalf("group show = %q", group.Stdout)
	}
}
