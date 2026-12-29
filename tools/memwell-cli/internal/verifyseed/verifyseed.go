// Package verifyseed performs read-only verification of the seeded Cosmos DB state.
package verifyseed

import (
	"context"
	"fmt"
	"sort"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// CosmosReader is the read-only Cosmos surface used by verification.
type CosmosReader interface {
	FetchOne(ctx context.Context, container, docID, partitionKey string) (map[string]any, error)
	ReadAll(ctx context.Context, container string) ([]map[string]any, error)
	Count(ctx context.Context, container string) (int, error)
}

// Options are the dependencies for one verification run.
type Options struct {
	Log          *log.Logger
	Cosmos       CosmosReader
	MemoryID     string
	HouseholdID  string
	ChronicleIDs []string
}

var ownerManagedFields = []string{"contact", "relation", "status"}

type verifier struct {
	opts     Options
	failures int
}

// Run verifies the live Cosmos state and returns a non-zero code on any failure.
func Run(ctx context.Context, opts Options) int {
	v := &verifier{opts: opts}
	opts.Log.Info("Seed verification (read-only)")
	v.verifyCosmos(ctx)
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
	text, _ := memory["text"].(string)
	v.check("memory carries deterministic text", strings.TrimSpace(text) != "", "")
	for _, removed := range []string{"embedding", "promptId", "guardianStatus", "changeFeedProcessed"} {
		if _, ok := memory[removed]; ok {
			v.bad("memory contains obsolete AI field: " + removed)
		}
	}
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
	if _, ok := contributor["promptCadence"]; ok {
		v.bad("contributor contains obsolete promptCadence field")
	}
	return true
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
