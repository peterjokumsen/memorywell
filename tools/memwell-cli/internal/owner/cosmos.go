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

// StoredDocument is a raw contributor document plus its concurrency version.
type StoredDocument struct {
	Document map[string]any
	Version  string
}

// OwnerVersion is the singleton owner record plus its concurrency version.
type OwnerVersion struct {
	Record  Record
	Version string
}

type cosmosContainer interface {
	CreateItem(context.Context, azcosmos.PartitionKey, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	ReadItem(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	ReplaceItem(context.Context, azcosmos.PartitionKey, string, []byte, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	DeleteItem(context.Context, azcosmos.PartitionKey, string, *azcosmos.ItemOptions) (azcosmos.ItemResponse, error)
	NewQueryItemsPager(string, azcosmos.PartitionKey, *azcosmos.QueryOptions) queryPager
}

type queryPager interface {
	More() bool
	NextPage(context.Context) (azcosmos.QueryItemsResponse, error)
}

type sdkContainer struct{ client *azcosmos.ContainerClient }

func (c sdkContainer) CreateItem(ctx context.Context, key azcosmos.PartitionKey, item []byte, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	return c.client.CreateItem(ctx, key, item, options)
}

func (c sdkContainer) ReadItem(ctx context.Context, key azcosmos.PartitionKey, id string, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	return c.client.ReadItem(ctx, key, id, options)
}

func (c sdkContainer) ReplaceItem(ctx context.Context, key azcosmos.PartitionKey, id string, item []byte, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	return c.client.ReplaceItem(ctx, key, id, item, options)
}

func (c sdkContainer) DeleteItem(ctx context.Context, key azcosmos.PartitionKey, id string, options *azcosmos.ItemOptions) (azcosmos.ItemResponse, error) {
	return c.client.DeleteItem(ctx, key, id, options)
}

func (c sdkContainer) NewQueryItemsPager(query string, key azcosmos.PartitionKey, options *azcosmos.QueryOptions) queryPager {
	return &sdkPager{pager: c.client.NewQueryItemsPager(query, key, options)}
}

type sdkPager struct {
	pager interface {
		More() bool
		NextPage(context.Context) (azcosmos.QueryItemsResponse, error)
	}
}

func (p *sdkPager) More() bool { return p.pager.More() }

func (p *sdkPager) NextPage(ctx context.Context) (azcosmos.QueryItemsResponse, error) {
	return p.pager.NextPage(ctx)
}

// CosmosStore is the azcosmos-backed Store used by the owner command.
type CosmosStore struct {
	client           *azcosmos.Client
	db               *azcosmos.DatabaseClient
	containerFactory func(string) (cosmosContainer, error)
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
	store := &CosmosStore{client: client, db: db}
	store.containerFactory = store.sdkContainer
	return store, nil
}

// Close releases the Cosmos client.
func (s *CosmosStore) Close() {
	if s != nil && s.client != nil {
		s.client.Close()
	}
}

func (s *CosmosStore) sdkContainer(name string) (cosmosContainer, error) {
	container, err := s.db.NewContainer(name)
	if err != nil {
		return nil, fmt.Errorf("cosmos container %s: %w", name, err)
	}
	return sdkContainer{client: container}, nil
}

func (s *CosmosStore) getContainer(name string) (cosmosContainer, error) {
	if s.containerFactory == nil {
		return nil, fmt.Errorf("cosmos container factory is not configured")
	}
	return s.containerFactory(name)
}

// GetOwnerVersioned reads the singleton owner record with its ETag version.
func (s *CosmosStore) GetOwnerVersioned(ctx context.Context) (*OwnerVersion, error) {
	container, err := s.getContainer(ContainerInstance)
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
	return &OwnerVersion{Record: record, Version: string(response.ETag)}, nil
}

// CreateOwner creates the singleton owner record, returning its version.
func (s *CosmosStore) CreateOwner(ctx context.Context, record Record) (string, error) {
	container, err := s.getContainer(ContainerInstance)
	if err != nil {
		return "", err
	}
	encoded, err := json.Marshal(record)
	if err != nil {
		return "", fmt.Errorf("encode owner record: %w", err)
	}
	response, err := container.CreateItem(
		ctx,
		azcosmos.NewPartitionKeyString(OwnerDocumentID),
		encoded,
		nil)
	if err != nil {
		if isConflict(err) {
			return "", ErrConflict
		}
		return "", fmt.Errorf("create owner record: %w", err)
	}
	return string(response.ETag), nil
}

// ReplaceOwner replaces the owner record only when its version matches.
func (s *CosmosStore) ReplaceOwner(
	ctx context.Context,
	record Record,
	expectedVersion string,
) (string, error) {
	if strings.TrimSpace(expectedVersion) == "" {
		return "", ErrConflict
	}
	container, err := s.getContainer(ContainerInstance)
	if err != nil {
		return "", err
	}
	encoded, err := json.Marshal(record)
	if err != nil {
		return "", fmt.Errorf("encode owner record: %w", err)
	}
	etag := azcore.ETag(expectedVersion)
	response, err := container.ReplaceItem(
		ctx,
		azcosmos.NewPartitionKeyString(OwnerDocumentID),
		OwnerDocumentID,
		encoded,
		&azcosmos.ItemOptions{IfMatchEtag: &etag})
	if err != nil {
		if isConflict(err) || isNotFound(err) || hasStatusCode(err, http.StatusPreconditionFailed) {
			return "", ErrConflict
		}
		return "", fmt.Errorf("replace owner record: %w", err)
	}
	return string(response.ETag), nil
}

// DeleteOwner removes the singleton owner record only when its version matches.
func (s *CosmosStore) DeleteOwner(
	ctx context.Context,
	expectedVersion string,
) (bool, error) {
	if strings.TrimSpace(expectedVersion) == "" {
		return false, nil
	}
	container, err := s.getContainer(ContainerInstance)
	if err != nil {
		return false, err
	}
	etag := azcore.ETag(expectedVersion)
	_, err = container.DeleteItem(
		ctx,
		azcosmos.NewPartitionKeyString(OwnerDocumentID),
		OwnerDocumentID,
		&azcosmos.ItemOptions{IfMatchEtag: &etag})
	if err != nil {
		if isNotFound(err) || isConflict(err) || hasStatusCode(err, http.StatusPreconditionFailed) {
			return false, nil
		}
		return false, fmt.Errorf("delete owner record: %w", err)
	}
	return true, nil
}

// ListHouseholds returns all household documents, including soft-deleted ones.
func (s *CosmosStore) ListHouseholds(ctx context.Context) ([]Household, error) {
	container, err := s.getContainer(ContainerHouseholds)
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
	container, err := s.getContainer(ContainerContributors)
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

// GetContributorVersioned reads one contributor document with its ETag.
func (s *CosmosStore) GetContributorVersioned(
	ctx context.Context,
	householdID string,
	contributorID string,
) (*StoredDocument, error) {
	container, err := s.getContainer(ContainerContributors)
	if err != nil {
		return nil, err
	}
	response, err := container.ReadItem(
		ctx,
		azcosmos.NewPartitionKeyString(householdID),
		contributorID,
		nil)
	if err != nil {
		if isNotFound(err) {
			return nil, nil
		}
		return nil, fmt.Errorf("read contributor: %w", err)
	}
	var document map[string]any
	if err := json.Unmarshal(response.Value, &document); err != nil {
		return nil, fmt.Errorf("decode contributor: %w", err)
	}
	return &StoredDocument{Document: document, Version: string(response.ETag)}, nil
}

// CreateContributor creates a contributor document if it does not exist.
func (s *CosmosStore) CreateContributor(
	ctx context.Context,
	householdID string,
	document map[string]any,
) (string, error) {
	container, err := s.getContainer(ContainerContributors)
	if err != nil {
		return "", err
	}
	encoded, err := json.Marshal(document)
	if err != nil {
		return "", fmt.Errorf("encode contributor: %w", err)
	}
	response, err := container.CreateItem(
		ctx,
		azcosmos.NewPartitionKeyString(householdID),
		encoded,
		nil)
	if err != nil {
		if isConflict(err) {
			return "", ErrConflict
		}
		return "", fmt.Errorf("create contributor: %w", err)
	}
	return string(response.ETag), nil
}

// ReplaceContributor updates a contributor only when its version matches.
func (s *CosmosStore) ReplaceContributor(
	ctx context.Context,
	householdID string,
	document map[string]any,
	expectedVersion string,
) (string, error) {
	if strings.TrimSpace(expectedVersion) == "" {
		return "", ErrConflict
	}
	id, _ := document["id"].(string)
	if strings.TrimSpace(id) == "" {
		return "", fmt.Errorf("contributor id is required")
	}
	container, err := s.getContainer(ContainerContributors)
	if err != nil {
		return "", err
	}
	encoded, err := json.Marshal(document)
	if err != nil {
		return "", fmt.Errorf("encode contributor: %w", err)
	}
	etag := azcore.ETag(expectedVersion)
	response, err := container.ReplaceItem(
		ctx,
		azcosmos.NewPartitionKeyString(householdID),
		id,
		encoded,
		&azcosmos.ItemOptions{IfMatchEtag: &etag})
	if err != nil {
		if isNotFound(err) || isConflict(err) || hasStatusCode(err, http.StatusPreconditionFailed) {
			return "", ErrConflict
		}
		return "", fmt.Errorf("replace contributor: %w", err)
	}
	return string(response.ETag), nil
}

// DeleteContributor removes a contributor only when its version matches.
func (s *CosmosStore) DeleteContributor(
	ctx context.Context,
	householdID string,
	contributorID string,
	expectedVersion string,
) (bool, error) {
	if strings.TrimSpace(expectedVersion) == "" {
		return false, nil
	}
	container, err := s.getContainer(ContainerContributors)
	if err != nil {
		return false, err
	}
	etag := azcore.ETag(expectedVersion)
	_, err = container.DeleteItem(
		ctx,
		azcosmos.NewPartitionKeyString(householdID),
		contributorID,
		&azcosmos.ItemOptions{IfMatchEtag: &etag})
	if err != nil {
		if isNotFound(err) || isConflict(err) || hasStatusCode(err, http.StatusPreconditionFailed) {
			return false, nil
		}
		return false, fmt.Errorf("delete contributor: %w", err)
	}
	return true, nil
}

func queryDocuments(
	ctx context.Context,
	container cosmosContainer,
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
