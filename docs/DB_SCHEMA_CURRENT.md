# Current data stores

This is the target data shape described by `infra/modules/cosmos.bicep`,
`infra/modules/storage.bicep` and the Go seed command
(`./tools/shims/memwell seed`). The target Bicep templates and Core/BFF code are
the implementation sources of truth. Live resources may still contain data from
retired containers; see "Retained live data" below.

## Cosmos DB

The database name is `memorywell`. Cosmos remains the canonical store. The Bicep
template defines these target containers and partition keys:

| Container           | Partition key  | Notes                                                                              |
| ------------------- | -------------- | ---------------------------------------------------------------------------------- |
| `households`        | `/id`          | Household documents                                                                |
| `instance`          | `/id`          | Owner-bootstrap singleton (`instance/owner`)                                       |
| `chronicles`        | `/householdId` | Household chronicles                                                               |
| `contributors`      | `/householdId` | Membership, role, contributor metadata and per-chronicle `displayAlias` map        |
| `invites`           | `/householdId` | Single-use hashed household invitations                                            |
| `memories`          | `/chronicleId` | Deterministic memories, media links and provenance; no vector index                |
| `transcripts`       | `/chronicleId` | Explicit transcript records (manual/web or optional contributor API submission)    |
| `flags`             | `/chronicleId` | Human review and alias-request flags                                               |
| `aliasHistory`      | `/chronicleId` | Deterministic alias change history                                                 |
| `integrationGrants` | `/userId`      | Explicit chronologically scoped AI integration consent grants and revocation state |
| `auditEvents`       | `/householdId` | Append-only redacted metadata for contributor API/MCP actions                      |
| `idempotencyKeys`   | `/userId`      | Recorded idempotency keys, request digests and resulting resource IDs              |
| `rateLimits`        | `/id`          | Per-principal/integration bounded request counters                                 |

No vector embedding policy, `prompts`, `digests`, `leases` or `consumerEvents`
container is defined by the target template. Legacy documents that still carry
old AI/change-feed fields are read safely and ignored; no destructive rewrite is
performed during the cutover.

### Deterministic memory shape

Memory writes from web and contributor API flows go through the shared
`memorywell_core` domain service. A canonical memory keeps legacy (`body`,
`aliasAtWriteTime`) and web (`text`, `authorAlias`) compatibility fields in
sync alongside deterministic contributor-provided/extracted-in-flow metadata
(`topic`, `milestone`, `date`), contributor tags, privacy flag, provenance,
media links/metadata (`photoUrl`, `photoMedia`, `audioUrl`, `audioMedia`,
`hasAudio`), alias change request fields where applicable, and timestamps.
Writes use ETag/conditional updates where concurrent edits can occur so
concurrent media linking, tags or privacy edits are not lost. There is no
embedding, prompt, Guardian/change-feed state, token count or model metadata.

Review flags (`flags`) and alias history entries use deterministic IDs so
retries upsert rather than duplicate. Alias validation/application shares the
same Core service in web and contributor API paths.

The `invites` document keeps household, role, relationship, status, expiry and
claim audit fields (`claimedBy`, `claimedAt`, `contributorId`). Invite tokens
are returned once at creation and only a SHA-256 `tokenHash` is stored;
plaintext `code`/`token` are accepted only as legacy claim input and removed on
successful claim. Claiming writes contributor membership and per-chronicle
`aliasHistory` entries (`sourceInviteId`) with compensating rollback.

Contributor `displayAlias` has one canonical shape: a per-chronicle map keyed
by chronicle ID, for example `{ "chron-seed-1": "Gaga", "chron-seed-2": "Granny" }`.
Legacy plain-string values are normalised to this map when read and kept under
the `*` fallback key until a chronicle-specific alias is applied. Cadence data
is retired; newly written contributor documents omit `promptCadence`.

### Contributor API, grants and audit containers

- `integrationGrants` documents bind the verified actor identity
  (`identityProvider`/`issuer`, `userId`/`subject`), the verified OAuth client
  identifier (`clientId` from `azp`/`appid`) and a household/chronicle to a
  subset of contributor scopes (`memory.read`, `memory.write`, `media.read`,
  `media.write`, `transcript.write`), with status, timestamps and
  expiry/revocation metadata. Grants without a verified client binding are
  rejected and require re-consent. No admin or delete scope exists.
- `auditEvents` are append-only, partitioned by household, and carry actor,
  integration, operation, resource type/ID, outcome, request ID and timestamp.
  They never store bearer tokens, raw headers or memory/transcript content.
- `idempotencyKeys` map a principal+client-scoped request key, operation,
  request digest and resource type/version to a recorded response/resource ID
  so safe retries re-authorize and return the same result while conflicting
  payload reuse fails closed; stale pending records are recoverable.
- `rateLimits` hold CAS-protected per-principal/client fixed-window counters for
  API and MCP abuse protection across instances without an always-ready paid
  service; see [API_V1.md](API_V1.md) and [AUTH_IDENTITY.md](AUTH_IDENTITY.md).
- Transcript records carry provenance identifying the target memory, matching
  source audio `mediaContentHash`, media container/blob and source memory
  version; no automatic transcription is implied.

### Runtime container access and local provisioning

BFF and Core Cosmos stores reuse process-lifetime database/container proxies
created from the IaC-owned database and containers above. Hot paths do not
call `create_database_if_not_exists` or `create_container_if_not_exists`; a
missing/misconfigured container fails visibly from its first operation rather
than silently provisioning or falling back. For local emulator setup, start the
emulator (`pnpm dev:cosmos`) and provision/seed the database and containers
through `./tools/shims/memwell seed` before running the BFF; tests use the
in-memory store. Partition-key filters target single-partition queries where
applicable, and authorization lookups are memoized only within one request.

The seed writes one household, two chronicles, four contributor memberships and
one deterministic memory for synthetic verification.

## Blob Storage

Target private containers are `photos` and `voice-notes` (canonical originals),
`media-derived` (regenerable variants), `temporary-uploads` (short-lived
staging), and `bff-deployment` (Functions deployment package plus the required
Functions host storage account). Versioning and blob/container soft delete stay
enabled. There is no target `eventgrid-dlq` container or application queue.

## Retained live data and PostgreSQL retirement

PostgreSQL and its pgvector `documents` mirror are retired from source and
target Bicep. Existing live Cosmos containers (`prompts`, `digests`, `leases`,
`consumerEvents`), obsolete memory fields, Storage queues/DLQ blobs and any
existing PostgreSQL server/data remain until explicit owner-approved export,
verification and cleanup. Incremental Bicep omission is not deletion evidence.
See [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md) and the
restore retention notes in [BACKUP_RESTORE.md](BACKUP_RESTORE.md).
