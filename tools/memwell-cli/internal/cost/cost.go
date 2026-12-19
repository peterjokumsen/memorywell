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
	now := time.Now
	if opts.Now != nil {
		now = opts.Now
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

	var items []map[string]any
	decoder := json.NewDecoder(strings.NewReader(result.Stdout))
	decoder.UseNumber()
	if err := decoder.Decode(&items); err != nil && strings.TrimSpace(result.Stdout) != "" {
		opts.Log.Error("Could not parse cost response.")
		return 1
	}

	total := 0.0
	for _, item := range items {
		raw, ok := item["pretaxCost"]
		if !ok || raw == nil {
			continue
		}
		switch value := raw.(type) {
		case json.Number:
			if number, err := value.Float64(); err == nil {
				total += number
			}
		case string:
			if number, err := strconv.ParseFloat(value, 64); err == nil {
				total += number
			}
		case float64:
			total += value
		}
	}

	opts.Log.Success(fmt.Sprintf("Month-to-date cost (last %d days): $%.2f", days, total))
	opts.Log.Info("Expected idle cost with no environment deployed: $0 (ACR removed/teardownable).")
	return 0
}
