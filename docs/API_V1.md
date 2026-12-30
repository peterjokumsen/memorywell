# Contributor REST API v1

`/api/v1` is the versioned contributor surface for user-owned AI tools and
automation. It is a narrow DTO API over shared MemoryWell domain/authorization
services — it does not expose raw Cosmos CRUD, delete or admin operations, and
it has no model inference or vector search.

## Authentication and consent

Every request requires a delegated Entra External ID access token in
`Authorization: Bearer <token>` whose issuer/audience/signature/expiry and
delegated scopes are verified server-side (see
[`AUTH_IDENTITY.md`](AUTH_IDENTITY.md)). The token must include the operation's
scope, its verified OAuth client identifier (`azp`/`appid`) must match an
active, unexpired, unrevoked chronicle-scoped grant containing that scope, and
the caller must retain live household membership/role. Grantee browser consent
may target only a configured client identifier (or bind to the verified browser
client); unbound legacy grants are rejected. Revoking one client grant never
affects another client's independent grant.

| Scope              | Operations                                                                |
| ------------------ | ------------------------------------------------------------------------- |
| `memory.read`      | list granted chronicles, search/list/get visible memories, media metadata |
| `memory.write`     | create/update memories in granted chronicles                              |
| `media.read`       | retrieve authorized private media                                         |
| `media.write`      | attach uploaded photo/voice media to visible memories                     |
| `transcript.write` | submit an optional authorized transcript for a visible memory             |

Browser tokens (`access_as_user`) are accepted only by browser endpoints and
cannot call `/api/v1`; contributor tokens cannot call browser CRUD/session
routes. Owner/Full Contributor rules, household/chronicle scope and privacy
visibility always apply; caller-supplied identity/ownership/security fields
(`contributorId`, `householdId`, `isPrivate` for non-Owners, etc.) are rejected
with `403`. Grant consent/listing/revocation is managed by the signed-in browser
at `GET/POST /api/v1/grants` and `POST /api/v1/grants/{id}/revoke`.

## Endpoints

| Method  | Path                                                        | Notes                                                                                                                                                                                                                                                                                                                                                                                                                                |
| ------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `GET`   | `/api/v1/chronicles`                                        | Chronicles with an active `memory.read` grant and live membership.                                                                                                                                                                                                                                                                                                                                                                   |
| `GET`   | `/api/v1/chronicles/{chronicleId}/memories`                 | Search/list with `q` (text), `tag`, `from`/`to` (`YYYY-MM-DD`), `limit` (1–100, default 20), `offset` (≤100000). Date filters use the memory's effective date: a calendar-valid historical `date` (`YYYY-MM-DD`, including leap-year rules) takes precedence, falling back to `createdAt` only when `date` is absent/invalid; counts, ordering and pages share that filter. Returns `{items, limit, offset, hasMore, total}`.        |
| `POST`  | `/api/v1/chronicles/{chronicleId}/memories`                 | Create memory: `text` (required, ≤10000), optional `date` (`YYYY-MM-DD`), `topic` (≤100), `milestone` (≤200), `tags` (≤20 unique, each ≤40), `isPrivate` (Owner only).                                                                                                                                                                                                                                                               |
| `GET`   | `/api/v1/chronicles/{chronicleId}/memories/{id}`            | Visible memory; response includes `ETag`.                                                                                                                                                                                                                                                                                                                                                                                            |
| `PATCH` | `/api/v1/chronicles/{chronicleId}/memories/{id}`            | Requires `If-Match: "<etag>"` (`428` if absent, `412` if stale, `409` on concurrent write conflict). Partial update of the create fields.                                                                                                                                                                                                                                                                                            |
| `POST`  | `/api/v1/chronicles/{chronicleId}/memories/{id}/media`      | Authorized multipart media attach (`file`, `chronicle_id`, `memory_id` matching path; 10 MiB limit; validated photo/audio). Requires both `media.write` and `memory.write` scopes/grants plus write authorization on the target memory before upload and during conditional retries. Returns stored metadata (`status=stored`, no transcription).                                                                                    |
| `GET`   | `/api/v1/chronicles/{chronicleId}/memories/{id}/media`      | Streaming private media retrieval (`kind=photo                                                                                                                                                                                                                                                                                                                                                                                       | voice`, `variant=display | thumbnail | original`where applicable) after membership/privacy checks; supports`Range`bytes and exposes`Accept-Ranges`/`Content-Range`. |
| `POST`  | `/api/v1/chronicles/{chronicleId}/memories/{id}/transcript` | Optional transcript submission: `text` (required ≤50000), `mediaContentHash` (required SHA-256 of the memory's current audio media; `sourceMediaHash` accepted alias), optional `mediaVersion` (current memory ETag or media hash), `memoryId` (must match path), `language`, `durationSeconds`, `source`. Rejects missing/wrong/stale source media and cross-resource payloads; records provenance without automatic transcription. |

## Idempotency, bounds and audit

- Responses use explicit allowlisted DTOs for memories, transcripts, chronicles
  and grants; raw Cosmos documents/internal fields such as `_etag` are never
  exposed in JSON (concurrency version is returned only as the `ETag` header).
- Search/list pushes visibility, text/tag/date filters, ordering and
  `offset`/`limit` into partition-aware bounded store queries instead of
  materializing a whole chronicle before paging. `count` uses the same filter
  conditions; response items use DTOs.
- Mutations accept `Idempotency-Key` (`A-Za-z0-9._:-`, max 128 chars) scoped to
  the principal and verified client. Replays first re-authorize the live grant,
  membership and resource (privacy/deleted/role state), bind the stored
  operation/resource type/version and return the correct memory, transcript or
  media result. Reusing a key with a different request returns `409`. Pending
  concurrent replay returns `409`; stale pending records use fenced lease
  ownership for exclusive takeover, and conditional completion/cancellation
  prevents stale workers overwriting a newer claim. Mutations that commit
  before journal completion or audit persistence failing leave durable commit
  evidence per request on the committed resource so retry recovers the
  committed representation/audit even after later keyed mutations, without
  duplicate writes or misleading conflicts. Deterministic memory IDs include
  the verified OAuth client identity consistently with idempotency journal
  scoping; failed media cleanup is deferred rather than deleting shared
  content-addressed blobs across instances.
- Requests may include `X-Request-Id` (safe identifier pattern); every response
  echoes a validated/generated `X-Request-Id`.
- Per-principal/client rate limiting uses CAS-protected counters in the
  Cosmos/in-memory `rateLimits` container (compatible with scale-to-zero and no
  paid service) and returns `429` with `Retry-After`. Request bodies and query
  parameters are bounded; malformed/unknown fields return `400`/`422`.
- Every authenticated operation appends an `auditEvents` record containing
  actor, integration client, operation, resource IDs, household/chronicle,
  result/status, request ID and timestamp. Audit records never include access
  tokens, credentials or private memory text. Mutation success is not reported
  if durable audit persistence fails; a durable mutation keeps its completed
  idempotency record so retry replays safely and records the audit.
- There are no delete, admin, membership, grant-creation-from-API or inference
  endpoints. External AI providers bill contributors directly.

## Example (synthetic)

```sh
curl -X POST "$BFF_URL/api/v1/chronicles/$CHRONICLE_ID/memories" \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: synthetic-example-1" \
  -d '{"text":"Synthetic memory","date":"2026-01-15","tags":["synthetic"]}'
```

OpenAPI is served at `GET /api/openapi.json`; generated TS types live in
`libs/ts-lib-api-types/src/generated.ts` and synthetic request examples live in
`bruno/bff/v1/`.
