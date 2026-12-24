package owner

import (
	"bytes"
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type fakeStore struct {
	owner        *Record
	households   []Household
	contributors map[string][]map[string]any
	writes       []string

	createOwner func(Record) error
}

func newFakeStore() *fakeStore {
	return &fakeStore{contributors: map[string][]map[string]any{}}
}

func (f *fakeStore) GetOwner(context.Context) (*Record, error) {
	if f.owner == nil {
		return nil, nil
	}
	clone := f.owner.clone()
	return &clone, nil
}

func (f *fakeStore) CreateOwner(_ context.Context, record Record) error {
	if f.createOwner != nil {
		if err := f.createOwner(record); err != nil {
			return err
		}
	}
	if f.owner != nil {
		return ErrConflict
	}
	f.writes = append(f.writes, "create-owner")
	clone := record.clone()
	f.owner = &clone
	return nil
}

func (f *fakeStore) ReplaceOwner(_ context.Context, record Record, expectedStatus string) error {
	if f.owner == nil || f.owner.Status != expectedStatus {
		return ErrConflict
	}
	f.writes = append(f.writes, "replace-owner")
	clone := record.clone()
	f.owner = &clone
	return nil
}

func (f *fakeStore) ListHouseholds(context.Context) ([]Household, error) {
	return append([]Household(nil), f.households...), nil
}

func (f *fakeStore) ListContributors(_ context.Context, householdID string) ([]map[string]any, error) {
	docs := f.contributors[householdID]
	result := make([]map[string]any, 0, len(docs))
	for _, doc := range docs {
		result = append(result, cloneMap(doc))
	}
	return result, nil
}

func (f *fakeStore) UpsertContributor(_ context.Context, householdID string, document map[string]any) error {
	f.writes = append(f.writes, "upsert-contributor")
	id, _ := document["id"].(string)
	docs := f.contributors[householdID]
	for index, existing := range docs {
		if existing["id"] == id {
			docs[index] = cloneMap(document)
			f.contributors[householdID] = docs
			return nil
		}
	}
	f.contributors[householdID] = append(docs, cloneMap(document))
	return nil
}

func runOwner(t *testing.T, store Store, opts Options) (int, string, string) {
	t.Helper()
	var out bytes.Buffer
	var logs bytes.Buffer
	opts.Store = store
	opts.Out = &out
	opts.Log = log.New(log.Options{Out: &logs, Data: &out, Format: log.FormatLocal})
	if opts.Now == nil {
		opts.Now = func() time.Time { return time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC) }
	}
	code := Run(context.Background(), opts)
	return code, out.String(), logs.String()
}

func TestBootstrapCreatesPendingRecordAndIsIdempotent(t *testing.T) {
	store := newFakeStore()

	code, out, logs := runOwner(t, store, Options{
		Command:          "bootstrap",
		IdentityProvider: "AAD",
		UserID:           " owner-1 ",
	})
	if code != 0 {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	if store.owner == nil {
		t.Fatal("owner record was not created")
	}
	if store.owner.Status != StatusPending || store.owner.IdentityProvider != "aad" || store.owner.UserID != "owner-1" {
		t.Fatalf("owner = %+v", store.owner)
	}
	if !strings.Contains(logs, "configured") {
		t.Fatalf("logs = %q", logs)
	}

	secondCode, _, secondLogs := runOwner(t, store, Options{
		Command:          "bootstrap",
		IdentityProvider: "aad",
		UserID:           "owner-1",
	})
	if secondCode != 0 {
		t.Fatalf("second code = %d, logs = %s", secondCode, secondLogs)
	}
	if len(store.writes) != 1 {
		t.Fatalf("writes = %v, want idempotent single create", store.writes)
	}
	if !strings.Contains(secondLogs, "already pending") {
		t.Fatalf("second logs = %q", secondLogs)
	}
	_ = out
}

func TestBootstrapDryRunDoesNotWrite(t *testing.T) {
	store := newFakeStore()
	var out bytes.Buffer
	var logs bytes.Buffer
	logger := log.New(log.Options{Out: &logs, Data: &out, Format: log.FormatLocal})
	logger.SetDryRun(true)
	code := Run(context.Background(), Options{
		Command:          "bootstrap",
		Log:              logger,
		Out:              &out,
		Store:            store,
		IdentityProvider: "aad",
		UserID:           "owner-1",
	})
	if code != 0 {
		t.Fatalf("code = %d, logs = %s", code, logs.String())
	}
	if len(store.writes) != 0 || store.owner != nil {
		t.Fatalf("dry-run wrote state: owner=%+v writes=%v", store.owner, store.writes)
	}
	if !strings.Contains(out.String(), "[dry-run]") {
		t.Fatalf("output = %q", out.String())
	}
}

func TestBootstrapRefusesExistingHouseholdsAndConflictingOwner(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Existing"}}
	code, _, logs := runOwner(t, store, Options{
		Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
	})
	if code == 0 || !strings.Contains(logs, "repair") {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	if store.owner != nil || len(store.writes) != 0 {
		t.Fatalf("unexpected writes: %+v %v", store.owner, store.writes)
	}

	store = newFakeStore()
	store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "someone-else", Status: StatusPending}
	code, _, logs = runOwner(t, store, Options{
		Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
	})
	if code == 0 || !strings.Contains(logs, "different identity") {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	if store.owner.UserID != "someone-else" || len(store.writes) != 0 {
		t.Fatalf("existing owner was changed: %+v %v", store.owner, store.writes)
	}
}

func TestBootstrapConcurrentCreateConflictReloadsIdempotently(t *testing.T) {
	store := newFakeStore()
	store.createOwner = func(record Record) error {
		clone := record.clone()
		store.owner = &clone
		return ErrConflict
	}
	code, _, logs := runOwner(t, store, Options{
		Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
	})
	if code != 0 || !strings.Contains(logs, "idempotent") {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	if len(store.writes) != 0 {
		t.Fatalf("writes = %v", store.writes)
	}
}

func TestStatusReportsStatesAndNeverClaimsAuthenticatedReadiness(t *testing.T) {
	cases := []struct {
		name       string
		setup      func(*fakeStore)
		wantStatus string
		wantCode   int
	}{
		{
			name:       "unconfigured",
			setup:      func(*fakeStore) {},
			wantStatus: "unconfigured",
			wantCode:   1,
		},
		{
			name: "pending",
			setup: func(store *fakeStore) {
				store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending}
			},
			wantStatus: "pending",
			wantCode:   1,
		},
		{
			name: "initialized",
			setup: func(store *fakeStore) {
				store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusClaimed, HouseholdID: "h1", ContributorID: "c1"}
				store.households = []Household{{ID: "h1", Name: "Family"}}
				store.contributors["h1"] = []map[string]any{
					{"id": "c1", "householdId": "h1", "userId": "owner-1", "identityProvider": "aad", "role": "Owner"},
				}
			},
			wantStatus: "initialized",
			wantCode:   0,
		},
		{
			name: "claimed missing membership",
			setup: func(store *fakeStore) {
				store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusClaimed, HouseholdID: "h1", ContributorID: "c1"}
				store.households = []Household{{ID: "h1", Name: "Family"}}
			},
			wantStatus: "needs_repair",
			wantCode:   1,
		},
		{
			name: "pending with existing household",
			setup: func(store *fakeStore) {
				store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending}
				store.households = []Household{{ID: "h1", Name: "Family"}}
			},
			wantStatus: "needs_repair",
			wantCode:   1,
		},
		{
			name: "stuck initializing",
			setup: func(store *fakeStore) {
				store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusInitializing}
			},
			wantStatus: "needs_repair",
			wantCode:   1,
		},
		{
			name: "household without owner record",
			setup: func(store *fakeStore) {
				store.households = []Household{{ID: "h1", Name: "Family"}}
				store.contributors["h1"] = []map[string]any{
					{"id": "c1", "householdId": "h1", "userId": "owner-1", "role": "Owner"},
				}
			},
			wantStatus: "needs_repair",
			wantCode:   1,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			store := newFakeStore()
			tc.setup(store)
			code, out, logs := runOwner(t, store, Options{Command: "status", JSON: true})
			if code != tc.wantCode {
				t.Fatalf("code = %d, want %d, logs = %s", code, tc.wantCode, logs)
			}
			var report StatusReport
			if err := json.Unmarshal([]byte(out), &report); err != nil {
				t.Fatalf("json = %q: %v", out, err)
			}
			if report.Status != tc.wantStatus {
				t.Fatalf("status = %q, want %q", report.Status, tc.wantStatus)
			}
			if report.Status == "initialized" && report.ActiveOwnerMemberships != 1 {
				t.Fatalf("owner memberships = %d", report.ActiveOwnerMemberships)
			}
		})
	}
}

func TestRepairReplacesPendingConfigOnlyWithReplaceAndConfirmation(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "old-owner", Status: StatusPending}

	code, _, _ := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "new-owner",
	})
	if code == 0 || len(store.writes) != 0 {
		t.Fatalf("code = %d writes = %v", code, store.writes)
	}

	code, _, _ = runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "new-owner", Replace: true,
	})
	if code == 0 || len(store.writes) != 0 {
		t.Fatalf("confirmation should be required: code = %d writes = %v", code, store.writes)
	}

	code, _, logs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "new-owner", Replace: true, Yes: true,
	})
	if code != 0 {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	if store.owner.UserID != "new-owner" || store.owner.Status != StatusPending || len(store.writes) != 1 {
		t.Fatalf("owner = %+v writes = %v", store.owner, store.writes)
	}
}

func TestRepairRestoresOwnerMembershipForExistingHouseholdWithoutOwner(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{
		{
			"id":           "existing-contributor",
			"householdId":  "h1",
			"userId":       "owner-1",
			"name":         "Owner",
			"role":         "Full Contributor",
			"displayAlias": map[string]any{"c1": "Nana"},
		},
	}

	code, _, _ := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
	})
	if code == 0 || len(store.writes) != 0 {
		t.Fatalf("missing --household must fail without writes: code=%d writes=%v", code, store.writes)
	}

	code, _, _ = runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code != 0 {
		t.Fatalf("code = %d", code)
	}
	if store.owner == nil || store.owner.Status != StatusClaimed || store.owner.HouseholdID != "h1" || store.owner.ContributorID != "existing-contributor" {
		t.Fatalf("owner = %+v", store.owner)
	}
	contributors := store.contributors["h1"]
	if len(contributors) != 1 {
		t.Fatalf("contributors = %+v", contributors)
	}
	if contributors[0]["role"] != RoleOwner {
		t.Fatalf("role = %v", contributors[0]["role"])
	}
	if contributors[0]["displayAlias"] == nil {
		t.Fatalf("unrelated contributor fields were lost: %+v", contributors[0])
	}

	writesBefore := len(store.writes)
	secondCode, _, secondLogs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if secondCode != 0 || len(store.writes) != writesBefore || !strings.Contains(secondLogs, "no changes") {
		t.Fatalf("idempotent repair: code=%d writes=%v logs=%s", secondCode, store.writes, secondLogs)
	}
}

func TestRepairCreatesDeterministicContributorWhenMissing(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusClaimed, HouseholdID: "h1"}
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{}

	code, out, logs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1",
	})
	if code == 0 || len(store.writes) != 0 {
		t.Fatalf("confirmation required: code=%d writes=%v logs=%s", code, store.writes, logs)
	}

	code, out, logs = runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code != 0 {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	docs := store.contributors["h1"]
	if len(docs) != 1 {
		t.Fatalf("docs = %+v", docs)
	}
	wantID := ids.UUID5(ids.NamespaceURL, "contributor|h1|owner-1")
	if docs[0]["id"] != wantID || docs[0]["userId"] != "owner-1" || docs[0]["identityProvider"] != "aad" || docs[0]["role"] != RoleOwner {
		t.Fatalf("contributor = %+v, want id %s", docs[0], wantID)
	}
	if store.owner.ContributorID != wantID {
		t.Fatalf("owner record contributor = %q, want %q", store.owner.ContributorID, wantID)
	}
	_ = out
}

func TestRepairBindsLegacyUnboundOwnerRecord(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{
		{
			"id":           "legacy-owner",
			"householdId":  "h1",
			"contact":      "nana@example.com",
			"email":        "nana@example.com",
			"role":         "Owner",
			"displayAlias": map[string]any{"c1": "Nana"},
		},
	}

	code, _, logs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code != 0 {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	if len(store.contributors["h1"]) != 1 {
		t.Fatalf("expected legacy record to be rebound, got contributors = %+v", store.contributors["h1"])
	}
	bound := store.contributors["h1"][0]
	if bound["id"] != "legacy-owner" || bound["userId"] != "owner-1" || bound["identityProvider"] != "aad" || bound["role"] != RoleOwner {
		t.Fatalf("rebound contributor = %+v", bound)
	}
	if bound["displayAlias"] == nil || bound["contact"] != "nana@example.com" {
		t.Fatalf("unrelated fields were lost: %+v", bound)
	}
	if store.owner == nil || store.owner.Status != StatusClaimed || store.owner.ContributorID != "legacy-owner" {
		t.Fatalf("owner record = %+v", store.owner)
	}

	statusCode, out, statusLogs := runOwner(t, store, Options{Command: "status", JSON: true})
	if statusCode != 0 {
		t.Fatalf("status code = %d, logs = %s, out = %s", statusCode, statusLogs, out)
	}
	var report StatusReport
	if err := json.Unmarshal([]byte(out), &report); err != nil {
		t.Fatalf("status json = %q: %v", out, err)
	}
	if report.Status != "initialized" || report.ActiveOwnerMemberships != 1 {
		t.Fatalf("report = %+v", report)
	}
}

func TestRepairRefusesToOverwriteActiveOwner(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{
		{"id": "existing-owner", "householdId": "h1", "userId": "different-owner", "identityProvider": "aad", "role": "Owner"},
	}
	code, _, logs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "never overwrites") {
		t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
	}
}

func TestRepairResetsClaimedRecordWithoutHouseholds(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{
		ID:               OwnerDocumentID,
		IdentityProvider: "aad",
		UserID:           "owner-1",
		Status:           StatusClaimed,
		HouseholdID:      "h-missing",
		ContributorID:    "c1",
	}

	code, _, _ := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
	})
	if code == 0 || len(store.writes) != 0 {
		t.Fatalf("confirmation required: code=%d writes=%v", code, store.writes)
	}
	code, _, logs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
	})
	if code != 0 {
		t.Fatalf("code = %d, logs = %s", code, logs)
	}
	if store.owner.Status != StatusPending || store.owner.HouseholdID != "" || store.owner.ContributorID != "" {
		t.Fatalf("owner = %+v", store.owner)
	}
}

func TestRepairRefusesStuckInitializing(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusInitializing}
	code, _, logs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
	})
	if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "unsupported state") {
		t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
	}
}
