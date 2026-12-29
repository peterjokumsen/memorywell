# Web API (BFF)

The web backend-for-frontend is the single Python 3.11 Azure Functions v2 app
in `backends/bff` (`function_app.py` + `memorywell_bff`). It is the authoritative
product HTTP surface: manual web CRUD, invite claim, human review, private media,
session/bootstrap, versioned contributor API (`/api/v1`), thin MCP adapter
(`/api/mcp`), health and OpenAPI. Internal AI prompts/chat/cadence and the
background Workers host were removed by the BYOAI cutover
([ADR 0008](adr/0008-byoai-cutover.md), #547–#552).

## Web entities and endpoints

The BFF registers collection and item routes for:

`households`, `chronicles`, `contributors`, `invites`, `memories`,
`transcripts`, `flags`, and `alias-history`.

It also serves `GET /api/session` as the server-authoritative authenticated
session/membership contract described below.

With the default Functions `/api` route prefix, each entity supports:

- `GET /api/{entity}` — list, with optional `householdId`, `chronicleId`,
  `contributorId`, and `includeDeleted` query filters
- `GET /api/{entity}/{id}` — read an item
- `POST /api/{entity}` — create
- `PUT /api/{entity}/{id}` — replace
- `PATCH /api/{entity}/{id}` — partial update
- `DELETE /api/{entity}/{id}` — soft delete
- `POST /api/invites/claim` — authenticated invite claim. The owner-created
  invite token is issued once as a high-entropy `token` in the invite creation
  response and only its SHA-256 `tokenHash` is persisted; list/item responses
  never expose the plaintext or hash. The claim body is
  `{ "token": "...", "displayAlias": "..." }` (legacy `code` and query `token`
  remain accepted for older clients/proxies) and returns the claimed invite
  document without token material. Tokens are single-use; revoked/expired
  invites (default expiry 14 days; date-only values expire at the end of that
  UTC day) are rejected, alias validation rejects invalid/conflicting aliases,
  and claims are serialized per invite with compensating rollback on write
  failure. The claim marks the invite `claimed`, creates or updates contributor
  membership with the invite role and selected display alias (including a
  canonical per-chronicle alias map), writes deterministic alias history per
  household chronicle, and is rate-limited per authenticated principal (10
  attempts per minute). Rejections never echo or log token values.
- `POST /api/review/alias/{flagId}/apply` — owner-only composite alias
  application: updates the contributor alias, writes deterministic alias
  history, and marks the alias flag approved with server-side rollback and
  per-target serialization so failures cannot leave partial state.
- `POST /api/review/report` — authenticated human report route for contributors
  to flag a memory for owner review without any AI classification model.
- `POST /api/uploads` — authenticated multipart media upload. Requests are
  bounded to 10 MiB (`413`), validated for allowed audio/photo content types,
  magic bytes/image decoding, safe filename, memory id and canonical contributor
  membership (`422`/`403`), persisted privately to `voice-notes` or `photos`
  with deterministic content-hash names and photo derivatives in
  `media-derived`, and linked to an existing live memory document
  (`photoUrl`/`photoMedia` or `hasAudio`/`audioUrl`/`audioMedia`). Uploads whose
  memory is missing/deleted return `404`, and link mutation conflicts return
  `409`; success is never reported unless the memory link succeeds. Voice
  uploads return stored private-blob metadata (no event/transcription queue);
  photo uploads return `status=stored` with `kind`, `content_hash`, `container`,
  `blob_name` and derived variants.
- `GET /api/media/{memoryId}` — authorized streaming retrieval
  (`kind=photo|voice`, `variant=display|thumbnail|original`) after membership
  and memory visibility checks; returns private headers and raw bytes, failing
  closed for unauthenticated/unauthorized/missing media. Public blob/container
  access remains disabled.
- `POST /api/memories/record` and `GET /api/memories/chronicle/{chronicleId}` —
  legacy snake_case memory response compatibility over the same BFF
  authorization, privacy visibility and shared deterministic memory service.
- `GET /api/health`, `GET /api/ready` — operational probes. Liveness returns
  `{ "status": "ok" }`; readiness validates the configured Cosmos dependency
  and returns `503` with `status=unavailable` when not ready. The BFF OpenAPI
  document remains at `GET /api/openapi.json`.

Removed routes: `/api/prompts` CRUD, `POST /api/prompts/generate`,
`POST /api/prompts/chat` and `GET /api/prompts/pending`. Requests to those
paths fail as unsupported; there is no compatibility/dual runtime.

### Contributor API and MCP

- `/api/v1` — delegated contributor integration API for chronicles, bounded
  memory search/list/get/create/update, media attach/retrieval, optional
  transcript submission and integration grants. Media responses are private,
  support byte ranges and CORS exposes `ETag`, `X-Request-Id`, `Retry-After`
  and range headers to configured browser origins only. It requires delegated token
  scopes plus an active chronicle-scoped grant, idempotency keys, If-Match/ETag
  conflicts, rate limiting and redacted append-only audit events. See
  [API_V1.md](API_V1.md) and [AUTH_IDENTITY.md](AUTH_IDENTITY.md).
- `POST /api/mcp` and `GET /api/.well-known/oauth-protected-resource` — thin
  Streamable HTTP JSON-RPC MCP adapter (`initialize`, `ping`, `tools/list`,
  `tools/call`) over the same `/api/v1` service/authorization layer, with
  `confirm: true` required for mutations. See
  [MCP_INTEGRATIONS.md](MCP_INTEGRATIONS.md) and
  [`skills/memorywell-contributor/SKILL.md`](../skills/memorywell-contributor/SKILL.md).

`GET /api/memories` also accepts `householdId` to return memories across all
chronicles in that household in one request, with optional `limit`, `offset`,
and `since` (ISO date/timestamp) parameters for recent-activity pagination.
`OPTIONS` is supported for CORS. Deleted records are excluded unless
`includeDeleted=true`. Responses are raw Cosmos documents, so the typed web
client (`libs/ts-lib-api-client`) normalises untyped fields on read, including
legacy plain-string contributor `displayAlias` values to the canonical
per-chronicle map. Legacy AI/change-feed fields may exist in old documents and
are ignored.

## OpenAPI and generated types

- The BFF serves its spec at `GET /api/openapi.json`.
- `cd libs/ts-lib-api-types && npm run generate` generates
  `libs/ts-lib-api-types/src/generated.ts` from the running BFF on port `7071`.
- Do not edit generated files by hand.

## Local development

- Start the BFF: `pnpm dev:bff` (Functions host on port `7071`).
- The app uses the Python 3.11 Azure Functions v2 programming model
  (`function_app.py` + `memorywell_bff`) and requires the locked `uv`
  workspace environment plus Azure Functions Core Tools v4. Copy
  `backends/bff/local.settings.json.template` to the ignored
  `local.settings.json` for local Cosmos emulator settings. Run the Python host
  with `pnpm dev:bff` (`uv run --project .. --frozen --all-packages --group dev
func start --port 7071`; Playwright uses the same default and sets
  `FUNCTIONS_WORKER_RUNTIME=python`). Local dev uses synthetic auth only when
  `DEPLOYMENT_ENVIRONMENT=dev` and `DEV_SYNTHETIC_USERS_ENABLED=true`.
- Start Cosmos emulator, Azurite (Functions host state), BFF and web together:
  `pnpm dev:all`.

## Authentication, authorization, and CORS

- Product HTTP endpoints require either a verified Bearer access token or, only
  in explicit dev-disposable synthetic mode (`DEPLOYMENT_ENVIRONMENT=dev` and
  `DEV_SYNTHETIC_USERS_ENABLED=true`), a valid synthetic
  `x-ms-client-principal` header for local fixtures/tests. In non-synthetic
  environments spoofed principal/identity headers are rejected; malformed
  headers fail closed. Public probes are limited to `/api/health`,
  `/api/ready`, OpenAPI/discovery and CORS preflight `OPTIONS`. See
  [AUTH_IDENTITY.md](AUTH_IDENTITY.md) for Entra External ID issuer/audience/
  JWKS/tenant validation, browser OIDC PKCE setup and delegated scopes/grants.
- **Membership-only authorization:** the verified principal contributes only
  identity (`userId`, display/userDetails, `identityProvider`). Provider role
  or household claims never grant product access. Domain roles and household
  scope come exclusively from Cosmos `contributors` documents matched by
  stored verified `(identityProvider, userId)`; email/contact/userDetails are
  never used to authorize. Duplicate/ambiguous matches fail closed. Legacy
  contributor documents without `userId` require explicit operator repair.
- `GET /api/session` returns `401` when unauthenticated, `503` when Cosmos is
  not configured, or `200` with:
  `{ status, user: { userId, displayName, identityProvider }, memberships:
[{ householdId, contributorId, role }], canInitializeHousehold }`.
  `status` is `ready` when the principal has at least one unambiguous
  membership, `setup_required` when the matching initial-owner bootstrap is
  pending with zero households, otherwise `unassigned`. A stale or revoked
  membership fails closed (`403`).
- **Initial-owner bootstrap:** `infra/modules/cosmos.bicep` defines the
  dedicated `instance` container (`partition key /id`). The singleton
  `instance/owner` document stores `{ id: "owner", identityProvider, userId,
status: pending|initializing|claimed, householdId?, contributorId?,
claimToken?, claimStartedAt?, claimMode?, createdAt?, claimedAt?,
updatedAt? }` and is written by `memwell owner bootstrap/repair` (see
  [`CLI.md`](CLI.md)). Only a matching pending record with zero households
  grants `setup_required`: the BFF then permits only `GET /api/session` and
  `POST /api/households`. That request atomically claims
  `pending -> initializing` with an ETag-conditional replace recording a fresh
  `claimToken`, `claimStartedAt` and `claimMode: "setup"`, creates the first
  household and deterministic founder `Owner` contributor, then marks the
  record `claimed` only if the stored version, claim token, identity and
  `initializing` status still match; the same fences guard rollback to
  `pending`. Concurrent/stale attempts yield one success and `409` conflicts.
  Strict single-household rule: once any household exists, `POST /api/households`
  returns `409`.
- **Guarded repair:** `memwell owner repair --household <id> --yes` is the
  documented recovery path when households exist without an active Owner or an
  initialization was interrupted/stale. It uses versioned owner reservations
  and conditional contributor writes with reconciliation before compensation,
  preserves unrelated memberships/data, never overwrites an active Owner,
  requires explicit `--household`/`--replace` and confirmation, and supports
  `--dry-run` and `--stale-after` (default `2m`). Active initialization is
  refused; stale initialization is inspected/reconciled idempotently.
  `memwell owner status` reports recorded Cosmos state only; `/api/ready`
  remains dependency readiness and does not assert authenticated owner
  verification.
- Memory reads enforce role/privacy visibility: Full Contributors see only
  their own memories, Observers see non-private memories, and Owners see all
  except memories marked private by another Owner/Admin. Only Owners may set
  `isPrivate` on memory create/update. Owners manage households, chronicles,
  contributors, invites, flags and alias-application review; Owners and Full
  Contributors can write memories, transcripts, uploads and alias history;
  Observers are read-only. Recipients remain locked to their dedicated view.
- Contributor API/MCP calls additionally require delegated token scopes and
  live chronicle-scoped grants; see [API_V1.md](API_V1.md). Grants never grant
  Owner/admin/delete capabilities and revocation/expiry denies immediately.
- CORS uses an explicit allowlist from `CORS_ALLOWED_ORIGINS` (comma-separated
  origins, usually the Static Web App URL plus local development origins); the
  browser calls the BFF directly at its configured API origin, not through a
  Static Web App linked `/api` proxy.
  Wildcards are rejected. The API fails preflight/requests from origins outside
  the allowlist; the BFF mirrors the same configured allowlist when writing
  CORS response headers. CORS is never authorization.
- Local development can use the origins in `.env.example`; deployed
  environments must set `CORS_ALLOWED_ORIGINS` explicitly to the SWA URL.
