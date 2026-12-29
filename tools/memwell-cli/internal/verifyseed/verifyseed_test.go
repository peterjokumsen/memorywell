package verifyseed

import (
	"bytes"
	"context"
	"errors"
	"testing"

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
	countErr error
}

func (f *fakeCosmosReader) FetchOne(_ context.Context, container, docID, _ string) (map[string]any, error) {
	if f.fetchErr != nil {
		return nil, f.fetchErr
	}
	return f.one[container+"/"+docID], nil
}

func (f *fakeCosmosReader) ReadAll(_ context.Context, container string) ([]map[string]any, error) {
	return f.all[container], nil
}

func (f *fakeCosmosReader) Count(_ context.Context, container string) (int, error) {
	if f.countErr != nil {
		return 0, f.countErr
	}
	return f.counts[container], nil
}

func goodOptions(t *testing.T) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	cosmos := &fakeCosmosReader{
		one: map[string]map[string]any{
			"memories/" + MemoryID: {
				"aliasAtWriteTime": "Gaga",
				"text":             "Synthetic memory",
				"date":             "2026-01-15",
				"tags":             []any{"synthetic"},
				"source":           "seed",
			},
			"contributors/contrib-seed-1": {
				"contact": "x", "relation": "y", "status": "active",
				"displayAlias": map[string]any{"chron-seed-1": "Gaga", "chron-seed-2": "Granny"},
			},
		},
		counts: map[string]int{
			"households": 1, "chronicles": 2, "contributors": 4,
			"memories": 1, "flags": 2, "aliasHistory": 1,
		},
	}
	return Options{
		Log: logger, Cosmos: cosmos,
		MemoryID: MemoryID, HouseholdID: HouseholdID, ChronicleIDs: ChronicleIDs,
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
		{"text missing", func(o *Options) { delete(o.Cosmos.(*fakeCosmosReader).one["memories/"+MemoryID], "text") }},
		{"obsolete embedding field", func(o *Options) {
			o.Cosmos.(*fakeCosmosReader).one["memories/"+MemoryID]["embedding"] = []float64{0.1}
		}},
		{"owner field missing", func(o *Options) {
			delete(o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"], "contact")
		}},
		{"alias map missing", func(o *Options) {
			delete(o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"], "displayAlias")
		}},
		{"alias missing chronicle", func(o *Options) {
			o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"]["displayAlias"] =
				map[string]any{"chron-seed-1": "Gaga"}
		}},
		{"obsolete prompt cadence", func(o *Options) {
			o.Cosmos.(*fakeCosmosReader).one["contributors/contrib-seed-1"]["promptCadence"] = map[string]any{"chron-seed-1": "weekly"}
		}},
		{"counts mismatch", func(o *Options) { o.Cosmos.(*fakeCosmosReader).counts["flags"] = 99 }},
		{"fetch error", func(o *Options) { o.Cosmos.(*fakeCosmosReader).fetchErr = errors.New("boom") }},
		{"count error", func(o *Options) { o.Cosmos.(*fakeCosmosReader).countErr = errors.New("boom") }},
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
	if got := formatCounts(map[string]int{"b": 2, "a": 1}); got != `{"a": 1, "b": 2}` {
		t.Fatalf("formatCounts = %s", got)
	}
}
