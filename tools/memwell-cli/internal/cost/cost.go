// Package cost reports month-to-date Azure spend for the configured
// subscription.
package cost

import (
	"context"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// Options are the dependencies for one cost run.
type Options struct {
	Config config.Config
	Log    *log.Logger
	Az     az.Runner
	Days   int
	Now    func() time.Time
}

// Run queries Azure Cost Management and prints the total.
func Run(ctx context.Context, opts Options) int {
	now := opts.Now
	if now == nil {
		now = time.Now
	}
	days := opts.Days
	if days <= 0 {
		days = 30
	}

	opts.Log.InitCommandLog("cost")
	opts.Az.Run(ctx, az.AZ("account", "set", "--subscription", opts.Config.SubscriptionID))

	opts.Log.Info("Querying month-to-date cost...")
	result := opts.Az.Capture(ctx, az.AZ(
		"consumption", "usage", "list",
		"--start-date", now().AddDate(0, 0, -days).Format("2006-01-02"),
		"--end-date", now().Format("2006-01-02"),
		"-o", "json",
	), false)
	if result.ExitCode != 0 {
		opts.Log.Error("Cost query failed (requires Cost Management Reader).")
		return 1
	}
	total, ok := parseTotal(result.Stdout)
	if !ok {
		opts.Log.Error("Could not parse cost response.")
		return 1
	}

	opts.Log.Success(fmt.Sprintf("Month-to-date cost (last %d days): $%.2f", days, total))
	opts.Log.Info("Expected idle cost with no environment deployed: $0 (ACR removed/teardownable).")
	return 0
}

// parseTotal sums pretaxCost across the usage rows. An empty response is a
// valid zero; malformed JSON is not.
func parseTotal(stdout string) (float64, bool) {
	var items []map[string]any
	decoder := json.NewDecoder(strings.NewReader(stdout))
	decoder.UseNumber()
	if err := decoder.Decode(&items); err != nil && strings.TrimSpace(stdout) != "" {
		return 0, false
	}
	total := 0.0
	for _, item := range items {
		total += costValue(item["pretaxCost"])
	}
	return total, true
}

func costValue(raw any) float64 {
	switch value := raw.(type) {
	case json.Number:
		number, err := value.Float64()
		if err != nil {
			return 0
		}
		return number
	case string:
		number, err := strconv.ParseFloat(value, 64)
		if err != nil {
			return 0
		}
		return number
	case float64:
		return value
	default:
		return 0
	}
}
