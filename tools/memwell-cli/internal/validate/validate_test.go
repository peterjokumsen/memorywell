package validate

import (
	"bytes"
	"context"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type fakeHTTP struct {
	handler func(*http.Request) (*http.Response, error)
}

func (f fakeHTTP) Do(req *http.Request) (*http.Response, error) { return f.handler(req) }

func httpResponse(code int, body string) *http.Response {
	return &http.Response{StatusCode: code, Body: io.NopCloser(strings.NewReader(body))}
}

func newValidateOptions(t *testing.T, h func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	return Options{
		Config:   config.FromEnv(t.TempDir(), map[string]string{"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub"}),
		Log:      logger,
		Az:       &az.Fake{Handler: h},
		LookPath: func(string) bool { return true },
	}, buf
}

func writeInfra(t *testing.T, root string) {
	t.Helper()
	files := map[string]string{
		"infra/main.bicep":            "targetScope = 'subscription'",
		"infra/modules/storage.bicep": "resource st 'Microsoft.Storage/storageAccounts@2022-09-01' = {}",
		"infra/main.bicepparam":       "using './main.bicep'",
	}
	for rel, content := range files {
		path := filepath.Join(root, rel)
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

func TestRunBicepCompilesAllFiles(t *testing.T) {
	opts, buf := newValidateOptions(t, func(cmd az.Command) az.Result {
		if cmd.Name == "az" && len(cmd.Args) > 2 && cmd.Args[0] == "bicep" {
			return az.Result{Stdout: `{"ok":true}`}
		}
		return az.Result{}
	})
	writeInfra(t, opts.Config.Root)
	if code := RunBicep(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	for _, rel := range []string{"infra/main.json", "infra/modules/storage.json", "infra/main.parameters.json"} {
		if _, err := os.Stat(filepath.Join(opts.Config.Root, "build", "bicep", rel)); err != nil {
			t.Errorf("compiled file missing: %s", rel)
		}
	}
	if !strings.Contains(buf.String(), "All 3 file(s) compiled cleanly.") {
		t.Fatalf("output = %s", buf.String())
	}
}

func TestRunBicepSkipParams(t *testing.T) {
	opts, buf := newValidateOptions(t, func(az.Command) az.Result { return az.Result{Stdout: "{}"} })
	writeInfra(t, opts.Config.Root)
	opts.SkipParams = true
	if code := RunBicep(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "All 2 file(s) compiled cleanly.") {
		t.Fatalf("output = %s", buf.String())
	}
}

func TestRunBicepFailureAndWarnings(t *testing.T) {
	tests := []struct {
		name   string
		result az.Result
		want   string
	}{
		{name: "exit failure", result: az.Result{ExitCode: 1, Stderr: "boom"}, want: "build failed"},
		{name: "warning in stderr", result: az.Result{Stdout: "{}", Stderr: "Warning: deprecated"}, want: "Warning: deprecated"},
		{name: "warning in stdout", result: az.Result{Stdout: "{} // warning: x"}, want: "warning: x"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newValidateOptions(t, func(az.Command) az.Result { return tt.result })
			writeInfra(t, opts.Config.Root)
			if code := RunBicep(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
			if !strings.Contains(buf.String(), tt.want) {
				t.Fatalf("output = %s", buf.String())
			}
		})
	}
}

func TestRunBicepCompilerSelection(t *testing.T) {
	t.Run("bicep mode", func(t *testing.T) {
		opts, _ := newValidateOptions(t, func(cmd az.Command) az.Result {
			if cmd.Name != "bicep" {
				t.Errorf("unexpected command %s", cmd.String())
			}
			return az.Result{Stdout: "{}"}
		})
		opts.LookPath = func(name string) bool { return name == "bicep" }
		writeInfra(t, opts.Config.Root)
		if code := RunBicep(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
	})

	t.Run("no compiler", func(t *testing.T) {
		opts, buf := newValidateOptions(t, func(az.Command) az.Result { return az.Result{} })
		opts.LookPath = func(string) bool { return false }
		if code := RunBicep(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "Neither 'az' nor 'bicep'") {
			t.Fatalf("output = %s", buf.String())
		}
	})

	t.Run("unknown mode", func(t *testing.T) {
		t.Setenv("BICEP_MODE", "magic")
		opts, buf := newValidateOptions(t, func(az.Command) az.Result { return az.Result{} })
		if code := RunBicep(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "Unknown BICEP_MODE") {
			t.Fatalf("output = %s", buf.String())
		}
	})
}

func TestIsSafeHost(t *testing.T) {
	tests := map[string]bool{
		"example.com":           true,
		"a-b.azurewebsites.net": true,
		"":                      false,
		"bad/host":              false,
		"bad?host":              false,
		"bad@host":              false,
		"-leading.com":          false,
	}
	for host, want := range tests {
		if got := isSafeHost(host); got != want {
			t.Errorf("isSafeHost(%q) = %t, want %t", host, got, want)
		}
	}
}

func probeLogger() (*log.Logger, *bytes.Buffer) {
	buf := &bytes.Buffer{}
	return log.New(log.Options{Out: buf, Format: log.FormatLocal}), buf
}

func probeOptions(logger *log.Logger, h func(az.Command) az.Result, httpDoer HTTPDoer) ProbeOptions {
	return ProbeOptions{
		Az:          &az.Fake{Handler: h},
		Log:         logger,
		HTTP:        httpDoer,
		MaxAttempts: 1,
		Sleep:       func(time.Duration) {},
		RGName:      "rg-mw-dev",
	}
}

func TestFunctionAppProbe(t *testing.T) {
	logger, _ := probeLogger()
	tests := []struct {
		name      string
		app       string
		handler   func(az.Command) az.Result
		wantFails int
		wantSkips int
	}{
		{name: "missing app", app: "", handler: func(az.Command) az.Result { return az.Result{} }, wantFails: 0, wantSkips: 1},
		{name: "not provisioned", app: "fn", handler: func(az.Command) az.Result { return az.Result{ExitCode: 1} }, wantFails: 0, wantSkips: 1},
		{name: "running", app: "fn", handler: func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "properties.state") {
				return az.Result{Stdout: "Running\n"}
			}
			return az.Result{Stdout: "fn\n"}
		}, wantFails: 0, wantSkips: 0},
		{name: "stopped", app: "fn", handler: func(cmd az.Command) az.Result {
			if strings.Contains(strings.Join(cmd.Args, " "), "properties.state") {
				return az.Result{Stdout: "Stopped\n"}
			}
			return az.Result{Stdout: "fn\n"}
		}, wantFails: 1, wantSkips: 0},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			probe := FunctionAppProbe{opts: probeOptions(logger, tt.handler, nil), app: tt.app}
			failures, skips := probe.Run(context.Background())
			if failures != tt.wantFails || skips != tt.wantSkips {
				t.Fatalf("failures=%d skips=%d, want %d/%d", failures, skips, tt.wantFails, tt.wantSkips)
			}
		})
	}
}

func TestBFFProbe(t *testing.T) {
	logger, _ := probeLogger()
	tests := []struct {
		name      string
		fqdn      string
		body      string
		code      int
		wantFails int
		wantSkips int
	}{
		{"missing", "", "", 0, 0, 1},
		{"unsafe", "bad host", "", 0, 1, 0},
		{"valid", "bff.example.com", `{"openapi":"3.0.0"}`, 200, 0, 0},
		{"auth protected", "bff.example.com", "", 401, 0, 0},
		{"invalid body", "bff.example.com", `{"foo":1}`, 200, 1, 0},
		{"http error", "bff.example.com", "", 500, 1, 0},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			httpDoer := fakeHTTP{handler: func(*http.Request) (*http.Response, error) {
				return httpResponse(tt.code, tt.body), nil
			}}
			probe := BFFProbe{opts: probeOptions(logger, func(az.Command) az.Result { return az.Result{} }, httpDoer), fqdn: tt.fqdn}
			failures, skips := probe.Run(context.Background())
			if failures != tt.wantFails || skips != tt.wantSkips {
				t.Fatalf("failures=%d skips=%d", failures, skips)
			}
		})
	}
}

func TestWebProbe(t *testing.T) {
	logger, _ := probeLogger()
	tests := []struct {
		name      string
		url       string
		code      int
		wantFails int
		wantSkips int
	}{
		{"missing", "", 0, 0, 1},
		{"insecure", "http://example.com", 0, 1, 0},
		{"ok", "https://example.com", 200, 0, 0},
		{"error", "https://example.com", 500, 1, 0},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			httpDoer := fakeHTTP{handler: func(*http.Request) (*http.Response, error) {
				return httpResponse(tt.code, "body"), nil
			}}
			probe := WebProbe{opts: probeOptions(logger, func(az.Command) az.Result { return az.Result{} }, httpDoer), url: tt.url}
			failures, skips := probe.Run(context.Background())
			if failures != tt.wantFails || skips != tt.wantSkips {
				t.Fatalf("failures=%d skips=%d", failures, skips)
			}
		})
	}
}

type stubChecker struct {
	codes []int
	calls []string
}

func (s *stubChecker) CheckGroup(_ context.Context, rg string, _ bool) int {
	s.calls = append(s.calls, rg)
	code := 0
	if len(s.codes) > 0 {
		code = s.codes[0]
		s.codes = s.codes[1:]
	}
	return code
}

func telemetryAbsent(cmd az.Command) bool {
	joined := strings.Join(cmd.Args, " ")
	return strings.Contains(joined, "app-insights") ||
		strings.Contains(joined, "functionapp config appsettings") ||
		strings.Contains(joined, "workspace show")
}

func TestRunResources(t *testing.T) {
	t.Run("nothing deployed", func(t *testing.T) {
		opts, buf := newValidateOptions(t, func(cmd az.Command) az.Result {
			if telemetryAbsent(cmd) {
				return az.Result{ExitCode: 1}
			}
			return az.Result{}
		})
		opts.HTTP = fakeHTTP{handler: func(*http.Request) (*http.Response, error) { return httpResponse(500, ""), nil }}
		if code := RunResources(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "no resource groups found") {
			t.Fatalf("output = %s", buf.String())
		}
	})

	t.Run("groups and probes", func(t *testing.T) {
		opts, buf := newValidateOptions(t, func(cmd az.Command) az.Result {
			if cmd.Args[0] == "group" && cmd.Args[1] == "list" {
				return az.Result{Stdout: "rg-mw-dev\nrg-mw-shared\n"}
			}
			return az.Result{}
		})
		opts.HTTP = fakeHTTP{handler: func(*http.Request) (*http.Response, error) { return httpResponse(500, ""), nil }}
		checker := &stubChecker{codes: []int{2, 1}}
		opts.Checker = checker
		if code := RunResources(context.Background(), opts); code != 1 {
			t.Fatalf("code = %d", code)
		}
		if len(checker.calls) != 2 {
			t.Fatalf("checker calls = %v", checker.calls)
		}
		out := buf.String()
		if !strings.Contains(out, "rg-mw-dev: all Succeeded.") || !strings.Contains(out, "rg-mw-shared: not all Succeeded.") {
			t.Fatalf("output = %s", out)
		}
		if !strings.Contains(out, "check(s) FAILED") {
			t.Fatalf("output = %s", out)
		}
	})

	t.Run("absent group counts as skip", func(t *testing.T) {
		opts, buf := newValidateOptions(t, func(cmd az.Command) az.Result {
			if cmd.Args[0] == "group" && cmd.Args[1] == "list" {
				return az.Result{Stdout: "rg-mw-dev\n"}
			}
			if telemetryAbsent(cmd) {
				return az.Result{ExitCode: 1}
			}
			return az.Result{}
		})
		opts.HTTP = fakeHTTP{handler: func(*http.Request) (*http.Response, error) { return httpResponse(500, ""), nil }}
		opts.Checker = &stubChecker{codes: []int{0}}
		if code := RunResources(context.Background(), opts); code != 0 {
			t.Fatalf("code = %d", code)
		}
		if !strings.Contains(buf.String(), "Skipped (not yet provisioned): 9") {
			t.Fatalf("output = %s", buf.String())
		}
	})
}
