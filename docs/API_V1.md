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
scope and the user must have an active, unexpired, unrevoked chronicle-scoped
grant containing that scope and live household membership.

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

| Method  | Path                                                        | Notes                                                                                                                                                                                    |
| ------- | ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET`   | `/api/v1/chronicles`                                        | Chronicles with an active `memory.read` grant and live membership.                                                                                                                       |
| `GET`   | `/api/v1/chronicles/{chronicleId}/memories`                 | Search/list with `q` (text), `tag`, `from`/`to` (`YYYY-MM-DD`), `limit` (1–100, default 20), `offset` (≤100000). Returns `{items, limit, offset, hasMore, total}`.                       |
| `POST`  | `/api/v1/chronicles/{chronicleId}/memories`                 | Create memory: `text` (required, ≤10000), optional `date` (`YYYY-MM-DD`), `topic` (≤100), `milestone` (≤200), `tags` (≤20 unique, each ≤40), `isPrivate` (Owner only).                   |
| `GET`   | `/api/v1/chronicles/{chronicleId}/memories/{id}`            | Visible memory; response includes `ETag`.                                                                                                                                                |
| `PATCH` | `/api/v1/chronicles/{chronicleId}/memories/{id}`            | Requires `If-Match: "<etag>"` (`428` if absent, `412` if stale, `409` on concurrent write conflict). Partial update of the create fields.                                                |
| `POST`  | `/api/v1/chronicles/{chronicleId}/memories/{id}/media`      | Authorized multipart media attach (`file`, `chronicle_id`, `memory_id` matching path; 10 MiB limit; validated photo/audio). Returns stored metadata (`status=stored`, no transcription). |
| `GET`   | `/api/v1/chronicles/{chronicleId}/memories/{id}/media`      | Streaming private media retrieval (`kind=photo                                                                                                                                           | voice`, `variant=display | thumbnail | original` where applicable) after membership/privacy checks. |
| `POST`  | `/api/v1/chronicles/{chronicleId}/memories/{id}/transcript` | Optional transcript submission: `text` (required ≤50000), optional `language`, `durationSeconds`, `source`. Content-deterministic deduplication.                                         |

## Idempotency, bounds and audit

- Mutations accept `Idempotency-Key` (`A-Za-z0-9._:-`, max 128 chars). Replays
  return the original result without repeating the mutation; reusing a key with
  a different request returns `409`. Pending concurrent replay returns `409`.
- Requests may include `X-Request-Id` (safe identifier pattern); every response
  echoes a validated/generated `X-Request-Id`.
- Per-principal rate limiting returns `429` with `Retry-After`; request bodies
  and query parameters are bounded; malformed/unknown fields return `400`/`422`.
- Every authenticated operation appends an `auditEvents` record containing
  actor, integration client, operation, resource IDs, household/chronicle,
  result/status, request ID and timestamp. Audit records never include access
  tokens, credentials or private memory text. Mutation success is not reported
  if durable audit persistence fails.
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
