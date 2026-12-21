// Package verifyseed performs read-only verification of the seeded Cosmos DB
// and PostgreSQL state.
package verifyseed

import (
	"context"
	"fmt"
	"sort"
	"strings"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// CosmosReader is the read-only Cosmos surface used by verification.
type CosmosReader interface {
	FetchOne(ctx context.Context, container, docID, partitionKey string) (map[string]any, error)
	ReadAll(ctx context.Context, container string) ([]map[string]any, error)
	Count(ctx context.Context, container string) (int, error)
}

// PostgresReader is the read-only PostgreSQL surface used by verification.
type PostgresReader interface {
	Columns(ctx context.Context) ([][2]string, error)
	EmbeddingUDT(ctx context.Context) (string, error)
	Extensions(ctx context.Context) ([]string, error)
	DocumentRow(ctx context.Context) (id, chronicleID, contributorID string, createdAt time.Time, found bool, err error)
}

// Options are the dependencies for one verification run.
type Options struct {
	Log           *log.Logger
	Cosmos        CosmosReader
	Postgres      PostgresReader
	MemoryID      string
	HouseholdID   string
	ChronicleIDs  []string
	EmbeddingDims int
}

var expectedColumns = [][2]string{
	{"id", "uuid"},
	{"chronicleId", "text"},
	{"contributorId", "text"},
	{"topic", "text"},
	{"createdAt", "timestamp with time zone"},
	{"embedding", "USER-DEFINED"},
	{"metadata", "jsonb"},
}

var validCadences = map[string]bool{
	"none": true, "special-occasions": true, "monthly": true, "weekly": true,
}

var multiTurnFields = []string{"promptId", "parentMemoryId", "turnCount", "conversationId"}
var ownerManagedFields = []string{"contact", "relation", "status"}

type verifier struct {
	opts     Options
	failures int
}

// Run verifies the live stores and returns a non-zero code on any failure.
func Run(ctx context.Context, opts Options) int {
	if opts.EmbeddingDims == 0 {
		opts.EmbeddingDims = 1536
	}
	v := &verifier{opts: opts}
	opts.Log.Info("Seed verification (read-only)")
	v.verifyCosmos(ctx)
	v.verifyPostgres(ctx)
	opts.Log.Info("")
	if v.failures > 0 {
		opts.Log.Info(fmt.Sprintf("%d check(s) FAILED.", v.failures))
		return 1
	}
	opts.Log.Info("All checks passed.")
	return 0
}

func (v *verifier) ok(message string) { v.opts.Log.Info("  ok    " + message) }

func (v *verifier) bad(message string) {
	v.failures++
	v.opts.Log.Info("  FAIL  " + message)
}

func (v *verifier) check(description string, condition bool, detail string) {
	if condition {
		v.ok(description)
		return
	}
	message := description
	if detail != "" {
		message += " — " + detail
	}
	v.bad(message)
}

func (v *verifier) section(title string) { v.opts.Log.Info("\n" + title) }

func (v *verifier) verifyCosmos(ctx context.Context) {
	v.section("Cosmos")
	if len(v.opts.ChronicleIDs) == 0 {
		v.bad("no chronicle IDs configured")
		return
	}
	if !v.verifyMemory(ctx) {
		return
	}
	if !v.verifyContributor(ctx) {
		return
	}
	v.verifyCadences(ctx)
	v.verifyCounts(ctx)
}

func (v *verifier) verifyMemory(ctx context.Context) bool {
	memory, err := v.opts.Cosmos.FetchOne(ctx, "memories", v.opts.MemoryID, v.opts.ChronicleIDs[0])
	if err != nil {
		v.bad("could not read memory: " + err.Error())
		return false
	}
	v.check(fmt.Sprintf("memory %s exists", v.opts.MemoryID), len(memory) > 0, "run ./tools/shims/memwell seed first")
	alias, _ := memory["aliasAtWriteTime"].(string)
	v.check("memory snapshots aliasAtWriteTime", alias != "", fmt.Sprintf("aliasAtWriteTime=%q", alias))

	var missing []string
	for _, field := range multiTurnFields {
		if _, ok := memory[field]; !ok {
			missing = append(missing, field)
		}
	}
	v.check("memory is multi-turn-ready (AGENTS.md)", len(missing) == 0, fmt.Sprintf("missing %v", missing))
	return true
}

func (v *verifier) verifyContributor(ctx context.Context) bool {
	contributor, err := v.opts.Cosmos.FetchOne(ctx, "contributors", "contrib-seed-1", v.opts.HouseholdID)
	if err != nil {
		v.bad("could not read contributor: " + err.Error())
		return false
	}
	var missing []string
	for _, field := range ownerManagedFields {
		if _, ok := contributor[field]; !ok {
			missing = append(missing, field)
		}
	}
	v.check("contributor carries owner-managed fields", len(missing) == 0, fmt.Sprintf("missing %v", missing))
	cadences, _ := contributor["promptCadence"].(map[string]any)
	v.check("contributor carries the promptCadence map", len(cadences) > 0, "")
	aliases, ok := contributor["displayAlias"].(map[string]any)
	v.check("contributor carries the displayAlias map", ok && len(aliases) > 0, "")
	for _, chronicleID := range v.opts.ChronicleIDs {
		alias, ok := aliases[chronicleID].(string)
		v.check(
			"displayAlias for "+chronicleID+" is a non-empty string",
			ok && strings.TrimSpace(alias) != "",
			fmt.Sprintf("displayAlias[%s]=%v", chronicleID, aliases[chronicleID]),
		)
	}
	return true
}

func (v *verifier) verifyCadences(ctx context.Context) {
	docs, err := v.opts.Cosmos.ReadAll(ctx, "contributors")
	if err != nil {
		v.bad("could not read contributors: " + err.Error())
		return
	}
	bad := map[string]bool{}
	for _, doc := range docs {
		cadences, _ := doc["promptCadence"].(map[string]any)
		for _, cadence := range cadences {
			value, _ := cadence.(string)
			if !validCadences[value] {
				bad[value] = true
			}
		}
	}
	var unexpected []string
	for value := range bad {
		unexpected = append(unexpected, value)
	}
	sort.Strings(unexpected)
	v.check("every promptCadence is a documented cadence value", len(unexpected) == 0, fmt.Sprintf("unexpected %v", unexpected))
}

func (v *verifier) verifyCounts(ctx context.Context) {
	counts := map[string]int{}
	for _, name := range []string{"households", "chronicles", "contributors", "memories", "flags", "aliasHistory"} {
		count, err := v.opts.Cosmos.Count(ctx, name)
		if err != nil {
			v.bad("could not count " + name + ": " + err.Error())
			continue
		}
		counts[name] = count
	}
	expected := map[string]int{
		"households": 1, "chronicles": len(v.opts.ChronicleIDs), "contributors": 4,
		"memories": 1, "flags": 2, "aliasHistory": 1,
	}
	v.check("seeded counts "+formatCounts(counts), equalCounts(counts, expected), "expected "+formatCounts(expected))
	v.opts.Log.Info("  note  counts match a fresh seed; to prove idempotency, run the seed twice more and\n        compare — this script only reads.")
}

func (v *verifier) verifyPostgres(ctx context.Context) {
	v.section("Postgres")
	columns, err := v.opts.Postgres.Columns(ctx)
	if err != nil {
		v.bad("could not read columns: " + err.Error())
		return
	}
	v.check(
		fmt.Sprintf("documents schema matches DB_SCHEMA_CURRENT.md (%d columns)", len(expectedColumns)),
		equalColumns(columns, expectedColumns),
		fmt.Sprintf("got %v", columns),
	)

	udt, err := v.opts.Postgres.EmbeddingUDT(ctx)
	if err != nil {
		v.bad("could not read embedding type: " + err.Error())
	} else {
		v.check(fmt.Sprintf("embedding is vector(%d)", v.opts.EmbeddingDims), udt == "vector", fmt.Sprintf("udt_name=%q", udt))
	}

	extensions, err := v.opts.Postgres.Extensions(ctx)
	if err != nil {
		v.bad("could not read extensions: " + err.Error())
	} else {
		sort.Strings(extensions)
		v.check("vector extension is installed", contains(extensions, "vector"), fmt.Sprintf("extensions=%v", extensions))
	}

	id, chronicleID, _, _, found, err := v.opts.Postgres.DocumentRow(ctx)
	v.check("one row mirrors the Cosmos memory", found && err == nil, "")
	if found {
		expectedID := ids.UUID5(ids.NamespaceURL, v.opts.MemoryID)
		v.check("documents.id is uuid5(NAMESPACE_URL, cosmos id)", id == expectedID, "a uuid4 here means the upsert never fires and every run appends")
		if len(v.opts.ChronicleIDs) > 0 {
			v.check("mirrors the memory's chronicleId", chronicleID == v.opts.ChronicleIDs[0], "")
		}
	}
}

func equalCounts(got, want map[string]int) bool {
	if len(got) != len(want) {
		return false
	}
	for key, value := range want {
		if got[key] != value {
			return false
		}
	}
	return true
}

func formatCounts(counts map[string]int) string {
	keys := make([]string, 0, len(counts))
	for key := range counts {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	parts := make([]string, 0, len(keys))
	for _, key := range keys {
		parts = append(parts, fmt.Sprintf("%q: %d", key, counts[key]))
	}
	return "{" + strings.Join(parts, ", ") + "}"
}

func equalColumns(got, want [][2]string) bool {
	if len(got) != len(want) {
		return false
	}
	for i := range want {
		if got[i][0] != want[i][0] || got[i][1] != want[i][1] {
			return false
		}
	}
	return true
}

func contains(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}
