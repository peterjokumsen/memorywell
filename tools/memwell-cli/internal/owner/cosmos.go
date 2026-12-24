package owner

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"

	"github.com/Azure/azure-sdk-for-go/sdk/azcore"
	"github.com/Azure/azure-sdk-for-go/sdk/azidentity"
	"github.com/Azure/azure-sdk-for-go/sdk/data/azcosmos"
)

// CosmosStore is the azcosmos-backed Store used by the owner command.
type CosmosStore struct {
	client *azcosmos.Client
	db     *azcosmos.DatabaseClient
}

var _ Store = (*CosmosStore)(nil)

// NewCosmosStore connects to a Cosmos database with DefaultAzureCredential.
func NewCosmosStore(endpoint, database string) (*CosmosStore, error) {
	if strings.TrimSpace(endpoint) == "" {
		return nil, fmt.Errorf("Cosmos endpoint is not configured")
	}
	credential, err := azidentity.NewDefaultAzureCredential(nil)
	if err != nil {
		return nil, fmt.Errorf("azure credential: %w", err)
	}
	client, err := azcosmos.NewClient(endpoint, credential, nil)
	if err != nil {
		return nil, fmt.Errorf("cosmos client: %w", err)
	}
	db, err := client.NewDatabase(database)
	if err != nil {
		client.Close()
		return nil, fmt.Errorf("cosmos database %s: %w", database, err)
	}
	return &CosmosStore{client: client, db: db}, nil
}

// Close releases the Cosmos client.
func (s *CosmosStore) Close() {
	if s != nil && s.client != nil {
		s.client.Close()
	}
}

func (s *CosmosStore) container(name string) (*azcosmos.ContainerClient, error) {
	container, err := s.db.NewContainer(name)
	if err != nil {
		return nil, fmt.Errorf("cosmos container %s: %w", name, err)
	}
	return container, nil
}

// GetOwner reads the singleton owner record, returning nil when absent.
func (s *CosmosStore) GetOwner(ctx context.Context) (*Record, error) {
	container, err := s.container(ContainerInstance)
	if err != nil {
		return nil, err
	}
	response, err := container.ReadItem(ctx, azcosmos.NewPartitionKeyString(OwnerDocumentID), OwnerDocumentID, nil)
	if err != nil {
		if isNotFound(err) {
			return nil, nil
		}
		return nil, fmt.Errorf("read owner record: %w", err)
	}
	var record Record
	if err := json.Unmarshal(response.Value, &record); err != nil {
		return nil, fmt.Errorf("decode owner record: %w", err)
	}
	return &record, nil
}

// CreateOwner creates the singleton owner record, failing on conflict.
func (s *CosmosStore) CreateOwner(ctx context.Context, record Record) error {
	container, err := s.container(ContainerInstance)
	if err != nil {
		return err
	}
	encoded, err := json.Marshal(record)
	if err != nil {
		return fmt.Errorf("encode owner record: %w", err)
	}
	_, err = container.CreateItem(ctx, azcosmos.NewPartitionKeyString(OwnerDocumentID), encoded, nil)
	if err != nil {
		if isConflict(err) {
			return ErrConflict
		}
		return fmt.Errorf("create owner record: %w", err)
	}
	return nil
}

// ReplaceOwner replaces the owner record only when the current status matches.
func (s *CosmosStore) ReplaceOwner(ctx context.Context, record Record, expectedStatus string) error {
	container, err := s.container(ContainerInstance)
	if err != nil {
		return err
	}
	current, err := container.ReadItem(ctx, azcosmos.NewPartitionKeyString(OwnerDocumentID), OwnerDocumentID, nil)
	if err != nil {
		if isNotFound(err) {
			return ErrConflict
		}
		return fmt.Errorf("read owner record: %w", err)
	}
	var existing Record
	if err := json.Unmarshal(current.Value, &existing); err != nil {
		return fmt.Errorf("decode owner record: %w", err)
	}
	if existing.Status != expectedStatus {
		return ErrConflict
	}
	encoded, err := json.Marshal(record)
	if err != nil {
		return fmt.Errorf("encode owner record: %w", err)
	}
	etag := current.ETag
	_, err = container.ReplaceItem(
		ctx,
		azcosmos.NewPartitionKeyString(OwnerDocumentID),
		OwnerDocumentID,
		encoded,
		&azcosmos.ItemOptions{IfMatchEtag: &etag})
	if err != nil {
		if isConflict(err) || isNotFound(err) || hasStatusCode(err, http.StatusPreconditionFailed) {
			return ErrConflict
		}
		return fmt.Errorf("replace owner record: %w", err)
	}
	return nil
}

// ListHouseholds returns all household documents, including soft-deleted ones.
func (s *CosmosStore) ListHouseholds(ctx context.Context) ([]Household, error) {
	container, err := s.container(ContainerHouseholds)
	if err != nil {
		return nil, err
	}
	documents, err := queryDocuments(ctx, container, "SELECT * FROM c", azcosmos.NewPartitionKey())
	if err != nil {
		return nil, fmt.Errorf("list households: %w", err)
	}
	households := make([]Household, 0, len(documents))
	for _, doc := range documents {
		id, _ := doc["id"].(string)
		if strings.TrimSpace(id) == "" {
			continue
		}
		name, _ := doc["name"].(string)
		households = append(households, Household{ID: id, Name: name})
	}
	return households, nil
}

// ListContributors returns raw contributor documents for a household so
// updates can preserve unrelated fields.
func (s *CosmosStore) ListContributors(ctx context.Context, householdID string) ([]map[string]any, error) {
	container, err := s.container(ContainerContributors)
	if err != nil {
		return nil, err
	}
	documents, err := queryDocuments(
		ctx,
		container,
		"SELECT * FROM c",
		azcosmos.NewPartitionKeyString(householdID))
	if err != nil {
		return nil, fmt.Errorf("list contributors: %w", err)
	}
	return documents, nil
}

// UpsertContributor writes a contributor document preserving its raw fields.
func (s *CosmosStore) UpsertContributor(ctx context.Context, householdID string, document map[string]any) error {
	container, err := s.container(ContainerContributors)
	if err != nil {
		return err
	}
	encoded, err := json.Marshal(document)
	if err != nil {
		return fmt.Errorf("encode contributor: %w", err)
	}
	_, err = container.UpsertItem(ctx, azcosmos.NewPartitionKeyString(householdID), encoded, nil)
	if err != nil {
		return fmt.Errorf("upsert contributor: %w", err)
	}
	return nil
}

func queryDocuments(
	ctx context.Context,
	container *azcosmos.ContainerClient,
	query string,
	partitionKey azcosmos.PartitionKey,
) ([]map[string]any, error) {
	pager := container.NewQueryItemsPager(query, partitionKey, nil)
	documents := make([]map[string]any, 0)
	for pager.More() {
		page, err := pager.NextPage(ctx)
		if err != nil {
			return nil, err
		}
		for _, item := range page.Items {
			var document map[string]any
			if err := json.Unmarshal(item, &document); err != nil {
				return nil, fmt.Errorf("decode document: %w", err)
			}
			documents = append(documents, document)
		}
	}
	return documents, nil
}

func isNotFound(err error) bool {
	return hasStatusCode(err, http.StatusNotFound)
}

func isConflict(err error) bool {
	return hasStatusCode(err, http.StatusConflict)
}

func hasStatusCode(err error, status int) bool {
	var responseErr *azcore.ResponseError
	return errors.As(err, &responseErr) && responseErr.StatusCode == status
}
