package check

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type handler = func(az.Command) az.Result

func newOptions(t *testing.T, h handler) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	cfg := config.FromEnv(t.TempDir(), map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub",
	})
	fake := &az.Fake{Handler: h}
	return Options{Config: cfg, Log: logger, Az: fake, Sub: deploy.New(fake, logger)}, buf
}

func succeededGroup(h handler) handler {
	return func(cmd az.Command) az.Result {
		if len(cmd.Args) > 1 && cmd.Args[0] == "group" && cmd.Args[1] == "show" {
			return az.Result{Stdout: "Succeeded\n"}
		}
		return h(cmd)
	}
}

func TestRunStateSingleGroupSucceeded(t *testing.T) {
	opts, buf := newOptions(t, succeededGroup(func(cmd az.Command) az.Result {
		switch {
		case cmd.Args[0] == "resource" && cmd.Args[1] == "list":
			return az.Result{Stdout: "res-one\t/id/one\nres-two\t/id/two\n"}
		case cmd.Args[0] == "resource" && cmd.Args[1] == "show":
			return az.Result{Stdout: "Succeeded\n"}
		}
		return az.Result{}
	}))
	if code := RunState(context.Background(), opts, []string{"--rg", "rg-mw-dev"}); code != ExitAllSucceeded {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, want := range []string{"Resource group rg-mw-dev", "provisioningState", "res-one", "res-two", "OK:"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestRunStateSingleGroupAbsent(t *testing.T) {
	opts, buf := newOptions(t, func(az.Command) az.Result { return az.Result{ExitCode: 1} })
	if code := RunState(context.Background(), opts, []string{"--rg", "rg-mw-dev"}); code != ExitAbsent {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "not found (deleted or never created)") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunStateSingleGroupFailedResource(t *testing.T) {
	opts, _ := newOptions(t, succeededGroup(func(cmd az.Command) az.Result {
		switch {
		case cmd.Args[0] == "resource" && cmd.Args[1] == "list":
			return az.Result{Stdout: "broken\t/id/broken\n"}
		case cmd.Args[0] == "resource" && cmd.Args[1] == "show":
			return az.Result{Stdout: "Failed\n"}
		}
		return az.Result{}
	}))
	if code := RunState(context.Background(), opts, []string{"--rg", "rg-mw-dev"}); code != ExitNotSucceeded {
		t.Fatalf("code = %d", code)
	}
}

func TestRunStateSingleGroupSummary(t *testing.T) {
	summaryPath := filepath.Join(t.TempDir(), "summary.md")
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal, SummaryPath: summaryPath})
	cfg := config.FromEnv(t.TempDir(), map[string]string{"BASE_NAME": "mw", "SUBSCRIPTION_ID": "sub"})
	fake := &az.Fake{Handler: succeededGroup(func(cmd az.Command) az.Result {
		if cmd.Args[0] == "resource" && cmd.Args[1] == "list" {
			return az.Result{Stdout: "res\t/id\n"}
		}
		if cmd.Args[0] == "resource" && cmd.Args[1] == "show" {
			return az.Result{Stdout: "Succeeded\n"}
		}
		return az.Result{}
	})}
	opts := Options{Config: cfg, Log: logger, Az: fake, Sub: deploy.New(fake, logger)}
	if code := RunState(context.Background(), opts, []string{"--rg", "rg-mw-dev", "--summary"}); code != ExitAllSucceeded {
		t.Fatalf("code = %d", code)
	}
	data, err := os.ReadFile(summaryPath)
	if err != nil {
		t.Fatal(err)
	}
	text := string(data)
	for _, want := range []string{"### rg-mw-dev at", "| Resource | State |", "| _resource group_ | Succeeded |", "| res | Succeeded |"} {
		if !strings.Contains(text, want) {
			t.Errorf("summary missing %q:\n%s", want, text)
		}
	}
}

func TestRunStateUsageErrors(t *testing.T) {
	tests := [][]string{
		{"--bogus"},
		{"--rg"},
		{"--rg", "rg-x", "--auto"},
		{"--rg", "rg-x", "--env-only"},
		{"--summary"},
		{"--rg="},
	}
	for _, args := range tests {
		t.Run(strings.Join(args, " "), func(t *testing.T) {
			opts, _ := newOptions(t, func(az.Command) az.Result { return az.Result{} })
			if code := RunState(context.Background(), opts, args); code != ExitUsage {
				t.Fatalf("args %v: code = %d", args, code)
			}
		})
	}
}

func TestRunStateHelp(t *testing.T) {
	opts, _ := newOptions(t, func(az.Command) az.Result { return az.Result{} })
	if code := RunState(context.Background(), opts, []string{"--help"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
}

func TestRunStateAutoNoGroups(t *testing.T) {
	opts, buf := newOptions(t, func(az.Command) az.Result { return az.Result{} })
	if code := RunState(context.Background(), opts, nil); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "nothing deployed yet") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunStateAutoGroups(t *testing.T) {
	opts, buf := newOptions(t, succeededGroup(func(cmd az.Command) az.Result {
		if cmd.Args[0] == "group" && cmd.Args[1] == "list" {
			return az.Result{Stdout: "rg-mw-dev\nrg-mw-shared\n"}
		}
		return az.Result{}
	}))
	if code := RunState(context.Background(), opts, []string{"--auto"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "Found 2 group(s)") || !strings.Contains(out, "auto-discovered") {
		t.Fatalf("output = %q", out)
	}
}

func TestRunStateExplicitSharedOnly(t *testing.T) {
	opts, buf := newOptions(t, succeededGroup(func(az.Command) az.Result { return az.Result{} }))
	if code := RunState(context.Background(), opts, []string{"--shared-only"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "shared only") || !strings.Contains(out, "rg-mw-shared (shared)") {
		t.Fatalf("output = %q", out)
	}
	if strings.Contains(out, "rg-mw-dev (environment)") {
		t.Fatalf("environment group should be skipped: %q", out)
	}
}

func TestRunLogging(t *testing.T) {
	opts, buf := newOptions(t, func(az.Command) az.Result { return az.Result{} })
	if code := RunLogging(opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Logging self-check passed.") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunDispatchesLogging(t *testing.T) {
	opts, buf := newOptions(t, func(az.Command) az.Result { return az.Result{} })
	if code := Run(context.Background(), opts, []string{"logging"}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "info line") {
		t.Fatalf("output = %q", buf.String())
	}
}
