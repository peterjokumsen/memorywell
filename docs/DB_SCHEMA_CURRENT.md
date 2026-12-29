# Current data stores

This is the provisioned data shape described by `infra/modules/cosmos.bicep`,
`infra/modules/postgres.bicep`, and the Go seed command (`./tools/shims/memwell seed`). The seed command and Bicep
templates are the implementation sources of truth.

## Cosmos DB

The database name is `memorywell`. The Bicep template defines these containers
and partition keys:

| Container        | Partition key  | Notes                                                                         |
| ---------------- | -------------- | ----------------------------------------------------------------------------- |
| `households`     | `/id`          | Household documents                                                           |
| `chronicles`     | `/householdId` | Per-child chronicles                                                          |
| `contributors`   | `/householdId` | Membership, role, alias, and cadence data                                     |
| `invites`        | `/householdId` | Household invitations                                                         |
| `prompts`        | `/chronicleId` | Prompt records                                                                |
| `memories`       | `/chronicleId` | Vector index on `/embedding` (float32, cosine, 1536 dimensions)               |
| `transcripts`    | `/chronicleId` | Voice transcription records                                                   |
| `flags`          | `/chronicleId` | Guardian/review flags                                                         |
| `aliasHistory`   | `/chronicleId` | Alias history                                                                 |
| `digests`        | `/chronicleId` | Persisted chronicle memory digests                                            |
| `leases`         | `/id`          | Cosmos change-feed processor leases                                           |
| `consumerEvents` | `/consumer`    | Durable per-consumer Storage Queue event claims/processing state (30-day TTL) |

`consumerEvents` documents are keyed by a deterministic UUID for
`consumer + eventId` with fields `id`, `consumer`, `eventId`, `businessKey`,
`status` (`processing`/`pending`/`processed`/`poisoned`), `attempts`,
`leaseUntil`, timestamps and `lastErrorType` (no message content). Conditional
create/replace prevents duplicate claims; the 30-day TTL bounds retention for
replay/outage recovery and can be tuned with measured evidence.

The seed writes one household, two chronicles, four contributor membership
records, and one memory. The memory snapshots its contributor and alias and
includes the single-shot/multi-turn fields used by the current data shape.

Memory writes from the API, BFF, and Functions all go through the shared
`memorywell_core` processing pipeline. A canonical memory document keeps both
legacy (`body`, `aliasAtWriteTime`) and web (`text`, `authorAlias`) fields in
sync, adds extracted metadata (`topic`, `milestone`, `date`), contributor
`tags`, media links/metadata (`photoUrl`, `photoMedia`, `audioUrl`,
`audioMedia`, `hasAudio`), `aliasChangeRequested`/`requestedAlias`, a
1536-dimensional `embedding` (float array matching the Cosmos vector policy),
timestamps, and Guardian processing state (`changeFeedProcessed`,
`changeFeedAttempts`, `guardianStatus`, `guardianFlagId`). Worker processing
round-trips these fields via conditional/field-level updates rather than
replacing concurrent upload-linked media metadata, tags or privacy edits.
Change-feed deferrals use a bounded attempt counter so unavailable AI does not
create a self-triggering write loop; ordinary deliveries skip AI calls for
exhausted records, the daily timer retries a bounded recovery batch, and
successful recovery resets the counter.
Guardian review flags (`flags`) and alias history entries are written with
deterministic IDs so retries upsert rather than duplicate them. Digests are
stored in the `digests` container keyed by chronicle and UTC day.

The `invites` document keeps household, role, relationship, status, expiry, and
claim audit fields (`claimedBy`, `claimedAt`, `contributorId`). Invite tokens
are returned once when an invite is created and only a SHA-256 `tokenHash` is
stored; plaintext `code`/`token` fields are accepted only as legacy claim input
and removed on successful claim. Claiming writes contributor membership and
per-chronicle `aliasHistory` entries (`sourceInviteId`) alongside the invite
state update.

Contributor `displayAlias` has one canonical shape: a per-chronicle map keyed
by chronicle ID, for example `{ "chron-seed-1": "Gaga", "chron-seed-2": "Granny" }`.
Legacy documents that still store a plain string are normalised to this map
when web clients read them from the BFF, kept under the `*` fallback key until
a chronicle-specific alias is applied. `promptCadence` uses the same
per-chronicle map shape.

### Runtime container access and local provisioning

BFF and Core Cosmos stores reuse process-lifetime database/container proxies
created from the IaC-owned database and containers documented above. Hot paths
do not call `create_database_if_not_exists` or
`create_container_if_not_exists`; a missing/misconfigured container fails
visibly from its first operation (including `container.read()` validation)
rather than silently provisioning or falling back. For local emulator setup,
start the emulator (`pnpm dev:cosmos`) and provision/seed the database and
containers through the existing `./tools/shims/memwell seed` path before
running the BFF; tests use the in-memory store. Partition-key filters target
single-partition queries where applicable, authorization lookups are memoized
only within one request, and memory list queries push visibility/deleted/since
filtering, ordering and bounded paging into Cosmos where the existing index and
legacy-record contract permit it.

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

PostgreSQL mirroring is optional and disabled by default
(`ENABLE_POSTGRES=false`). When enabled, the shared repository mirrors every
memory upsert using the same deterministic UUID v5, persisting the
1536-dimensional embedding and metadata JSON containing
`content`/`text`, `memory_id`, `chronicle_id`, `contributor_id`,
`household_id`, `alias_at_write_time`, `date`, `topic`, and `milestone`.
Upserts are idempotent so retrying a failed write is safe. With
`ENABLE_POSTGRES=true`, the API uses `COSMOS_*`/`POSTGRES_CONNECTION_STRING`
configuration and BFF/Functions receive the Key Vault-referenced connection
string; when disabled, those settings are omitted and apps fall back to the
in-memory mirror while Cosmos remains canonical.

## Dependency inventory and reconciliation (#238 evaluation)

Every application memory read/write uses `MemoryRepository` in shared Core:
Cosmos is the canonical store; `PostgresMemoryMirror` mirrors every upsert with
a deterministic UUID v5 (`memorywell_core.persistence.uuid5.uuid5`) and metadata containing
`memory_id`, `chronicle_id`, `contributor_id`, `household_id`, aliases, text/
body, topic, milestone and date. When `ENABLE_POSTGRES=true`, API, BFF and
Functions configure the mirror through the Key Vault
`POSTGRES_CONNECTION_STRING` secret; the Go CLI seed creates the `vector`
extension/table and mirrors one fixture row, and `verify-seed` checks the
Postgres schema and mirrored row. With the default `ENABLE_POSTGRES=false`, the
secret/settings are not provisioned and the mirror fallback is in-memory; the
seed commands require `ENABLE_POSTGRES=true` and a provisioned server. `memorywell_core/agents/rag.py` and
`memorywell_core/persistence/postgres.py` preserve the pgvector retrieval
contract for parity, while Cosmos-scoped retrieval filters chronicle partition,
household, contributor, `isDeleted` and embedding before `VectorDistance`
ranking.

Reconcile divergent rows by comparing deterministic memory IDs and the metadata
fields above via `verify-seed` or an export query; do not delete rows without a
documented reconciliation and verified recovery (#88). Evaluation decision and
migration thresholds are recorded in
[`adr/0004-cosmos-only-persistence.md`](adr/0004-cosmos-only-persistence.md):
PostgreSQL and the mirror remain the default until live benchmark/restore
evidence justifies an opt-in cutover.

## Current scope

The current Bicep deployment defines Cosmos DB and PostgreSQL; it does not
define a Redis resource. The separate `leases` container is infrastructure for
the change-feed trigger and is not one of the BFF's CRUD entities.
