# Current data stores

This is the provisioned data shape described by `infra/modules/cosmos.bicep`,
`infra/modules/postgres.bicep`, and the Go seed command (`./tools/shims/memwell seed`). The seed command and Bicep
templates are the implementation sources of truth.

## Cosmos DB

The database name is `memorywell`. The Bicep template defines these containers
and partition keys:

| Container      | Partition key  | Notes                                                           |
| -------------- | -------------- | --------------------------------------------------------------- |
| `households`   | `/id`          | Household documents                                             |
| `chronicles`   | `/householdId` | Per-child chronicles                                            |
| `contributors` | `/householdId` | Membership, role, alias, and cadence data                       |
| `invites`      | `/householdId` | Household invitations                                           |
| `prompts`      | `/chronicleId` | Prompt records                                                  |
| `memories`     | `/chronicleId` | Vector index on `/embedding` (float32, cosine, 1536 dimensions) |
| `transcripts`  | `/chronicleId` | Voice transcription records                                     |
| `flags`        | `/chronicleId` | Guardian/review flags                                           |
| `aliasHistory` | `/chronicleId` | Alias history                                                   |
| `leases`       | `/id`          | Cosmos change-feed processor leases                             |

The seed writes one household, two chronicles, four contributor membership
records, and one memory. The memory snapshots its contributor and alias and
includes the single-shot/multi-turn fields used by the current data shape.

Contributor `displayAlias` has one canonical shape: a per-chronicle map keyed
by chronicle ID, for example `{ "chron-seed-1": "Gaga", "chron-seed-2": "Granny" }`.
Legacy documents that still store a plain string are normalised to this map
when web clients read them from the BFF, kept under the `*` fallback key until
a chronicle-specific alias is applied. `promptCadence` uses the same
per-chronicle map shape.

## PostgreSQL

The `memorywell` database allows the `vector` extension; `./tools/shims/memwell seed`
installs it and creates the `documents` table if absent:

```sql
CREATE TABLE IF NOT EXISTS documents (
  id              uuid PRIMARY KEY,
  "chronicleId"   text,
  "contributorId" text,
  topic           text,
  "createdAt"     timestamptz,
  embedding       vector(1536),
  metadata        jsonb
);
```

The seed mirrors the Cosmos memory into this table using a stable UUID derived
from the Cosmos document ID. Embeddings are nullable in the seed row.

## Current scope

The current Bicep deployment defines Cosmos DB and PostgreSQL; it does not
define a Redis resource. The separate `leases` container is infrastructure for
the change-feed trigger and is not one of the BFF's CRUD entities.
