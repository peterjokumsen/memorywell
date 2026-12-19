package cli

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/check"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newRunContext(t *testing.T) (*RunContext, *bytes.Buffer, *bytes.Buffer) {
	t.Helper()
	stdout := &bytes.Buffer{}
	stderr := &bytes.Buffer{}
	logger := log.New(log.Options{Out: stderr, Data: stdout, Format: log.FormatLocal})
	return &RunContext{
		Config:  config.FromEnv("/repo", map[string]string{"BASE_NAME": "mw", "SUBSCRIPTION_ID": "sub"}),
		Logger:  logger,
		Az:      &az.Fake{},
		Stdout:  stdout,
		Stderr:  stderr,
		Stdin:   strings.NewReader(""),
		Version: "1.2.3",
	}, stdout, stderr
}

func TestCheckLogging(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	code := Run(context.Background(), rc, []string{"check", "logging"})
	if code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := stderr.String()
	for _, want := range []string{"check-logging", "success line", "Logging self-check passed."} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestCheckStateRuns(t *testing.T) {
	rc, _, _ := newRunContext(t)
	rc.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Args[0] == "group" && cmd.Args[1] == "show" {
			return az.Result{Stdout: "Succeeded\n"}
		}
		return az.Result{}
	}}
	if code := Run(context.Background(), rc, []string{"check", "state", "--rg", "rg-mw-dev"}); code != check.ExitAllSucceeded {
		t.Fatalf("code = %d", code)
	}
}

func TestHelp(t *testing.T) {
	for _, args := range [][]string{{"--help"}, {"help"}, {}} {
		rc, stdout, _ := newRunContext(t)
		if code := Run(context.Background(), rc, args); code != 0 {
			t.Fatalf("args %v: code = %d", args, code)
		}
		if !strings.Contains(stdout.String(), "memwell - MemoryWell automation CLI") {
			t.Fatalf("args %v: stdout = %q", args, stdout.String())
		}
	}
}

func TestVersion(t *testing.T) {
	rc, stdout, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"version"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if strings.TrimSpace(stdout.String()) != "1.2.3" {
		t.Fatalf("stdout = %q", stdout.String())
	}
}

func TestUnknownCommand(t *testing.T) {
	rc, _, stderr := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"nope"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Unknown command: nope") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}

func TestUnknownOption(t *testing.T) {
	rc, _, _ := newRunContext(t)
	if code := Run(context.Background(), rc, []string{"--nope"}); code != 2 {
		t.Fatalf("code = %d", code)
	}
}
