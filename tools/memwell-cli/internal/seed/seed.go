// Package seed writes the MemoryWell sample household into Cosmos DB and the
// mirrored documents row into PostgreSQL.
package seed

import (
	"context"
	"fmt"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	// SecretPostgres is the Key Vault secret holding the PostgreSQL DSN.
	SecretPostgres = "postgres-connection-string"
	// EmbeddingDims matches the Cosmos memories vector index.
	EmbeddingDims = 1536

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

// SecretStore resolves Key Vault secrets.
type SecretStore interface {
	Secret(ctx context.Context, name string) (string, error)
}

// CosmosStore is the subset of Cosmos operations the seed needs.
type CosmosStore interface {
	ContainerIDs(ctx context.Context) ([]string, error)
	CreateContainer(ctx context.Context, name, partitionKey string, vectorIndex bool) error
	Upsert(ctx context.Context, container string, doc map[string]any) error
	Count(ctx context.Context, container string) (int, error)
}

// PostgresStore is the subset of PostgreSQL operations the seed needs.
type PostgresStore interface {
	Exec(ctx context.Context, sql string, args ...any) error
	CountDocuments(ctx context.Context) (int, error)
	Close(ctx context.Context) error
}

// Options are the dependencies for one seed run.
type Options struct {
	Config   config.Config
	Log      *log.Logger
	Secrets  SecretStore
	Cosmos   CosmosStore
	Postgres PostgresStore
	Now      func() string
}

// Run seeds both stores and reports counts.
func Run(ctx context.Context, opts Options) int {
	now := NowISO
	if opts.Now != nil {
		now = opts.Now
	}
	if _, err := opts.Secrets.Secret(ctx, SecretPostgres); err != nil {
		opts.Log.Error("Could not resolve " + SecretPostgres + " from Key Vault: " + err.Error())
		return 1
	}
	if err := PostgresSchema(ctx, opts.Postgres); err != nil {
		opts.Log.Error("Could not create the PostgreSQL schema: " + err.Error())
		return 1
	}
	memory, err := SeedCosmos(ctx, opts.Cosmos, now)
	if err != nil {
		opts.Log.Error("Could not seed Cosmos DB: " + err.Error())
		return 1
	}
	if err := SeedDocuments(ctx, opts.Postgres, memory, now); err != nil {
		opts.Log.Error("Could not seed PostgreSQL documents: " + err.Error())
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
	total, err := opts.Postgres.CountDocuments(ctx)
	if err != nil {
		opts.Log.Error("Could not count documents: " + err.Error())
		return 1
	}

	opts.Log.Success("Seed complete.")
	for _, name := range []string{"households", "chronicles", "contributors", "memories", "flags", "aliasHistory"} {
		opts.Log.Info(fmt.Sprintf("  cosmos %s: %d", name, counts[name]))
	}
	opts.Log.Info(fmt.Sprintf("  postgres documents: %d", total))
	return 0
}

func upsert(ctx context.Context, store CosmosStore, container string, doc map[string]any) error {
	return store.Upsert(ctx, container, doc)
}
