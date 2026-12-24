package owner

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

type fakeStore struct {
	owner               *Record
	ownerVersion        int
	households          []Household
	contributors        map[string][]map[string]any
	contributorVersions map[string]int
	writes              []string

	createOwner func(Record) error
}

func newFakeStore() *fakeStore {
	return &fakeStore{
		contributors:        map[string][]map[string]any{},
		contributorVersions: map[string]int{},
	}
}

func versionKey(parts ...string) string { return strings.Join(parts, "|") }

func fakeCurrentVersion(versions map[string]int, key string) string {
	value := versions[key]
	if value <= 0 {
		value = 1
	}
	return fmt.Sprintf("%d", value)
}

func fakeTouchVersion(versions map[string]int, key string) string {
	value := versions[key]
	if value <= 0 {
		value = 1
	}
	value++
	versions[key] = value
	return fmt.Sprintf("%d", value)
}

func (f *fakeStore) GetOwnerVersioned(context.Context) (*OwnerVersion, error) {
	if f.owner == nil {
		return nil, nil
	}
	version := f.ownerVersion
	if version <= 0 {
		version = 1
	}
	return &OwnerVersion{Record: f.owner.clone(), Version: fmt.Sprintf("%d", version)}, nil
}

func (f *fakeStore) CreateOwner(_ context.Context, record Record) (string, error) {
	if f.createOwner != nil {
		if err := f.createOwner(record); err != nil {
			return "", err
		}
	}
	if f.owner != nil {
		return "", ErrConflict
	}
	f.writes = append(f.writes, "create-owner")
	clone := record.clone()
	f.owner = &clone
	f.ownerVersion = 1
	return "1", nil
}

func (f *fakeStore) ReplaceOwner(_ context.Context, record Record, expectedVersion string) (string, error) {
	if f.owner == nil {
		return "", ErrConflict
	}
	current := f.ownerVersion
	if current <= 0 {
		current = 1
	}
	if fmt.Sprintf("%d", current) != expectedVersion {
		return "", ErrConflict
	}
	f.writes = append(f.writes, "replace-owner")
	clone := record.clone()
	f.owner = &clone
	f.ownerVersion = current + 1
	return fmt.Sprintf("%d", f.ownerVersion), nil
}

func (f *fakeStore) DeleteOwner(_ context.Context, expectedVersion string) (bool, error) {
	if f.owner == nil {
		return false, nil
	}
	current := f.ownerVersion
	if current <= 0 {
		current = 1
	}
	if fmt.Sprintf("%d", current) != expectedVersion {
		return false, nil
	}
	f.writes = append(f.writes, "delete-owner")
	f.owner = nil
	f.ownerVersion = 0
	return true, nil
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

func (f *fakeStore) contributorIndex(householdID, contributorID string) int {
	docs := f.contributors[householdID]
	for index, doc := range docs {
		if stringField(doc, "id") == contributorID {
			return index
		}
	}
	return -1
}

func (f *fakeStore) GetContributorVersioned(
	_ context.Context,
	householdID string,
	contributorID string,
) (*StoredDocument, error) {
	index := f.contributorIndex(householdID, contributorID)
	if index < 0 {
		return nil, nil
	}
	doc := cloneMap(f.contributors[householdID][index])
	version := fakeCurrentVersion(f.contributorVersions, versionKey(householdID, contributorID))
	return &StoredDocument{Document: doc, Version: version}, nil
}

func (f *fakeStore) CreateContributor(
	_ context.Context,
	householdID string,
	document map[string]any,
) (string, error) {
	id := stringField(document, "id")
	if f.contributorIndex(householdID, id) >= 0 {
		return "", ErrConflict
	}
	f.writes = append(f.writes, "create-contributor")
	f.contributors[householdID] = append(f.contributors[householdID], cloneMap(document))
	key := versionKey(householdID, id)
	f.contributorVersions[key] = 1
	return "1", nil
}

func (f *fakeStore) ReplaceContributor(
	_ context.Context,
	householdID string,
	document map[string]any,
	expectedVersion string,
) (string, error) {
	id := stringField(document, "id")
	index := f.contributorIndex(householdID, id)
	if index < 0 {
		return "", ErrConflict
	}
	key := versionKey(householdID, id)
	if fakeCurrentVersion(f.contributorVersions, key) != expectedVersion {
		return "", ErrConflict
	}
	f.writes = append(f.writes, "replace-contributor")
	f.contributors[householdID][index] = cloneMap(document)
	return fakeTouchVersion(f.contributorVersions, key), nil
}

func (f *fakeStore) DeleteContributor(
	_ context.Context,
	householdID string,
	contributorID string,
	expectedVersion string,
) (bool, error) {
	index := f.contributorIndex(householdID, contributorID)
	if index < 0 {
		return false, nil
	}
	key := versionKey(householdID, contributorID)
	if fakeCurrentVersion(f.contributorVersions, key) != expectedVersion {
		return false, nil
	}
	f.writes = append(f.writes, "delete-contributor")
	docs := f.contributors[householdID]
	f.contributors[householdID] = append(docs[:index], docs[index+1:]...)
	return true, nil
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

func TestRepairRejectsActiveUnknownAndReconcilesStaleInitialization(t *testing.T) {
	now := func() time.Time { return time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC) }
	t.Run("active initialization is refused", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimStartedAt: "2026-12-24T11:59:30Z",
			ClaimMode: claimModeSetup,
		}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "appears active") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
	})

	t.Run("unknown timestamp requires explicit replace", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing,
		}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "--replace") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true, Replace: true,
		})
		if code != 0 || store.owner == nil || store.owner.Status != StatusPending {
			t.Fatalf("code=%d writes=%v logs=%s owner=%+v", code, store.writes, logs, store.owner)
		}
	})

	t.Run("stale setup before household resets pending", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimMode: claimModeSetup,
			ClaimStartedAt: "2026-12-24T11:50:00Z", UpdatedAt: "2026-12-24T11:50:00Z",
		}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true, Now: now,
		})
		if code != 0 || store.owner == nil || store.owner.Status != StatusPending || store.owner.ClaimToken != "" {
			t.Fatalf("code=%d writes=%v logs=%s owner=%+v", code, store.writes, logs, store.owner)
		}
		if strings.Contains(strings.Join(store.writes, ","), "create-contributor") {
			t.Fatalf("unexpected contributor write: %v", store.writes)
		}
	})

	t.Run("stale setup with founder membership finalizes claimed", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimMode: claimModeSetup,
			ClaimStartedAt: "2026-12-24T11:50:00Z", UpdatedAt: "2026-12-24T11:50:00Z",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "c1", "householdId": "h1", "userId": "owner-1", "identityProvider": "aad", "role": "Owner",
		}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true, Now: now,
		})
		if code != 0 || store.owner == nil || store.owner.Status != StatusClaimed || store.owner.HouseholdID != "h1" || store.owner.ContributorID != "c1" {
			t.Fatalf("code=%d writes=%v logs=%s owner=%+v", code, store.writes, logs, store.owner)
		}
		for _, write := range store.writes {
			if write == "create-contributor" || write == "replace-contributor" {
				t.Fatalf("unexpected contributor write: %v", store.writes)
			}
		}
	})

	t.Run("stale setup with household but missing contributor restores founder", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimMode: claimModeSetup,
			ClaimStartedAt: "2026-12-24T11:50:00Z", UpdatedAt: "2026-12-24T11:50:00Z",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		code, out, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true, Now: now,
		})
		if code != 0 {
			t.Fatalf("code=%d out=%s logs=%s", code, out, logs)
		}
		if store.owner == nil || store.owner.Status != StatusClaimed || store.owner.HouseholdID != "h1" {
			t.Fatalf("owner = %+v", store.owner)
		}
		docs := store.contributors["h1"]
		if len(docs) != 1 || docs[0]["role"] != RoleOwner || docs[0]["userId"] != "owner-1" {
			t.Fatalf("contributors = %+v", docs)
		}
	})

	t.Run("dry-run interrupted recovery performs no writes", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimMode: claimModeSetup,
			ClaimStartedAt: "2026-12-24T11:50:00Z", UpdatedAt: "2026-12-24T11:50:00Z",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		var out bytes.Buffer
		logger := log.New(log.Options{Out: &bytes.Buffer{}, Data: &out, Format: log.FormatLocal})
		logger.SetDryRun(true)
		code := Run(context.Background(), Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			Store: store, Log: logger, Out: &out, Now: now,
		})
		if code != 0 || len(store.writes) != 0 || !strings.Contains(out.String(), "[dry-run]") {
			t.Fatalf("code=%d writes=%v out=%s", code, store.writes, out.String())
		}
	})

	t.Run("stale repair reservation resumes or finalizes", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimMode: claimModeRepair,
			HouseholdID: "h1", ClaimStartedAt: "2026-12-24T11:50:00Z", UpdatedAt: "2026-12-24T11:50:00Z",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{}
		code, out, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true, Now: now,
		})
		if code != 0 {
			t.Fatalf("code=%d out=%s logs=%s", code, out, logs)
		}
		if store.owner == nil || store.owner.Status != StatusClaimed || len(store.contributors["h1"]) != 1 {
			t.Fatalf("owner=%+v contributors=%+v", store.owner, store.contributors["h1"])
		}
		writesAfter := len(store.writes)
		code, _, _ = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true, Now: now,
		})
		if code != 0 || len(store.writes) != writesAfter {
			t.Fatalf("repeat repair: code=%d writes=%v", code, store.writes)
		}
	})

	t.Run("stale setup with conflicting active owner is refused", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimMode: claimModeSetup,
			ClaimStartedAt: "2026-12-24T11:50:00Z", UpdatedAt: "2026-12-24T11:50:00Z",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "other", "householdId": "h1", "userId": "owner-2", "identityProvider": "aad", "role": "Owner",
		}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true, Now: now,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "different identity") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
	})
}

type hookStore struct {
	*fakeStore
	beforeCreateOwner      func()
	afterCreateOwner       func()
	beforeReplaceOwner     func()
	afterCreateContributor func()
	beforeGetContributor   func()
	failReplaceOwnerCall   int
	replaceOwnerCallCount  int
}

func (h *hookStore) CreateOwner(ctx context.Context, record Record) (string, error) {
	if h.beforeCreateOwner != nil {
		hook := h.beforeCreateOwner
		h.beforeCreateOwner = nil
		hook()
	}
	version, err := h.fakeStore.CreateOwner(ctx, record)
	if err == nil && h.afterCreateOwner != nil {
		hook := h.afterCreateOwner
		h.afterCreateOwner = nil
		hook()
	}
	return version, err
}

func (h *hookStore) ReplaceOwner(ctx context.Context, record Record, expectedVersion string) (string, error) {
	h.replaceOwnerCallCount++
	if h.beforeReplaceOwner != nil {
		hook := h.beforeReplaceOwner
		h.beforeReplaceOwner = nil
		hook()
	}
	if h.failReplaceOwnerCall > 0 && h.replaceOwnerCallCount == h.failReplaceOwnerCall {
		return "", ErrConflict
	}
	return h.fakeStore.ReplaceOwner(ctx, record, expectedVersion)
}

func (h *hookStore) CreateContributor(
	ctx context.Context,
	householdID string,
	document map[string]any,
) (string, error) {
	version, err := h.fakeStore.CreateContributor(ctx, householdID, document)
	if err == nil && h.afterCreateContributor != nil {
		hook := h.afterCreateContributor
		h.afterCreateContributor = nil
		hook()
	}
	return version, err
}

func (h *hookStore) GetContributorVersioned(ctx context.Context, householdID, contributorID string) (*StoredDocument, error) {
	result, err := h.fakeStore.GetContributorVersioned(ctx, householdID, contributorID)
	if h.beforeGetContributor != nil {
		hook := h.beforeGetContributor
		h.beforeGetContributor = nil
		hook()
	}
	return result, err
}

func TestConcurrentDifferentIdentityRepairsGrantOnlyWinner(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	entered := make(chan struct{})
	release := make(chan struct{})
	hooked := &hookStore{
		fakeStore: store,
		beforeCreateOwner: func() {
			close(entered)
			<-release
		},
	}
	type outcome struct {
		code int
		logs string
	}
	winner := make(chan outcome, 1)
	go func() {
		code, _, logs := runOwner(t, hooked, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
		})
		winner <- outcome{code: code, logs: logs}
	}()
	<-entered

	code, _, logs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-2", HouseholdID: "h1", Yes: true,
	})
	if code != 0 {
		t.Fatalf("winner failed: code=%d logs=%s", code, logs)
	}
	close(release)
	losing := <-winner
	if losing.code == 0 || !strings.Contains(losing.logs, "concurrently") {
		t.Fatalf("loser should conflict: code=%d logs=%s", losing.code, losing.logs)
	}
	if store.owner == nil || store.owner.UserID != "owner-2" || store.owner.Status != StatusClaimed {
		t.Fatalf("owner = %+v", store.owner)
	}
	contributors := store.contributors["h1"]
	if len(contributors) != 1 || contributors[0]["userId"] != "owner-2" || contributors[0]["role"] != RoleOwner {
		t.Fatalf("contributors = %+v", contributors)
	}
}

func TestPendingIdentityReplacementRacingRepairReservationFailsClosed(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{
		ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
	}
	store.households = []Household{{ID: "h1", Name: "Family"}}
	hooked := &hookStore{
		fakeStore: store,
		beforeReplaceOwner: func() {
			current, _ := store.GetOwnerVersioned(context.Background())
			changed := current.Record.clone()
			changed.UserID = "replacement-owner"
			_, _ = store.ReplaceOwner(context.Background(), changed, current.Version)
		},
	}
	code, _, logs := runOwner(t, hooked, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code == 0 || !strings.Contains(logs, "concurrently") {
		t.Fatalf("code=%d logs=%s", code, logs)
	}
	if store.owner == nil || store.owner.UserID != "replacement-owner" || store.owner.Status != StatusPending {
		t.Fatalf("owner = %+v", store.owner)
	}
	if len(store.contributors["h1"]) != 0 {
		t.Fatalf("losing repair wrote contributors: %+v", store.contributors["h1"])
	}
}

func TestContributorConcurrentEditConflictsAndCancelsReservation(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{
		ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
	}
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{{
		"id": "c1", "householdId": "h1", "userId": "owner-1", "identityProvider": "aad",
		"name": "Owner", "role": "Full Contributor", "displayAlias": map[string]any{"c1": "Old"},
	}}
	store.contributorVersions[versionKey("h1", "c1")] = 1
	hooked := &hookStore{
		fakeStore: store,
		beforeGetContributor: func() {
			current, _ := store.GetContributorVersioned(context.Background(), "h1", "c1")
			changed := cloneMap(current.Document)
			changed["displayAlias"] = map[string]any{"c1": "Concurrent"}
			_, _ = store.ReplaceContributor(context.Background(), "h1", changed, current.Version)
		},
	}
	code, _, logs := runOwner(t, hooked, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code == 0 || !strings.Contains(logs, "concurrently") {
		t.Fatalf("code=%d logs=%s", code, logs)
	}
	if store.owner == nil || store.owner.Status != StatusPending {
		t.Fatalf("reservation was not restored: %+v", store.owner)
	}
	docs := store.contributors["h1"]
	if len(docs) != 1 || docs[0]["role"] != "Full Contributor" {
		t.Fatalf("contributors = %+v", docs)
	}
	if docs[0]["displayAlias"].(map[string]any)["c1"] != "Concurrent" {
		t.Fatalf("concurrent edit was overwritten: %+v", docs[0])
	}
}

func TestConcurrentOwnerMembershipAfterWriteCompensatesLosingRepair(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	hooked := &hookStore{
		fakeStore: store,
		afterCreateContributor: func() {
			_, _ = store.CreateContributor(context.Background(), "h1", map[string]any{
				"id": "concurrent-owner", "householdId": "h1", "userId": "owner-2",
				"identityProvider": "aad", "role": "Owner", "status": "active",
			})
		},
	}
	code, _, logs := runOwner(t, hooked, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code == 0 || !strings.Contains(logs, "changed concurrently") {
		t.Fatalf("code=%d logs=%s", code, logs)
	}
	if store.owner != nil {
		t.Fatalf("reservation was not removed: %+v", store.owner)
	}
	docs := store.contributors["h1"]
	if len(docs) != 1 || docs[0]["userId"] != "owner-2" {
		t.Fatalf("losing Owner membership was not compensated: %+v", docs)
	}
}

func TestFinalizeConflictCompensatesCreatedContributorAndReservation(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	hooked := &hookStore{fakeStore: store, failReplaceOwnerCall: 1}
	code, _, logs := runOwner(t, hooked, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code == 0 || !strings.Contains(logs, "no membership changes were kept") {
		t.Fatalf("code=%d logs=%s", code, logs)
	}
	if store.owner != nil {
		t.Fatalf("owner reservation was not removed: %+v", store.owner)
	}
	if len(store.contributors["h1"]) != 0 {
		t.Fatalf("contributor was not compensated: %+v", store.contributors["h1"])
	}
}

func TestFinalizeConflictRestoresUpdatedContributorAndPreviousRecord(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{
		ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
	}
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{{
		"id": "c1", "householdId": "h1", "userId": "owner-1", "identityProvider": "aad",
		"name": "Owner", "role": "Full Contributor", "displayAlias": map[string]any{"c1": "Nana"},
	}}
	store.contributorVersions[versionKey("h1", "c1")] = 1
	hooked := &hookStore{fakeStore: store, failReplaceOwnerCall: 2}
	code, _, logs := runOwner(t, hooked, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
	})
	if code == 0 || !strings.Contains(logs, "no membership changes were kept") {
		t.Fatalf("code=%d logs=%s", code, logs)
	}
	if store.owner == nil || store.owner.Status != StatusPending {
		t.Fatalf("previous owner record was not restored: %+v", store.owner)
	}
	docs := store.contributors["h1"]
	if len(docs) != 1 || docs[0]["role"] != "Full Contributor" {
		t.Fatalf("contributor role was not restored: %+v", docs)
	}
	if docs[0]["displayAlias"].(map[string]any)["c1"] != "Nana" {
		t.Fatalf("contributor fields were not preserved: %+v", docs[0])
	}
}
