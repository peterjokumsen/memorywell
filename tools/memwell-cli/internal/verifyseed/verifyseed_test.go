package verifyseed

import (
	"bytes"
	"context"
	"errors"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	MemoryID    = "mem-seed-1"
	HouseholdID = "hh-seed-1"
)

var ChronicleIDs = []string{"chron-seed-1", "chron-seed-2"}

type fakeCosmosReader struct {
	one      map[string]map[string]any
	all      map[string][]map[string]any
	counts   map[string]int
	fetchErr error
	allErr   error
	countErr error
}

func (f *fakeCosmosReader) FetchOne(_ context.Context, container, docID, _ string) (map[string]any, error) {
	if f.fetchErr != nil {
		return nil, f.fetchErr
	}
	return f.one[container+"/"+docID], nil
}

func (f *fakeCosmosReader) ReadAll(_ context.Context, container string) ([]map[string]any, error) {
	if f.allErr != nil {
		return nil, f.allErr
	}
	return f.all[container], nil
}

func (f *fakeCosmosReader) Count(_ context.Context, container string) (int, error) {
	if f.countErr != nil {
		return 0, f.countErr
	}
	return f.counts[container], nil
}

type fakePostgresReader struct {
	columns    [][2]string
	udt        string
	extensions []string
	id         string
	chronicle  string
	found      bool
	columnsErr error
	udtErr     error
	extErr     error
	rowErr     error
}

func (f *fakePostgresReader) Columns(context.Context) ([][2]string, error) {
	return f.columns, f.columnsErr
}

func (f *fakePostgresReader) EmbeddingUDT(context.Context) (string, error) { return f.udt, f.udtErr }

func (f *fakePostgresReader) Extensions(context.Context) ([]string, error) {
	return f.extensions, f.extErr
}

func (f *fakePostgresReader) DocumentRow(context.Context) (string, string, string, time.Time, bool, error) {
	return f.id, f.chronicle, "contrib", time.Time{}, f.found, f.rowErr
}

func goodOptions(t *testing.T) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	cosmos := &fakeCosmosReader{
		one: map[string]map[string]any{
			"memories/" + MemoryID: {
				"aliasAtWriteTime": "Gaga", "promptId": "p", "parentMemoryId": nil,
				"turnCount": 0, "conversationId": "c",
			},
			"contributors/contrib-seed-1": {
				"contact": "x", "relation": "y", "status": "active",
				"displayAlias":  map[string]any{"chron-seed-1": "Gaga", "chron-seed-2": "Granny"},
				"promptCadence": map[string]any{"chron-seed-1": "weekly"},
			},
		},
		all: map[string][]map[string]any{
			"contributors": {{"promptCadence": map[string]any{"chron-seed-1": "weekly"}}},
		},
		counts: map[string]int{
			"households": 1, "chronicles": 2, "contributors": 4,
			"memories": 1, "flags": 2, "aliasHistory": 1,
		},
	}
	postgres := &fakePostgresReader{
		columns: expectedColumns, udt: "vector", extensions: []string{"plpgsql", "vector"},
		id: ids.UUID5(ids.NamespaceURL, MemoryID), chronicle: "chron-seed-1", found: true,
	}
	return Options{
		Log: logger, Cosmos: cosmos, Postgres: postgres,
		MemoryID: MemoryID, HouseholdID: HouseholdID, ChronicleIDs: ChronicleIDs,
		EmbeddingDims: 1536,
	}, buf
}

func TestRunPasses(t *testing.T) {
	opts, buf := goodOptions(t)
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d\n%s", code, buf.String())
	}
	if !bytes.Contains(buf.Bytes(), []byte("All checks passed.")) {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunFailures(t *testing.T) {
	tests := []struct {
		name   string
		mutate func(*Options)
	}{
		{"memory missing", func(o *Options) { o.Cosmos.(*fakeCosmosReader).one["memories/"+MemoryID] = map[string]any{} }},
		{"alias missing", func(o *Options) { delete(o.Cosmos.(*fakeCosmosReader).one["memories/"+MemoryID], "aliasAtWriteTime") }},
		{"multi-turn missing", func(o *Options) { delete(o.Cosmos.(*fakeCosmosReader).one["memories/"+MemoryID], "promptId") }},
		{"owner field missing", func(o *Options) { delete(o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"], "contact") }},
		{"alias map missing", func(o *Options) {
			delete(o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"], "displayAlias")
		}},
		{"alias plain string", func(o *Options) {
			o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"]["displayAlias"] = "Gaga"
		}},
		{"alias missing chronicle", func(o *Options) {
			o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"]["displayAlias"] =
				map[string]any{"chron-seed-1": "Gaga"}
		}},
		{"bad cadence", func(o *Options) {
			o.Cosmos.(*fakeCosmosReader).all["contributors"] = []map[string]any{
				{"promptCadence": map[string]any{"chron-seed-1": "hourly"}},
			}
		}},
		{"counts mismatch", func(o *Options) { o.Cosmos.(*fakeCosmosReader).counts["flags"] = 99 }},
		{"columns mismatch", func(o *Options) { o.Postgres.(*fakePostgresReader).columns = [][2]string{{"id", "text"}} }},
		{"embedding type", func(o *Options) { o.Postgres.(*fakePostgresReader).udt = "text" }},
		{"extension missing", func(o *Options) { o.Postgres.(*fakePostgresReader).extensions = []string{"plpgsql"} }},
		{"row missing", func(o *Options) { o.Postgres.(*fakePostgresReader).found = false }},
		{"uuid mismatch", func(o *Options) { o.Postgres.(*fakePostgresReader).id = "11111111-1111-4111-8111-111111111111" }},
		{"chronicle mismatch", func(o *Options) { o.Postgres.(*fakePostgresReader).chronicle = "other" }},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _ := goodOptions(t)
			tt.mutate(&opts)
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
		})
	}
}

func TestRunErrors(t *testing.T) {
	tests := []struct {
		name   string
		mutate func(*Options)
	}{
		{"fetch error", func(o *Options) { o.Cosmos.(*fakeCosmosReader).fetchErr = errors.New("boom") }},
		{"all error", func(o *Options) { o.Cosmos.(*fakeCosmosReader).allErr = errors.New("boom") }},
		{"count error", func(o *Options) { o.Cosmos.(*fakeCosmosReader).countErr = errors.New("boom") }},
		{"columns error", func(o *Options) { o.Postgres.(*fakePostgresReader).columnsErr = errors.New("boom") }},
		{"udt error", func(o *Options) { o.Postgres.(*fakePostgresReader).udtErr = errors.New("boom") }},
		{"extensions error", func(o *Options) { o.Postgres.(*fakePostgresReader).extErr = errors.New("boom") }},
		{"row error", func(o *Options) { o.Postgres.(*fakePostgresReader).rowErr = errors.New("boom") }},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, _ := goodOptions(t)
			tt.mutate(&opts)
			if code := Run(context.Background(), opts); code != 1 {
				t.Fatalf("code = %d", code)
			}
		})
	}
}

func TestRunWithoutChronicles(t *testing.T) {
	opts, _ := goodOptions(t)
	opts.ChronicleIDs = nil
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
}

func TestFormatCountsIsSorted(t *testing.T) {
	got := formatCounts(map[string]int{"b": 2, "a": 1})
	if got != `{"a": 1, "b": 2}` {
		t.Fatalf("formatCounts = %s", got)
	}
}
