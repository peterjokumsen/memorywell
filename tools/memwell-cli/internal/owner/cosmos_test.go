package owner

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"reflect"
	"strings"
	"testing"

	"github.com/Azure/azure-sdk-for-go/sdk/azcore"
	"github.com/Azure/azure-sdk-for-go/sdk/data/azcosmos"
)

type fakeContainer struct {
	createItem  func(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	readItem    func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	replaceItem func(context.Context, azcosmos.PartitionKey, string, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	deleteItem  func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	queryPager  func(string, azcosmos.PartitionKey, *azcosmos.QueryOptions) queryPager
}

func (f *fakeContainer) CreateItem(ctx context.Context, key azcosmos.PartitionKey, item []byte, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	if f.createItem == nil {
		return azcosmos.ItemResponse{}, errors.New("unexpected create")
	}
	return f.createItem(ctx, key, item, options)
}

func (f *fakeContainer) ReadItem(ctx context.Context, key azcosmos.PartitionKey, id string, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	if f.readItem == nil {
		return azcosmos.ItemResponse{}, errors.New("unexpected read")
	}
	return f.readItem(ctx, key, id, options)
}

func (f *fakeContainer) ReplaceItem(ctx context.Context, key azcosmos.PartitionKey, id string, item []byte, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	if f.replaceItem == nil {
		return azcosmos.ItemResponse{}, errors.New("unexpected replace")
	}
	return f.replaceItem(ctx, key, id, item, options)
}

func (f *fakeContainer) DeleteItem(ctx context.Context, key azcosmos.PartitionKey, id string, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	if f.deleteItem == nil {
		return azcosmos.ItemResponse{}, errors.New("unexpected delete")
	}
	return f.deleteItem(ctx, key, id, options)
}

func (f *fakeContainer) NewQueryItemsPager(query string, key azcosmos.PartitionKey, options *azcosmos.QueryOptions) queryPager {
	if f.queryPager == nil {
		return &fakePager{err: errors.New("unexpected query")}
	}
	return f.queryPager(query, key, options)
}

type fakePager struct {
	pages [][]byte
	index int
	err   error
}

func (f *fakePager) More() bool {
	if f.err != nil && f.index == 0 {
		return true
	}
	return f.index < len(f.pages)
}

func (f *fakePager) NextPage(context.Context) (azcosmos.QueryItemsResponse, error) {
	if f.err != nil {
		return azcosmos.QueryItemsResponse{}, f.err
	}
	if f.index >= len(f.pages) {
		return azcosmos.QueryItemsResponse{}, nil
	}
	page := f.pages[f.index]
	f.index++
	return azcosmos.QueryItemsResponse{Items: [][]byte{page}}, nil
}

func storeWithContainer(factory func(string) (cosmosContainer, error)) *CosmosStore {
	return &CosmosStore{containerFactory: factory}
}

func storeWithFakeContainer(t *testing.T, fake *fakeContainer) *CosmosStore {
	t.Helper()
	return storeWithContainer(func(string) (cosmosContainer, error) { return fake, nil })
}

func itemResponse(value string, etag string) azcosmos.ItemResponse {
	return azcosmos.ItemResponse{
		Value:    []byte(value),
		Response: azcosmos.Response{ETag: azcore.ETag(etag)},
	}
}

func statusError(status int) error {
	return &azcore.ResponseError{StatusCode: status}
}

func TestCosmosOwnerRecordReadWriteCASAttributes(t *testing.T) {
	ctx := context.Background()
	record := Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending}
	encoded, _ := json.Marshal(record)

	t.Run("reads versioned record", func(t *testing.T) {
		fake := &fakeContainer{readItem: func(_ context.Context, key azcosmos.PartitionKey, id string, _ *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			if !reflect.DeepEqual(key, azcosmos.NewPartitionKeyString(OwnerDocumentID)) || id != OwnerDocumentID {
				return azcosmos.ItemResponse{}, errors.New("unexpected key/id")
			}
			return itemResponse(string(encoded), "etag-1"), nil
		}}
		result, err := storeWithFakeContainer(t, fake).GetOwnerVersioned(ctx)
		if err != nil || result == nil || result.Version != "etag-1" || result.Record.UserID != "owner-1" {
			t.Fatalf("result=%+v err=%v", result, err)
		}
	})

	t.Run("record missing and failure paths", func(t *testing.T) {
		fake := &fakeContainer{readItem: func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, statusError(http.StatusNotFound)
		}}
		if result, err := storeWithFakeContainer(t, fake).GetOwnerVersioned(ctx); err != nil || result != nil {
			t.Fatalf("missing result=%+v err=%v", result, err)
		}
		fake.readItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).GetOwnerVersioned(ctx); err == nil {
			t.Fatal("expected read error")
		}
		fake.readItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return itemResponse("{not-json", "etag"), nil
		}
		if _, err := storeWithFakeContainer(t, fake).GetOwnerVersioned(ctx); err == nil {
			t.Fatal("expected decode error")
		}
		factoryErr := errors.New("factory boom")
		if _, err := storeWithContainer(func(string) (cosmosContainer, error) { return nil, factoryErr }).GetOwnerVersioned(ctx); err == nil {
			t.Fatal("expected container error")
		}
	})

	t.Run("creates record and maps conflicts", func(t *testing.T) {
		fake := &fakeContainer{createItem: func(_ context.Context, _ azcosmos.PartitionKey, item []byte, _ *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			var written map[string]any
			_ = json.Unmarshal(item, &written)
			if written["userId"] != "owner-1" {
				t.Fatalf("written = %+v", written)
			}
			return itemResponse("", "etag-created"), nil
		}}
		version, err := storeWithFakeContainer(t, fake).CreateOwner(ctx, record)
		if err != nil || version != "etag-created" {
			t.Fatalf("version=%q err=%v", version, err)
		}
		fake.createItem = func(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, statusError(http.StatusConflict)
		}
		if _, err := storeWithFakeContainer(t, fake).CreateOwner(ctx, record); !errors.Is(err, ErrConflict) {
			t.Fatalf("conflict err = %v", err)
		}
		fake.createItem = func(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).CreateOwner(ctx, record); err == nil {
			t.Fatal("expected create failure")
		}
	})

	t.Run("replaces only with matching version", func(t *testing.T) {
		fake := &fakeContainer{replaceItem: func(_ context.Context, _ azcosmos.PartitionKey, id string, item []byte, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			if id != OwnerDocumentID || options == nil || options.IfMatchEtag == nil || string(*options.IfMatchEtag) != "etag-1" {
				t.Fatalf("id=%q options=%+v", id, options)
			}
			return itemResponse("", "etag-2"), nil
		}}
		version, err := storeWithFakeContainer(t, fake).ReplaceOwner(ctx, record, "etag-1")
		if err != nil || version != "etag-2" {
			t.Fatalf("version=%q err=%v", version, err)
		}
		if _, err := storeWithFakeContainer(t, fake).ReplaceOwner(ctx, record, ""); !errors.Is(err, ErrConflict) {
			t.Fatalf("blank version err = %v", err)
		}
		for _, status := range []int{http.StatusNotFound, http.StatusConflict, http.StatusPreconditionFailed} {
			fake.replaceItem = func(context.Context, azcosmos.PartitionKey, string, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
				return azcosmos.ItemResponse{}, statusError(status)
			}
			if _, err := storeWithFakeContainer(t, fake).ReplaceOwner(ctx, record, "etag-1"); !errors.Is(err, ErrConflict) {
				t.Fatalf("status %d err = %v", status, err)
			}
		}
		fake.replaceItem = func(context.Context, azcosmos.PartitionKey, string, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).ReplaceOwner(ctx, record, "etag-1"); err == nil {
			t.Fatal("expected replace failure")
		}
	})

	t.Run("deletes only with matching version", func(t *testing.T) {
		fake := &fakeContainer{deleteItem: func(_ context.Context, _ azcosmos.PartitionKey, id string, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			if id != OwnerDocumentID || options == nil || options.IfMatchEtag == nil || string(*options.IfMatchEtag) != "etag-1" {
				t.Fatalf("id=%q options=%+v", id, options)
			}
			return itemResponse("", "etag-2"), nil
		}}
		removed, err := storeWithFakeContainer(t, fake).DeleteOwner(ctx, "etag-1")
		if err != nil || !removed {
			t.Fatalf("removed=%t err=%v", removed, err)
		}
		if removed, err := storeWithFakeContainer(t, fake).DeleteOwner(ctx, ""); err != nil || removed {
			t.Fatalf("blank removed=%t err=%v", removed, err)
		}
		for _, status := range []int{http.StatusNotFound, http.StatusConflict, http.StatusPreconditionFailed} {
			fake.deleteItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
				return azcosmos.ItemResponse{}, statusError(status)
			}
			if removed, err := storeWithFakeContainer(t, fake).DeleteOwner(ctx, "etag-1"); err != nil || removed {
				t.Fatalf("status %d removed=%t err=%v", status, removed, err)
			}
		}
		fake.deleteItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).DeleteOwner(ctx, "etag-1"); err == nil {
			t.Fatal("expected delete failure")
		}
	})
}

func TestCosmosListsDecodeQueriesAndSkipBlankHouseholdIDs(t *testing.T) {
	ctx := context.Background()
	t.Run("households", func(t *testing.T) {
		fake := &fakeContainer{queryPager: func(string, azcosmos.PartitionKey, *azcosmos.QueryOptions) queryPager {
			return &fakePager{pages: [][]byte{
				[]byte(`{"id":"h1","name":"Home"}`),
				[]byte(`{"id":" ","name":"Blank"}`),
				[]byte(`{"id":"h2"}`),
			}}
		}}
		households, err := storeWithFakeContainer(t, fake).ListHouseholds(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if len(households) != 2 || households[0] != (Household{ID: "h1", Name: "Home"}) || households[1].ID != "h2" {
			t.Fatalf("households = %+v", households)
		}
		fake.queryPager = func(string, azcosmos.PartitionKey, *azcosmos.QueryOptions) queryPager {
			return &fakePager{err: errors.New("query boom")}
		}
		if _, err := storeWithFakeContainer(t, fake).ListHouseholds(ctx); err == nil {
			t.Fatal("expected query error")
		}
		fake.queryPager = func(string, azcosmos.PartitionKey, *azcosmos.QueryOptions) queryPager {
			return &fakePager{pages: [][]byte{[]byte("not-json")}}
		}
		if _, err := storeWithFakeContainer(t, fake).ListHouseholds(ctx); err == nil {
			t.Fatal("expected decode error")
		}
		if _, err := storeWithContainer(func(string) (cosmosContainer, error) {
			return nil, errors.New("factory")
		}).ListHouseholds(ctx); err == nil {
			t.Fatal("expected container error")
		}
	})

	t.Run("contributors query and errors", func(t *testing.T) {
		fake := &fakeContainer{queryPager: func(string, azcosmos.PartitionKey, *azcosmos.QueryOptions) queryPager {
			return &fakePager{pages: [][]byte{[]byte(`{"id":"c1","userId":"owner-1","role":"Owner"}`)}}
		}}
		documents, err := storeWithFakeContainer(t, fake).ListContributors(ctx, "h1")
		if err != nil || len(documents) != 1 || documents[0]["role"] != "Owner" {
			t.Fatalf("documents=%+v err=%v", documents, err)
		}
		fake.queryPager = func(string, azcosmos.PartitionKey, *azcosmos.QueryOptions) queryPager {
			return &fakePager{err: errors.New("query boom")}
		}
		if _, err := storeWithFakeContainer(t, fake).ListContributors(ctx, "h1"); err == nil {
			t.Fatal("expected query error")
		}
		if _, err := storeWithContainer(func(string) (cosmosContainer, error) {
			return nil, errors.New("factory")
		}).ListContributors(ctx, "h1"); err == nil {
			t.Fatal("expected container error")
		}
	})
}

func TestCosmosContributorVersionedWriteAndCompensationPaths(t *testing.T) {
	ctx := context.Background()
	document := map[string]any{"id": "c1", "householdId": "h1", "userId": "owner-1", "role": "Owner"}
	encoded, _ := json.Marshal(document)

	t.Run("read versioned contributor", func(t *testing.T) {
		fake := &fakeContainer{readItem: func(_ context.Context, key azcosmos.PartitionKey, id string, _ *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			if !reflect.DeepEqual(key, azcosmos.NewPartitionKeyString("h1")) || id != "c1" {
				t.Fatalf("unexpected key/id")
			}
			return itemResponse(string(encoded), "etag-c1"), nil
		}}
		result, err := storeWithFakeContainer(t, fake).GetContributorVersioned(ctx, "h1", "c1")
		if err != nil || result == nil || result.Version != "etag-c1" || result.Document["role"] != "Owner" {
			t.Fatalf("result=%+v err=%v", result, err)
		}
		fake.readItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, statusError(http.StatusNotFound)
		}
		if result, err := storeWithFakeContainer(t, fake).GetContributorVersioned(ctx, "h1", "missing"); err != nil || result != nil {
			t.Fatalf("missing result=%+v err=%v", result, err)
		}
		fake.readItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return itemResponse("bad-json", "etag"), nil
		}
		if _, err := storeWithFakeContainer(t, fake).GetContributorVersioned(ctx, "h1", "c1"); err == nil {
			t.Fatal("expected decode error")
		}
		fake.readItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).GetContributorVersioned(ctx, "h1", "c1"); err == nil {
			t.Fatal("expected read error")
		}
	})

	t.Run("create contributor", func(t *testing.T) {
		fake := &fakeContainer{createItem: func(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return itemResponse("", "created-etag"), nil
		}}
		version, err := storeWithFakeContainer(t, fake).CreateContributor(ctx, "h1", document)
		if err != nil || version != "created-etag" {
			t.Fatalf("version=%q err=%v", version, err)
		}
		fake.createItem = func(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, statusError(http.StatusConflict)
		}
		if _, err := storeWithFakeContainer(t, fake).CreateContributor(ctx, "h1", document); !errors.Is(err, ErrConflict) {
			t.Fatalf("conflict err=%v", err)
		}
		fake.createItem = func(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).CreateContributor(ctx, "h1", document); err == nil {
			t.Fatal("expected create error")
		}
	})

	t.Run("replace contributor", func(t *testing.T) {
		fake := &fakeContainer{replaceItem: func(_ context.Context, _ azcosmos.PartitionKey, id string, _ []byte, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			if id != "c1" || options == nil || options.IfMatchEtag == nil || string(*options.IfMatchEtag) != "etag-1" {
				t.Fatalf("id=%q options=%+v", id, options)
			}
			return itemResponse("", "etag-2"), nil
		}}
		version, err := storeWithFakeContainer(t, fake).ReplaceContributor(ctx, "h1", document, "etag-1")
		if err != nil || version != "etag-2" {
			t.Fatalf("version=%q err=%v", version, err)
		}
		if _, err := storeWithFakeContainer(t, fake).ReplaceContributor(ctx, "h1", document, ""); !errors.Is(err, ErrConflict) {
			t.Fatalf("blank version err=%v", err)
		}
		if _, err := storeWithFakeContainer(t, fake).ReplaceContributor(ctx, "h1", map[string]any{"role": "Owner"}, "etag-1"); err == nil {
			t.Fatal("expected missing id error")
		}
		for _, status := range []int{http.StatusNotFound, http.StatusConflict, http.StatusPreconditionFailed} {
			fake.replaceItem = func(context.Context, azcosmos.PartitionKey, string, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
				return azcosmos.ItemResponse{}, statusError(status)
			}
			if _, err := storeWithFakeContainer(t, fake).ReplaceContributor(ctx, "h1", document, "etag-1"); !errors.Is(err, ErrConflict) {
				t.Fatalf("status %d err=%v", status, err)
			}
		}
		fake.replaceItem = func(context.Context, azcosmos.PartitionKey, string, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).ReplaceContributor(ctx, "h1", document, "etag-1"); err == nil {
			t.Fatal("expected replace error")
		}
	})

	t.Run("delete contributor", func(t *testing.T) {
		fake := &fakeContainer{deleteItem: func(_ context.Context, _ azcosmos.PartitionKey, id string, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			if id != "c1" || options == nil || options.IfMatchEtag == nil || string(*options.IfMatchEtag) != "etag-1" {
				t.Fatalf("id=%q options=%+v", id, options)
			}
			return itemResponse("", ""), nil
		}}
		removed, err := storeWithFakeContainer(t, fake).DeleteContributor(ctx, "h1", "c1", "etag-1")
		if err != nil || !removed {
			t.Fatalf("removed=%t err=%v", removed, err)
		}
		if removed, err := storeWithFakeContainer(t, fake).DeleteContributor(ctx, "h1", "c1", ""); err != nil || removed {
			t.Fatalf("blank removed=%t err=%v", removed, err)
		}
		for _, status := range []int{http.StatusNotFound, http.StatusConflict, http.StatusPreconditionFailed} {
			fake.deleteItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
				return azcosmos.ItemResponse{}, statusError(status)
			}
			if removed, err := storeWithFakeContainer(t, fake).DeleteContributor(ctx, "h1", "c1", "etag-1"); err != nil || removed {
				t.Fatalf("status %d removed=%t err=%v", status, removed, err)
			}
		}
		fake.deleteItem = func(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return azcosmos.ItemResponse{}, errors.New("boom")
		}
		if _, err := storeWithFakeContainer(t, fake).DeleteContributor(ctx, "h1", "c1", "etag-1"); err == nil {
			t.Fatal("expected delete error")
		}
	})
}

func TestCosmosStoreFactoryErrorsAndPagerAdapter(t *testing.T) {
	if _, err := NewCosmosStore("", "db"); err == nil {
		t.Fatal("expected empty endpoint error")
	}
	store := &CosmosStore{}
	if _, err := store.getContainer(ContainerInstance); err == nil {
		t.Fatal("expected unconfigured factory error")
	}
	pager := &sdkPager{pager: &fakePager{pages: [][]byte{[]byte(`{"id":"h1"}`)}}}
	if !pager.More() {
		t.Fatal("expected more pages")
	}
	if _, err := pager.NextPage(context.Background()); err != nil {
		t.Fatal(err)
	}
	if pager.More() {
		t.Fatal("expected exhausted pager")
	}
}

func TestCosmosStoreFactoryAndErrorBranches(t *testing.T) {
	ctx := context.Background()
	store, err := NewCosmosStore("https://example.documents.azure.com:443/", "db")
	if err != nil {
		t.Fatalf("NewCosmosStore: %v", err)
	}
	if _, err := store.sdkContainer(ContainerInstance); err != nil {
		t.Fatalf("sdkContainer: %v", err)
	}
	store.Close()
	var nilStore *CosmosStore
	nilStore.Close()
	(&CosmosStore{}).Close()

	bad := storeWithContainer(func(string) (cosmosContainer, error) {
		return nil, errors.New("factory error")
	})
	calls := []struct {
		name string
		run  func() error
	}{
		{"get owner", func() error { _, err := bad.GetOwnerVersioned(ctx); return err }},
		{"create owner", func() error { _, err := bad.CreateOwner(ctx, Record{}); return err }},
		{"replace owner", func() error { _, err := bad.ReplaceOwner(ctx, Record{}, "v"); return err }},
		{"delete owner", func() error { _, err := bad.DeleteOwner(ctx, "v"); return err }},
		{"list households", func() error { _, err := bad.ListHouseholds(ctx); return err }},
		{"list contributors", func() error { _, err := bad.ListContributors(ctx, "h1"); return err }},
		{"get contributor", func() error { _, err := bad.GetContributorVersioned(ctx, "h1", "c1"); return err }},
		{"create contributor", func() error { _, err := bad.CreateContributor(ctx, "h1", map[string]any{"id": "c1"}); return err }},
		{"replace contributor", func() error {
			_, err := bad.ReplaceContributor(ctx, "h1", map[string]any{"id": "c1"}, "v")
			return err
		}},
		{"delete contributor", func() error { _, err := bad.DeleteContributor(ctx, "h1", "c1", "v"); return err }},
	}
	for _, call := range calls {
		if err := call.run(); err == nil || !strings.Contains(err.Error(), "factory error") {
			t.Fatalf("%s err = %v", call.name, err)
		}
	}

	valid := storeWithFakeContainer(t, &fakeContainer{
		createItem: func(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return itemResponse("", "etag"), nil
		},
		replaceItem: func(context.Context, azcosmos.PartitionKey, string, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
			return itemResponse("", "etag"), nil
		},
	})
	invalid := map[string]any{"id": "c1", "bad": math.Inf(1)}
	if _, err := valid.CreateContributor(ctx, "h1", invalid); err == nil {
		t.Fatal("expected contributor encode error")
	}
	if _, err := valid.ReplaceContributor(ctx, "h1", invalid, "etag"); err == nil {
		t.Fatal("expected contributor replace encode error")
	}
}
