# API consolidation and retirement inventory (#366)

> **BYOAI supersession (#545/#552):** the later source cutover retired the
> background Workers host, Event Grid/queues, Cosmos prompts/digests/leases/
> consumerEvents, PostgreSQL/pgvector and internal prompt/chat endpoints. This
> document remains the historical #366 consolidation/security inventory; see
> [ADR 0008](adr/0008-byoai-cutover.md) and [ARCHITECTURE.md](ARCHITECTURE.md)
> for current runtime guidance.

> Historical decision record (completed under #366). Runtime was later migrated
> from .NET to Python 3.11 by #487–#493 (ADR 0007); this file preserves the
> API-consolidation mapping and is not current runtime/tooling guidance.

This document records the pre-retirement route, consumer and security
inventory for the standalone ASP.NET Core API (`backends/api`) and maps every
behavior to the consolidated BFF (`backends/bff`) or the background Workers
(`backends/workers`). The standalone API and its Container App hosting are
removed from the current codebase; no live Azure resource deletion, credential
revocation or external-consumer cutover is implied by this source change.

## Baseline and evidence

- Baseline date: 2026-12-23; audited main tree
  `8e8b936003e9d15700c9c30520878a3749ad9472` before implementation.
- In-repo browser traffic uses relative `/api/*` calls through
  `libs/ts-lib-api-client/src/bff-client.ts`; the local shell proxy and linked
  Static Web App already targeted the BFF on port `7071`, not the API.
- `pnpm dev:all` started Cosmos, Azurite, BFF and web; no in-repo command
  depended on the standalone API.
- In-repo consumers found: `backends/api/tests` parity tests, Bruno
  `bruno/api` requests (`/health`, `/ready`, `/prompts`), `memwell validate`
  API probes, docs, and deployment templates/CLI steps. Unknown external or
  mobile consumers cannot be verified from the repository and are explicitly
  flagged below.
- Existing automated baseline: all .NET, Go CLI, API-plugin and CI CLI tests
  passed on the audited main tree before edits. Post-consolidation verification
  is recorded on issue #366 and in the PR validation evidence.

## Security findings and trust boundary

| Finding                                                                                                                                                                                                                  | Severity                                            | Disposition                                                                                                                                                                                                                                                                                                     |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| API Container App had public ingress and authenticated requests solely by parsing unsigned `x-ms-client-principal` headers in `PrincipalAuthenticationMiddleware`; no platform Easy Auth/token check was in front of it. | High (potential spoofing; exploitation unconfirmed) | Contained by removing public API ingress with the Container App/API retirement. Do not deploy the old template.                                                                                                                                                                                                 |
| BFF trusted principal headers without a documented direct-access check.                                                                                                                                                  | Medium                                              | BFF stays behind App Service Easy Auth (`authsettingsV2` `requireAuthentication: true`, unauthenticated returns 401), which overwrites/validates the platform principal before Functions. Direct unauthenticated calls are rejected by Easy Auth. CORS remains an explicit allowlist and is not authentication. |
| Workers exposed a duplicate HTTP invite-claim trigger.                                                                                                                                                                   | Low/duplicate surface                               | Removed from Workers; invite claim is owned by the authenticated BFF route. Workers now expose only timer, Cosmos change-feed and Storage Queue triggers behind their platform boundary.                                                                                                                        |
| Cross-household/chronicle scope claims were not consistently enforced in BFF CRUD paths.                                                                                                                                 | Medium                                              | BFF authorization now rejects missing/out-of-scope household and chronicle targets and tests cover cross-household, cross-chronicle, unauthenticated, roleless, observer and author/privacy cases.                                                                                                              |
| Public API `/health`, `/ready`, `/openapi.json` were unauthenticated.                                                                                                                                                    | Low                                                 | Retired with API; BFF `/api/health` and `/api/ready` are additive probes and OpenAPI remains behind the configured edge auth (validation accepts 200 or 401).                                                                                                                                                   |
| Runtime container image/registry path (GHCR/ACR) and Container Apps environment/subnet.                                                                                                                                  | Cost/operational risk                               | Removed from product templates, CLI provisioning/publish and validation. Existing live ACR/Container App resources are not deleted by ARM omission; live retirement requires owner approval. The former CI workspace image was retired by #379 in favor of native pinned runners; see CI_NATIVE_RUNNERS.md.     |

Least-privilege identities and roles for Cosmos, Storage Queue, Event Grid,
Key Vault and deployment packages are preserved. No shared VNet, subnet,
identity, data, backup, monitoring or CI registry resource is removed from
live state by this change.

## Route and consumer mapping

The old API exposed root-level routes on its own hostname. The consolidated BFF
keeps its existing `/api/*` contract and serves the replacements below. Old
root-level API URLs are not silently advertised as reachable; any external
consumer using them must move to the BFF mapping before live host retirement
(owner approval required).

| Old API route                                                                                                                                                                       | Old method(s)             | In-repo consumers / unknown coverage                                                                    | Replacement / disposition                                                                                                                                                                                                                                                                                                                                                            |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------- | ------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `/health`, `/ready`                                                                                                                                                                 | GET                       | Bruno `bruno/api`, `memwell validate resources` APIProbe, hosting smoke notes                           | BFF `GET /api/health`, `GET /api/ready` (same `{ "status": "ok" }` body). Deployment validation now probes BFF OpenAPI and web.                                                                                                                                                                                                                                                      |
| `/openapi.json`                                                                                                                                                                     | GET                       | API parity test; deployment/docs references                                                             | BFF `GET /api/openapi.json` is authoritative; `libs/ts-lib-api-types` regenerated from it.                                                                                                                                                                                                                                                                                           |
| `/prompts`                                                                                                                                                                          | POST                      | API parity tests; Bruno `prompt.yml`. No in-repo web caller. Unknown external/mobile consumers flagged. | BFF `POST /api/prompts/generate` preserves snake_case request, `{"question": ...}` response, 422 validation, 429 quota `code`/`detail`, write-role authorization, household/chronicle scope and cancellation. Uses shared Core `PromptContextService` and `Prompter`. Intentionally not moved as a root route; owner should confirm no external consumer before live API retirement. |
| `/uploads`                                                                                                                                                                          | POST, multipart           | API parity test; docs `VOICE_PHOTO_PIPELINE.md`                                                         | BFF `POST /api/uploads` preserves `{filename,size,status,event_id}`, writes no blob (metadata-only stub), emits deterministic `voice.received` event via shared Core; write-role authorization. Full private Blob upload/transcription remains #109/#341.                                                                                                                            |
| `/memories`                                                                                                                                                                         | POST                      | API parity tests                                                                                        | BFF canonical `POST /api/memories` uses shared `IMemoryWriter` with role/privacy checks. Legacy snake_case compatibility is available at `POST /api/memories/record` (200 response shape with `alias_at_write_time`, `is_private`, etc.).                                                                                                                                            |
| `/memories/{chronicleId}`                                                                                                                                                           | GET                       | API parity tests                                                                                        | BFF `GET /api/memories?chronicleId=...` (canonical) and legacy-shape compatibility `GET /api/memories/chronicle/{chronicleId}`. Both enforce role/privacy visibility and scope.                                                                                                                                                                                                      |
| `/households`, `/chronicles`, `/contributors`, `/invites`, `/prompts`, `/memories`, `/transcripts`, `/flags`, `/alias-history` collection/item CRUD                                 | GET/POST/PUT/PATCH/DELETE | API proxy parity tests; docs; Bruno had moved to BFF                                                    | Retired proxy routes. Existing BFF `/api/{entity}` collection/item CRUD and `/api/review/alias/{flagId}/apply` remain authoritative with server-owned identity fields, soft delete, invite token hashing/sanitization and atomic alias application.                                                                                                                                  |
| `/invites/claim`                                                                                                                                                                    | POST                      | API proxy test; worker HTTP trigger test                                                                | BFF `POST /api/invites/claim` (single owner). Preserves token/`code`/query compatibility, authenticated principal requirement, single-use/expiry/revocation, alias validation, atomic claim, event emission and rate-limit retry-after. Workers trigger `http_invite_claim` removed.                                                                                                 |
| Worker `http_invite_claim` HTTP trigger                                                                                                                                             | POST                      | Worker invite tests                                                                                     | Removed duplicate HTTP surface; BFF owns HTTP invite claim.                                                                                                                                                                                                                                                                                                                          |
| `timer_cadence`                                                                                                                                                                     | Timer                     | Timer/queue tests                                                                                       | Retained unchanged in Workers.                                                                                                                                                                                                                                                                                                                                                       |
| `cosmos_changefeed`                                                                                                                                                                 | Cosmos change feed        | Change-feed tests                                                                                       | Retained unchanged in Workers.                                                                                                                                                                                                                                                                                                                                                       |
| `queue_cadence`, `queue_transcription`, `queue_memory_writer`, `queue_memory_digest`, `queue_guardian_review`, `queue_owner_review`, `queue_alias_requested`, `queue_alias_updated` | Storage Queue triggers    | Queue/handler/idempotency tests                                                                         | Retained unchanged in Workers, including queue names, poison handling, retries, quotas and event types.                                                                                                                                                                                                                                                                              |

## Compatibility and staged cutover / rollback

1. **Source compatibility (this change):** BFF owns browser HTTP/OpenAPI and
   the equivalent prompt/upload/memory/health endpoints; Workers keep event,
   queue, timer and change-feed responsibilities; Core remains the shared
   business-logic library. Generated TypeScript types are regenerated from BFF
   OpenAPI. No live Azure deployment or deletion is performed.
2. **Fresh environment:** provision foundation, databases, Event Grid,
   Functions (background Workers + BFF + Static Web App) and publish workers,
   BFF and web. No Docker build, GHCR/ACR runtime token or Container App is
   needed.
3. **Existing environment:** applying the updated Functions template updates
   the existing `func-*`, `bff-*`, `identity-*`, storage/Cosmos/network and SWA
   resources by name; ARM omission of the Container App, managed environment,
   subnet and ACR does not delete live resources. Keep the existing Container
   App untouched during a compatibility window if any owner-confirmed external
   consumer depends on legacy root routes.
4. **Live cutover gate:** owner-approved staging smoke (auth 401/403/positive
   role paths, cold starts, latency, event queue recovery, invite/review
   semantics, health) and confirmation of external consumers (especially
   legacy `/prompts`, `/uploads`, `/memories` clients). Only then retire the
   live Container App/old managed environment and revoke obsolete registry
   secrets, with explicit resource classification and backups untouched.
5. **Rollback:** redeploy the last known valid Container App template/CLI
   revision and previous `functions.bicep` if a live compatibility regression
   is found; data stores, identities, storage and SWA are unchanged. Never
   delete family data or backups as rollback. Failure of provisioning/what-if
   must return non-zero and must not cache/record success.

## Known deprecations and owner follow-ups

- Legacy root-level API URLs are intentionally not retained on the BFF
  hostname; the BFF mappings above are the supported contract. External
  consumer discovery requires owner confirmation before live retirement.
- Full upload/media storage/transcription and chat UI behavior remain owned by
  #109/#341 and #108; this change does not claim those features are complete.
- Live Azure resource deletion, credential revocation, container image/ACR
  retirement, staging smoke and observed before/after cost capture (#239) need
  explicit owner approval and are not performed automatically.
