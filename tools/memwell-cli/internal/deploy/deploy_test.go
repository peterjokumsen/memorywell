package deploy

import (
	"bytes"
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newLogger() (*log.Logger, *bytes.Buffer) {
	buf := &bytes.Buffer{}
	return log.New(log.Options{Out: buf, Format: log.FormatLocal}), buf
}

func noSleep(time.Duration) {}

func TestOutputsReady(t *testing.T) {
	tests := []struct {
		name     string
		out      string
		expected int
		optional []int
		want     bool
	}{
		{name: "empty", out: "", expected: 2, want: false},
		{name: "match", out: "a\tb", expected: 2, want: true},
		{name: "wrong count", out: "a\tb", expected: 3, want: false},
		{name: "empty field", out: "a\t", expected: 2, want: false},
		{name: "too many", out: "a\tb\tc", expected: 2, want: false},
		{name: "optional empty", out: "a\t", expected: 2, optional: []int{1}, want: true},
		{name: "optional empty middle", out: "a\t\tc", expected: 3, optional: []int{1}, want: true},
		{name: "non-optional empty fails", out: "a\t", expected: 2, optional: []int{0}, want: false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if got := OutputsReady(tt.out, tt.expected, tt.optional...); got != tt.want {
				t.Fatalf("OutputsReady(%q, %d, %v) = %t", tt.out, tt.expected, tt.optional, got)
			}
		})
	}
}

func TestNormalizeOutputPreservesTrailingOptionalFields(t *testing.T) {
	raw := "v1\nv2\nv3\nv4\nv5\nv6\n\n\n"
	out := normalizeOutput(raw)
	if out != "v1\tv2\tv3\tv4\tv5\tv6\t\t" {
		t.Fatalf("normalizeOutput = %q", out)
	}
	if !OutputsReady(out, 8, 6, 7) {
		t.Fatal("trailing optional fields should be ready")
	}
	if OutputsReady(out, 8) {
		t.Fatal("strict readiness should reject empty trailing fields")
	}
}

func TestFetchOutputsAndExistingAllowOptionalEmptyFields(t *testing.T) {
	logger, _ := newLogger()
	dep := &Deployment{Az: &az.Fake{Handler: func(az.Command) az.Result {
		return az.Result{Stdout: "a\nb\n\n"}
	}}, Log: logger, Sleep: noSleep, OutputAttempts: 2, OutputDelay: 0}
	out, err := dep.FetchOutputs(context.Background(), "dep", "query", 3, 2)
	if err != nil || out != "a\tb\t" {
		t.Fatalf("FetchOutputs = %q, %v", out, err)
	}
	existing, err := dep.FetchExistingOutputs(context.Background(), "dep", "query", 3, 2)
	if err != nil || existing != "a\tb\t" {
		t.Fatalf("FetchExistingOutputs = %q, %v", existing, err)
	}
}

func TestFetchOutputsRetries(t *testing.T) {
	logger, _ := newLogger()
	calls := 0
	fake := &az.Fake{Handler: func(az.Command) az.Result {
		calls++
		if calls < 3 {
			return az.Result{Stdout: "a\tb"}
		}
		return az.Result{Stdout: "a\tb\tc\n"}
	}}
	dep := &Deployment{Az: fake, Log: logger, Sleep: noSleep, OutputAttempts: 3, OutputDelay: 0}
	out, err := dep.FetchOutputs(context.Background(), "dep", "query", 3)
	if err != nil {
		t.Fatalf("FetchOutputs: %v", err)
	}
	if out != "a\tb\tc" {
		t.Fatalf("out = %q", out)
	}
	if calls != 3 {
		t.Fatalf("calls = %d", calls)
	}
}

func TestFetchOutputsGivesUp(t *testing.T) {
	logger, buf := newLogger()
	fake := &az.Fake{Handler: func(az.Command) az.Result { return az.Result{Stdout: "a"} }}
	dep := &Deployment{Az: fake, Log: logger, Sleep: noSleep, OutputAttempts: 2, OutputDelay: 0}
	if _, err := dep.FetchOutputs(context.Background(), "dep", "query", 3); err == nil {
		t.Fatal("expected an error")
	}
	if !strings.Contains(buf.String(), "Deployment missing expected outputs") {
		t.Fatalf("log = %q", buf.String())
	}
	if len(fake.Captured()) != 3 {
		t.Fatalf("captured = %d, want 2 attempts + 1 report", len(fake.Captured()))
	}
}

func TestFetchOutputsDryRun(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	logger.SetDryRun(true)
	dep := &Deployment{Az: &az.Fake{}, Log: logger}
	out, err := dep.FetchOutputs(context.Background(), "dep", "other", 3)
	if err != nil || out != "mock\tmock\tmock" {
		t.Fatalf("out = %q, err = %v", out, err)
	}
}

func TestGroupExists(t *testing.T) {
	tests := []struct {
		name    string
		result  az.Result
		want    string
		wantErr bool
	}{
		{"true", az.Result{Stdout: "true\n"}, "true", false},
		{"false", az.Result{Stdout: "false\n"}, "false", false},
		{"az failure", az.Result{ExitCode: 1}, "", true},
		{"unexpected", az.Result{Stdout: "maybe\n"}, "", true},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			logger, _ := newLogger()
			fake := &az.Fake{Handler: func(az.Command) az.Result { return tt.result }}
			dep := &Deployment{Az: fake, Log: logger}
			got, err := dep.GroupExists(context.Background(), "rg-x")
			if (err != nil) != tt.wantErr {
				t.Fatalf("err = %v, wantErr %t", err, tt.wantErr)
			}
			if got != tt.want {
				t.Fatalf("got = %q, want %q", got, tt.want)
			}
		})
	}
}

func TestSubscriptionNameCaches(t *testing.T) {
	logger, _ := newLogger()
	calls := 0
	fake := &az.Fake{Handler: func(az.Command) az.Result {
		calls++
		return az.Result{Stdout: "My Subscription\n"}
	}}
	cfg := config.Config{SubscriptionID: "sub", CacheDir: t.TempDir()}
	dep := &Deployment{Az: fake, Log: logger}
	if got := dep.SubscriptionName(context.Background(), cfg, false); got != "My Subscription" {
		t.Fatalf("name = %q", got)
	}
	if got := dep.SubscriptionName(context.Background(), cfg, false); got != "My Subscription" {
		t.Fatalf("cached name = %q", got)
	}
	if calls != 1 {
		t.Fatalf("calls = %d, want 1 (second call cached)", calls)
	}
	t.Setenv("SUBSCRIPTION_NAME", "From Env")
	if got := dep.SubscriptionName(context.Background(), cfg, false); got != "From Env" {
		t.Fatalf("env name = %q", got)
	}
}

func TestVaultIsSoftDeleted(t *testing.T) {
	logger, _ := newLogger()
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Args[0] == "keyvault" {
			return az.Result{Stdout: "kv-mw-dev\n"}
		}
		return az.Result{}
	}}
	dep := &Deployment{Az: fake, Log: logger}
	if !dep.VaultIsSoftDeleted(context.Background(), "kv-mw-dev") {
		t.Fatal("expected soft-deleted vault")
	}
	if dep.VaultIsSoftDeleted(context.Background(), "kv-other") {
		t.Fatal("unexpected vault match")
	}
}

func TestGroupProvisioningState(t *testing.T) {
	logger, _ := newLogger()
	fake := &az.Fake{Handler: func(az.Command) az.Result { return az.Result{Stdout: "Succeeded\n"} }}
	dep := &Deployment{Az: fake, Log: logger}
	if got := dep.GroupProvisioningState(context.Background(), "rg-x"); got != "Succeeded" {
		t.Fatalf("state = %q", got)
	}
	fake.Handler = func(az.Command) az.Result { return az.Result{ExitCode: 1} }
	if got := dep.GroupProvisioningState(context.Background(), "rg-x"); got != "absent" {
		t.Fatalf("state = %q", got)
	}
}

func TestRunRejectsBadResourceGroup(t *testing.T) {
	logger, buf := newLogger()
	fake := &az.Fake{}
	dep := &Deployment{Az: fake, Log: logger}
	if code := dep.Run(context.Background(), "not-rg", "dep", "create"); code != 64 {
		t.Fatalf("code = %d", code)
	}
	if len(fake.Ran()) != 0 {
		t.Fatal("az should not run for an invalid resource group")
	}
	if !strings.Contains(buf.String(), "Expected a resource group name") {
		t.Fatalf("log = %q", buf.String())
	}
}

func TestRunDryRunTracesCommand(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal, DryRunDelay: 0})
	logger.SetDryRun(true)
	fake := &az.Fake{}
	dep := &Deployment{Az: fake, Log: logger}
	if code := dep.Run(context.Background(), "rg-x", "dep", "create", "--name", "dep"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	ran := fake.Ran()
	if len(ran) != 1 || ran[0].Name != "az" || strings.Join(ran[0].Args[:3], " ") != "deployment sub create" {
		t.Fatalf("ran = %+v", ran)
	}
}

func TestAnalyzeWhatIf(t *testing.T) {
	tests := []struct {
		text string
		want bool
	}{
		{"", false},
		{"+ create rg", false},
		{"~ modify rg", false},
		{"- delete rg", true},
		{"- rg\n", true},
		{"will Delete this", true},
	}
	for _, tt := range tests {
		if got := AnalyzeWhatIf(tt.text); got != tt.want {
			t.Errorf("AnalyzeWhatIf(%q) = %t, want %t", tt.text, got, tt.want)
		}
	}
}

func TestSummarizeWhatIfDrift(t *testing.T) {
	text := "+ create\n- remove me\ndelete me too\n~ modify"
	got := SummarizeWhatIfDrift(text)
	if len(got) != 2 || got[0] != "- remove me" || got[1] != "delete me too" {
		t.Fatalf("drift = %v", got)
	}
}

func TestConfirmDestructiveNonInteractive(t *testing.T) {
	if !ConfirmDestructive(strings.NewReader(""), true) {
		t.Fatal("yes should confirm")
	}
	t.Setenv("CI", "true")
	if !ConfirmDestructive(strings.NewReader(""), false) {
		t.Fatal("CI should confirm")
	}
	t.Setenv("CI", "")
	if !ConfirmDestructive(strings.NewReader(""), false) {
		t.Fatal("non-TTY stdin should confirm")
	}
}

func TestElapsedLabel(t *testing.T) {
	tests := map[int]string{5: "5s", 60: "1m", 90: "1m30s"}
	for seconds, want := range tests {
		if got := elapsedLabel(seconds); got != want {
			t.Errorf("elapsedLabel(%d) = %q, want %q", seconds, got, want)
		}
	}
}

type fakeProcess struct {
	wait   func() error
	stdout string
	stderr string
}

func (p *fakeProcess) Wait() error {
	if p.wait != nil {
		return p.wait()
	}
	return nil
}

func (p *fakeProcess) Output() (string, string) { return p.stdout, p.stderr }

func TestRunWithProcess(t *testing.T) {
	logger, buf := newLogger()
	fake := &az.Fake{Handler: func(az.Command) az.Result { return az.Result{Stdout: "Succeeded\n"} }}
	ticks := make(chan time.Time)
	dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, Sleep: noSleep, PollTicks: ticks}
	release := make(chan struct{})
	dep.Start = func(context.Context, az.Command) (Process, error) {
		go func() {
			ticks <- time.Now()
			close(release)
		}()
		return &fakeProcess{
			wait:   func() error { <-release; return nil },
			stdout: "out", stderr: "err",
		}, nil
	}
	if code := dep.Run(context.Background(), "rg-x", "dep", "create"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if dep.LastOutput != "out\nerr" {
		t.Fatalf("LastOutput = %q", dep.LastOutput)
	}
	if !strings.Contains(buf.String(), "still running after") {
		t.Fatalf("heartbeat missing: %q", buf.String())
	}
}

func TestRunProcessFailure(t *testing.T) {
	logger, buf := newLogger()
	fake := &az.Fake{}
	dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, Sleep: noSleep}
	dep.Start = func(context.Context, az.Command) (Process, error) {
		return &fakeProcess{wait: func() error { return errors.New("boom") }, stderr: "bad"}, nil
	}
	if code := dep.Run(context.Background(), "rg-x", "dep", "create"); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "failed") || !strings.Contains(buf.String(), "Exit code: 1") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunStartError(t *testing.T) {
	logger, buf := newLogger()
	dep := &Deployment{Az: &az.Fake{}, Log: logger, PollEvery: time.Millisecond}
	dep.Start = func(context.Context, az.Command) (Process, error) { return nil, errors.New("no exec") }
	if code := dep.Run(context.Background(), "rg-x", "dep", "create"); code != 127 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Could not start") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunWhatIfHeartbeat(t *testing.T) {
	logger, buf := newLogger()
	fake := &az.Fake{}
	ticks := make(chan time.Time)
	dep := &Deployment{Az: fake, Log: logger, PollEvery: time.Millisecond, Sleep: noSleep, PollTicks: ticks}
	release := make(chan struct{})
	dep.Start = func(context.Context, az.Command) (Process, error) {
		go func() {
			ticks <- time.Now()
			close(release)
		}()
		return &fakeProcess{wait: func() error { <-release; return nil }}, nil
	}
	if code := dep.Run(context.Background(), "rg-x", "dep", "what-if"); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "still running after") || !strings.Contains(buf.String(), "What-if submitted") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestPromptDestructiveConfirmation(t *testing.T) {
	logger, _ := newLogger()
	if !PromptDestructiveConfirmation(logger, strings.NewReader(""), "- delete rg", true) {
		t.Fatal("yes should confirm")
	}
	t.Setenv("CI", "true")
	if !PromptDestructiveConfirmation(logger, strings.NewReader(""), "- delete rg", false) {
		t.Fatal("CI should confirm")
	}
	t.Setenv("CI", "")
	if !PromptDestructiveConfirmation(logger, strings.NewReader(""), "- delete rg", false) {
		t.Fatal("non-TTY should confirm")
	}
	if !PromptDestructiveConfirmation(logger, strings.NewReader(""), "", false) {
		t.Fatal("no drift should confirm")
	}
}

func TestSubscriptionNameRefresh(t *testing.T) {
	logger, _ := newLogger()
	calls := 0
	fake := &az.Fake{Handler: func(az.Command) az.Result {
		calls++
		return az.Result{Stdout: "Name\n"}
	}}
	cfg := config.Config{SubscriptionID: "sub", CacheDir: t.TempDir()}
	dep := &Deployment{Az: fake, Log: logger}
	dep.SubscriptionName(context.Background(), cfg, false)
	dep.SubscriptionName(context.Background(), cfg, false)
	if calls != 1 {
		t.Fatalf("calls = %d, want 1", calls)
	}
	dep.SubscriptionName(context.Background(), cfg, true)
	if calls != 2 {
		t.Fatalf("calls = %d, want refresh", calls)
	}
}

func TestFetchOutputsSettleDelay(t *testing.T) {
	logger, _ := newLogger()
	calls := 0
	fake := &az.Fake{Handler: func(az.Command) az.Result {
		calls++
		return az.Result{Stdout: "a\tb\tc\n"}
	}}
	sleeps := 0
	dep := &Deployment{Az: fake, Log: logger, Sleep: func(d time.Duration) { sleeps++ }, OutputAttempts: 2, OutputDelay: 0}
	out, err := dep.FetchOutputs(context.Background(), "dep", "query", 3)
	if err != nil || out != "a\tb\tc" {
		t.Fatalf("out = %q, err = %v", out, err)
	}
	if sleeps == 0 {
		t.Fatal("expected settle delay sleep")
	}
}

func TestNewDeploymentDefaults(t *testing.T) {
	logger, _ := newLogger()
	dep := New(&az.Fake{Handler: func(az.Command) az.Result { return az.Result{Stdout: "a\n"} }}, logger)
	if dep.OutputAttempts != 20 {
		t.Fatalf("OutputAttempts = %d", dep.OutputAttempts)
	}
	dep.Sleep = noSleep
	out, err := dep.FetchOutputs(context.Background(), "dep", "query", 1)
	if err != nil || out != "a" {
		t.Fatalf("out = %q, err = %v", out, err)
	}
}
