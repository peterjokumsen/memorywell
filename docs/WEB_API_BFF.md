# Web API (BFF)

The web backend-for-frontend is the Python 3.11 Azure Functions v2 app in
`backends/bff` (`function_app.py` + `memorywell_bff`). It is the authoritative
product HTTP surface: CRUD, invite claim, review, prompt generation, upload metadata/event,
legacy-shape memory compatibility, health and OpenAPI. Its HTTP Functions
preserve the existing CRUD routes, Cosmos document shape, and OpenAPI contract.

## Entities and endpoints

The BFF registers collection and item routes for:

`households`, `chronicles`, `contributors`, `invites`, `prompts`, `memories`,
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
  document without token material. Tokens are single-use, revoked invites and
  expired invites (default expiry 14 days; date-only values expire at the end
  of that UTC day) are rejected, alias validation rejects invalid/conflicting
  aliases, and claims are serialized per invite with compensating rollback on
  write failure. The claim marks the invite `claimed`, creates or updates the
  contributor membership with the invite role and selected display alias (including
  a canonical per-chronicle alias map), writes deterministic alias history per
  household chronicle, emits `invite.claimed` and `alias.updated` domain events,
  and is rate-limited per authenticated principal (10 attempts per minute).
  Rejections never echo or log token values.
- `POST /api/review/alias/{flagId}/apply` — owner-only composite alias
  application: updates the contributor alias, writes deterministic alias
  history, and marks the alias flag approved with server-side rollback and
  per-target serialization so failures cannot leave partial state.

Additional consolidated BFF routes:

- `POST /api/prompts/generate` — prompt generation over shared Core
  `PromptContextService` / `Prompter`, preserving the legacy snake_case
  request, `{"question": ...}` response, 422 validation, 429 AI quota
  (`code=ai_quota_exceeded`), 503 unconfigured/unavailable AI model
  (`code=ai_unavailable`), write-role authorization, household/chronicle scope
  and cancellation. Malformed JSON returns `400`. Memory creation fails closed
  (`503`) if the shared `IMemoryWriter` is not configured rather than writing
  directly to storage.
- `POST /api/prompts/chat` — authenticated Prompter chat contract used by
  `apps/web-chat`: accepts `{ chronicleId, contributorId, message, persona?, promptId? }`,
  resolves the verified session membership for the chronicle's household and
  rejects unauthenticated/observer/cross-household/identity-mismatch callers.
  The server derives the canonical contributor id and chronicle alias (with
  optional contributor persona), atomically claims the displayed pending/delivered
  prompt when supplied (or latest respondable prompt for legacy clients), saves
  the message through the shared memory pipeline, finalizes that prompt with
  `responded`/`respondedAt`/`responseMemoryId`, persists an idempotent delivered
  follow-up prompt linked to the actual parent prompt and returns
  `{ reply, savedMemoryId, followupPromptId }` so the next turn can explicitly
  associate with that follow-up. Concurrent responses cannot overwrite an active
  or completed response association (`409` conflict/busy); retrying the same
  prompt response returns the existing saved memory/follow-up without
  duplication. Prompt-response memory IDs are deterministic and existing stored
  memory is reused on retries after interruption, so retries do not overwrite
  concurrent memory edits or duplicate processing.
  Missing session or chronicle context is rejected rather than falling back to
  `default`/`anonymous` identifiers. Quota or unconfigured model calls never
  bypass AI limits: the memory is still persisted and a deterministic follow-up
  reply is returned.
- `GET /api/prompts/pending?chronicleId=...&contributorId=...` — authenticated
  prompt delivery endpoint for the active membership; returns
  `{ "prompt": <prompt record or null> }` and marks the latest pending prompt
  `delivered`.
- `POST /api/uploads` — authenticated multipart media upload. Requests are
  bounded to 10 MiB (`413`), validated for allowed audio/photo content types,
  magic bytes/image decoding, safe filename, memory id and canonical contributor
  membership (`422`/`403`), persisted privately to `voice-notes` or `photos`
  with deterministic content-hash names and photo derivatives in
  `media-derived`, and linked to an existing live memory document
  (`photoUrl`/`photoMedia` or `hasAudio`/`audioUrl`/`audioMedia`). Uploads whose
  memory is missing/deleted return `404`, and link mutation conflicts return
  `409`; success is never reported and voice events are not published unless
  the memory link succeeds. Voice uploads publish deterministic `voice.received`
  (memory id + content hash) and return `status=queued` with `event_id`; photo
  uploads return `status=stored` with `kind`, `content_hash`, `container`,
  `blob_name` and derived variants.
- `GET /api/media/{memoryId}` — authorized streaming retrieval
  (`kind=photo|voice`, `variant=display|thumbnail|original`) after membership
  and memory visibility checks; returns private headers and raw bytes, failing
  closed for unauthenticated/unauthorized/missing media. Public blob/container
  access remains disabled.
- `POST /api/memories/record` and `GET /api/memories/chronicle/{chronicleId}` —
  legacy snake_case memory response compatibility over the same BFF
  authorization, privacy visibility and shared `IMemoryWriter` behavior.
- `GET /api/health` and `GET /api/ready` — operational probes. Liveness
  returns `{ "status": "ok" }`; readiness validates the configured Cosmos
  dependency and returns `503` with `status=unavailable` when not ready. The
  BFF OpenAPI document remains at `GET /api/openapi.json`.

The retired standalone API root routes and proxy routes are mapped in
[`API_CONSOLIDATION.md`](API_CONSOLIDATION.md); no product browser caller used
them and the Container App host is retired by ADR 0006.

`GET /api/memories` also accepts `householdId` to return memories across
all chronicles in that household in one request, with optional `limit`,
`offset`, and `since` (ISO date/timestamp) parameters for recent-activity
pagination. `OPTIONS` is supported for CORS. Deleted records are excluded
unless `includeDeleted=true`. The implementation uses Cosmos DB through
`backends/bff/memorywell_bff/store.py`. Responses are raw Cosmos
documents, so the typed web client (`libs/ts-lib-api-client`) normalises
untyped fields on read, including legacy plain-string contributor
`displayAlias` values to the canonical per-chronicle map.

## OpenAPI and generated types

- The BFF serves its spec at `GET /api/openapi.json`.
- `cd libs/ts-lib-api-types && npm run generate` generates
  `libs/ts-lib-api-types/src/generated.ts` from the running BFF on port `7071`.
- The React app also has a generated client type file:
  `cd apps/web && npm run generate:api-types` reads
  `apps/web/src/api/openapi.json` and writes
  `apps/web/src/api/types.generated.ts`.

Do not edit generated files by hand.

## Local development

- Start the BFF: `pnpm dev:bff` (Functions host on port `7071`).
- The app uses the Python 3.11 Azure Functions v2 programming model
  (`function_app.py` + `memorywell_bff`) and requires the locked `uv`
  workspace environment plus Azure Functions Core Tools v4. Copy
  `local.settings.json.template` to the ignored `local.settings.json` for local
  Cosmos emulator settings. Run the Python host with `pnpm dev:bff` (`uv run --project .. --frozen
--all-packages --group dev func start --port 7071`; Playwright uses the same
  default and sets `FUNCTIONS_WORKER_RUNTIME=python`).
- Start the web/SWA proxy after the BFF is responding:
  `pnpm dev:web`.
- Start Cosmos emulator, Azurite, BFF, and web together:
  `pnpm dev:all`.

## Authentication, authorization, and CORS

- Product HTTP endpoints require an authenticated Easy Auth / Static Web Apps
  principal carried by the platform-issued `x-ms-client-principal` header.
  The raw principal-id header fallback is not accepted, malformed headers are
  rejected. Only public health/validation endpoints (`/health`, `/ready`,
  OpenAPI, and CORS preflight `OPTIONS`) are reachable without an
  authenticated principal. Hosting must terminate Easy Auth / SWA
  authentication at the trusted edge before forwarding these headers to the
  BFF.
- **Membership-only authorization:** the verified edge principal contributes
  only identity (`userId`, display/userDetails, `identityProvider`). Legacy
  role and household/chronicle scope claims are parsed as ignored identity
  data (or rejected/absent) and never grant product access. Domain roles and
  household scope come exclusively from Cosmos `contributors` documents
  matched by stored verified `userId` (plus `identityProvider` when recorded);
  email/contact/userDetails are never used to authorize. Duplicate/ambiguous
  matches fail closed. Legacy contributor documents without `userId` require
  explicit operator repair.
- `GET /api/session` returns `401` when unauthenticated, `503` when Cosmos is
  not configured, or `200` with:
  `{ status, user: { userId, displayName, identityProvider }, memberships:
[{ householdId, contributorId, role }], canInitializeHousehold }`.
  `status` is `ready` when the principal has at least one unambiguous
  membership, `setup_required` when the matching initial-owner bootstrap is
  pending with zero households, otherwise `unassigned`. The client may keep
  the selected household locally, but role/navigation resolve from that
  membership and reset when it disappears; every API request authorizes
  independently against the target household. A stale or revoked membership
  fails closed (`403`).
- **Initial-owner bootstrap:** `infra/modules/cosmos.bicep` defines the
  dedicated `instance` container (`partition key /id`). The singleton
  `instance/owner` document stores `{ id: "owner", identityProvider, userId,
status: pending|initializing|claimed, householdId?, contributorId?,
claimToken?, claimStartedAt?, claimMode?, createdAt?, claimedAt?,
updatedAt? }` and is written by `memwell owner bootstrap/repair` (see
  [`CLI.md`](CLI.md)). Only a matching pending record with zero households
  grants `setup_required`: the BFF then permits only `GET /api/session` and
  `POST /api/households`. That request atomically claims
  `pending -> initializing` with an ETag-conditional replace that records a
  fresh `claimToken`, `claimStartedAt` and `claimMode: "setup"`, creates the
  first household and deterministic founder `Owner` contributor, then marks
  the record `claimed` only if the stored version, claim token, identity and
  `initializing` status still match; the same fences guard rollback to
  `pending`. Completion/rollback clear the claim marker fields. Setup household
  and contributor documents carry operation/version ownership markers; writes
  and cleanup recheck the active claim and only conditionally delete an
  unedited operation-owned document after confirming rollback ownership.
  Ambiguous upsert/replace responses are reconciled by re-reading the singleton
  and documents so committed-but-response-lost completions return success while
  recovered, edited, or uncertain resources are preserved for operator repair.
  Concurrent or stale attempts yield one success and conflicts (`409`) for
  others without overwriting changed identity/version state.
  Strict single-household rule: once any household exists,
  `POST /api/households` returns `409`; there is no persistent instance-wide
  role or additional household creation path.
- **Guarded repair:** `memwell owner repair --household <id> --yes` is the
  documented recovery path when households exist without an active Owner or an
  initialization was interrupted/stale. It uses versioned owner reservations
  (`claimToken`/`claimStartedAt`/ETag), conditional contributor writes with
  snapshot/version revalidation and reconciliation of ambiguous write responses
  before compensation, preserves unrelated memberships/data, never overwrites
  an active Owner, requires explicit `--household`/`--replace` and
  confirmation, and supports `--dry-run` and `--stale-after` (default `2m`).
  Active initialization is refused; stale initialization is inspected and
  reconciled idempotently. `memwell owner status` reports recorded Cosmos state
  (including initialization activity) only; `/api/ready` remains dependency
  readiness and does not assert authenticated owner verification. Declare
  authenticated-owner readiness only after owner-approved signed-in
  verification.
- Memory reads enforce role/privacy visibility: Full Contributors see only
  their own memories, Observers see non-private memories, and Owners see all
  except memories marked private by another Owner/Admin. Only Owners may set
  `isPrivate` on memory create/update. Owners manage households, chronicles,
  contributors, invites, and flags; Owners and Full Contributors can write
  memories, prompts, transcripts, `uploads`, and alias history; Observers are
  read-only. Recipients remain locked to their dedicated view.
- The retired API proxy is no longer part of the request path. BFF memory,
  prompt, upload and invite-claim routes enforce the same membership role,
  household/chronicle scope and privacy rules directly through shared Core
  and BFF authorization services; the duplicate Workers invite HTTP trigger
  is removed. Invite claim persists the invitee's verified `userId` and
  `identityProvider`; the frontend refreshes `GET /api/session` after a
  successful claim, confirms the exact claimed household membership before
  navigation, and retries only the session check (never the invite) while
  pending instead of inferring authority from claims.
- CORS uses an explicit allowlist from `CORS_ALLOWED_ORIGINS` (comma-separated
  origins, usually the Static Web App URL plus local development ports).
  Wildcards are rejected. The API fails preflight/requests from origins outside
  the allowlist; the BFF mirrors the same configured allowlist when writing
  CORS response headers.
- Local development can use the origins in `.env.example`; production
  deployments must set `CORS_ALLOWED_ORIGINS` explicitly.
