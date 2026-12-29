package seed

import (
	"context"
	"fmt"
)

const (
	partitionID          = "/id"
	partitionHouseholdID = "/householdId"
	partitionChronicleID = "/chronicleId"
)

// PartitionKeys mirrors the business-container partition keys from
// infra/modules/cosmos.bicep.
var PartitionKeys = map[string]string{
	"households":        partitionID,
	"instance":          partitionID,
	"chronicles":        partitionHouseholdID,
	"contributors":      partitionHouseholdID,
	"invites":           partitionHouseholdID,
	"memories":          partitionChronicleID,
	"transcripts":       partitionChronicleID,
	"flags":             partitionChronicleID,
	"aliasHistory":      partitionChronicleID,
	"integrationGrants": "/userId",
	"auditEvents":       partitionHouseholdID,
	"idempotencyKeys":   "/userId",
	"rateLimits":        partitionID,
}

// SeedCosmos writes the household, chronicles, contributors, memory, flags and
// alias history, returning the memory document for verification.
func SeedCosmos(ctx context.Context, store CosmosStore, now func() string) (map[string]any, error) {
	timestamp := now()

	if err := upsert(ctx, store, "households", map[string]any{
		"id": HouseholdID, "name": "Seed Household", "createdAt": timestamp,
	}); err != nil {
		return nil, err
	}
	for _, chronicleID := range ChronicleIDs {
		if err := upsert(ctx, store, "chronicles", map[string]any{
			"id": chronicleID, "householdId": HouseholdID,
			"name": "Seed Chronicle " + chronicleID[len(chronicleID)-1:], "createdAt": timestamp,
		}); err != nil {
			return nil, err
		}
	}
	for _, contributor := range Contributors() {
		doc := map[string]any{"householdId": HouseholdID}
		for key, value := range contributor {
			doc[key] = value
		}
		if err := upsert(ctx, store, "contributors", doc); err != nil {
			return nil, err
		}
	}
	memory := BuildMemory(timestamp)
	if err := upsert(ctx, store, "memories", memory); err != nil {
		return nil, err
	}
	for _, flag := range seedFlags(timestamp) {
		if err := upsert(ctx, store, "flags", flag); err != nil {
			return nil, err
		}
	}
	author := Contributors()[0]
	if err := upsert(ctx, store, "aliasHistory", map[string]any{
		"id": AliasHistoryID, "householdId": HouseholdID, "chronicleId": ChronicleIDs[0],
		"contributorId": author["id"], "previousAlias": "Granny",
		"newAlias":     author["displayAlias"].(map[string]any)[ChronicleIDs[0]],
		"sourceFlagId": nil, "changedAt": timestamp,
	}); err != nil {
		return nil, err
	}
	return memory, nil
}

// EnsureContainer creates a business container when Bicep has not provisioned
// it yet.
func EnsureContainer(ctx context.Context, store CosmosStore, name string) error {
	ids, err := store.ContainerIDs(ctx)
	if err != nil {
		return err
	}
	for _, id := range ids {
		if id == name {
			return nil
		}
	}
	partitionKey, ok := PartitionKeys[name]
	if !ok {
		return fmt.Errorf("unknown container %q", name)
	}
	return store.CreateContainer(ctx, name, partitionKey)
}

// CountItems returns the item count for a container.
func CountItems(ctx context.Context, store CosmosStore, name string) (int, error) {
	return store.Count(ctx, name)
}
