# BYOAI single-cutover release readiness (#554)

This document consolidates the source implementation and offline validation
evidence for the coherent BYOAI cutover stack (#545/#546–#554). It separates
**verified source readiness** from **owner-approved live acceptance**; no live
Azure deployment, Entra tenant change, SKU change, destructive data cleanup,
production mutation or billing measurement is performed by this work.

## Stack and scope

| Issue | Layer / branch outcome                                                                   | Commit (local stack) |
| ----- | ---------------------------------------------------------------------------------------- | -------------------- |
| #546  | ADR 0008 architecture, threat model, migration/rollback/cost bounds                      | `fb9ab00`            |
| #547  | Deterministic Core/API memory, aliases, review; remove internal AI/agents/events/workers | `ffb9319`            |
| #548  | Entra External ID JWT/JWKS auth, scoped/receivable grants, browser OIDC/PKCE             | `93d6aa0`            |
| #549  | Versioned `/api/v1` contributor API, idempotency/ETag/audit/media/transcript             | `0d7c60d`            |
| #550  | Thin `/api/mcp` Streamable HTTP adapter, metadata discovery, portable skill              | `ca1960f`            |
| #551  | Web AI removal (`web-chat`/cadence/Prompter) and `web-integrations` "Connect AI" UI      | `a1675a9`            |
| #552  | Infrastructure/CLI retirement of Workers/Event Grid/queues/PostgreSQL/vector mirror      | `aa5e7e6`            |
| #553  | SWA Free default, direct OIDC bearer API, generated runtime config, CORS/spoof tests     | `ae73b41`            |
| #554  | Integrated offline readiness regression, full validation consolidation, this handover    | current layer        |

No legacy/internal AI prompt, chat, cadence, Curator/Guardian model, RAG,
embedding, automatic transcription, application queue, Event Grid, change-feed
or PostgreSQL runtime path remains in the target source. Manual contribution,
private media, membership/role/privacy authorization, invite claim, owner
bootstrap, human moderation/reports, backups and versioning are preserved.

## Offline validation evidence

Executed locally against the current stacked source on 2026-12-29 (Node 26
toolchain shell with the repository's lockfiles/venvs; no live Azure calls):

| Check                                        | Command                                                                                                                                                                                                                                                                                                                                 | Result                                                                                                                                                                                                                                                                                     |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Backend lint/typecheck/build/format/coverage | `pnpm exec nx run-many -t lint,typecheck,build,format:check,test:coverage -p backends-core,backends-bff`                                                                                                                                                                                                                                | Passed. Core: 83 tests; BFF: 136 tests; route policy 36 routes / 0 violations; Python complexity 0 blocking; Pyright 0 errors/warnings; wheels built; `coverage/backends/{core,bff}/coverage.xml` written.                                                                                 |
| Integrated BYOAI readiness                   | `cd backends && uv run --frozen --all-packages --group dev pytest -q bff/tests/test_byoai_cutover_readiness.py`                                                                                                                                                                                                                         | 3 passed: manual capture + human report/review with no AI/event/provider config, target OpenAPI surfaces/no retired AI routes, source workspace audit (no retired runtime/AI deps, target Cosmos containers, SWA Free/no linked config, direct static hosting config).                     |
| BFF synthetic E2E                            | `CI=true pnpm exec nx run backends-bff:e2e`                                                                                                                                                                                                                                                                                             | 8 passed (owner bootstrap/session, legacy-claim rejection, CORS allow/deny, CRUD, atomic alias apply, invite claim/reuse denial, membership/cross-household denial, soft delete).                                                                                                          |
| Web/coverage validation                      | `pnpm exec nx run-many -t test:coverage -p ts-lib-domain,ts-lib-api-client,web-lib-auth,web-lib-ui,ci-dashboard,web-shell,web-dashboard,web-timeline,web-capture,web-integrations,web-review,web-admin,web-admin-invite-claim,web-perf,@memorywell/web-plugin,@memorywell/api-plugin,@memorywell/nx-bicep,@memorywell/ts-lib-api-types` | 17 projects passed with coverage outputs. Includes direct OIDC PKCE login/callback/return-path/logout, direct API base URL/bearer session loading, CORS/spoof checks, invite/role/privacy flows and screenshot report coverage.                                                            |
| Web builds                                   | `pnpm exec nx run-many -t build -p web-shell,web-dashboard,web-timeline,web-capture,web-integrations,web-review,web-admin,web-admin-invite-claim,ci-dashboard`                                                                                                                                                                          | 9 projects built (web-shell output includes `memorywell-config.js` before bootstrap and direct-hosting static config).                                                                                                                                                                     |
| Web E2E behavior                             | `CI=true pnpm exec nx run-many -t e2e -p web-shell,web-capture,web-integrations,web-review,web-admin,web-admin-invite-claim,web-dashboard,web-timeline`                                                                                                                                                                                 | All 8 web app suites passed (desktop behavior specs; screenshot matrix remains opt-in via `WEB_E2E_SCREENSHOTS=1`/nightly).                                                                                                                                                                |
| Go CLI                                       | `pnpm exec nx run-many -t lint,test,test:coverage -p memwell-cli` (plus `cd tools/memwell-cli && go test ./...`)                                                                                                                                                                                                                        | Passed; covers provision/publish runtime-config validation and no linked backend/SWA SKU fallback, seed/verify-seed, backup verify without PostgreSQL, validate probes, infra wiring guard.                                                                                                |
| CI CLI                                       | `pnpm exec nx run-many -t lint,test,test:coverage -p ci-cli`                                                                                                                                                                                                                                                                            | Passed; 379 Python tests + Vitest, coverage XML written, lint/TypeScript evaluator/complexity checks passed.                                                                                                                                                                               |
| Bicep                                        | `pnpm exec nx run infra:build`, `pnpm exec nx run infra:lint`, `pnpm exec nx run infra:format:check`                                                                                                                                                                                                                                    | Passed; target templates compile/lint/format with SWA Free default and no retired modules/queues/vector/PostgreSQL.                                                                                                                                                                        |
| Docs/format hooks                            | `pnpm docs:dup`, `pre-commit run --all-files`                                                                                                                                                                                                                                                                                           | Passed; no documentation duplication, formatting/whitespace/JSON/YAML/OpenAPI hooks clean.                                                                                                                                                                                                 |
| SWA/static-host source checks                | Included in Go publish and Python readiness tests                                                                                                                                                                                                                                                                                       | Generated `/memorywell-config.js` has explicit HTTPS API origin, issuer/client/redirect/logout/scopes and fail-closed validation; no `staticwebapp backends link`; `/api/*` same-origin returns 404; no `/.auth` dependency; SPA fallback/assets/federation manifest cache rules verified. |

### Not run / owner-gated live acceptance

The following are intentionally **not claimed** and remain explicit owner
decisions/actions:

- Live Entra External ID tenant/app registrations (`ENTRA_EXTERNAL_ID_ISSUER`,
  `ENTRA_API_CLIENT_ID`, `ENTRA_SPA_CLIENT_ID`, redirect/CORS values), user
  sign-in/consent, legacy identity export/`(iss, sub)` migration and MCP OAuth
  harness smoke tests. Source tests use synthetic headers/JWKS/tokens only.
- Live dev/staging provisioning, Functions/SWA deployment, SWA Free SKU change
  or Standard fallback acceptance, custom-domain/TLS/Free quota behavior,
  CORS/ingress verification and deployed Playwright/screenshot acceptance.
- Production deployment or mutation, live resource deletion/cleanup (Workers,
  Event Grid, queues/DLQ, PostgreSQL, obsolete containers/data, legacy
  Container App/ACR), and destructive data operations.
- Live isolated restore drill/measured RPO/RTO and database/media recovery
  evidence; live cost baseline/after billing capture (`memwell cost --days 30
--format json`) and savings claims.
- Remote GitHub CI `Required` and `SonarCloud Code Analysis` results on the
  pushed current PR heads, including any Sonar new-code findings/quality gate.
  These must be watched and remediated within the repository 3-attempt cap
  after the stack is pushed/opened.

## Cutover runbook and rollback

1. **Human review and merge** the stacked PRs in order (#546 → #554); no agent
   merges. Each layer is independently revertible; closing references apply only
   when merged to default branch.
2. **Owner provisions External ID per environment** (dev first, staging next):
   separate external tenant/app registrations, public SPA PKCE client with
   exact `https://<web-host>/` redirect/logout URIs, API audience/scopes
   (`access_as_user` + contributor scopes), no client secrets/paid M2M. Set
   server/publish variables documented in [AUTH_IDENTITY.md](AUTH_IDENTITY.md)
   and [CI_TEARDOWN.md](CI_TEARDOWN.md).
3. **Pre-cleanup inventory and baseline:** run read-only `memwell cost --days 30
--format json`, `memwell validate resources`, `memwell backup verify`, and
   resource inventory. Export/reconcile legacy identity mappings and any
   required legacy data; retain backups/exports before any cleanup.
4. **Owner-approved dev cutover:** provision with `SWA_SKU=Free` default and
   deploy BFF/web; verify direct OIDC login/logout/redirect, generated runtime
   config, CORS allowed/denied origins, spoofed-header rejection, manual
   capture/timeline/media/report/review, invite/membership/role downgrade,
   cross-household/private denial, `/api/v1` idempotency/conflict/audit, MCP
   protocol/grants/revocation and `/api/health`/`/api/ready`. Validate SWA Free
   deployment/assets/federation/SPA routing and custom-domain/TLS constraints.
5. **Owner-approved staging validation:** run staging lifecycle dry-run then
   provision/deploy with protected synthetic validation; keep private
   Cosmos/Blob networking, private BFF VNet integration, backups/soft-delete,
   Key Vault protections and budget alerts. If SWA Free has a reproducible
   blocking limit, set `SWA_SKU=Standard` and record the exact blocker, cost and
   next steps in #553 before proceeding.
6. **Owner-approved cleanup and cost capture:** follow
   [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md) stages
   (inventory/export/verify → dev → staging → cleanup). Capture matching
   before/after `memwell cost` windows and restore-drill evidence; never report
   projected savings as measured.
7. **Rollback:** redeploy the previous validated template/artifact revision,
   keep the single-BFF bearer path (or temporarily restore the prior revision),
   and preserve canonical Cosmos data, media originals and backups. Because the
   source cutover does not delete live retired resources, rollback does not
   require recreating Workers/Event Grid/queues/PostgreSQL. If any destructive
   cleanup has occurred, restore from the verified backup/export first; do not
   delete additional resources during incursion/rollback.

## Safe dev data cleanup and recovery

- Dev is disposable/synthetic (`Lifecycle=disposable`, `DataClass=synthetic`);
  use `./tools/shims/memwell teardown --dry-run --purge-vault`, then approved
  teardown or targeted cleanup. Never delete production/family data, original
  media or backups to hit a cost target.
- `memwell seed` now writes only deterministic Cosmos fixtures for the target
  containers; `memwell verify-seed` checks target fields/counts and rejects
  obsolete AI/cadence fields. It does not require PostgreSQL. Existing legacy
  containers/data in live environments are retained until owner-approved
  export/cleanup per [DB_SCHEMA_CURRENT.md](DB_SCHEMA_CURRENT.md) and
  [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).
- Recovery follows [BACKUP_RESTORE.md](BACKUP_RESTORE.md): Cosmos continuous /
  periodic backup, Blob versioning/soft delete, Key Vault soft delete/purge
  protection; legacy PostgreSQL backup validation was removed from `memwell
backup verify` because the target no longer depends on it.

## Benchmark, cost and issue reconciliation

- **#522 performance work:** existing performance/benchmark docs and the
  opt-in `web-perf` harness remain intact; this cutover adds no runtime
  container, always-ready instance, paid inference, queue or Event Grid
  dependency. Live cold/warm startup and authenticated API benchmarks require
  owner-approved deployed dev and are not claimed as measured here. Use the
  existing [PERFORMANCE.md](PERFORMANCE.md) workflow and record before/after
  measurements against the deployed revision.
- **#237/#239 cost:** the target removes Workers, Event Grid, application
  queues, optional PostgreSQL and paid AI inference; SWA defaults to Free and
  Entra External ID core is free within published MAU limits (no paid add-ons).
  No live billing baseline exists in the repository; capture real 30-day
  `memwell cost --format json` before/after windows and update #237/#239 only
  with observed evidence. See [HOSTING.md](HOSTING.md) and
  [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).
- **#89 (quality control):** human report/review, retained manual moderation
  and alias conflict review are source/offline verified; AI Guardian scoring
  is intentionally retired by #545/#547 and cannot be claimed as a preserved
  automated quality feature.
- **#282 (production readiness):** source packaging, backups, protected
  profiles, keyless RBAC, monitoring and offline readiness are validated; live
  staging/production acceptance, External ID setup and owner approvals remain
  open.
- **#394/#141 (profiles/teardown):** deployment profile contracts, staged
  allowlists, fail-closed private networking and teardown guards remain in
  force and offline tests pass; no live profile/network/resource change is
  claimed.
- **#487–#493 (Python migration):** Python 3.11 single runtime and Core/BFF
  workspace are preserved; `backends/workers` and obsolete queue/Event
  Grid/PostgreSQL/pgvector packages were retired by #552. Historical migration
  evidence remains in [PYTHON_MIGRATION.md](PYTHON_MIGRATION.md) and ADR 0007.

## Remaining blockers / next owner approvals

- Approve and configure Entra External ID dev/staging tenants, SPA/API app
  registrations, redirect/logout URIs, CORS origins and contributor scopes.
- Approve dev then staging provisioning/deployment and run live acceptance
  (including SWA Free quota/domain/TLS verification or recorded Standard
  fallback).
- Approve identity/data export reconciliation, legacy cleanup and measured
  restore drill.
- Approve live cleanup of retired Azure resources and capture actual billing
  before/after; no savings should be claimed until then.
- Remote CI/Sonar must run on the pushed current stack PR heads; resolve any
  findings without weakening gates within the 3-attempt remediation cap.
