package owner

import (
	"context"
	"errors"
	"strings"
	"testing"
)

type commitErrorStore struct {
	*fakeStore
	createOwnerAfter         func(Record) error
	replaceOwnerAfter        func(Record, string) error
	replaceOwnerOverride     func(Record, string) (bool, string, error)
	createContributorAfter   func(string, map[string]any) error
	replaceContributorAfter  func(string, map[string]any, string) error
	deleteContributorAfter   func(string, string, string) error
	deleteOwnerAfter         func(string) error
	beforeGetContributorRead func()
	getOwnerVersionedHook    func() error
}

func (s *commitErrorStore) CreateOwner(ctx context.Context, record Record) (string, error) {
	version, err := s.fakeStore.CreateOwner(ctx, record)
	if err == nil && s.createOwnerAfter != nil {
		if hookErr := s.createOwnerAfter(record); hookErr != nil {
			return version, hookErr
		}
	}
	return version, err
}

func (s *commitErrorStore) ReplaceOwner(ctx context.Context, record Record, expectedVersion string) (string, error) {
	if s.replaceOwnerOverride != nil {
		if handled, version, err := s.replaceOwnerOverride(record, expectedVersion); handled {
			return version, err
		}
	}
	version, err := s.fakeStore.ReplaceOwner(ctx, record, expectedVersion)
	if err == nil && s.replaceOwnerAfter != nil {
		if hookErr := s.replaceOwnerAfter(record, expectedVersion); hookErr != nil {
			return version, hookErr
		}
	}
	return version, err
}

func (s *commitErrorStore) DeleteOwner(ctx context.Context, expectedVersion string) (bool, error) {
	removed, err := s.fakeStore.DeleteOwner(ctx, expectedVersion)
	if err == nil && s.deleteOwnerAfter != nil {
		if hookErr := s.deleteOwnerAfter(expectedVersion); hookErr != nil {
			return removed, hookErr
		}
	}
	return removed, err
}

func (s *commitErrorStore) GetOwnerVersioned(ctx context.Context) (*OwnerVersion, error) {
	if s.getOwnerVersionedHook != nil {
		if err := s.getOwnerVersionedHook(); err != nil {
			return nil, err
		}
	}
	return s.fakeStore.GetOwnerVersioned(ctx)
}

func (s *commitErrorStore) GetContributorVersioned(
	ctx context.Context,
	householdID, contributorID string,
) (*StoredDocument, error) {
	if s.beforeGetContributorRead != nil {
		hook := s.beforeGetContributorRead
		s.beforeGetContributorRead = nil
		hook()
	}
	return s.fakeStore.GetContributorVersioned(ctx, householdID, contributorID)
}

func (s *commitErrorStore) CreateContributor(
	ctx context.Context,
	householdID string,
	document map[string]any,
) (string, error) {
	version, err := s.fakeStore.CreateContributor(ctx, householdID, document)
	if err == nil && s.createContributorAfter != nil {
		if hookErr := s.createContributorAfter(householdID, document); hookErr != nil {
			return version, hookErr
		}
	}
	return version, err
}

func (s *commitErrorStore) ReplaceContributor(
	ctx context.Context,
	householdID string,
	document map[string]any,
	expectedVersion string,
) (string, error) {
	version, err := s.fakeStore.ReplaceContributor(ctx, householdID, document, expectedVersion)
	if err == nil && s.replaceContributorAfter != nil {
		if hookErr := s.replaceContributorAfter(householdID, document, expectedVersion); hookErr != nil {
			return version, hookErr
		}
	}
	return version, err
}

func (s *commitErrorStore) DeleteContributor(
	ctx context.Context,
	householdID, contributorID, expectedVersion string,
) (bool, error) {
	removed, err := s.fakeStore.DeleteContributor(ctx, householdID, contributorID, expectedVersion)
	if err == nil && s.deleteContributorAfter != nil {
		if hookErr := s.deleteContributorAfter(householdID, contributorID, expectedVersion); hookErr != nil {
			return removed, hookErr
		}
	}
	return removed, err
}

func TestRepairRejectsContributorRebindBeforeVersionedRead(t *testing.T) {
	tests := []struct {
		name    string
		initial map[string]any
		rebound map[string]any
	}{
		{
			name: "legacy unbound owner",
			initial: map[string]any{
				"id": "c1", "householdId": "h1", "role": RoleOwner,
			},
			rebound: map[string]any{
				"id": "c1", "householdId": "h1", "userId": "owner-2",
				"identityProvider": "aad", "role": RoleOwner,
			},
		},
		{
			name: "matching contributor",
			initial: map[string]any{
				"id": "c1", "householdId": "h1", "userId": "owner-1",
				"identityProvider": "aad", "role": "Full Contributor",
				"displayAlias": map[string]any{"c1": "Nana"},
			},
			rebound: map[string]any{
				"id": "c1", "householdId": "h1", "userId": "owner-2",
				"identityProvider": "aad", "role": RoleOwner,
				"displayAlias": map[string]any{"c1": "Nana"},
			},
		},
	}
	for _, testCase := range tests {
		t.Run(testCase.name, func(t *testing.T) {
			store := newFakeStore()
			store.owner = &Record{
				ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
			}
			store.households = []Household{{ID: "h1", Name: "Family"}}
			store.contributors["h1"] = []map[string]any{cloneMap(testCase.initial)}
			store.contributorVersions[versionKey("h1", "c1")] = 1
			wrapped := &commitErrorStore{
				fakeStore: store,
				beforeGetContributorRead: func() {
					document := cloneMap(store.contributors["h1"][0])
					for key, value := range testCase.rebound {
						document[key] = value
					}
					store.contributors["h1"][0] = document
					store.contributorVersions[versionKey("h1", "c1")] = 2
				},
			}

			code, _, logs := runOwner(t, wrapped, Options{
				Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
				HouseholdID: "h1", Yes: true,
			})

			if code == 0 || !strings.Contains(logs, "concurrently") {
				t.Fatalf("code=%d logs=%s", code, logs)
			}
			if store.owner == nil ||
				store.owner.Status != StatusPending ||
				store.owner.UserID != "owner-1" ||
				store.owner.ClaimToken != "" {
				t.Fatalf("reservation was not safely restored: %+v", store.owner)
			}
			docs := store.contributors["h1"]
			if len(docs) != 1 ||
				docs[0]["userId"] != "owner-2" ||
				docs[0]["role"] != RoleOwner {
				t.Fatalf("rebound contributor was overwritten or duplicated: %+v", docs)
			}
		})
	}
}

func TestCommitThenErrorReservationCreateAndReplaceConverges(t *testing.T) {
	t.Run("create reservation", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		failed := false
		wrapped := &commitErrorStore{
			fakeStore: store,
			createOwnerAfter: func(Record) error {
				if !failed {
					failed = true
					return errors.New("timeout after create owner")
				}
				return nil
			},
		}
		code, _, logs := runOwner(t, wrapped, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			HouseholdID: "h1", Yes: true,
		})
		if code != 0 {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
		if store.owner == nil || store.owner.Status != StatusClaimed {
			t.Fatalf("owner = %+v", store.owner)
		}
		if len(store.contributors["h1"]) != 1 ||
			store.contributors["h1"][0]["userId"] != "owner-1" ||
			store.contributors["h1"][0]["role"] != RoleOwner {
			t.Fatalf("contributors = %+v", store.contributors["h1"])
		}
	})

	t.Run("replace reservation", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		failed := false
		wrapped := &commitErrorStore{
			fakeStore: store,
			replaceOwnerAfter: func(record Record, _ string) error {
				if !failed && record.Status == StatusInitializing && record.ClaimMode == claimModeRepair {
					failed = true
					return errors.New("timeout after reserve replace")
				}
				return nil
			},
		}
		code, _, logs := runOwner(t, wrapped, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			HouseholdID: "h1", Yes: true,
		})
		if code != 0 {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
		if store.owner == nil || store.owner.Status != StatusClaimed {
			t.Fatalf("owner = %+v", store.owner)
		}
		if len(store.contributors["h1"]) != 1 {
			t.Fatalf("contributors = %+v", store.contributors["h1"])
		}
	})
}

func TestCommitThenErrorContributorCreateAndReplaceConverges(t *testing.T) {
	t.Run("create contributor", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		failed := false
		wrapped := &commitErrorStore{
			fakeStore: store,
			createContributorAfter: func(string, map[string]any) error {
				if !failed {
					failed = true
					return errors.New("timeout after create contributor")
				}
				return nil
			},
		}
		code, _, logs := runOwner(t, wrapped, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			HouseholdID: "h1", Yes: true,
		})
		if code != 0 {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
		if store.owner == nil || store.owner.Status != StatusClaimed {
			t.Fatalf("owner = %+v", store.owner)
		}
		docs := store.contributors["h1"]
		if len(docs) != 1 || docs[0]["userId"] != "owner-1" || docs[0]["role"] != RoleOwner {
			t.Fatalf("contributors = %+v", docs)
		}
	})

	t.Run("replace contributor", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "c1", "householdId": "h1", "userId": "owner-1",
			"identityProvider": "aad", "name": "Owner", "role": "Full Contributor",
			"displayAlias": map[string]any{"c1": "Nana"},
		}}
		store.contributorVersions[versionKey("h1", "c1")] = 1
		failed := false
		wrapped := &commitErrorStore{
			fakeStore: store,
			replaceContributorAfter: func(_ string, document map[string]any, _ string) error {
				if !failed && document["role"] == RoleOwner {
					failed = true
					return errors.New("timeout after update contributor")
				}
				return nil
			},
		}
		code, _, logs := runOwner(t, wrapped, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			HouseholdID: "h1", Yes: true,
		})
		if code != 0 {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
		if store.owner == nil || store.owner.Status != StatusClaimed {
			t.Fatalf("owner = %+v", store.owner)
		}
		docs := store.contributors["h1"]
		if len(docs) != 1 || docs[0]["role"] != RoleOwner {
			t.Fatalf("contributors = %+v", docs)
		}
		alias, ok := docs[0]["displayAlias"].(map[string]any)
		if !ok || alias["c1"] != "Nana" {
			t.Fatalf("unrelated fields were lost: %+v", docs[0])
		}
	})
}

func TestCommitThenErrorFinalizationIsSuccessAndPreservesMembership(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	failed := false
	wrapped := &commitErrorStore{
		fakeStore: store,
		replaceOwnerAfter: func(record Record, _ string) error {
			if !failed && record.Status == StatusClaimed {
				failed = true
				return errors.New("timeout after finalize commit")
			}
			return nil
		},
	}
	code, _, logs := runOwner(t, wrapped, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
		HouseholdID: "h1", Yes: true,
	})
	if code != 0 {
		t.Fatalf("code=%d logs=%s", code, logs)
	}
	if store.owner == nil || store.owner.Status != StatusClaimed {
		t.Fatalf("owner = %+v", store.owner)
	}
	docs := store.contributors["h1"]
	if len(docs) != 1 || docs[0]["userId"] != "owner-1" || docs[0]["role"] != RoleOwner {
		t.Fatalf("committed Owner membership was compensated: %+v", docs)
	}
	for _, write := range store.writes {
		if write == "delete-contributor" || write == "delete-owner" {
			t.Fatalf("destructive compensation after committed finalization: %v", store.writes)
		}
	}
}

func TestFinalizationCommitThenErrorWithReadFailurePreservesCommittedStateForRetry(t *testing.T) {
	store := newFakeStore()
	store.households = []Household{{ID: "h1", Name: "Family"}}
	failed := false
	readFailed := false
	wrapped := &commitErrorStore{
		fakeStore: store,
		replaceOwnerAfter: func(record Record, _ string) error {
			if !failed && record.Status == StatusClaimed {
				failed = true
				readFailed = true
				return errors.New("timeout after finalize commit")
			}
			return nil
		},
		getOwnerVersionedHook: func() error {
			if readFailed {
				readFailed = false
				return errors.New("read unavailable after finalize")
			}
			return nil
		},
	}
	code, _, logs := runOwner(t, wrapped, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
		HouseholdID: "h1", Yes: true,
	})
	if code == 0 {
		t.Fatalf("expected uncertain failure, logs=%s", logs)
	}
	if store.owner == nil || store.owner.Status != StatusClaimed {
		t.Fatalf("committed owner state was changed: %+v", store.owner)
	}
	docs := store.contributors["h1"]
	if len(docs) != 1 || docs[0]["userId"] != "owner-1" || docs[0]["role"] != RoleOwner {
		t.Fatalf("committed membership was removed: %+v", docs)
	}

	retryCode, _, retryLogs := runOwner(t, store, Options{
		Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
		HouseholdID: "h1", Yes: true,
	})
	if retryCode != 0 || !strings.Contains(retryLogs, "no changes") {
		t.Fatalf("idempotent retry code=%d logs=%s", retryCode, retryLogs)
	}
}

func TestCompensationCommitThenErrorReconcilesWithoutLosingConcurrentOwner(t *testing.T) {
	t.Run("created contributor delete response lost", func(t *testing.T) {
		store := newFakeStore()
		store.households = []Household{{ID: "h1", Name: "Family"}}
		failed := false
		wrapped := &commitErrorStore{
			fakeStore: store,
			createContributorAfter: func(householdID string, _ map[string]any) error {
				_, err := store.CreateContributor(context.Background(), householdID, map[string]any{
					"id": "concurrent-owner", "householdId": householdID, "userId": "owner-2",
					"identityProvider": "aad", "role": RoleOwner, "status": "active",
				})
				return err
			},
			deleteContributorAfter: func(string, string, string) error {
				if !failed {
					failed = true
					return errors.New("timeout after delete contributor")
				}
				return nil
			},
		}
		code, _, logs := runOwner(t, wrapped, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			HouseholdID: "h1", Yes: true,
		})
		if code == 0 || !strings.Contains(logs, "concurrently") {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
		if store.owner != nil {
			t.Fatalf("reservation was not removed: %+v", store.owner)
		}
		docs := store.contributors["h1"]
		if len(docs) != 1 || docs[0]["userId"] != "owner-2" {
			t.Fatalf("concurrent owner or losing membership was mishandled: %+v", docs)
		}
	})

	t.Run("updated contributor restore response lost", func(t *testing.T) {
		store := newFakeStore()
		store.owner = &Record{
			ID: OwnerDocumentID, IdentityProvider: "aad", UserID: "owner-1", Status: StatusPending,
		}
		store.households = []Household{{ID: "h1", Name: "Family"}}
		store.contributors["h1"] = []map[string]any{{
			"id": "c1", "householdId": "h1", "userId": "owner-1",
			"identityProvider": "aad", "name": "Owner", "role": "Full Contributor",
			"displayAlias": map[string]any{"c1": "Nana"},
		}}
		store.contributorVersions[versionKey("h1", "c1")] = 1
		concurrentAdded := false
		restoreFailed := false
		wrapped := &commitErrorStore{
			fakeStore: store,
			replaceContributorAfter: func(householdID string, document map[string]any, _ string) error {
				if document["role"] == RoleOwner && !concurrentAdded {
					concurrentAdded = true
					_, err := store.CreateContributor(context.Background(), householdID, map[string]any{
						"id": "concurrent-owner", "householdId": householdID, "userId": "owner-2",
						"identityProvider": "aad", "role": RoleOwner, "status": "active",
					})
					return err
				}
				if document["role"] == "Full Contributor" && !restoreFailed {
					restoreFailed = true
					return errors.New("timeout after restore contributor")
				}
				return nil
			},
		}
		code, _, logs := runOwner(t, wrapped, Options{
			Command: "repair", IdentityProvider: "aad", UserID: "owner-1",
			HouseholdID: "h1", Yes: true,
		})
		if code == 0 || !strings.Contains(logs, "concurrently") {
			t.Fatalf("code=%d logs=%s", code, logs)
		}
		if store.owner == nil || store.owner.Status != StatusPending {
			t.Fatalf("reservation was not restored: %+v", store.owner)
		}
		docs := store.contributors["h1"]
		if len(docs) != 2 {
			t.Fatalf("contributors = %+v", docs)
		}
		for _, doc := range docs {
			if doc["id"] == "c1" {
				if doc["role"] != "Full Contributor" || doc["userId"] != "owner-1" {
					t.Fatalf("previous contributor was not restored: %+v", doc)
				}
				alias, ok := doc["displayAlias"].(map[string]any)
				if !ok || alias["c1"] != "Nana" {
					t.Fatalf("unrelated fields were lost: %+v", doc)
				}
			}
		}
	})
}
