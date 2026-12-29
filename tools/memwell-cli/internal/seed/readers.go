package seed

import (
	"context"
	"encoding/json"

	"github.com/Azure/azure-sdk-for-go/sdk/data/azcosmos"
)

// FetchOne reads one item by id within a partition.
func (s *CosmosClientStore) FetchOne(ctx context.Context, containerName, docID, partitionKey string) (map[string]any, error) {
	container, err := s.db.NewContainer(containerName)
	if err != nil {
		return nil, err
	}
	pager := container.NewQueryItemsPager(
		"SELECT * FROM c WHERE c.id = @id",
		azcosmos.NewPartitionKeyString(partitionKey),
		&azcosmos.QueryOptions{QueryParameters: []azcosmos.QueryParameter{{Name: "@id", Value: docID}}},
	)
	for pager.More() {
		page, err := pager.NextPage(ctx)
		if err != nil {
			return nil, err
		}
		if len(page.Items) == 0 {
			continue
		}
		var doc map[string]any
		if err := json.Unmarshal(page.Items[0], &doc); err != nil {
			return nil, err
		}
		return doc, nil
	}
	return map[string]any{}, nil
}

// ReadAll reads every item in a container (cross-partition).
func (s *CosmosClientStore) ReadAll(ctx context.Context, containerName string) ([]map[string]any, error) {
	container, err := s.db.NewContainer(containerName)
	if err != nil {
		return nil, err
	}
	pager := container.NewQueryItemsPager("SELECT * FROM c", azcosmos.NewPartitionKey(), nil)
	var docs []map[string]any
	for pager.More() {
		page, err := pager.NextPage(ctx)
		if err != nil {
			return nil, err
		}
		for _, item := range page.Items {
			var doc map[string]any
			if err := json.Unmarshal(item, &doc); err != nil {
				return nil, err
			}
			docs = append(docs, doc)
		}
	}
	return docs, nil
}
