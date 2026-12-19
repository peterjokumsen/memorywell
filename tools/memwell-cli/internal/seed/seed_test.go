package seed

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type fakeSecret struct {
	value string
	err   error
}

func (f fakeSecret) Secret(context.Context, string) (string, error) { return f.value, f.err }

type fakeCosmos struct {
	containers []string
	created    []string
	docs       map[string][]map[string]any
	counts     map[string]int
	listErr    error
	createErr  error
	upsertErr  error
	countErr   error
}

func newFakeCosmos() *fakeCosmos {
	return &fakeCosmos{docs: map[string][]map[string]any{}, counts: map[string]int{}}
}

func (f *fakeCosmos) ContainerIDs(context.Context) ([]string, error) { return f.containers, f.listErr }

func (f *fakeCosmos) CreateContainer(_ context.Context, name, partitionKey string, vector bool) error {
	if f.createErr != nil {
		return f.createErr
	}
	f.created = append(f.created, fmt.Sprintf("%s|%s|%t", name, partitionKey, vector))
	f.containers = append(f.containers, name)
	return nil
}

func (f *fakeCosmos) Upsert(_ context.Context, container string, doc map[string]any) error {
	if f.upsertErr != nil {
		return f.upsertErr
	}
	f.docs[container] = append(f.docs[container], doc)
	return nil
}

func (f *fakeCosmos) Count(_ context.Context, name string) (int, error) {
	return f.counts[name], f.countErr
}

type execCall struct {
	sql  string
	args []any
}

type fakePostgres struct {
	execs    []execCall
	count    int
	execErr  error
	countErr error
	closed   bool
}

func (f *fakePostgres) Exec(_ context.Context, sql string, args ...any) error {
	if f.execErr != nil {
		return f.execErr
	}
	f.execs = append(f.execs, execCall{sql: sql, args: args})
	return nil
}

func (f *fakePostgres) CountDocuments(context.Context) (int, error) { return f.count, f.countErr }

func (f *fakePostgres) Close(context.Context) error {
	f.closed = true
	return nil
}

func testLogger(t *testing.T) (*log.Logger, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	return log.New(log.Options{Out: buf, Format: log.FormatLocal}), buf
}

func TestUUID5MatchesPython(t *testing.T) {
	if got := ids.UUID5(ids.NamespaceURL, "mem-seed-1"); got != "d9e283db-7ade-54a8-b23b-139ba9e19519" {
		t.Fatalf("UUID5 = %q", got)
	}
}

func TestContributorsShape(t *testing.T) {
	contributors := Contributors()
	if len(contributors) != 4 {
		t.Fatalf("contributors = %d", len(contributors))
	}
	roles := map[string]bool{}
	for _, contributor := range contributors {
		roles[contributor["role"].(string)] = true
		for _, field := range []string{"contact", "relation", "status", "displayAlias", "promptCadence"} {
			if _, ok := contributor[field]; !ok {
				t.Errorf("contributor %v missing %s", contributor["id"], field)
			}
		}
		aliases := contributor["displayAlias"].(map[string]any)
		cadences := contributor["promptCadence"].(map[string]any)
		for _, chronicle := range ChronicleIDs {
			if _, ok := aliases[chronicle]; !ok {
				t.Errorf("alias missing for %s", chronicle)
			}
			if cadence, ok := cadences[chronicle].(string); !ok || !validCadence(cadence) {
				t.Errorf("invalid cadence %v", cadences[chronicle])
			}
		}
	}
	for _, role := range []string{"Owner", "Full Contributor", "Observer"} {
		if !roles[role] {
			t.Errorf("missing role %s", role)
		}
	}
}

func validCadence(value string) bool {
	switch value {
	case "none", "special-occasions", "monthly", "weekly":
		return true
	}
	return false
}

func TestBuildMemory(t *testing.T) {
	memory := BuildMemory("2026-01-01T00:00:00Z")
	if memory["id"] != MemoryID || memory["householdId"] != HouseholdID {
		t.Fatalf("memory = %+v", memory)
	}
	if memory["aliasAtWriteTime"] != "Gaga" {
		t.Fatalf("alias = %v", memory["aliasAtWriteTime"])
	}
	for _, field := range []string{"promptId", "parentMemoryId", "turnCount", "conversationId"} {
		if _, ok := memory[field]; !ok {
			t.Errorf("memory missing %s", field)
		}
	}
}

func TestEnsureContainer(t *testing.T) {
	ctx := context.Background()
	store := newFakeCosmos()
	if err := EnsureContainer(ctx, store, "households"); err != nil {
		t.Fatal(err)
	}
	if len(store.created) != 1 || store.created[0] != "households|/id|false" {
		t.Fatalf("created = %v", store.created)
	}
	if err := EnsureContainer(ctx, store, "memories"); err != nil {
		t.Fatal(err)
	}
	if store.created[1] != "memories|/chronicleId|true" {
		t.Fatalf("created = %v", store.created)
	}
	before := len(store.created)
	if err := EnsureContainer(ctx, store, "households"); err != nil {
		t.Fatal(err)
	}
	if len(store.created) != before {
		t.Fatal("existing container should not be recreated")
	}
	if err := EnsureContainer(ctx, store, "unknown"); err == nil {
		t.Fatal("expected an error for an unknown container")
	}
}

func TestSeedCosmos(t *testing.T) {
	store := newFakeCosmos()
	for name := range PartitionKeys {
		store.containers = append(store.containers, name)
	}
	now := func() string { return "2026-01-01T00:00:00Z" }
	memory, err := SeedCosmos(context.Background(), store, now)
	if err != nil {
		t.Fatal(err)
	}
	if memory["id"] != MemoryID {
		t.Fatalf("memory = %+v", memory)
	}
	expected := map[string]int{
		"households": 1, "chronicles": 2, "contributors": 4,
		"memories": 1, "flags": 2, "aliasHistory": 1,
	}
	for container, count := range expected {
		if len(store.docs[container]) != count {
			t.Errorf("%s docs = %d, want %d", container, len(store.docs[container]), count)
		}
	}
	if store.docs["flags"][0]["id"] != FlagMemoryID || store.docs["flags"][1]["id"] != FlagAliasID {
		t.Errorf("flags = %v", store.docs["flags"])
	}
	if store.docs["contributors"][0]["householdId"] != HouseholdID {
		t.Errorf("contributor household = %v", store.docs["contributors"][0]["householdId"])
	}
}

func TestSeedCosmosUpsertError(t *testing.T) {
	store := newFakeCosmos()
	store.upsertErr = errors.New("boom")
	if _, err := SeedCosmos(context.Background(), store, NowISO); err == nil {
		t.Fatal("expected an error")
	}
}

func TestPostgresSchema(t *testing.T) {
	store := &fakePostgres{}
	if err := PostgresSchema(context.Background(), store); err != nil {
		t.Fatal(err)
	}
	if len(store.execs) != 2 {
		t.Fatalf("execs = %d", len(store.execs))
	}
	if !strings.Contains(store.execs[0].sql, "CREATE EXTENSION IF NOT EXISTS vector") {
		t.Fatalf("first statement = %s", store.execs[0].sql)
	}
	if !strings.Contains(store.execs[1].sql, "CREATE TABLE IF NOT EXISTS documents") {
		t.Fatalf("second statement = %s", store.execs[1].sql)
	}
	store.execErr = errors.New("boom")
	if err := PostgresSchema(context.Background(), store); err == nil {
		t.Fatal("expected an error")
	}
}

func TestSeedDocuments(t *testing.T) {
	store := &fakePostgres{}
	memory := BuildMemory("2026-01-01T00:00:00Z")
	memory["metadata"] = map[string]any{"source": "seed"}
	if err := SeedDocuments(context.Background(), store, memory, NowISO); err != nil {
		t.Fatal(err)
	}
	if len(store.execs) != 1 {
		t.Fatalf("execs = %d", len(store.execs))
	}
	args := store.execs[0].args
	if args[0] != "d9e283db-7ade-54a8-b23b-139ba9e19519" {
		t.Fatalf("doc id = %v", args[0])
	}
	if args[1] != ChronicleIDs[0] || args[2] != "contrib-seed-1" || args[3] != "family-events" {
		t.Fatalf("args = %v", args)
	}
	if args[4] != "2026-01-01T00:00:00Z" {
		t.Fatalf("createdAt = %v", args[4])
	}
	if args[5] != `{"source":"seed"}` {
		t.Fatalf("metadata = %v", args[5])
	}

	noCreated := BuildMemory("")
	if err := SeedDocuments(context.Background(), store, noCreated, func() string { return "filled" }); err != nil {
		t.Fatal(err)
	}
	if store.execs[1].args[4] != "filled" {
		t.Fatalf("createdAt fallback = %v", store.execs[1].args[4])
	}
}

func TestRunSuccess(t *testing.T) {
	logger, buf := testLogger(t)
	cosmos := newFakeCosmos()
	cosmos.counts = map[string]int{"households": 1, "flags": 2}
	postgres := &fakePostgres{count: 3}
	opts := Options{
		Log: logger, Secrets: fakeSecret{value: "dsn"}, Cosmos: cosmos, Postgres: postgres,
		Now: func() string { return "2026-01-01T00:00:00Z" },
	}
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	out := buf.String()
	for _, want := range []string{"Seed complete.", "cosmos households: 1", "cosmos flags: 2", "postgres documents: 3"} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
}

func TestRunFailures(t *testing.T) {
	tests := []struct {
		name   string
		mutate func(*Options)
	}{
		{"secret", func(o *Options) { o.Secrets = fakeSecret{err: errors.New("no vault")} }},
		{"schema", func(o *Options) { o.Postgres.(*fakePostgres).execErr = errors.New("ddl") }},
		{"cosmos", func(o *Options) { o.Cosmos.(*fakeCosmos).upsertErr = errors.New("cosmos") }},
		{"count", func(o *Options) { o.Cosmos.(*fakeCosmos).countErr = errors.New("count") }},
		{"count documents", func(o *Options) { o.Postgres.(*fakePostgres).countErr = errors.New("count") }},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			logger, _ := testLogger(t)
			opts := Options{
				Log: logger, Secrets: fakeSecret{value: "dsn"},
				Cosmos: newFakeCosmos(), Postgres: &fakePostgres{},
				Now: func() string { return "now" },
			}
			tt.mutate(&opts)
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
		})
	}
}
