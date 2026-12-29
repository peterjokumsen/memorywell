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

func (f *fakeCosmos) CreateContainer(_ context.Context, name, partitionKey string) error {
	if f.createErr != nil {
		return f.createErr
	}
	f.created = append(f.created, fmt.Sprintf("%s|%s", name, partitionKey))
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

func TestContributorsShapeHasNoObsoleteAIOrCadenceFields(t *testing.T) {
	contributors := Contributors()
	if len(contributors) != 4 {
		t.Fatalf("contributors = %d", len(contributors))
	}
	roles := map[string]bool{}
	for _, contributor := range contributors {
		roles[contributor["role"].(string)] = true
		for _, field := range []string{"contact", "relation", "status", "displayAlias"} {
			if _, ok := contributor[field]; !ok {
				t.Errorf("contributor %v missing %s", contributor["id"], field)
			}
		}
		for _, removed := range []string{"promptCadence", "cadence"} {
			if _, ok := contributor[removed]; ok {
				t.Errorf("contributor contains obsolete field %s", removed)
			}
		}
		aliases := contributor["displayAlias"].(map[string]any)
		for _, chronicle := range ChronicleIDs {
			if _, ok := aliases[chronicle]; !ok {
				t.Errorf("alias missing for %s", chronicle)
			}
		}
	}
	for _, role := range []string{"Owner", "Full Contributor", "Observer"} {
		if !roles[role] {
			t.Errorf("missing role %s", role)
		}
	}
}

func TestBuildMemoryIsDeterministicAndOmitsAIState(t *testing.T) {
	memory := BuildMemory("2026-01-01T00:00:00Z")
	if memory["id"] != MemoryID || memory["householdId"] != HouseholdID {
		t.Fatalf("memory = %+v", memory)
	}
	if memory["aliasAtWriteTime"] != "Gaga" {
		t.Fatalf("alias = %v", memory["aliasAtWriteTime"])
	}
	for _, field := range []string{"text", "date", "tags", "source"} {
		if _, ok := memory[field]; !ok {
			t.Errorf("memory missing %s", field)
		}
	}
	for _, removed := range []string{"promptId", "parentMemoryId", "turnCount", "conversationId", "embedding"} {
		if _, ok := memory[removed]; ok {
			t.Errorf("memory contains obsolete AI field %s", removed)
		}
	}
}

func TestEnsureContainer(t *testing.T) {
	ctx := context.Background()
	store := newFakeCosmos()
	if err := EnsureContainer(ctx, store, "households"); err != nil {
		t.Fatal(err)
	}
	if len(store.created) != 1 || store.created[0] != "households|/id" {
		t.Fatalf("created = %v", store.created)
	}
	if err := EnsureContainer(ctx, store, "integrationGrants"); err != nil {
		t.Fatal(err)
	}
	if store.created[1] != "integrationGrants|/userId" {
		t.Fatalf("created = %v", store.created)
	}
	if _, ok := PartitionKeys["prompts"]; ok {
		t.Fatal("prompts container should be removed from target map")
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
	memory, err := SeedCosmos(context.Background(), store, func() string { return "2026-01-01T00:00:00Z" })
	if err != nil {
		t.Fatal(err)
	}
	if memory["id"] != MemoryID {
		t.Fatalf("memory = %+v", memory)
	}
	expected := map[string]int{"households": 1, "chronicles": 2, "contributors": 4, "memories": 1, "flags": 2, "aliasHistory": 1}
	for container, count := range expected {
		if len(store.docs[container]) != count {
			t.Errorf("%s docs = %d, want %d", container, len(store.docs[container]), count)
		}
	}
}

func TestSeedCosmosUpsertError(t *testing.T) {
	store := newFakeCosmos()
	store.upsertErr = errors.New("boom")
	if _, err := SeedCosmos(context.Background(), store, NowISO); err == nil {
		t.Fatal("expected an error")
	}
}

func TestRunSuccessAndFailures(t *testing.T) {
	logger, buf := testLogger(t)
	cosmos := newFakeCosmos()
	cosmos.counts = map[string]int{"households": 1, "flags": 2}
	opts := Options{Log: logger, Cosmos: cosmos, Now: func() string { return "now" }}
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	for _, want := range []string{"Seed complete.", "cosmos households: 1", "cosmos flags: 2"} {
		if !strings.Contains(buf.String(), want) {
			t.Errorf("output missing %q", want)
		}
	}
	for _, mutate := range []func(*Options){
		func(o *Options) { o.Cosmos.(*fakeCosmos).upsertErr = errors.New("cosmos") },
		func(o *Options) { o.Cosmos.(*fakeCosmos).countErr = errors.New("count") },
	} {
		logger, _ := testLogger(t)
		o := Options{Log: logger, Cosmos: newFakeCosmos(), Now: func() string { return "now" }}
		mutate(&o)
		if code := Run(context.Background(), o); code != 1 {
			t.Fatalf("code = %d", code)
		}
	}
}
