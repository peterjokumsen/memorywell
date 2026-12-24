package owner

import (
	"bytes"
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func fixedOwnerTestNow() time.Time {
	return time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)
}

type faultStore struct {
	*fakeStore
	getOwnerErr           error
	createOwnerErr        error
	replaceOwnerErr       error
	deleteOwnerErr        error
	listHouseholdsErr     error
	listContributorErr    map[string]error
	createContributorErr  error
	getContributorErr     error
	replaceContributorErr error
	deleteContributorErr  error
}

func (f *faultStore) GetOwnerVersioned(ctx context.Context) (*OwnerVersion, error) {
	if f.getOwnerErr != nil {
		return nil, f.getOwnerErr
	}
	return f.fakeStore.GetOwnerVersioned(ctx)
}

func (f *faultStore) CreateOwner(ctx context.Context, record Record) (string, error) {
	if f.createOwnerErr != nil {
		return "", f.createOwnerErr
	}
	return f.fakeStore.CreateOwner(ctx, record)
}

func (f *faultStore) ReplaceOwner(ctx context.Context, record Record, expectedVersion string) (string, error) {
	if f.replaceOwnerErr != nil {
		return "", f.replaceOwnerErr
	}
	return f.fakeStore.ReplaceOwner(ctx, record, expectedVersion)
}

func (f *faultStore) DeleteOwner(ctx context.Context, expectedVersion string) (bool, error) {
	if f.deleteOwnerErr != nil {
		return false, f.deleteOwnerErr
	}
	return f.fakeStore.DeleteOwner(ctx, expectedVersion)
}

func (f *faultStore) ListHouseholds(ctx context.Context) ([]Household, error) {
	if f.listHouseholdsErr != nil {
		return nil, f.listHouseholdsErr
	}
	return f.fakeStore.ListHouseholds(ctx)
}

func (f *faultStore) ListContributors(ctx context.Context, householdID string) ([]map[string]any, error) {
	if err := f.listContributorErr[householdID]; err != nil {
		return nil, err
	}
	return f.fakeStore.ListContributors(ctx, householdID)
}

func (f *faultStore) CreateContributor(ctx context.Context, householdID string, document map[string]any) (string, error) {
	if f.createContributorErr != nil {
		return "", f.createContributorErr
	}
	return f.fakeStore.CreateContributor(ctx, householdID, document)
}

func (f *faultStore) GetContributorVersioned(ctx context.Context, householdID, contributorID string) (*StoredDocument, error) {
	if f.getContributorErr != nil {
		return nil, f.getContributorErr
	}
	return f.fakeStore.GetContributorVersioned(ctx, householdID, contributorID)
}

func (f *faultStore) ReplaceContributor(ctx context.Context, householdID string, document map[string]any, expectedVersion string) (string, error) {
	if f.replaceContributorErr != nil {
		return "", f.replaceContributorErr
	}
	return f.fakeStore.ReplaceContributor(ctx, householdID, document, expectedVersion)
}

func (f *faultStore) DeleteContributor(ctx context.Context, householdID, contributorID, expectedVersion string) (bool, error) {
	if f.deleteContributorErr != nil {
		return false, f.deleteContributorErr
	}
	return f.fakeStore.DeleteContributor(ctx, householdID, contributorID, expectedVersion)
}

func ownerOptsForStore(store Store) Options {
	logger := log.New(log.Options{Out: &bytes.Buffer{}, Data: &bytes.Buffer{}, Format: log.FormatLocal})
	return Options{Log: logger, Out: &bytes.Buffer{}, Store: store, Now: fixedOwnerTestNow}
}

type bootstrapConflictReloadStore struct {
	*fakeStore
	getCalls int
}

func (s *bootstrapConflictReloadStore) GetOwnerVersioned(ctx context.Context) (*OwnerVersion, error) {
	s.getCalls++
	if s.getCalls > 1 {
		return nil, errors.New("reload failed")
	}
	return s.fakeStore.GetOwnerVersioned(ctx)
}

func (s *bootstrapConflictReloadStore) CreateOwner(context.Context, Record) (string, error) {
	return "", ErrConflict
}

func TestOwnerRunAndBootstrapEdgeCases(t *testing.T) {
	ctx := context.Background()
	if code := Run(ctx, Options{}); code != 1 {
		t.Fatalf("nil store/default options code = %d", code)
	}
	if code := Run(ctx, Options{Command: "unknown", Store: newFakeStore()}); code != ExitUsage {
		t.Fatalf("unknown command code = %d", code)
	}
	for _, testCase := range []struct {
		provider string
		userID   string
	}{
		{"", "owner-1"},
		{"aad", ""},
		{"aad x", "owner-1"},
		{"aad", "owner\n1"},
	} {
		if _, err := parseIdentity(testCase.provider, testCase.userID); err == nil {
			t.Fatalf("expected parseIdentity error for %+v", testCase)
		}
	}

	if code, _, _ := runOwner(t, newFakeStore(), Options{Command: "bootstrap"}); code != ExitUsage {
		t.Fatalf("invalid bootstrap identity code = %d", code)
	}
	if code, _, _ := runOwner(t, newFakeStore(), Options{Command: "repair"}); code != ExitUsage {
		t.Fatalf("invalid repair identity code = %d", code)
	}
	readFailure := &faultStore{fakeStore: newFakeStore(), getOwnerErr: errors.New("owner read failed")}
	if code, _, logs := runOwner(t, readFailure, Options{
		Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
	}); code != 1 || !strings.Contains(logs, "Could not inspect owner state") {
		t.Fatalf("bootstrap read error code=%d logs=%s", code, logs)
	}
	writeFailure := &faultStore{fakeStore: newFakeStore(), createOwnerErr: errors.New("owner write failed")}
	if code, _, logs := runOwner(t, writeFailure, Options{
		Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
	}); code != 1 || !strings.Contains(logs, "Could not create owner bootstrap") {
		t.Fatalf("bootstrap write error code=%d logs=%s", code, logs)
	}

	store := newFakeStore()
	raced := &hookStore{
		fakeStore: store,
		beforeCreateOwner: func() {
			_, _ = store.CreateOwner(ctx, Record{
				ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "other-owner", Status: StatusPending,
			})
		},
	}
	if code, _, logs := runOwner(t, raced, Options{
		Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
	}); code != 1 || !strings.Contains(logs, "conflicted with an existing or concurrent record") {
		t.Fatalf("bootstrap conflict code=%d logs=%s", code, logs)
	}
	reloadFailure := &bootstrapConflictReloadStore{fakeStore: newFakeStore()}
	if code, _, logs := runOwner(t, reloadFailure, Options{
		Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
	}); code != 1 || !strings.Contains(logs, "could not be reloaded") {
		t.Fatalf("bootstrap reload error code=%d logs=%s", code, logs)
	}

	t.Run("existing claimed record initialized", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusClaimed, HouseholdID: "h1", ContributorID: "c1",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "c1", "householdId": "h1", "userId": "owner-1",
			"identityProvider": "aad", "role": "Owner",
		}}
		code, _, logs := runOwner(t, store, Options{
			Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
		})
		if code != 0 || !strings.Contains(logs, "already initialized") {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
	})

	t.Run("existing claimed record needing repair", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusClaimed, HouseholdID: "h1",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		code, _, logs := runOwner(t, store, Options{
			Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
		})
		if code != 1 || !strings.Contains(logs, "needs repair") {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
	})

	t.Run("existing initializing and unknown statuses", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusInitializing,
		}
		code, _, logs := runOwner(t, store, Options{
			Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
		})
		if code != 1 || !strings.Contains(logs, "initialization is in progress or interrupted") {
			t.Fatalf("initializing code=%d logs=%s", code, logs)
		}
		store.owner.Status = "mystery"
		code, _, logs = runOwner(t, store, Options{
			Command: "bootstrap", IdentityProvider: "aad", UserID: "owner-1",
		})
		if code != 1 || !strings.Contains(logs, "requires repair before rerunning bootstrap") {
			t.Fatalf("unknown status code=%d logs=%s", code, logs)
		}
	})
}

func TestOwnerStatusAndInitializationEdgeCases(t *testing.T) {
	opts := ownerOptsForStore(newFakeStore())
	opts.StaleAfter = time.Minute
	if status, _ := resolveOwnerStatus(ownerState{owner: &Record{Status: "mystery"}}, 0, 0, opts); status != "needs_repair" {
		t.Fatalf("unknown status = %s", status)
	}
	if status, reason := resolveClaimedStatus(ownerState{
		owner:      &Record{Status: StatusClaimed},
		households: []Household{{ID: "h1"}},
	}, 1, 1); status != "needs_repair" || !strings.Contains(reason, "missing its household link") {
		t.Fatalf("missing link = %s/%s", status, reason)
	}
	if status, reason := resolveClaimedStatus(ownerState{
		owner:      &Record{Status: StatusClaimed, HouseholdID: "h1"},
		households: []Household{{ID: "h1"}},
	}, 1, 2); status != "needs_repair" || !strings.Contains(reason, "additional active Owner") {
		t.Fatalf("extra owner = %s/%s", status, reason)
	}
	stale := &Record{ClaimStartedAt: fixedOwnerTestNow().Add(-time.Hour).Format(time.RFC3339Nano)}
	if _, reason := resolveInitializingStatus(opts, stale); !strings.Contains(reason, "run guarded") {
		t.Fatalf("stale reason = %s", reason)
	}
	future := &Record{ClaimStartedAt: fixedOwnerTestNow().Add(time.Minute).Format(time.RFC3339Nano)}
	active, _, known := initializationActivity(Options{Now: fixedOwnerTestNow}, future)
	if !active || !known {
		t.Fatalf("future activity active=%t known=%t", active, known)
	}
	if !isDeletedDocument(map[string]any{"isDeleted": true}) ||
		!isDeletedDocument(map[string]any{"deletedAt": "2026-01-01T00:00:00Z"}) {
		t.Fatal("deleted markers were not recognized")
	}
	if _, err := selectRepairContributor([]map[string]any{
		{"id": "a", "role": "Owner"},
		{"id": "b", "role": "Owner"},
	}, identity{Provider: "aad", UserID: "owner-1"}); err == nil {
		t.Fatal("expected duplicate legacy owner error")
	}
	document, contributorID := buildOwnerContributor(
		"h1",
		nil,
		identity{Provider: "aad", UserID: "owner-1"},
		"",
		"2026-12-24T12:00:00Z",
	)
	if contributorID == "" || document["role"] != RoleOwner {
		t.Fatalf("generated contributor id=%q document=%+v", contributorID, document)
	}
	if _, ok := buildMembershipPlan(opts, []map[string]any{
		{"id": "a", "householdId": "h1", "userId": "owner-1", "identityProvider": "aad", "role": "Owner"},
		{"id": "b", "householdId": "h1", "userId": "owner-1", "identityProvider": "aad", "role": "Owner"},
	}, identity{Provider: "aad", UserID: "owner-1"}, "h1", ""); ok {
		t.Fatal("duplicate active matching owners should fail plan")
	}

	report, err := buildStatusReport(
		context.Background(),
		ownerState{
			owner:        &Record{ID: OwnerDocumentID, HouseholdID: "h1"},
			contributors: map[string][]map[string]any{},
		},
		Options{
			Log:   testLogger(t),
			Store: &faultStore{fakeStore: newFakeStore(), listContributorErr: map[string]error{"h1": errors.New("list failed")}},
			Now:   fixedOwnerTestNow,
		},
	)
	if err == nil || report.HouseholdID != "h1" {
		t.Fatalf("buildStatusReport report=%+v err=%v", report, err)
	}

	for _, store := range []Store{
		&faultStore{fakeStore: newFakeStore(), getOwnerErr: errors.New("owner read failed")},
		&faultStore{fakeStore: newFakeStore(), listHouseholdsErr: errors.New("households failed")},
	} {
		if code, _, logs := runOwner(t, store, Options{Command: "status"}); code != 1 || !strings.Contains(logs, "Could not inspect owner state") {
			t.Fatalf("status load error code=%d logs=%s", code, logs)
		}
	}
	contributorFailure := &faultStore{
		fakeStore:          newFakeStore(),
		listContributorErr: map[string]error{"h1": errors.New("contributors failed")},
	}
	contributorFailure.households = []Household{{ID: "h1", Name: "Family"}}
	if code, _, logs := runOwner(t, contributorFailure, Options{Command: "status"}); code != 1 || !strings.Contains(logs, "Could not inspect owner state") {
		t.Fatalf("status contributor error code=%d logs=%s", code, logs)
	}
}

func TestOwnerRepairGuardsAndDryRuns(t *testing.T) {
	dryRunOptions := func(store Store) Options {
		opts := ownerOptsForStore(store)
		logger := log.New(log.Options{Out: &bytes.Buffer{}, Data: opts.Out, Format: log.FormatLocal})
		logger.SetDryRun(true)
		opts.Log = logger
		return opts
	}

	t.Run("pending existing owner dry-run update", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "c1", "householdId": "h1", "userId": "owner-1",
			"identityProvider": "aad", "role": "Owner",
		}}
		opts := dryRunOptions(store)
		opts.Command = "repair"
		opts.IdentityProvider = "aad"
		opts.UserID = "owner-1"
		opts.HouseholdID = "h1"
		opts.Yes = true
		var out bytes.Buffer
		opts.Out = &out
		if code := Run(context.Background(), opts); code != 0 || !strings.Contains(out.String(), "update owner bootstrap to claimed") {
			t.Fatalf("code=%d out=%s", code, out.String())
		}
	})

	t.Run("pending replace dry-run", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "old-owner", Status: StatusPending,
		}
		opts := dryRunOptions(store)
		opts.Command = "repair"
		opts.IdentityProvider = "aad"
		opts.UserID = "owner-2"
		opts.Replace = true
		opts.Yes = true
		var out bytes.Buffer
		opts.Out = &out
		if code := Run(context.Background(), opts); code != 0 || !strings.Contains(out.String(), "Would replace pending owner bootstrap") {
			t.Fatalf("code=%d out=%s", code, out.String())
		}
	})

	t.Run("claimed reset dry-run without households", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusClaimed,
		}
		opts := dryRunOptions(store)
		opts.Command = "repair"
		opts.IdentityProvider = "aad"
		opts.UserID = "owner-1"
		opts.Yes = true
		var out bytes.Buffer
		opts.Out = &out
		if code := Run(context.Background(), opts); code != 0 || !strings.Contains(out.String(), "reset claimed owner bootstrap") {
			t.Fatalf("code=%d out=%s", code, out.String())
		}
	})

	t.Run("repair without record dry-run reservation", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		opts := dryRunOptions(store)
		opts.Command = "repair"
		opts.IdentityProvider = "aad"
		opts.UserID = "owner-1"
		opts.HouseholdID = "h1"
		var out bytes.Buffer
		opts.Out = &out
		if code := Run(context.Background(), opts); code != 0 || !strings.Contains(out.String(), "fenced owner bootstrap reservation") {
			t.Fatalf("code=%d out=%s", code, out.String())
		}
	})

	t.Run("claimed record missing link and missing household", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusClaimed,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code != 1 || !strings.Contains(logs, "no household link") {
			t.Fatalf("missing link code=%d logs=%s", code, logs)
		}
		store.owner.HouseholdID = "missing"
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code != 1 || !strings.Contains(logs, "household was not found") {
			t.Fatalf("missing target code=%d logs=%s", code, logs)
		}
	})

	t.Run("interrupted initialization validation failures", func(t *testing.T) {
		staleTime := fixedOwnerTestNow().Add(-time.Hour).Format(time.RFC3339Nano)
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "", UserID: "owner-1",
			Status: StatusInitializing, ClaimStartedAt: staleTime, ClaimMode: claimModeSetup,
		}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code != 1 || !strings.Contains(logs, "Initialization owner identity is invalid") {
			t.Fatalf("invalid id code=%d logs=%s", code, logs)
		}
		store.owner.IdentityProvider = "aad"
		store.owner.ClaimMode = claimModeRepair
		store.owner.HouseholdID = "h1"
		store.households = []Household{{ID: "h1", Name: "Family"}, {ID: "h2", Name: "Other"}}
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h2", Yes: true,
		})
		if code != 1 || !strings.Contains(logs, "different household") {
			t.Fatalf("mismatch code=%d logs=%s", code, logs)
		}
		store.owner.HouseholdID = "missing"
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code != 1 || !strings.Contains(logs, "household target was not found") {
			t.Fatalf("missing init target code=%d logs=%s", code, logs)
		}
	})
}

func TestOwnerContributorChangeAndReservationErrors(t *testing.T) {
	ctx := context.Background()
	id := identity{Provider: "aad", UserID: "owner-1"}

	createFailure := &faultStore{fakeStore: newFakeStore(), createContributorErr: errors.New("create failed")}
	opts := ownerOptsForStore(createFailure)
	if _, err := applyContributorChange(ctx, opts, id, "h1", membershipPlan{
		contributorID: "c1", needsWrite: true, create: true,
	}, "now"); err == nil || !strings.Contains(err.Error(), "create Owner membership") {
		t.Fatalf("create error = %v", err)
	}

	readFailure := &faultStore{fakeStore: newFakeStore(), getContributorErr: errors.New("read failed")}
	opts = ownerOptsForStore(readFailure)
	if _, err := applyContributorChange(ctx, opts, id, "h1", membershipPlan{
		contributorID: "c1", needsWrite: true,
	}, "now"); err == nil || !strings.Contains(err.Error(), "read Owner membership") {
		t.Fatalf("read error = %v", err)
	}

	missing := &faultStore{fakeStore: newFakeStore()}
	opts = ownerOptsForStore(missing)
	if _, err := applyContributorChange(ctx, opts, id, "h1", membershipPlan{
		contributorID: "c1", needsWrite: true,
	}, "now"); err == nil || !strings.Contains(err.Error(), "changed concurrently") {
		t.Fatalf("missing contributor error = %v", err)
	}

	replaceFailure := &faultStore{fakeStore: newFakeStore(), replaceContributorErr: errors.New("replace failed")}
	replaceFailure.contributors["h1"] = []map[string]any{{
		"id": "c1", "householdId": "h1", "userId": "owner-1", "role": "Full Contributor",
	}}
	replaceFailure.contributorVersions[versionKey("h1", "c1")] = 1
	opts = ownerOptsForStore(replaceFailure)
	if _, err := applyContributorChange(ctx, opts, id, "h1", membershipPlan{
		contributorID: "c1",
		needsWrite:    true,
		snapshot:      snapshotContributor(replaceFailure.contributors["h1"][0]),
	}, "now"); err == nil || !strings.Contains(err.Error(), "update Owner membership") {
		t.Fatalf("replace error = %v", err)
	}

	deleteFailure := &faultStore{fakeStore: newFakeStore(), deleteContributorErr: errors.New("delete failed")}
	deleteFailure.contributors["h1"] = []map[string]any{{
		"id": "c1", "householdId": "h1", "userId": "owner-1", "role": "Owner",
	}}
	opts = ownerOptsForStore(deleteFailure)
	if err := compensateContributor(ctx, opts, "h1", contributorChange{
		created:       true,
		contributorID: "c1",
		appliedDoc:    deleteFailure.contributors["h1"][0],
		newVersion:    "1",
	}); err == nil {
		t.Fatal("expected delete compensation error")
	}
	if err := compensateContributor(ctx, opts, "h1", contributorChange{contributorID: "c1"}); err != nil {
		t.Fatalf("missing previous doc should be a no-op: %v", err)
	}

	listFailure := &faultStore{
		fakeStore:          newFakeStore(),
		listContributorErr: map[string]error{"h1": errors.New("list failed")},
	}
	opts = ownerOptsForStore(listFailure)
	if err := validateMembershipAfterWrite(ctx, opts, id, "h1", "c1"); err == nil {
		t.Fatal("expected membership recheck list error")
	}
	if _, ok := loadHouseholdContributors(ctx, opts, ownerState{
		contributors: map[string][]map[string]any{},
	}, "h1"); ok {
		t.Fatal("expected contributor load failure")
	}

	deleteOwnerFailure := &faultStore{fakeStore: newFakeStore(), deleteOwnerErr: errors.New("delete owner failed")}
	opts = ownerOptsForStore(deleteOwnerFailure)
	if err := cancelReservation(ctx, opts, &ownerReservation{
		reservation:    Record{ID: OwnerDocumentID},
		reservationVer: "version",
	}); err == nil {
		t.Fatal("expected DeleteOwner error from cancelReservation")
	}

	opts = ownerOptsForStore(listFailure)
	reservation := &ownerReservation{
		reservation:    Record{ID: OwnerDocumentID, ContributorID: "c1"},
		reservationVer: "missing",
	}
	if err := applyFreshReservation(ctx, opts, id, "h1", reservation); err == nil || !strings.Contains(err.Error(), "load contributors") {
		t.Fatalf("applyFreshReservation list error = %v", err)
	}

	conflict := &faultStore{fakeStore: newFakeStore()}
	conflict.contributors["h1"] = []map[string]any{{
		"id": "other", "householdId": "h1", "userId": "owner-2",
		"identityProvider": "aad", "role": "Owner",
	}}
	opts = ownerOptsForStore(conflict)
	if err := applyFreshReservation(ctx, opts, id, "h1", &ownerReservation{
		reservation:    Record{ID: OwnerDocumentID, ContributorID: "c1"},
		reservationVer: "missing",
	}); err == nil || !strings.Contains(err.Error(), "rollback failed") {
		t.Fatalf("applyFreshReservation rollback error = %v", err)
	}

	completeFailure := &faultStore{fakeStore: newFakeStore(), createContributorErr: errors.New("create failed")}
	reservationRecord := Record{
		ID:               OwnerDocumentID,
		IdentityProvider: "aad",
		UserID:           "owner-1",
		Status:           StatusInitializing,
		HouseholdID:      "h1",
		ContributorID:    "c1",
		ClaimToken:       "claim-token",
		ClaimMode:        claimModeRepair,
	}
	completeFailure.owner = &reservationRecord
	completeFailure.ownerVersion = 1
	opts = ownerOptsForStore(completeFailure)
	if err := applyMembershipAndComplete(
		ctx,
		opts,
		id,
		"h1",
		membershipPlan{contributorID: "c1", needsWrite: true, create: true},
		&ownerReservation{reservation: reservationRecord, reservationVer: "1"},
	); err == nil || !strings.Contains(err.Error(), "create Owner membership") {
		t.Fatalf("applyMembershipAndComplete create error = %v", err)
	}
	if completeFailure.owner != nil {
		t.Fatalf("reservation was not canceled: %+v", completeFailure.owner)
	}
}
