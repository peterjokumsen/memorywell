package seed

import (
	"context"
	"encoding/json"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/ids"
)

const createExtensionSQL = "CREATE EXTENSION IF NOT EXISTS vector"

const createDocumentsSQL = `
CREATE TABLE IF NOT EXISTS documents (
    id              uuid PRIMARY KEY,
    "chronicleId"   text,
    "contributorId" text,
    topic           text,
    "createdAt"     timestamptz,
    embedding       vector(1536),
    metadata        jsonb
)
`

const upsertDocumentSQL = `
INSERT INTO documents (
    id, "chronicleId", "contributorId", topic, "createdAt", embedding, metadata
)
VALUES ($1::uuid, $2, $3, $4, $5, NULL, $6::jsonb)
ON CONFLICT (id) DO UPDATE SET
    "chronicleId"   = EXCLUDED."chronicleId",
    "contributorId" = EXCLUDED."contributorId",
    topic           = EXCLUDED.topic,
    "createdAt"     = EXCLUDED."createdAt",
    metadata        = EXCLUDED.metadata
`

// PostgresSchema creates the vector extension and documents table.
func PostgresSchema(ctx context.Context, store PostgresStore) error {
	if err := store.Exec(ctx, createExtensionSQL); err != nil {
		return err
	}
	return store.Exec(ctx, createDocumentsSQL)
}

// SeedDocuments mirrors the seeded Cosmos memory into the documents table.
func SeedDocuments(ctx context.Context, store PostgresStore, memory map[string]any, now func() string) error {
	docID := ids.UUID5(ids.NamespaceURL, memory["id"].(string))
	createdAt := memory["createdAt"]
	if createdAt == nil || createdAt == "" {
		createdAt = now()
	}
	metadata := memory["metadata"]
	if metadata == nil {
		metadata = map[string]any{}
	}
	encoded, err := json.Marshal(metadata)
	if err != nil {
		return err
	}
	return store.Exec(ctx, upsertDocumentSQL,
		docID,
		memory["chronicleId"],
		memory["contributorId"],
		memory["topic"],
		createdAt,
		string(encoded),
	)
}
