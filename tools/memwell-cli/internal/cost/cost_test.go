package cost

import (
	"bytes"
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newOptions(t *testing.T, handler func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	return Options{
		Config: config.FromEnv(t.TempDir(), map[string]string{"BASE_NAME": "mw", "SUBSCRIPTION_ID": "sub"}),
		Log:    logger,
		Az:     &az.Fake{Handler: handler},
		Out:    &bytes.Buffer{},
		Days:   7,
		Now:    func() time.Time { return time.Date(2026, 12, 19, 12, 0, 0, 0, time.UTC) },
	}, buf
}

func usageHandler(body string) func(az.Command) az.Result {
	return func(cmd az.Command) az.Result {
		if cmd.Args[0] == "consumption" {
			return az.Result{Stdout: body}
		}
		return az.Result{}
	}
}

func TestRunAggregatesCost(t *testing.T) {
	opts, buf := newOptions(t, usageHandler(`[{"pretaxCost":"1.50"},{"pretaxCost":2.25},{"pretaxCost":null},{"other":1}]`))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "Month-to-date cost (last 7 days): $3.75") {
		t.Fatalf("output = %q", out)
	}
	if !strings.Contains(out, "excluded from totals") {
		t.Fatalf("missing unavailable warning: %q", out)
	}
	fake := opts.Az.(*az.Fake)
	calls := fake.Captured()
	if len(calls) != 1 {
		t.Fatalf("captures = %d", len(calls))
	}
	args := strings.Join(calls[0].Args, " ")
	if !strings.Contains(args, "--start-date 2026-12-12") || !strings.Contains(args, "--end-date 2026-12-19") {
		t.Fatalf("args = %s", args)
	}
}

func TestRunGroupsByEnvironmentResourceServiceAndCostType(t *testing.T) {
	rows := `[
		{"pretaxCost":"4.00","currency":"USD","usageStart":"2026-12-18T00:00:00Z","usageEnd":"2026-12-18T23:00:00Z",
		 "resourceGroup":"rg-mw-dev","instanceName":"ca-mw-dev","consumedService":"Microsoft.App","meterCategory":"Container Apps","meterName":"vCPU Duration","chargeType":"Usage"},
		{"pretaxCost":"5.00","currency":"USD","usageStart":"2026-12-18T00:00:00Z","usageEnd":"2026-12-18T23:00:00Z",
		 "resourceGroup":"rg-mw-shared","instanceName":"acrmw","consumedService":"Microsoft.ContainerRegistry","meterCategory":"Container Registry","meterName":"Basic","chargeType":"Recurring"},
		{"pretaxCost":"1.25","currency":"USD","usageStart":"2026-12-18T00:00:00Z","usageEnd":"2026-12-18T23:00:00Z",
		 "resourceGroup":"other-rg","instanceName":"st-misc","consumedService":"Microsoft.Storage","meterCategory":"Storage","meterName":"Hot LRS"}
	]`
	opts, buf := newOptions(t, usageHandler(rows))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	out := buf.String()
	for _, want := range []string{
		"By environment:",
		"shared: $5.00",
		"dev: $4.00",
		"unknown: $1.25",
		"By resource:",
		"rg-mw-dev/ca-mw-dev: $4.00",
		"By service/meter:",
		"Microsoft.ContainerRegistry / Container Registry / Basic: $5.00",
		"By cost type:",
		"recurring: $5.00",
		"usage: $5.25",
		"Period: 2026-12-12 to 2026-12-19",
		"currency: USD",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "stale") {
		t.Fatalf("recent data marked stale: %s", out)
	}
}

func TestRunJSONFormat(t *testing.T) {
	rows := `[{"pretaxCost":2.5,"currency":"EUR","usageStart":"2026-12-18","resourceGroup":"rg-mw-dev","instanceName":"ca-mw-dev","consumedService":"Microsoft.App","meterName":"vCPU"}]`
	opts, _ := newOptions(t, usageHandler(rows))
	opts.Format = "json"
	out := opts.Out.(*bytes.Buffer)
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var report Report
	if err := json.Unmarshal(out.Bytes(), &report); err != nil {
		t.Fatalf("invalid json: %v\n%s", err, out.String())
	}
	if report.TotalCost != 2.5 || report.Currency != "EUR" || report.Rows != 1 {
		t.Fatalf("report = %+v", report)
	}
	if len(report.Environments) != 1 || report.Environments[0].Key != "dev" {
		t.Fatalf("environments = %+v", report.Environments)
	}
	if len(report.CostTypes) != 1 || report.CostTypes[0].Key != "usage" {
		t.Fatalf("costTypes = %+v", report.CostTypes)
	}
}

func TestRunMarkdownFormat(t *testing.T) {
	rows := `[{"pretaxCost":1,"currency":"USD","usageStart":"2026-12-18","resourceGroup":"rg-mw-dev","instanceName":"ca-mw-dev"}]`
	opts, _ := newOptions(t, usageHandler(rows))
	opts.Format = "markdown"
	out := opts.Out.(*bytes.Buffer)
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	for _, want := range []string{"## Azure cost report", "| dev | 1.00 | 1 | 0 |", "Budgets are alert thresholds, not spending caps."} {
		if !strings.Contains(out.String(), want) {
			t.Errorf("markdown missing %q:\n%s", want, out.String())
		}
	}
}

func TestRunInvalidFormat(t *testing.T) {
	opts, buf := newOptions(t, usageHandler(`[{"pretaxCost":1}]`))
	opts.Format = "xml"
	if code := Run(context.Background(), opts); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Unknown cost format") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunCostQueryFailure(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		if cmd.Args[0] == "consumption" {
			return az.Result{ExitCode: 1, Stderr: "denied"}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Cost query failed") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunUnparseableCost(t *testing.T) {
	opts, buf := newOptions(t, usageHandler("{not json"))
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Could not parse cost response.") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunEmptyCostResponse(t *testing.T) {
	opts, buf := newOptions(t, usageHandler(""))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "$0.00") {
		t.Fatalf("output = %q", out)
	}
	if !strings.Contains(out, "No usage rows returned") {
		t.Fatalf("zero usage not reported: %q", out)
	}
}

func TestRunMissingAllCostsFailsClearly(t *testing.T) {
	opts, buf := newOptions(t, usageHandler(`[{"usageStart":"2026-12-18","pretaxCost":null},{"foo":1}]`))
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Cost data unavailable") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunDelayedDataWarnsWithoutFabricating(t *testing.T) {
	rows := `[{"pretaxCost":"3.00","currency":"USD","usageStart":"2026-12-01T00:00:00Z","usageEnd":"2026-12-01T23:00:00Z","resourceGroup":"rg-mw-dev"}]`
	opts, buf := newOptions(t, usageHandler(rows))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	if !strings.Contains(out, "may be delayed/stale") || !strings.Contains(out, "2026-12-01T23:00:00Z") {
		t.Fatalf("output = %q", out)
	}
	if !strings.Contains(out, "Latest usage: 2026-12-01T23:00:00Z") {
		t.Fatalf("output = %q", out)
	}
}

func TestRunMissingUsageDatesWarnsFreshnessUnavailable(t *testing.T) {
	opts, buf := newOptions(t, usageHandler(`[{"pretaxCost":"1.00"}]`))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "freshness is unavailable") {
		t.Fatalf("output = %q", buf.String())
	}
}
