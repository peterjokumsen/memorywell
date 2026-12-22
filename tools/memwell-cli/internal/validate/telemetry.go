package validate

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

type telemetryProbeOptions struct {
	Config config.Config
	Log    interface {
		Info(string)
		Success(string)
		Error(string)
	}
	Az      az.Runner
	Outputs *config.Outputs
}

const skippedNotProvisioned = ": skipped (not provisioned yet)."

type appInsightsInfo struct {
	Name             string `json:"name"`
	ConnectionString string `json:"connectionString"`
}

type appSetting struct {
	Name  string `json:"name"`
	Value string `json:"value"`
}

type containerEnv struct {
	Name  string `json:"name"`
	Value string `json:"value"`
}

type AppInsightsProbe struct{ opts telemetryProbeOptions }

func (p AppInsightsProbe) Run(ctx context.Context) (int, int) {
	name := fmt.Sprintf("ai-%s-%s", p.opts.Config.BaseName, p.opts.Config.Environment)
	result := p.opts.Az.Capture(ctx, az.AZ(
		"monitor", "app-insights", "component", "show",
		"--app", name, flagResourceGroup, p.opts.Config.RGName,
		flagQuery, "{name:name,connectionString:properties.ConnectionString}", "-o", "json",
	), false)
	if result.ExitCode != 0 {
		p.opts.Log.Info("Application Insights: skipped (not provisioned yet).")
		return 0, 1
	}
	var info appInsightsInfo
	if err := json.Unmarshal([]byte(result.Stdout), &info); err != nil {
		p.opts.Log.Error("Application Insights: could not parse configuration response.")
		return 1, 0
	}
	if strings.TrimSpace(info.ConnectionString) == "" {
		p.opts.Log.Error("Application Insights " + name + ": connection string is missing.")
		return 1, 0
	}
	p.opts.Log.Success("Application Insights " + name + ": configured.")
	return 0, 0
}

type AppTelemetryConfigProbe struct {
	opts    telemetryProbeOptions
	kind    string
	appName string
	service string
}

func (p AppTelemetryConfigProbe) Run(ctx context.Context) (int, int) {
	if p.appName == "" {
		p.opts.Log.Info(p.label() + skippedNotProvisioned)
		return 0, 1
	}
	settings, skipped, errMessage := p.readSettings(ctx)
	if skipped {
		p.opts.Log.Info(p.label() + skippedNotProvisioned)
		return 0, 1
	}
	if errMessage != "" {
		p.opts.Log.Error(errMessage)
		return 1, 0
	}
	return p.validateSettings(settings)
}

func (p AppTelemetryConfigProbe) readSettings(ctx context.Context) (map[string]string, bool, string) {
	if p.kind == "containerapp" {
		return p.readContainerSettings(ctx)
	}
	return p.readFunctionSettings(ctx)
}

func (p AppTelemetryConfigProbe) readContainerSettings(ctx context.Context) (map[string]string, bool, string) {
	result := p.opts.Az.Capture(ctx, az.AZ(
		"containerapp", "show", "--name", p.appName, flagResourceGroup, p.opts.Config.RGName,
		flagQuery, "properties.template.containers[0].env", "-o", "json",
	), false)
	if result.ExitCode != 0 {
		return nil, true, ""
	}
	var env []containerEnv
	if err := json.Unmarshal([]byte(result.Stdout), &env); err != nil {
		return nil, false, p.label() + ": could not parse container app telemetry settings."
	}
	return envSettings(env), false, ""
}

func (p AppTelemetryConfigProbe) readFunctionSettings(ctx context.Context) (map[string]string, bool, string) {
	result := p.opts.Az.Capture(ctx, az.AZ(
		"functionapp", "config", "appsettings", "list",
		"--name", p.appName, flagResourceGroup, p.opts.Config.RGName,
		flagQuery, "[].{name:name,value:value}", "-o", "json",
	), false)
	if result.ExitCode != 0 {
		return nil, true, ""
	}
	var entries []appSetting
	if err := json.Unmarshal([]byte(result.Stdout), &entries); err != nil {
		return nil, false, p.label() + ": could not parse app telemetry settings."
	}
	settings := map[string]string{}
	for _, entry := range entries {
		settings[entry.Name] = entry.Value
	}
	return settings, false, ""
}

func envSettings(env []containerEnv) map[string]string {
	settings := map[string]string{}
	for _, entry := range env {
		settings[entry.Name] = entry.Value
	}
	return settings
}

func (p AppTelemetryConfigProbe) validateSettings(settings map[string]string) (int, int) {
	required := []string{
		"APPLICATIONINSIGHTS_CONNECTION_STRING",
		"OTEL_SERVICE_NAME",
		"OTEL_TRACES_SAMPLER_ARG",
		"Logging__LogLevel__Default",
	}
	var missing []string
	for _, key := range required {
		if strings.TrimSpace(settings[key]) == "" {
			missing = append(missing, key)
		}
	}
	if len(missing) > 0 {
		p.opts.Log.Error(p.label() + ": missing telemetry settings: " + strings.Join(missing, ", "))
		return 1, 0
	}
	if settings["OTEL_SERVICE_NAME"] != p.service {
		p.opts.Log.Error(p.label() + ": OTEL_SERVICE_NAME=" + settings["OTEL_SERVICE_NAME"] + " (expected " + p.service + ").")
		return 1, 0
	}
	p.opts.Log.Success(p.label() + ": OpenTelemetry export, service name and sampling configured.")
	return 0, 0
}

func (p AppTelemetryConfigProbe) label() string {
	switch p.kind {
	case "containerapp":
		return "API telemetry"
	case "bff":
		return "BFF telemetry"
	default:
		return "Functions telemetry"
	}
}

type TelemetryIngestionProbe struct{ opts telemetryProbeOptions }

func (p TelemetryIngestionProbe) Run(ctx context.Context) (int, int) {
	workspaceName := fmt.Sprintf("log-%s-%s", p.opts.Config.BaseName, p.opts.Config.Environment)
	workspace := p.opts.Az.Capture(ctx, az.AZ(
		"monitor", "log-analytics", "workspace", "show",
		flagResourceGroup, p.opts.Config.RGName,
		"--workspace-name", workspaceName,
		flagQuery, "customerId", "-o", "tsv",
	), false)
	if workspace.ExitCode != 0 {
		p.opts.Log.Info("Telemetry ingestion: skipped (Log Analytics workspace not provisioned yet).")
		return 0, 1
	}
	customerID := strings.TrimSpace(workspace.Stdout)
	if customerID == "" {
		p.opts.Log.Error("Telemetry ingestion: Log Analytics workspace has no customerId.")
		return 1, 0
	}
	query := "union AppTraces, AppRequests, AppDependencies, AppExceptions, AppMetrics | where TimeGenerated > ago(24h) | summarize count=count()"
	result := p.opts.Az.Capture(ctx, az.AZ(
		"monitor", "log-analytics", "query",
		"--workspace", customerID,
		"--analytics-query", query,
		"-o", "json",
	), false)
	if result.ExitCode != 0 {
		p.opts.Log.Error("Telemetry ingestion probe failed (requires Log Analytics Reader).")
		return 1, 0
	}
	count, ok := parseTelemetryCount(result.Stdout)
	if !ok {
		p.opts.Log.Error("Telemetry ingestion: could not parse query response.")
		return 1, 0
	}
	if count <= 0 {
		p.opts.Log.Error("Telemetry ingestion: no telemetry rows found in the last 24h.")
		return 1, 0
	}
	p.opts.Log.Success(fmt.Sprintf("Telemetry ingestion: %.0f row(s) in the last 24h.", count))
	return 0, 0
}

func parseTelemetryCount(stdout string) (float64, bool) {
	trimmed := strings.TrimSpace(stdout)
	if trimmed == "" {
		return 0, false
	}
	var rows []map[string]any
	if err := json.Unmarshal([]byte(trimmed), &rows); err != nil {
		return 0, false
	}
	if len(rows) == 0 {
		return 0, true
	}
	for key, value := range rows[0] {
		if !strings.EqualFold(key, "count") {
			continue
		}
		switch number := value.(type) {
		case float64:
			return number, true
		case json.Number:
			parsed, err := number.Float64()
			if err == nil {
				return parsed, true
			}
		case string:
			var parsed float64
			if _, err := fmt.Sscanf(number, "%f", &parsed); err == nil {
				return parsed, true
			}
		}
	}
	return 0, false
}

func telemetryProbes(opts Options, outputs *config.Outputs) []Probe {
	probeOpts := telemetryProbeOptions{
		Config:  opts.Config,
		Log:     opts.Log,
		Az:      opts.Az,
		Outputs: outputs,
	}
	return []Probe{
		AppInsightsProbe{opts: probeOpts},
		AppTelemetryConfigProbe{
			opts:    probeOpts,
			kind:    "functions",
			appName: outputs.GetString("functions.functionAppName"),
			service: "memorywell-functions",
		},
		AppTelemetryConfigProbe{
			opts:    probeOpts,
			kind:    "bff",
			appName: outputs.GetString("bff.functionAppName"),
			service: "memorywell-bff",
		},
		AppTelemetryConfigProbe{
			opts:    probeOpts,
			kind:    "containerapp",
			appName: outputs.GetString("containerapp.appName"),
			service: "memorywell-api",
		},
		TelemetryIngestionProbe{opts: probeOpts},
	}
}

// RunTelemetry runs read-only Application Insights configuration and recent
// ingestion probes.
func RunTelemetry(ctx context.Context, opts Options) int {
	opts.Log.InitCommandLog("validate-telemetry")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))
	outputs, err := config.LoadOutputs(opts.Config.OutputsPath())
	if err != nil {
		opts.Log.Warn("Could not read outputs: " + err.Error())
	}
	failures, skips := 0, 0
	for _, probe := range telemetryProbes(opts, outputs) {
		probeFailures, probeSkips := probe.Run(ctx)
		failures += probeFailures
		skips += probeSkips
	}
	opts.Log.Step("Summary")
	opts.Log.Info(fmt.Sprintf("Skipped (not yet provisioned): %d", skips))
	if failures == 0 {
		opts.Log.Success("All telemetry checks passed.")
		return 0
	}
	opts.Log.Error(fmt.Sprintf("%d telemetry check(s) FAILED.", failures))
	return 1
}
