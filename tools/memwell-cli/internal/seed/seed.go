// Package seed writes the MemoryWell synthetic household into Cosmos DB.
package seed

import (
	"context"
	"fmt"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	// HouseholdID is the fixed seeded household.
	HouseholdID = "hh-seed-1"
	// MemoryID is the fixed seeded memory.
	MemoryID = "mem-seed-1"
	// FlagMemoryID is the seeded memory flag.
	FlagMemoryID = "flag-seed-1"
	// FlagAliasID is the seeded alias flag.
	FlagAliasID = "flag-seed-2"
	// AliasHistoryID is the seeded alias history row.
	AliasHistoryID = "alias-history-seed-1"
)

// ChronicleIDs are the seeded chronicles.
var ChronicleIDs = []string{"chron-seed-1", "chron-seed-2"}

// CosmosStore is the subset of Cosmos operations the seed needs.
type CosmosStore interface {
	ContainerIDs(ctx context.Context) ([]string, error)
	CreateContainer(ctx context.Context, name, partitionKey string) error
	Upsert(ctx context.Context, container string, doc map[string]any) error
	Count(ctx context.Context, container string) (int, error)
}

// Options are the dependencies for one seed run.
type Options struct {
	Config config.Config
	Log    *log.Logger
	Cosmos CosmosStore
	Now    func() string
}

// Run seeds Cosmos DB and reports counts.
func Run(ctx context.Context, opts Options) int {
	now := NowISO
	if opts.Now != nil {
		now = opts.Now
	}
	if _, err := SeedCosmos(ctx, opts.Cosmos, now); err != nil {
		opts.Log.Error("Could not seed Cosmos DB: " + err.Error())
		return 1
	}
	counts := map[string]int{}
	for _, name := range []string{"households", "chronicles", "contributors", "memories", "flags", "aliasHistory"} {
		count, err := opts.Cosmos.Count(ctx, name)
		if err != nil {
			opts.Log.Error("Could not count " + name + ": " + err.Error())
			return 1
		}
		counts[name] = count
	}
	opts.Log.Success("Seed complete.")
	for _, name := range []string{"households", "chronicles", "contributors", "memories", "flags", "aliasHistory"} {
		opts.Log.Info(fmt.Sprintf("  cosmos %s: %d", name, counts[name]))
	}
	return 0
}

func upsert(ctx context.Context, store CosmosStore, container string, doc map[string]any) error {
	return store.Upsert(ctx, container, doc)
}
