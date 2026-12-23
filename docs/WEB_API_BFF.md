# Web API (BFF)

The web backend-for-frontend is the .NET 10 Azure Functions isolated-worker app
in `bffs/web-bff`. Its REPR-style HTTP Functions preserve the existing CRUD
routes, Cosmos document shape, and OpenAPI contract.

## Entities and endpoints

The BFF registers collection and item routes for:

`households`, `chronicles`, `contributors`, `invites`, `prompts`, `memories`,
`transcripts`, `flags`, and `alias-history`.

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

`GET /api/memories` also accepts `householdId` to return memories across
all chronicles in that household in one request, with optional `limit`,
`offset`, and `since` (ISO date/timestamp) parameters for recent-activity
pagination. `OPTIONS` is supported for CORS. Deleted records are excluded
unless `includeDeleted=true`. The implementation uses Cosmos DB through
`bffs/web-bff/Services/CosmosEntityStore.cs`. Responses are raw Cosmos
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
- The app uses the .NET isolated worker and requires the .NET 10 SDK plus Azure
  Functions Core Tools v4. Copy `local.settings.json.template` to the ignored
  `local.settings.json` for local Cosmos emulator settings.
- Start the web/SWA proxy after the BFF is responding:
  `pnpm dev:web`.
- Start Cosmos emulator, Azurite, BFF, and web together:
  `pnpm dev:all`.

## Authentication, authorization, and CORS

- Product HTTP endpoints require an authenticated Easy Auth / Static Web Apps
  principal carried by the platform-issued `x-ms-client-principal` header.
  The raw principal-id header fallback is not accepted, malformed headers are
  rejected, and API endpoints require a domain role. Only public
  health/validation endpoints (`/health`, `/ready`, OpenAPI, and CORS
  preflight `OPTIONS`) are reachable without one. Hosting must terminate Easy
  Auth / SWA authentication at the trusted edge before forwarding these
  headers to the API or BFF.
- Memory reads enforce role/privacy visibility: Full Contributors see only
  their own memories, Observers see non-private memories, and Owners see all
  except memories marked private by another Owner/Admin. Only Owners may set
  `isPrivate` on memory create/update.
- Roles are derived server-side from verified role claims and, when present,
  the household contributor membership document. Owners manage households,
  chronicles, contributors, invites, and flags; Owners and Full Contributors
  can write memories, prompts, transcripts, and alias history; Observers are
  read-only. Principals without a domain role are rejected. Household/chronicle
  scope claims further restrict access to matching resources when present; the
  BFF also resolves contributor membership within the target household and
  never searches across households to infer a role.
- The API proxy validates the principal before forwarding requests and
  propagates the normalized principal headers to the BFF/functions. Memory,
  prompt, upload, and invite-claim endpoints enforce the same role rules.
- CORS uses an explicit allowlist from `CORS_ALLOWED_ORIGINS` (comma-separated
  origins, usually the Static Web App URL plus local development ports).
  Wildcards are rejected. The API fails preflight/requests from origins outside
  the allowlist; the BFF mirrors the same configured allowlist when writing
  CORS response headers.
- Local development can use the origins in `.env.example`; production
  deployments must set `CORS_ALLOWED_ORIGINS` explicitly.
