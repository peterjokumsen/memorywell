package validate

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newTelemetryProbeOptions(t *testing.T, handler func(az.Command) az.Result) (telemetryProbeOptions, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	return telemetryProbeOptions{
		Config: config.FromEnv(t.TempDir(), map[string]string{
			"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub",
		}),
		Log: logger,
		Az:  &az.Fake{Handler: handler},
	}, buf
}

func TestAppInsightsProbe(t *testing.T) {
	tests := []struct {
		name      string
		handler   func(az.Command) az.Result
		wantFails int
		wantSkips int
		wantOut   string
	}{
		{
			name:      "not provisioned",
			handler:   func(az.Command) az.Result { return az.Result{ExitCode: 1} },
			wantSkips: 1,
			wantOut:   "skipped (not provisioned yet)",
		},
		{
			name: "configured",
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: `{"name":"ai-mw-dev","connectionString":"InstrumentationKey=abc"}`}
			},
			wantOut: "configured",
		},
		{
			name: "missing connection string",
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: `{"name":"ai-mw-dev","connectionString":""}`}
			},
			wantFails: 1,
			wantOut:   "connection string is missing",
		},
		{
			name: "malformed response",
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: "{bad"}
			},
			wantFails: 1,
			wantOut:   "could not parse",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newTelemetryProbeOptions(t, tt.handler)
			failures, skips := (AppInsightsProbe{opts: opts}).Run(context.Background())
			if failures != tt.wantFails || skips != tt.wantSkips {
				t.Fatalf("failures=%d skips=%d, want %d/%d", failures, skips, tt.wantFails, tt.wantSkips)
			}
			if !strings.Contains(buf.String(), tt.wantOut) {
				t.Fatalf("output missing %q: %s", tt.wantOut, buf.String())
			}
		})
	}
}

func TestAppTelemetryConfigProbe(t *testing.T) {
	healthyFunctionSettings := `[
		{"name":"APPLICATIONINSIGHTS_CONNECTION_STRING","value":"InstrumentationKey=abc"},
		{"name":"OTEL_SERVICE_NAME","value":"memorywell-functions"},
		{"name":"OTEL_TRACES_SAMPLER_ARG","value":"0.25"},
		{"name":"Logging__LogLevel__Default","value":"Warning"}
	]`
	healthyContainerEnv := `[
		{"name":"APPLICATIONINSIGHTS_CONNECTION_STRING","value":"InstrumentationKey=abc"},
		{"name":"OTEL_SERVICE_NAME","value":"memorywell-api"},
		{"name":"OTEL_TRACES_SAMPLER_ARG","value":"1.0"},
		{"name":"Logging__LogLevel__Default","value":"Information"}
	]`
	tests := []struct {
		name      string
		probe     AppTelemetryConfigProbe
		handler   func(az.Command) az.Result
		wantFails int
		wantSkips int
		wantOut   string
	}{
		{
			name:      "missing app skipped",
			probe:     AppTelemetryConfigProbe{kind: "functions", service: "memorywell-functions"},
			handler:   func(az.Command) az.Result { return az.Result{} },
			wantSkips: 1,
			wantOut:   "skipped (not provisioned yet)",
		},
		{
			name:  "functions configured",
			probe: AppTelemetryConfigProbe{kind: "functions", appName: "func-mw-dev", service: "memorywell-functions"},
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: healthyFunctionSettings}
			},
			wantOut: "configured",
		},
		{
			name:  "missing settings fail",
			probe: AppTelemetryConfigProbe{kind: "bff", appName: "bff-mw-dev", service: "memorywell-bff"},
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: `[{"name":"OTEL_SERVICE_NAME","value":"memorywell-bff"}]`}
			},
			wantFails: 1,
			wantOut:   "missing telemetry settings",
		},
		{
			name:  "service mismatch fail",
			probe: AppTelemetryConfigProbe{kind: "functions", appName: "func-mw-dev", service: "memorywell-functions"},
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: strings.ReplaceAll(healthyFunctionSettings, "memorywell-functions", "wrong-service")}
			},
			wantFails: 1,
			wantOut:   "OTEL_SERVICE_NAME=wrong-service",
		},
		{
			name:  "container app configured",
			probe: AppTelemetryConfigProbe{kind: "containerapp", appName: "ca-mw-dev", service: "memorywell-api"},
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: healthyContainerEnv}
			},
			wantOut: "configured",
		},
		{
			name:  "container app malformed",
			probe: AppTelemetryConfigProbe{kind: "containerapp", appName: "ca-mw-dev", service: "memorywell-api"},
			handler: func(az.Command) az.Result {
				return az.Result{Stdout: "{bad"}
			},
			wantFails: 1,
			wantOut:   "could not parse",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newTelemetryProbeOptions(t, tt.handler)
			probe := tt.probe
			probe.opts = opts
			failures, skips := probe.Run(context.Background())
			if failures != tt.wantFails || skips != tt.wantSkips {
				t.Fatalf("failures=%d skips=%d, want %d/%d", failures, skips, tt.wantFails, tt.wantSkips)
			}
			if !strings.Contains(buf.String(), tt.wantOut) {
				t.Fatalf("output missing %q: %s", tt.wantOut, buf.String())
			}
		})
	}
}

func TestTelemetryIngestionProbe(t *testing.T) {
	tests := []struct {
		name      string
		handler   func(az.Command) az.Result
		wantFails int
		wantSkips int
		wantOut   string
	}{
		{
			name:      "workspace absent skips",
			handler:   func(az.Command) az.Result { return az.Result{ExitCode: 1} },
			wantSkips: 1,
			wantOut:   "skipped (Log Analytics workspace not provisioned yet)",
		},
		{
			name: "workspace without customer id",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "workspace show") {
					return az.Result{Stdout: ""}
				}
				return az.Result{}
			},
			wantFails: 1,
			wantOut:   "no customerId",
		},
		{
			name: "recent telemetry found",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "workspace show") {
					return az.Result{Stdout: "guid\n"}
				}
				if strings.Contains(strings.Join(cmd.Args, " "), "log-analytics query") {
					return az.Result{Stdout: `[{"count":42}]`}
				}
				return az.Result{}
			},
			wantOut: "42 row(s)",
		},
		{
			name: "zero rows fails",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "workspace show") {
					return az.Result{Stdout: "guid\n"}
				}
				return az.Result{Stdout: `[{"count":0}]`}
			},
			wantFails: 1,
			wantOut:   "no telemetry rows found",
		},
		{
			name: "query failure fails",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "workspace show") {
					return az.Result{Stdout: "guid\n"}
				}
				return az.Result{ExitCode: 1}
			},
			wantFails: 1,
			wantOut:   "probe failed",
		},
		{
			name: "malformed query response fails",
			handler: func(cmd az.Command) az.Result {
				if strings.Contains(strings.Join(cmd.Args, " "), "workspace show") {
					return az.Result{Stdout: "guid\n"}
				}
				return az.Result{Stdout: "not-json"}
			},
			wantFails: 1,
			wantOut:   "could not parse query response",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf := newTelemetryProbeOptions(t, tt.handler)
			failures, skips := (TelemetryIngestionProbe{opts: opts}).Run(context.Background())
			if failures != tt.wantFails || skips != tt.wantSkips {
				t.Fatalf("failures=%d skips=%d, want %d/%d", failures, skips, tt.wantFails, tt.wantSkips)
			}
			if !strings.Contains(buf.String(), tt.wantOut) {
				t.Fatalf("output missing %q: %s", tt.wantOut, buf.String())
			}
		})
	}
}

func TestRunTelemetry(t *testing.T) {
	opts, buf := newValidateOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "app-insights"):
			return az.Result{ExitCode: 1}
		case strings.Contains(joined, "functionapp config appsettings"):
			return az.Result{ExitCode: 1}
		case strings.Contains(joined, "containerapp show"):
			return az.Result{ExitCode: 1}
		case strings.Contains(joined, "workspace show"):
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	})
	if code := RunTelemetry(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if !strings.Contains(buf.String(), "Skipped (not yet provisioned): 5") {
		t.Fatalf("output = %s", buf.String())
	}
}
