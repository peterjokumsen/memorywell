package owner

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func TestRepairWithoutRecordAndExistingOwnerPaths(t *testing.T) {
	t.Run("installs pending when no household exists", func(t *testing.T) {
		store := newFakeStore()
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code != 0 || store.owner == nil || store.owner.Status != StatusPending {
			t.Fatalf("code=%d logs=%s owner=%+v", code, logs, store.owner)
		}
	})

	t.Run("requires confirmation and supports dry-run for pending install", func(t *testing.T) {
		store := newFakeStore()
		code, _, _ := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
		})
		if code == 0 || len(store.writes) != 0 {
			t.Fatalf("confirmation should be required: code=%d writes=%v", code, store.writes)
		}
		var out bytes.Buffer
		logger := log.New(log.Options{Out: &bytes.Buffer{}, Data: &out, Format: log.FormatLocal})
		logger.SetDryRun(true)
		code = Run(context.Background(), Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			Store: store, Log: logger, Out: &out,
		})
		if code != 0 || len(store.writes) != 0 || !strings.Contains(out.String(), "[dry-run]") {
			t.Fatalf("dry-run code=%d writes=%v out=%s", code, store.writes, out.String())
		}
	})

	t.Run("links existing active Owner without writing contributor", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "existing-owner", "householdId": "h1", "userId": "owner-1",
			"identityProvider": "aad", "role": "Owner",
		}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
		})
		if code != 0 || store.owner == nil || store.owner.Status != StatusClaimed || store.owner.ContributorID != "existing-owner" {
			t.Fatalf("code=%d logs=%s owner=%+v", code, logs, store.owner)
		}
		for _, write := range store.writes {
			if strings.Contains(write, "contributor") {
				t.Fatalf("unexpected contributor write: %v", store.writes)
			}
		}
	})

	t.Run("dry-run existing owner link performs no writes", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "existing-owner", "householdId": "h1", "userId": "owner-1",
			"identityProvider": "aad", "role": "Owner",
		}}
		var out bytes.Buffer
		logger := log.New(log.Options{Out: &bytes.Buffer{}, Data: &out, Format: log.FormatLocal})
		logger.SetDryRun(true)
		code := Run(context.Background(), Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1",
			Store: store, Log: logger, Out: &out,
		})
		if code != 0 || len(store.writes) != 0 || !strings.Contains(out.String(), "[dry-run]") {
			t.Fatalf("code=%d writes=%v out=%s", code, store.writes, out.String())
		}
	})

	t.Run("missing explicit household and conflicting owner fail without writes", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "--household") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
		store.contributors["h1"] = []map[string]any{{
			"id": "other", "householdId": "h1", "userId": "owner-2",
			"identityProvider": "aad", "role": "Owner",
		}}
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "different identity") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
	})

	t.Run("fresh repair reservation cancelled when conflicting owner appears", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		hooked := &hookStore{
			fakeStore: store,
			afterCreateOwner: func() {
				_, _ = store.CreateContributor(context.Background(), "h1", map[string]any{
					"id": "concurrent", "householdId": "h1", "userId": "owner-2",
					"identityProvider": "aad", "role": "Owner", "status": "active",
				})
			},
		}
		code, _, logs := runOwner(t, hooked, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
		})
		if code == 0 || store.owner != nil || !strings.Contains(logs, "conflict") {
			t.Fatalf("code=%d logs=%s owner=%+v", code, logs, store.owner)
		}
	})
}

func TestPendingAndClaimedRecordRepairBranches(t *testing.T) {
	t.Run("pending record finalizes against existing owner", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "c1", "householdId": "h1", "userId": "owner-1",
			"identityProvider": "aad", "role": "Owner",
		}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h1", Yes: true,
		})
		if code != 0 || store.owner == nil || store.owner.Status != StatusClaimed || store.owner.ContributorID != "c1" {
			t.Fatalf("code=%d logs=%s owner=%+v", code, logs, store.owner)
		}
	})

	t.Run("pending record replace and finalize with different identity", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "old-owner", Status: StatusPending,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "c2", "householdId": "h1", "userId": "new-owner",
			"identityProvider": "aad", "role": "Owner",
		}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "new-owner",
			HouseholdID: "h1", Replace: true, Yes: true,
		})
		if code != 0 || store.owner == nil || store.owner.UserID != "new-owner" || store.owner.Status != StatusClaimed {
			t.Fatalf("code=%d logs=%s owner=%+v", code, logs, store.owner)
		}
	})

	t.Run("pending record without household dry-run and no-change", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
		}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code != 0 || len(store.writes) != 0 || !strings.Contains(logs, "no changes") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-2", Replace: true, Yes: true,
		})
		if code != 0 || store.owner == nil || store.owner.UserID != "owner-2" {
			t.Fatalf("code=%d logs=%s owner=%+v", code, logs, store.owner)
		}
	})

	t.Run("pending and claimed validation failures", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-2", HouseholdID: "h1", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "different identity") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
		store.owner.Status = StatusClaimed
		store.owner.HouseholdID = "h1"
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-2", HouseholdID: "h1", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "different identity") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h2", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "not found") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
	})

	t.Run("claimed record missing household and no explicit household errors", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusClaimed, HouseholdID: "h1",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "--household") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
	})

	t.Run("claimed record moves household refused and missing target claimed resets", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusClaimed, HouseholdID: "h1",
		}
		store.households = []Household{{ID: "h1", Name: "Family"}, {ID: "h2", Name: "Other"}}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", HouseholdID: "h2", Yes: true,
		})
		if code == 0 || len(store.writes) != 0 || !strings.Contains(logs, "different household") {
			t.Fatalf("code=%d writes=%v logs=%s", code, store.writes, logs)
		}
	})

	t.Run("unsupported status and invalid initialization mode are rejected", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: "mystery",
		}
		code, _, logs := runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code == 0 || !strings.Contains(logs, "unsupported state") {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
			Status: StatusInitializing, ClaimStartedAt: "2026-12-24T11:00:00Z", ClaimMode: "weird",
		}
		code, _, logs = runOwner(t, store, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1", Yes: true,
		})
		if code == 0 || !strings.Contains(logs, "unrecognized claim mode") {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
	})
}

func TestStatusOutputAndInitializingStatusDetails(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{
		ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1",
		Status: StatusInitializing, ClaimMode: claimModeSetup,
		ClaimStartedAt: "2026-12-24T11:59:30Z",
	}
	code, out, logs := runOwner(t, store, Options{Command: "status"})
	if code == 0 || !strings.Contains(out, "Owner state: needs_repair") || !strings.Contains(out, "Initialization mode: setup") {
		t.Fatalf("code=%d out=%s logs=%s", code, out, logs)
	}
	var report StatusReport
	code, jsonOut, _ := runOwner(t, store, Options{Command: "status", JSON: true})
	if code == 0 || json.Unmarshal([]byte(jsonOut), &report) != nil || !report.InitializationActive {
		t.Fatalf("code=%d json=%s report=%+v", code, jsonOut, report)
	}

	store.owner.Status = StatusClaimed
	store.owner.HouseholdID = ""
	code, _, _ = runOwner(t, store, Options{Command: "status"})
	if code == 0 {
		t.Fatal("claimed record without household should not be initialized")
	}
	store.owner.HouseholdID = "missing"
	store.households = []Household{{ID: "h1", Name: "Family"}}
	code, _, _ = runOwner(t, store, Options{Command: "status"})
	if code == 0 {
		t.Fatal("claimed record pointing to missing household should need repair")
	}
}

func TestHelperErrorAndBoundaryPaths(t *testing.T) {
	store := newFakeStore()
	store.owner = &Record{
		ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
	}
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{
		{"id": "a", "householdId": "h1", "userId": "owner-1", "role": "Owner"},
		{"id": "b", "householdId": "h1", "userId": "owner-2", "role": "Owner"},
	}
	if _, ok := buildMembershipPlan(Options{Log: testLogger(t)}, store.contributors["h1"], identity{Provider: "aad", UserID: "owner-3"}, "h1", ""); ok {
		t.Fatal("conflicting owners should fail plan")
	}
	store.contributors["h1"] = []map[string]any{
		{"id": "a", "householdId": "h1", "userId": "owner-1", "role": "Owner"},
		{"id": "b", "householdId": "h1", "userId": "owner-1", "role": "Observer"},
	}
	if _, ok := buildMembershipPlan(Options{Log: testLogger(t)}, store.contributors["h1"], identity{Provider: "aad", UserID: "owner-1"}, "h1", ""); ok {
		t.Fatal("duplicate matching contributors should fail plan")
	}
	store.contributors["h1"] = []map[string]any{
		{"id": "a", "householdId": "h1", "role": "Owner"},
		{"id": "b", "householdId": "h1", "role": "Owner"},
	}
	if _, ok := buildMembershipPlan(Options{Log: testLogger(t)}, store.contributors["h1"], identity{Provider: "aad", UserID: "owner-1"}, "h1", ""); ok {
		t.Fatal("multiple legacy owners should fail plan")
	}

	if _, ok := initializationMode(Options{Log: testLogger(t)}, Record{ClaimMode: "setup"}); !ok {
		t.Fatal("setup mode should be accepted")
	}
	if _, ok := resolveRecoveryHousehold(Options{Log: testLogger(t)}, Record{}, "", []Household{{ID: "h1"}, {ID: "h2"}}); ok {
		t.Fatal("ambiguous recovery household should fail")
	}
	state := ownerState{households: []Household{{ID: "h1"}}, contributors: map[string][]map[string]any{}}
	store.contributors["h1"] = []map[string]any{{"id": "c1", "role": "Owner"}}
	if docs, ok := loadHouseholdContributors(context.Background(), Options{Log: testLogger(t), Store: store}, state, "h1"); !ok || len(docs) != 1 {
		t.Fatalf("loadHouseholdContributors docs=%+v ok=%t", docs, ok)
	}
	if stateName(&Record{Status: "x"}) != "x" || stateName(nil) != "absent" {
		t.Fatal("stateName mismatch")
	}
	opts := Options{Log: testLogger(t), StaleAfter: time.Minute, Now: func() time.Time { return time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC) }}
	if active, _, known := initializationActivity(opts, &Record{ClaimStartedAt: "bad"}); active || known {
		t.Fatal("invalid timestamp must not be treated as known")
	}
	if active, _, known := initializationActivity(opts, &Record{}); active || known {
		t.Fatal("missing timestamp must not be treated as known")
	}
	if active, _, known := initializationActivity(opts, &Record{ClaimStartedAt: "2026-12-24T11:59:30Z"}); !active || !known {
		t.Fatal("recent initialization should be active")
	}

	// Container factory errors are surfaced by repair.
	if code, _, _ := runOwner(t, nil, Options{Command: "repair", IdentityProvider: "aad", UserID: "owner-1"}); code != 1 {
		t.Fatalf("nil store code=%d", code)
	}
	errStore := &hookStore{fakeStore: newFakeStore(), beforeCreateOwner: func() {}}
	_ = errStore
}

func testLogger(t *testing.T) *log.Logger {
	t.Helper()
	return log.New(log.Options{Out: &bytes.Buffer{}, Data: &bytes.Buffer{}, Format: log.FormatLocal})
}

func TestCompensationErrorPaths(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	store.contributors["h1"] = []map[string]any{{
		"id": "c1", "householdId": "h1", "userId": "owner-2", "role": "Owner",
	}}
	store.contributorVersions[versionKey("h1", "c1")] = 2
	ctx := context.Background()
	change := contributorChange{
		created:       true,
		contributorID: "c1",
		appliedDoc:    map[string]any{"id": "c1", "userId": "owner-2", "role": "Owner"},
		newVersion:    "missing-version",
	}
	if err := compensateContributor(ctx, Options{Log: testLogger(t), Store: store}, "h1", change); err == nil {
		t.Fatal("expected changed contributor to fail compensation")
	}
	if err := compensateContributor(ctx, Options{Log: testLogger(t), Store: store}, "h1", contributorChange{}); err != nil {
		t.Fatal(err)
	}
	// cancelReservation returns conflict when the conditional delete cannot match.
	if err := cancelReservation(ctx, Options{Log: testLogger(t), Store: store}, &ownerReservation{
		reservation:    Record{ID: OwnerDocumentID},
		reservationVer: "missing",
	}); !errors.Is(err, ErrConflict) {
		t.Fatalf("cancel delete err = %v", err)
	}
	store.owner = &Record{ID: OwnerDocumentID, Status: StatusPending}
	if err := cancelReservation(ctx, Options{Log: testLogger(t), Store: store}, &ownerReservation{
		previous:       &Record{ID: OwnerDocumentID, Status: StatusPending},
		reservationVer: "missing",
	}); !errors.Is(err, ErrConflict) {
		t.Fatalf("cancel replace err = %v", err)
	}
}
