package seed

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/Azure/azure-sdk-for-go/sdk/azidentity"
	"github.com/Azure/azure-sdk-for-go/sdk/data/azcosmos"
)

// CosmosClientStore is the azcosmos-backed CosmosStore.
type CosmosClientStore struct {
	client *azcosmos.Client
	db     *azcosmos.DatabaseClient
}

var _ CosmosStore = (*CosmosClientStore)(nil)

// NewCosmosStore connects to a Cosmos database with DefaultAzureCredential.
func NewCosmosStore(endpoint, database string) (*CosmosClientStore, error) {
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
		return nil, fmt.Errorf("cosmos database %s: %w", database, err)
	}
	return &CosmosClientStore{client: client, db: db}, nil
}

// Close releases the client.
func (s *CosmosClientStore) Close() { s.client.Close() }

// ContainerIDs lists existing containers.
func (s *CosmosClientStore) ContainerIDs(ctx context.Context) ([]string, error) {
	pager := s.db.NewQueryContainersPager("SELECT * FROM c", nil)
	var ids []string
	for pager.More() {
		page, err := pager.NextPage(ctx)
		if err != nil {
			return nil, err
		}
		for _, container := range page.Containers {
			ids = append(ids, container.ID)
		}
	}
	return ids, nil
}

// CreateContainer creates a container with the target hash partition key.
func (s *CosmosClientStore) CreateContainer(ctx context.Context, name, partitionKey string) error {
	properties := azcosmos.ContainerProperties{
		ID: name,
		PartitionKeyDefinition: azcosmos.PartitionKeyDefinition{
			Kind:  azcosmos.PartitionKeyKindHash,
			Paths: []string{partitionKey},
		},
	}
	_, err := s.db.CreateContainer(ctx, properties, nil)
	return err
}

// Upsert writes a document keyed by its container partition key.
func (s *CosmosClientStore) Upsert(ctx context.Context, containerName string, doc map[string]any) error {
	partitionPath, ok := PartitionKeys[containerName]
	if !ok {
		return fmt.Errorf("unknown container %q", containerName)
	}
	field := strings.TrimPrefix(partitionPath, "/")
	value, ok := doc[field]
	if !ok {
		return fmt.Errorf("document for %s is missing partition key field %s", containerName, field)
	}
	encoded, err := json.Marshal(doc)
	if err != nil {
		return err
	}
	container, err := s.db.NewContainer(containerName)
	if err != nil {
		return err
	}
	_, err = container.UpsertItem(ctx, azcosmos.NewPartitionKeyString(fmt.Sprint(value)), encoded, nil)
	return err
}

// Count returns the number of items in a container.
func (s *CosmosClientStore) Count(ctx context.Context, containerName string) (int, error) {
	container, err := s.db.NewContainer(containerName)
	if err != nil {
		return 0, err
	}
	pager := container.NewQueryItemsPager("SELECT VALUE COUNT(1) FROM c", azcosmos.NewPartitionKey(), nil)
	total := 0
	for pager.More() {
		page, err := pager.NextPage(ctx)
		if err != nil {
			return 0, err
		}
		for _, item := range page.Items {
			var count int
			if err := json.Unmarshal(item, &count); err != nil {
				return 0, err
			}
			total += count
		}
	}
	return total, nil
}
