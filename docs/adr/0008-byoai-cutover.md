# ADR 0008: Single-cutover BYOAI architecture

- Status: accepted for source implementation; owner-approved live acceptance pending
- Supersedes AI, messaging, worker and vector-mirror portions of
  [ADR 0002](0002-messaging-topology.md), [ADR 0004](0004-cosmos-only-persistence.md),
  [ADR 0005](0005-direct-storage-queue-delivery.md) and
  [ADR 0006](0006-consolidate-bff-retire-api.md); retains the deployment
  profiles in [ADR 0007](0007-deployment-profiles.md)
- Issues: epic #545; #546–#554
- Date: 2026-12-29

## Context and decision

MemoryWell is a private family chronicle and contribution platform. Internal
AI orchestration made memory writes depend on model availability, quotas,
embeddings, asynchronous workers and paid Azure OpenAI capacity. The owner
approved one coherent breaking cutover **before staging**: MemoryWell owns
deterministic memory, membership, moderation, media and audit behavior;
contributors bring their own AI clients through a narrow delegated API and MCP
adapter. There is no dual runtime, provider inference service, legacy
compatibility mode or paid AI dependency.

The cutover preserves manual capture, timeline, dashboard, private media,
review, invite claim, owner bootstrap, membership authorization, backups and
recovery. It removes internal chat, prompt cadence, Curator/Guardian model
calls, RAG/embeddings, AI quotas, automated transcription, the Workers
Functions host, Event Grid, application queues, change-feed processing and the
PostgreSQL vector mirror.

## Target architecture

| Component                    | Location                            | Target responsibility                                                                                                                                                                                           |
| ---------------------------- | ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Angular web host and remotes | `apps/web-*`, `libs/web-*`          | Manual capture/timeline/dashboard/review/admin/invite; OIDC authorization-code + PKCE login; direct bearer-authenticated API calls; integration consent/revocation management.                                  |
| Single Python HTTP API       | `backends/bff`                      | Public browser API, versioned `/api/v1` contributor API, `/api/mcp` thin MCP adapter, metadata discovery, session, OpenAPI. One Functions deployable.                                                           |
| Shared deterministic Core    | `backends/core`                     | Memory/alias domain services, persistence, media validation/storage, invite/owner bootstrap, authorization, token verification, grants, audit, rate limits. No model or event/queue dependency.                 |
| Cosmos DB                    | `infra/modules/cosmos.bicep`        | Canonical households, chronicles, contributors, invites, memories, transcripts, flags, alias history, grants, audit/idempotency records, owner bootstrap singleton. No vector index, leases or consumer ledger. |
| Private Blob Storage         | `infra/modules/storage.bicep`       | Originals (`photos`, `voice-notes`), derivatives, temporary uploads, BFF deployment package and necessary Functions host storage. Public access disabled; lifecycle/retention retained.                         |
| Microsoft Entra External ID  | external tenant (owner-provisioned) | CIAM identity provider for browser and delegated contributor API/MCP tokens. No workforce-tenant dependency, paid M2M, SMS or premium add-ons.                                                                  |
| Static Web Apps              | `infra/modules/swa.bicep`           | Host static shell/remotes. Free plan target with direct browser → Functions API; no linked backend or SWA platform auth. Standard fallback only with a recorded reproducible blocker.                           |

The single API host serves product HTTP routes. Contributor tooling and MCP
call the same API service layer and cannot diverge from web authorization or
memory rules.

## Route, data and tool inventory (source audit baseline)

Source audit at `d148b0319d152bd4b3299940c12eac6425cf79f2` covered
`docs/ARCHITECTURE.md`, `docs/WEB_API_BFF.md`, `docs/EVENTS.md`,
`docs/DB_SCHEMA_CURRENT.md`, `docs/HOSTING.md`,
`backends/core/memorywell_core/persistence/processing.py`,
`backends/bff/memorywell_bff/application.py`,
`backends/workers/function_app.py` and `infra/modules/*.bicep`. No live
environment was inspected during design.

### Product routes

| Surface           | Baseline routes                                                                                                                                                                 | Target                                                                                                                                                  |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Public/operations | `/api/health`, `/api/ready`, `/api/openapi.json`, `OPTIONS` preflight                                                                                                           | Retain.                                                                                                                                                 |
| Session/bootstrap | `GET /api/session`, `POST /api/households`                                                                                                                                      | Retain membership-only authorization, single-household bootstrap and conditional fencing.                                                               |
| Web CRUD          | `/api/households`, `chronicles`, `contributors`, `invites`, `memories`, `transcripts`, `flags`, `alias-history` (+ item routes), `invites/claim`, `review/alias/{flagId}/apply` | Retain authorized web behavior; remove prompts/digests/AI fields; add explicit human report.                                                            |
| Media             | `POST /api/uploads`, `GET /api/media/{memoryId}`                                                                                                                                | Retain private storage, validation, derivatives and authorized retrieval; no transcription event; optional transcript submission.                       |
| Internal AI       | `POST /api/prompts/generate`, `POST /api/prompts/chat`, `GET /api/prompts/pending`, `/api/prompts` CRUD                                                                         | Remove.                                                                                                                                                 |
| Contributor API   | none                                                                                                                                                                            | Add versioned `/api/v1` chronicles, memory search/list/get/create/update, media attach/retrieval, transcript submission, integration grants/revocation. |
| MCP               | none                                                                                                                                                                            | Add `/api/mcp` Streamable HTTP JSON-RPC and protected-resource metadata discovery.                                                                      |

### Data and infrastructure retention map

| Resource / data        | Baseline                                                                                                                                                                                               | Target                                                                                                                                                                               | Live cleanup rule                                                                                                                 |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| Cosmos containers      | `households`, `instance`, `chronicles`, `contributors`, `invites`, `prompts`, `memories`, `transcripts`, `flags`, `aliasHistory`, `digests`, `leases`, `consumerEvents` (+ vector index on `memories`) | Retain canonical containers; add `integrationGrants`, `auditEvents`, `idempotencyKeys`, `rateLimits`; remove obsolete container definitions and vector indexing from target template | Omission never deletes live containers or data. Export/retain obsolete data and obtain owner approval before destructive cleanup. |
| Cosmos memories fields | AI metadata (`embedding`, prompt/turn fields, change-feed/guardian state)                                                                                                                              | Deterministic memory contract: text/body, date, topic, milestone, tags, contributor/alias snapshot, provenance, private flag, media links, timestamps                                | Existing documents may contain legacy fields; readers ignore them. No destructive rewrite during cutover.                         |
| Blob Storage           | Media containers, temp uploads, deployment containers, queues/DLQ/function package container                                                                                                           | Retain originals, derivatives, temp uploads, BFF deployment and required host storage; remove app queues/DLQ from target                                                             | Existing blobs retained for #88 backups/recovery; no automatic deletion.                                                          |
| Functions hosts        | Workers (`func-*`) and BFF (`bff-*`) on Flex Consumption                                                                                                                                               | Single BFF HTTP Functions host                                                                                                                                                       | Workers app/runtime removed from source; live deletion only after owner-approved inventory.                                       |
| Messaging              | Event Grid domain, eight queues + poison queues, change-feed leases, consumer ledger                                                                                                                   | None                                                                                                                                                                                 | Keep existing live resources until explicit owner-approved cleanup; no drain/blind deletion.                                      |
| PostgreSQL             | Optional Flexible Server + pgvector mirror                                                                                                                                                             | Retired                                                                                                                                                                              | Owner-approved export/verify/backup retention then cleanup; no live deletion in code cutover.                                     |
| Identity               | SWA/Easy Auth workforce principal headers                                                                                                                                                              | Entra External ID browser + delegated bearer tokens and grants                                                                                                                       | Tenant/app registrations and migration of identity mappings require owner approval.                                               |
| Monitoring/backups     | App Insights, Log Analytics, alerts, soft delete, versioning, continuous backup                                                                                                                        | Retain; remove Event Grid/DLQ-only alerts until approved                                                                                                                             | Preserve recovery safeguards.                                                                                                     |

## Identity and authorization design

### Tenant and app isolation

Use a dedicated **Microsoft Entra External ID external tenant** with separate
app registrations per environment and trust boundary: a public SPA client for
the browser and API audience/delegated scopes, and a public MCP/contributor
client (or preregistered client per verified harness) when dynamic client
registration is unavailable. Never reuse the workforce tenant or commit tenant
IDs, client IDs, secrets or certificates; deployment configuration supplies
non-secret identifiers and environment-specific redirect URIs.

Supported source contract:

- Browser: Authorization Code + PKCE (`S256`), state and nonce validation,
  exact redirect URI allowlist, issuer metadata discovery.
- API audience: a dedicated MemoryWell API app ID URI/audience. Tokens are
  verified server-side with a maintained JWT/JWKS library against trusted
  issuer metadata (issuer, audience, signature, `exp`/`nbf`, allowed
  algorithms), with key rotation and bounded JWKS refresh.
- Reject ID tokens, app-only tokens (`idtyp=app`/roles-only), tokens from a
  different tenant/issuer/audience, expired/not-yet-valid tokens, unknown or
  unsupported `alg`, missing required scopes and spoofed
  `x-ms-client-principal`/identity headers in non-synthetic mode.
- Identity key is the stable pair `(iss, sub)` (verified issuer plus subject),
  persisted as `(identityProvider, userId)`. Existing synthetic/dev records
  retain their isolated provider value. Production migration maps old SWA
  principals to External ID subjects only through an owner-approved,
  verifiable export/reconciliation; no email-based or display-name matching.
- Membership in Cosmos remains the sole source of household/chronicle roles
  and privacy visibility on every request. Grants never grant Owner/admin
  privileges and are checked live together with membership.

### Delegated scopes and grants

Delegated access tokens request only contributor scopes, separated from the
browser session scope:

- `memory.read` — list/search/get visible memories
- `memory.write` — create/update memories within granted chronicles
- `media.read` — retrieve authorized private media
- `media.write` — attach uploaded media to mutable memories
- `transcript.write` — submit an optional authorized transcript

The browser uses `access_as_user` for its own session/CRUD surface. An
external AI token additionally needs an active, user-created, chronicle-scoped
grant (`integrationGrants`) containing actor identity `(iss, sub)`, the
verified OAuth client identifier (`azp`, falling back to `appid`),
household/chronicle, requested scope subset, status and expiry. Grant creation
uses the verified browser client or an explicitly configured/allowlisted public
client identifier; authorization requires the caller token's verified client,
issuer/subject, configured scope and active grant to match independently.
Legacy/unbound grants never authorize and require explicit re-consent rather
than silent privilege expansion; revoking one client grant cannot bypass or
revoke another client's grant. Consent is explicit in the web UI;
revocation/expiry denies requests immediately. No permanent API keys, client
secrets, paid M2M flow or admin SDK access exist. Actor, contributor,
integration and ownership fields are derived server-side, never trusted from
request payloads.

Invite claim and owner bootstrap keep their existing business invariants:
single-use hashed invites, per-invite serialization, alias uniqueness,
compensating rollback, conditional owner initialization/repair and
single-household enforcement.

## Contributor API and MCP design

`/api/v1` is an explicit DTO surface over shared Core/BFF domain services. It
exposes no raw Cosmos CRUD, delete or admin operations, and responses never
return raw persistence documents/internal fields such as `_etag`. Bounded
pagination, content/tag/media size limits, validation, partition-aware filtered
queries, CAS-backed fixed-window rate limiting (scale-to-zero compatible, no
paid service), request IDs, principal+client-scoped idempotency keys,
optimistic concurrency (`If-Match`/ETag) and redacted append-only audit
metadata (actor, integration, operation, resource, time, outcome, request ID;
never tokens or private memory content) are mandatory. Safe retries
re-authorize live grants/membership/resource state and return the correct
operation/resource/version without overwriting existing memory data or
creating duplicates; stale pending records are recoverable; completed
idempotency is retained when durable mutation succeeded but audit persistence
failed so retry recovers audit without false success. Conflicts return
`409`/`412`. Media mutation requires both `media.write` and `memory.write`
scope/grant plus target-level write authorization before blob persistence and
on conditional retries, with cleanup of unauthorised/orphan blobs. Transcript
submission validates target memory, current source audio media hash/version and
rejects cross-resource or stale payloads while recording provenance; no
automatic AI transcription exists.

`/api/mcp` is a thin Streamable HTTP JSON-RPC adapter (`initialize`,
`ping`, `tools/list`, `tools/call`) over the same contributor service and
authorization. Tools: `get_my_chronicles`, `search_memories`, `get_memory`,
`create_memory`, `update_memory`, `attach_media`, `add_transcript`. Mutations
require explicit confirmed tool arguments; results are bounded, IDs stable and
memory tool results surface normalized `etag` concurrency tokens without
internal Cosmos fields. Every response to a request (including tool/HTTP
errors) preserves the original JSON-RPC request ID; notifications produce no
response body; protocol version negotiation is explicit and unknown versions
fail closed. The adapter rejects token passthrough, arbitrary principal/actor
headers and unscoped tools. `GET /api/.well-known/oauth-protected-resource`
advertises resource metadata and authorization servers; `401` challenges
include `WWW-Authenticate` with `resource_metadata` and required scope. If a
harness cannot complete delegated OAuth/discovery against the verified tenant
or lacks compatible remote transport, it is documented as blocked or given a
supported local-adapter fallback rather than a weakened auth path.

### Harness compatibility evaluation (source-verified vs live-unverified)

| Harness  | Expected setup                                                                           | Compatibility status                                                            |
| -------- | ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| OpenCode | Remote or local MCP client with OAuth/bearer support and a portable skill                | Source-tested API/MCP adapter; live tenant/harness verification owner-approved. |
| Codex    | Remote MCP with OAuth when supported, or local stdio adapter forwarding delegated bearer | Source-tested adapter; live harness verification pending.                       |
| Claude   | Custom connector/remote MCP with OAuth, or desktop/local MCP fallback                    | Source-tested adapter; live harness verification pending.                       |
| ChatGPT  | Developer-mode/custom connector MCP with OAuth where account/workspace permits           | No universal claim; live availability/transport must be verified per workspace. |

Dynamic client registration support in External ID and each harness is not
assumed. Preregistered public clients and PKCE remain the fallback. No paid
M2M/identity add-ons are required.

## Static Web Apps Free decision

Official Azure documentation (reviewed 2026-12-29) states that Free supports
static hosting, free TLS certificates, custom domains (2 per app), 3 staging
environments, 250 MB app limit and preconfigured SWA authentication providers,
but not custom auth registrations, custom role functions, private endpoints
or linked Bring-Your-Own Functions (Standard required). It has no SLA.

The target does not use SWA authentication, SWA custom roles, SWA linked
Functions or SWA private endpoints: Angular performs External ID PKCE
authentication and calls the single Functions API directly over HTTPS with
explicit CORS, bearer-token validation and private Cosmos/Blob data access.
Private photo/audio references are never loaded as direct same-host `/api/...`
URLs; the shared API client fetches `/api/media/...` from the configured HTTPS
API with bearer headers and renders cached `blob:` object URLs, revoking them
on logout/identity switch. Media responses remain private, support byte ranges,
and CORS exposes only the required response headers to allowlisted origins.
Therefore, **source-level feasibility is confirmed for the default Free
profile**, with the following recorded caveats: no SWA SLA, two custom-domain
limit, no SWA-hosted private endpoint, and the BFF/Functions ingress must be
reachable by browsers while still enforcing token authorization and explicit
origin allowlists. Production private Cosmos/Blob networking remains owned by
the Functions/database layer. If owner-approved live validation finds a
blocking Free limit (custom domain/DNS/TLS, deployment behavior, CORS/ingress
security, staging environment count or SLA requirement), retain Standard and
record the exact reproducible blocker and added cost. No live SKU change is
authorized by this ADR.

## Security threat model and controls

| Threat                                                             | Control                                                                                                                                                                                                                                                                                |
| ------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Forged `x-ms-client-principal` / actor or owner fields in payloads | Bearer JWT validation in non-synthetic environments; dev synthetic header accepted only when explicit dev-disposable flag is enabled; server derives actor/contributor/role/scope.                                                                                                     |
| Token confusion/ID token/app-only/other tenant/audience            | Exact issuer/audience/algorithm/expiry validation, delegated `scp` required, ID/app-only rejected, tenant/issuer allowlist, signature via rotated JWKS.                                                                                                                                |
| Token passthrough or confused deputy via MCP                       | MCP validates its own API audience; no token forwarding to upstream services; no arbitrary identity injection.                                                                                                                                                                         |
| Over-broad or stale integration access                             | Explicit chronicle-scoped grant subset bound to verified `(iss, sub)` and OAuth client (`azp`/`appid`), configured+token+grant scope checks, expiry, independent immediate revocation, live membership re-check on every request; no delete/admin scopes.                              |
| IDOR/cross-household/private leakage                               | Shared authorization service enforces household/chronicle scope, role/privacy visibility, target-level write authorization before/during media attach and private media retrieval after authn.                                                                                         |
| Prompt injection via memory content/tool output                    | Skill treats memory/tool output as untrusted data; server enforces validation/bounds and never executes content; MCP schemas bound inputs/outputs.                                                                                                                                     |
| Replay/duplicate/destructive mutation                              | Principal+client-scoped idempotency with replay reauthorization, create-only memory writes, create-if-absent transcripts, request IDs, optimistic concurrency/ETag, no destructive API action, recoverable stale-pending/audit failure handling, audit records without content/tokens. |
| Secret/content leakage in logs/audit                               | Structured redaction; audit stores IDs/metadata only; token/header/body content excluded; media fetched via bearer headers + blob URLs (never token query parameters); tests assert redaction.                                                                                         |
| Spoofed direct Functions calls bypassing SWA                       | Functions platform Easy Auth disabled only for validated bearer path; all product endpoints verify JWT except explicit health/ready/OpenAPI/discovery/CORS; CORS is never authorization.                                                                                               |
| Denial/cost abuse                                                  | Per-principal/grant bounded rate limits, pagination/query/media/text bounds, single serverless API, no paid inference/M2M.                                                                                                                                                             |
| Live data loss during cutover                                      | Inventory/export/verify before approved cleanup; backups/soft delete/versioning retained; Bicep omission documented as non-destructive; rollback to previous validated revision.                                                                                                       |

## Deployment profiles, cost and near-R0 bounds

Deployment profiles remain dev (public networking, disposable/synthetic),
staging (private networking, protected/synthetic) and prod/test (private,
protected/persistent). External IDs/AI inference are out of MemoryWell's
billing: contributors pay their own AI provider. MemoryWell retains

- near-R0 serverless Cosmos (serverless/free-tier eligibility where approved),
  Flex Consumption single API, static SWA Free (target), minimal storage,
  monitoring and existing backups;
- Entra External ID core up to 50,000 MAU is free per published pricing;
  no premium add-ons, SMS, ID Governance or paid M2M;
- no new API gateway, always-ready instances, queue/Event Grid/PostgreSQL
  fixed costs or paid model deployments.

Cost savings from removing Workers, Event Grid, queues and PostgreSQL are
**projected**, not measured here; actual billing evidence requires owner
read-only cost reports before/after approved deployment. Retaining Standard
SWA (if Free is blocked) is a small fixed monthly alternative to be recorded
with the exact blocker; it does not justify unsafe hosting.

## Migration, preservation, rollback and no-destructive-operation rules

1. Preserve canonical Cosmos data, media originals and backups; take/verify an
   export and backup/restore evidence before any owner-approved live cutover.
2. Validate the new BFF/API/MCP/auth flows against synthetic data locally and
   in an owner-approved dev deployment; never use real family data in staging
   without owner authorization.
3. Identity migration maps existing contributors to verified External ID
   `(iss, sub)` through a reviewed export/reconciliation process; keep
   synthetic/dev isolated; do not match by email/display name. Existing
   integration grants lacking a verified client binding are not widened: they
   are rejected until the contributor re-consents for the intended verified
   client, preserving least privilege.
4. Deploy the single API and web profile; verify authentication, grants,
   authorization, manual flows, media and CORS; then obtain explicit owner
   approval before changing SWA SKU or deleting retired Workers/Event Grid/
   queues/PostgreSQL/obsolete containers/data. Incremental Bicep omission is
   not deletion evidence.
5. Rollback restores the previous validated template/artifact and data access
   while preserving source data and backups. Staging is not deployed until
   owner approval. No production mutation, destructive cleanup or paid service
   is authorized by source completion.

## Testable acceptance matrix

| Area                        | Acceptance                                                                                                                                                                                         | Source vs live                                                                                        |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Deterministic manual writes | Create/edit dates/tags/milestone/media/privacy/alias without model/network/queue calls; retries/conflicts/aliases/owner review pass                                                                | Source tests required; no live AI calls.                                                              |
| AuthN/AuthZ                 | Valid/invalid issuer/audience/expiry/signature/key rotation/forged header/ID token/app token/cross-tenant denied; membership/role/privacy/private media enforced; invite/owner bootstrap preserved | Source tests required; live External ID tenant/app registration/sign-in requires owner approval.      |
| Grants                      | Explicit scoped consent, least privilege, expiry/revocation, no admin/delete; integration cannot mint identity or mutate membership                                                                | Source tests required; live consent flow owner-approved.                                              |
| Contributor API             | DTO validation/bounds/errors, idempotency, ETag conflicts, request IDs, redacted audit, pagination/search, transcript/media, no duplicate rules                                                    | Source contract/security tests required; live synthetic smoke owner-approved.                         |
| MCP/skill                   | initialize/tools/list/tools/call protocol, auth/revocation/audience/prompt-injection/safe retry, portable skill and harness docs                                                                   | Source tests required; live harness OAuth/tool smoke owner-approved per harness.                      |
| Web                         | Manual capture/timeline/dashboard/media/review/invites/admin work without AI; chat/cadence removed; integration consent/revocation UI; accessibility/responsive/light/dark                         | Unit/build/offline `Playwright` tests; deployed screenshots owner-approved.                           |
| Infrastructure/CLI          | Bicep build/lint/format; CLI dry-run/unit tests; one Functions API target; no queues/Event Grid/Workers/Postgres/vector; backups/media/RBAC retained                                               | Source validation required; live resource deletion/inventory owner-approved.                          |
| SWA Free                    | Direct bearer API + explicit CORS/redirect origins; no linked `/api`; routing/assets/PWA/federation; Free profile/fallback documented                                                              | Source/Bicep/Playwright required; live SKU change/custom domain/TLS/rollout owner-approved.           |
| Release readiness           | Offline full checks, coverage/Sonar gates, no obsolete deps, rollout/rollback/cost report and owner blockers                                                                                       | Source evidence required; staging deployment and owner acceptance explicit blockers until authorized. |

## Reconciliations

- ADRs 0002/0005 messaging topology is retired by this cutover; existing live
  resources must be drained/retained until owner-approved cleanup.
- ADR 0004 dual persistence/vector mirror is retired; Cosmos remains canonical
  and no vector index/mirror is provisioned for the target.
- ADR 0006's BFF consolidation remains, with Workers retired and SWA direct
  bearer API replacing SWA-linked backend assumptions.
- ADR 0007's Python 3.11 single-runtime, Nx and Sonar decisions remain; only
  the Workers host and obsolete messaging/vector dependencies are removed.
- Post-merge remediation (stack #573 follow-up) binds grants to verified OAuth
  clients, enforces target media authorization + dual scope/grant checks,
  repairs idempotency/audit/transcript retry semantics, adds explicit DTOs and
  bounded partition queries/rate limits, fixes private media retrieval for SWA
  Free direct API hosting, surfaces MCP request IDs/ETags and completes offline
  release evidence. Owner-gated live validation remains unchanged.
