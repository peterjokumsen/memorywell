package seed

import (
	"context"
	"encoding/json"
	"time"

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

// Columns returns the documents table's (name, data type) pairs.
func (s *PostgresConnection) Columns(ctx context.Context) ([][2]string, error) {
	rows, err := s.conn.Query(ctx,
		"SELECT column_name, data_type FROM information_schema.columns "+
			"WHERE table_name = 'documents' ORDER BY ordinal_position")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var columns [][2]string
	for rows.Next() {
		var name, dataType string
		if err := rows.Scan(&name, &dataType); err != nil {
			return nil, err
		}
		columns = append(columns, [2]string{name, dataType})
	}
	return columns, rows.Err()
}

// EmbeddingUDT returns the user-defined type name for the embedding column.
func (s *PostgresConnection) EmbeddingUDT(ctx context.Context) (string, error) {
	var udt string
	err := s.conn.QueryRow(ctx,
		"SELECT udt_name FROM information_schema.columns "+
			"WHERE table_name = 'documents' AND column_name = 'embedding'").Scan(&udt)
	return udt, err
}

// Extensions lists installed PostgreSQL extensions.
func (s *PostgresConnection) Extensions(ctx context.Context) ([]string, error) {
	rows, err := s.conn.Query(ctx, "SELECT extname FROM pg_extension")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var names []string
	for rows.Next() {
		var name string
		if err := rows.Scan(&name); err != nil {
			return nil, err
		}
		names = append(names, name)
	}
	return names, rows.Err()
}

// DocumentRow returns the first mirrored documents row.
func (s *PostgresConnection) DocumentRow(ctx context.Context) (string, string, string, time.Time, bool, error) {
	var (
		id          string
		chronicleID *string
		contributor *string
		createdAt   *time.Time
	)
	err := s.conn.QueryRow(ctx,
		`SELECT id, "chronicleId", "contributorId", "createdAt" FROM documents LIMIT 1`,
	).Scan(&id, &chronicleID, &contributor, &createdAt)
	if err != nil {
		if err.Error() == "no rows in result set" {
			return "", "", "", time.Time{}, false, nil
		}
		return "", "", "", time.Time{}, false, err
	}
	var created time.Time
	if createdAt != nil {
		created = *createdAt
	}
	chronicle := ""
	if chronicleID != nil {
		chronicle = *chronicleID
	}
	contributorID := ""
	if contributor != nil {
		contributorID = *contributor
	}
	return id, chronicle, contributorID, created, true, nil
}
