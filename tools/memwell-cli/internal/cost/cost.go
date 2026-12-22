// Package cost reports Azure spend for the configured subscription by
// environment, resource, service/meter and cost type.
package cost

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	staleAfter = 48 * time.Hour
	dateLayout = "2006-01-02"
)

// Options are the dependencies for one cost run.
type Options struct {
	Config config.Config
	Log    *log.Logger
	Az     az.Runner
	Out    io.Writer
	Days   int
	Format string
	Now    func() time.Time
}

// GroupTotal is one grouped cost line.
type GroupTotal struct {
	Key         string  `json:"key"`
	Cost        float64 `json:"cost"`
	Rows        int     `json:"rows"`
	Unavailable int     `json:"unavailable"`
}

// Report is the machine-readable cost summary.
type Report struct {
	PeriodStart  string       `json:"periodStart"`
	PeriodEnd    string       `json:"periodEnd"`
	Currency     string       `json:"currency"`
	TotalCost    float64      `json:"totalCost"`
	Rows         int          `json:"rows"`
	KnownRows    int          `json:"knownRows"`
	Unavailable  int          `json:"unavailableRows"`
	LatestUsage  string       `json:"latestUsage,omitempty"`
	Stale        bool         `json:"stale"`
	Warnings     []string     `json:"warnings,omitempty"`
	Environments []GroupTotal `json:"environments"`
	Resources    []GroupTotal `json:"resources"`
	Services     []GroupTotal `json:"services"`
	CostTypes    []GroupTotal `json:"costTypes"`
}

type usageRow struct {
	usageStart       time.Time
	usageEnd         time.Time
	resourceGroup    string
	instanceName     string
	consumedService  string
	meterCategory    string
	meterSubCategory string
	meterName        string
	product          string
	currency         string
	unit             string
	chargeType       string
	cost             float64
	hasCost          bool
}

// Run queries Azure Cost Management and prints a grouped cost report.
func Run(ctx context.Context, opts Options) int {
	now := opts.Now
	if now == nil {
		now = time.Now
	}
	days := opts.Days
	if days <= 0 {
		days = 30
	}
	if opts.Out == nil {
		opts.Out = os.Stdout
	}

	opts.Log.InitCommandLog("cost")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))

	opts.Log.Info("Querying cost for the last " + strconv.Itoa(days) + " day(s)...")
	end := now()
	start := end.AddDate(0, 0, -days)
	result := opts.Az.Capture(ctx, az.AZ(
		"consumption", "usage", "list",
		"--start-date", start.Format(dateLayout),
		"--end-date", end.Format(dateLayout),
		"-o", "json",
	), false)
	if result.ExitCode != 0 {
		opts.Log.Error("Cost query failed (requires Cost Management Reader).")
		return 1
	}
	rows, ok := parseRows(result.Stdout)
	if !ok {
		opts.Log.Error("Could not parse cost response.")
		return 1
	}

	report := buildReport(rows, start, end, opts.Config.BaseName, now())
	if report.Rows > 0 && report.KnownRows == 0 {
		opts.Log.Error("Cost data unavailable: all " + strconv.Itoa(report.Rows) + " usage row(s) lacked a cost value.")
		return 1
	}

	switch strings.ToLower(strings.TrimSpace(opts.Format)) {
	case "", "text":
		printText(opts, report, days)
	case "json":
		if err := writeJSON(opts.Out, report); err != nil {
			opts.Log.Error(err.Error())
			return 1
		}
	case "markdown", "md":
		writeMarkdown(opts.Out, report, days)
	default:
		opts.Log.Error("Unknown cost format: " + opts.Format + " (expected text, json or markdown)")
		return 2
	}
	return 0
}

func parseRows(stdout string) ([]usageRow, bool) {
	if strings.TrimSpace(stdout) == "" {
		return nil, true
	}
	var items []map[string]any
	decoder := json.NewDecoder(strings.NewReader(stdout))
	decoder.UseNumber()
	if err := decoder.Decode(&items); err != nil {
		return nil, false
	}
	rows := make([]usageRow, 0, len(items))
	for _, item := range items {
		cost, hasCost := costValue(item["pretaxCost"])
		if !hasCost {
			cost, hasCost = firstCostValue(item, "pretax_cost", "cost", "amount", "paygCost", "payg_cost")
		}
		row := usageRow{
			usageStart:       parseTime(stringField(item, "usageStart", "usage_start", "date", "usageDate", "usage_date")),
			usageEnd:         parseTime(stringField(item, "usageEnd", "usage_end")),
			resourceGroup:    stringField(item, "resourceGroup", "resource_group", "resourceGroupName", "resource_group_name"),
			instanceName:     stringField(item, "instanceName", "instance_name", "resourceName", "resource_name", "name"),
			consumedService:  stringField(item, "consumedService", "consumed_service", "serviceName", "service_name"),
			meterCategory:    stringField(item, "meterCategory", "meter_category", "service", "category"),
			meterSubCategory: stringField(item, "meterSubCategory", "meter_sub_category"),
			meterName:        stringField(item, "meterName", "meter_name", "meter"),
			product:          stringField(item, "product", "productName", "product_name"),
			currency:         stringField(item, "currency", "currencyCode", "currency_code"),
			unit:             stringField(item, "unitOfMeasure", "unit_of_measure", "unit"),
			chargeType:       stringField(item, "chargeType", "charge_type", "costType", "cost_type", "frequency", "pricingModel", "pricing_model"),
			cost:             cost,
			hasCost:          hasCost,
		}
		if row.usageEnd.IsZero() {
			row.usageEnd = row.usageStart
		}
		rows = append(rows, row)
	}
	return rows, true
}

type reportAccumulator struct {
	report     Report
	envTotals  map[string]*GroupTotal
	resTotals  map[string]*GroupTotal
	svcTotals  map[string]*GroupTotal
	typeTotals map[string]*GroupTotal
	currencies map[string]bool
	latest     time.Time
	latestRaw  string
	baseName   string
}

func buildReport(rows []usageRow, start, end time.Time, baseName string, now time.Time) Report {
	acc := &reportAccumulator{
		report: Report{
			PeriodStart:  start.UTC().Format(dateLayout),
			PeriodEnd:    end.UTC().Format(dateLayout),
			Rows:         len(rows),
			Environments: []GroupTotal{},
			Resources:    []GroupTotal{},
			Services:     []GroupTotal{},
			CostTypes:    []GroupTotal{},
		},
		envTotals:  map[string]*GroupTotal{},
		resTotals:  map[string]*GroupTotal{},
		svcTotals:  map[string]*GroupTotal{},
		typeTotals: map[string]*GroupTotal{},
		currencies: map[string]bool{},
		baseName:   baseName,
	}
	for _, row := range rows {
		acc.addRow(row)
	}
	acc.report.Currency = joinSorted(acc.currencies)
	acc.report.Warnings = acc.warnings(now)
	acc.report.Environments = sortedTotals(acc.envTotals)
	acc.report.Resources = sortedTotals(acc.resTotals)
	acc.report.Services = sortedTotals(acc.svcTotals)
	acc.report.CostTypes = sortedTotals(acc.typeTotals)
	return acc.report
}

func (a *reportAccumulator) addRow(row usageRow) {
	if row.currency != "" {
		a.currencies[row.currency] = true
	}
	if row.hasCost {
		a.report.TotalCost += row.cost
		a.report.KnownRows++
	} else {
		a.report.Unavailable++
	}
	rowTime := row.usageEnd
	if rowTime.IsZero() {
		rowTime = row.usageStart
	}
	if !rowTime.IsZero() && rowTime.After(a.latest) {
		a.latest = rowTime
		a.latestRaw = rowTime.UTC().Format("2006-01-02T15:04:05Z")
	}
	addTotal(a.envTotals, environmentKey(row.resourceGroup, a.baseName), row)
	addTotal(a.resTotals, resourceKey(row), row)
	addTotal(a.svcTotals, serviceKey(row), row)
	addTotal(a.typeTotals, classifyCostType(row), row)
}

func (a *reportAccumulator) warnings(now time.Time) []string {
	var warnings []string
	switch {
	case a.report.Rows == 0:
		warnings = append(warnings,
			"No usage rows returned for the requested window; this may be zero usage or delayed data.")
	case a.latest.IsZero():
		warnings = append(warnings,
			"Usage period is missing from all rows; cost freshness is unavailable.")
	default:
		a.report.LatestUsage = a.latestRaw
		if a.latest.Before(now.Add(-staleAfter)) {
			a.report.Stale = true
			warnings = append(warnings,
				"Cost data may be delayed/stale; latest usage is "+a.report.LatestUsage+".")
		}
	}
	if a.report.Unavailable > 0 {
		warnings = append(warnings,
			fmt.Sprintf("%d row(s) had no usable cost value and are excluded from totals (not treated as zero).", a.report.Unavailable))
	}
	return warnings
}

func addTotal(groups map[string]*GroupTotal, key string, row usageRow) {
	total, ok := groups[key]
	if !ok {
		total = &GroupTotal{Key: key}
		groups[key] = total
	}
	total.Rows++
	if row.hasCost {
		total.Cost += row.cost
	} else {
		total.Unavailable++
	}
}

func sortedTotals(groups map[string]*GroupTotal) []GroupTotal {
	result := make([]GroupTotal, 0, len(groups))
	for _, total := range groups {
		result = append(result, *total)
	}
	sort.Slice(result, func(i, j int) bool {
		if result[i].Cost != result[j].Cost {
			return result[i].Cost > result[j].Cost
		}
		return result[i].Key < result[j].Key
	})
	return result
}

func environmentKey(resourceGroup, baseName string) string {
	if resourceGroup == "" {
		return "unknown"
	}
	if baseName != "" {
		prefix := "rg-" + baseName + "-"
		if strings.HasPrefix(resourceGroup, prefix) {
			if env := strings.TrimPrefix(resourceGroup, prefix); env != "" {
				return env
			}
		}
	}
	if strings.HasSuffix(resourceGroup, "-shared") {
		return "shared"
	}
	return "unknown"
}

func resourceKey(row usageRow) string {
	name := row.instanceName
	if name == "" {
		name = "(unnamed)"
	}
	if row.resourceGroup != "" {
		return row.resourceGroup + "/" + name
	}
	return name
}

func serviceKey(row usageRow) string {
	parts := []string{row.consumedService, row.meterCategory, row.meterName}
	if len(parts[0]) == 0 && len(parts[1]) == 0 && len(parts[2]) == 0 {
		if row.product != "" {
			return row.product
		}
		return "unknown"
	}
	var nonEmpty []string
	for _, part := range parts {
		if part != "" {
			nonEmpty = append(nonEmpty, part)
		}
	}
	return strings.Join(nonEmpty, " / ")
}

func classifyCostType(row usageRow) string {
	explicit := strings.ToLower(strings.TrimSpace(row.chargeType))
	if explicit != "" {
		switch {
		case strings.Contains(explicit, "recurr"), strings.Contains(explicit, "reserv"),
			strings.Contains(explicit, "commit"), strings.Contains(explicit, "purchase"):
			return "recurring"
		case strings.Contains(explicit, "usage"), strings.Contains(explicit, "consum"),
			strings.Contains(explicit, "overage"):
			return "usage"
		default:
			return explicit
		}
	}
	text := strings.ToLower(strings.Join([]string{
		row.consumedService, row.meterCategory, row.meterName, row.product,
	}, " "))
	switch {
	case strings.Contains(text, "reservation"), strings.Contains(text, "savings plan"),
		strings.Contains(text, "commitment"):
		return "recurring"
	case strings.Contains(text, "containerregistry") && strings.Contains(text, "basic"):
		return "recurring"
	case strings.Contains(text, "servicebus") && (strings.Contains(text, "standard") || strings.Contains(text, "namespace")):
		return "recurring"
	default:
		return "usage"
	}
}

func printText(opts Options, report Report, days int) {
	opts.Log.Success("Month-to-date cost (last " + strconv.Itoa(days) + " days): " + formatMoney(report.TotalCost, report.Currency))
	opts.Log.Info("Period: " + report.PeriodStart + " to " + report.PeriodEnd +
		" | rows: " + strconv.Itoa(report.Rows) +
		" | known: " + strconv.Itoa(report.KnownRows) +
		" | unavailable: " + strconv.Itoa(report.Unavailable) +
		" | currency: " + displayCurrency(report.Currency))
	if report.LatestUsage != "" {
		opts.Log.Info("Latest usage: " + report.LatestUsage)
	}
	for _, warning := range report.Warnings {
		opts.Log.Warn(warning)
	}
	printGroups(opts, "By environment", report.Environments, report.Currency)
	printGroups(opts, "By resource", report.Resources, report.Currency)
	printGroups(opts, "By service/meter", report.Services, report.Currency)
	printGroups(opts, "By cost type", report.CostTypes, report.Currency)
	opts.Log.Info("Budgets are alert thresholds, not spending caps.")
	opts.Log.Info("Expected idle cost with no environment deployed: $0 (ACR removed/teardownable).")
}

func printGroups(opts Options, heading string, groups []GroupTotal, currency string) {
	opts.Log.Step(heading + ":")
	if len(groups) == 0 {
		opts.Log.Info("  (none)")
		return
	}
	for _, group := range groups {
		line := fmt.Sprintf("  %s: %s (%d row(s)", group.Key, formatMoney(group.Cost, currency), group.Rows)
		if group.Unavailable > 0 {
			line += fmt.Sprintf(", %d unavailable", group.Unavailable)
		}
		line += ")"
		opts.Log.Info(line)
	}
}

func writeJSON(out io.Writer, report Report) error {
	data, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		return fmt.Errorf("encode cost report: %w", err)
	}
	_, err = fmt.Fprintln(out, string(data))
	return err
}

func writeMarkdown(out io.Writer, report Report, days int) {
	fmt.Fprintf(out, "## Azure cost report (last %d days)\n\n", days)
	fmt.Fprintf(out, "- Period: %s to %s\n", report.PeriodStart, report.PeriodEnd)
	fmt.Fprintf(out, "- Currency: %s\n", displayCurrency(report.Currency))
	fmt.Fprintf(out, "- Total known cost: %s\n", formatMoney(report.TotalCost, report.Currency))
	fmt.Fprintf(out, "- Rows: %d (known %d, unavailable %d)\n", report.Rows, report.KnownRows, report.Unavailable)
	if report.LatestUsage != "" {
		fmt.Fprintf(out, "- Latest usage: %s%s\n", report.LatestUsage, staleSuffix(report.Stale))
	}
	for _, warning := range report.Warnings {
		fmt.Fprintf(out, "- Warning: %s\n", warning)
	}
	fmt.Fprintln(out)
	writeMarkdownGroups(out, "Environment", report.Environments)
	writeMarkdownGroups(out, "Resource", report.Resources)
	writeMarkdownGroups(out, "Service/meter", report.Services)
	writeMarkdownGroups(out, "Cost type", report.CostTypes)
	fmt.Fprintln(out, "Budgets are alert thresholds, not spending caps.")
}

func writeMarkdownGroups(out io.Writer, heading string, groups []GroupTotal) {
	fmt.Fprintf(out, "### By %s\n\n", heading)
	if len(groups) == 0 {
		fmt.Fprint(out, "_No rows._\n\n")
		return
	}
	fmt.Fprintln(out, "| Key | Cost | Rows | Unavailable |")
	fmt.Fprintln(out, "| --- | --- | --- | --- |")
	for _, group := range groups {
		fmt.Fprintf(out, "| %s | %.2f | %d | %d |\n", group.Key, group.Cost, group.Rows, group.Unavailable)
	}
	fmt.Fprintln(out)
}

func staleSuffix(stale bool) string {
	if stale {
		return " (stale)"
	}
	return ""
}

func formatMoney(amount float64, currency string) string {
	if currency == "" || strings.EqualFold(currency, "USD") {
		return fmt.Sprintf("$%.2f", amount)
	}
	return fmt.Sprintf("%s %.2f", currency, amount)
}

func displayCurrency(currency string) string {
	if currency == "" {
		return "unavailable"
	}
	return currency
}

func joinSorted(values map[string]bool) string {
	keys := make([]string, 0, len(values))
	for key := range values {
		if key != "" {
			keys = append(keys, key)
		}
	}
	sort.Strings(keys)
	return strings.Join(keys, ",")
}

func stringField(item map[string]any, keys ...string) string {
	for _, key := range keys {
		raw, ok := item[key]
		if !ok || raw == nil {
			continue
		}
		switch value := raw.(type) {
		case string:
			if strings.TrimSpace(value) != "" {
				return strings.TrimSpace(value)
			}
		case json.Number:
			return value.String()
		case float64:
			return strconv.FormatFloat(value, 'f', -1, 64)
		}
	}
	return ""
}

func firstCostValue(item map[string]any, keys ...string) (float64, bool) {
	for _, key := range keys {
		if value, ok := costValue(item[key]); ok {
			return value, true
		}
	}
	return 0, false
}

// costValue parses a cost field, reporting false for missing, null or
// malformed values so callers never fabricate zero.
func costValue(raw any) (float64, bool) {
	switch value := raw.(type) {
	case nil:
		return 0, false
	case json.Number:
		number, err := value.Float64()
		if err != nil {
			return 0, false
		}
		return number, true
	case string:
		trimmed := strings.TrimSpace(value)
		if trimmed == "" {
			return 0, false
		}
		number, err := strconv.ParseFloat(trimmed, 64)
		if err != nil {
			return 0, false
		}
		return number, true
	case float64:
		return value, true
	default:
		return 0, false
	}
}

func parseTime(raw string) time.Time {
	if raw == "" {
		return time.Time{}
	}
	for _, layout := range []string{time.RFC3339, "2006-01-02T15:04:05", dateLayout} {
		if parsed, err := time.Parse(layout, raw); err == nil {
			return parsed
		}
	}
	return time.Time{}
}
