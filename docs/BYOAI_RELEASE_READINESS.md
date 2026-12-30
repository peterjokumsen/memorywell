# BYOAI single-cutover release readiness (#554)

This document consolidates source implementation and offline validation
evidence for the coherent BYOAI cutover (#545/#546–#554), the historical
post-merge remediation stack #581 (#578–#580), and the single residual PR
targeting #545/#547–#550/#554. It separates **verified source readiness** from **owner-approved live
acceptance**. No live Azure deployment, Entra tenant mutation, SKU change,
destructive data cleanup, production mutation or billing measurement is
performed or claimed by this work.

## Baseline and delivery history

Historical #573 baseline after human merge is `main` commit `1391e60`
(PRs #564–#572). Stack #581 (#578–#580) was later human-merged to `main` at
`0c7cc03` (`a9ebc3f`, `6fd4431`, `0c7cc03` merge commits). The current focused
residual remediation is a single PR on branch `fix/545-byoai-residual-findings`
targeting `main`; its exact candidate SHA and trigger runs are recorded in the
PR/#545/#554 handover rather than in this tracked document.

| Historical layer | Issues                 | Final reviewed PR head | Scope                                                                                                                                                                                                                                                                                                                                     |
| ---------------- | ---------------------- | ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PR #578          | #547, #548, #549       | `444105d`              | Verified OAuth client-bound grants and independent revocation, create-only memory integrity, target-level media authorization with orphan cleanup, idempotency replay/audit recovery/transcript retry fixes                                                                                                                               |
| PR #579          | #549, #550, #551, #553 | `016a2fa`              | Explicit DTOs, bounded partition-aware queries/counts, CAS-backed rate limiting, transcript media linkage/version validation, MCP request IDs/ETags/version negotiation, private media blob-URL retrieval, CORS header exposure/range support, integration UI binding/revocation/expiry, OIDC hardening, OpenAPI/generated contracts/docs |
| PR #580          | #546, #552, #554       | `73b6e13`              | ADR/readiness reconciliation, integrated regression/Bicep/CLI/Playwright-screenshot validation evidence and owner-gate documentation                                                                                                                                                                                                      |
| Residual PR      | #545, #547–#550, #554  | Current candidate      | Client-bound REST/MCP chronicle discovery, conservative deferred media cleanup safe across independent instances, fenced idempotency recovery with durable per-request evidence and client-scoped memory IDs, calendar-date validation parity across Cosmos/in-memory, and reconciled release evidence                                    |

No legacy/internal AI prompt, chat, cadence, Curator/Guardian model, RAG,
embedding, automatic transcription, application queue, Event Grid, change-feed
or PostgreSQL runtime path remains in the target source. Manual contribution,
private media, membership/role/privacy authorization, invite claim, owner
bootstrap, human moderation/reports, backups/versioning and a single Python
Functions API host are preserved. #522 remains deferred until secured BYOAI dev
validation and rebaselining.

## Offline validation evidence

Executed locally against the post-#581 residual candidate on 2026-12-30 (Node 26
toolchain shell with repository lockfiles/venvs; no live Azure calls):

| Check                                        | Command                                                                                                                                                                                                                                                                                                                                                 | Verified result                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Backend lint/typecheck/build/format/coverage | `pnpm exec nx run-many -t lint,typecheck,build,format:check,test:coverage -p backends-core,backends-bff --skip-nx-cache`                                                                                                                                                                                                                                | Passed (12/12 targets). 264 Core/BFF tests passed (94 Core, 170 BFF) including the residual regression suite for client-bound REST/MCP discovery, cross-instance deferred media cleanup, durable per-request idempotency evidence/client-scoped memory IDs, fenced takeover/recovery (create/update/media/transcript), and calendar-date parity; Ruff/Pyright/complexity/route policy/format clean; wheels and coverage XML built (Core 85%, BFF 85%).                                                                                                                                    |
| Residual regression suite                    | `cd backends && uv run --frozen --all-packages --group dev pytest -q bff/tests/test_bff_residual_findings.py bff/tests/test_bff_cosmos_query_optimization.py core/tests/test_media.py`                                                                                                                                                                  | Passed and included in the full backend suite count above. Covers REST/MCP discovery with two clients/disjoint scopes/revocation, independent-storage-service deferred cleanup preserving concurrent media, duplicate/concurrent/partial upload behavior, exclusive stale takeover/fencing, client-scoped memory IDs for identical keys, consecutive keyed updates/intervening mutations/delayed retries using durable per-request evidence, create/media/transcript recovery, and calendar-date/leap-year/fallback/filter/count/pagination parity plus Cosmos regex calendar validation. |
| Integrated BYOAI readiness                   | `cd backends && uv run --frozen --all-packages --group dev pytest -q bff/tests/test_byoai_cutover_readiness.py`                                                                                                                                                                                                                                         | Included in the 170 BFF test run: manual capture/report/review without AI/event/provider configs, target OpenAPI surfaces/no retired AI routes, and source workspace audit (single API host/no retired dependencies/containers, SWA Free/direct static hosting).                                                                                                                                                                                                                                                                                                                          |
| BFF synthetic E2E                            | `CI=true pnpm exec nx run backends-bff:e2e --skip-nx-cache`                                                                                                                                                                                                                                                                                             | Passed (8 passed; 4 dependency tasks including Core/BFF builds and shell/dashboard builds).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Web tests/coverage                           | `pnpm exec nx run-many -t test:coverage -p ts-lib-domain,ts-lib-api-client,web-lib-auth,web-lib-ui,ci-dashboard,web-shell,web-dashboard,web-timeline,web-capture,web-integrations,web-review,web-admin,web-admin-invite-claim,web-perf,@memorywell/web-plugin,@memorywell/api-plugin,@memorywell/nx-bicep,@memorywell/ts-lib-api-types --skip-nx-cache` | All 17 projects with coverage target passed (ts-lib-api-types has no test target). Includes authenticated media blob-URL resolution/cache/clear-on-session, OIDC issuer/ID-token/state/nonce/PKCE/logout fail-closed checks, integration binding/revocation/expiry UI, role/privacy/media/timeline/dashboard/capture flows and API/mock generators.                                                                                                                                                                                                                                       |
| Web builds                                   | `pnpm exec nx run-many -t build -p web-shell,web-dashboard,web-timeline,web-capture,web-integrations,web-review,web-admin,web-admin-invite-claim,ci-dashboard --skip-nx-cache`                                                                                                                                                                          | Passed (9/9 projects); web-shell output includes runtime config before bootstrap and direct-host static config.                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Web E2E behavior + screenshots               | `WEB_E2E_SCREENSHOTS=1 CI=true pnpm exec nx run-many -t e2e -p web-shell,web-capture,web-integrations,web-review,web-admin,web-admin-invite-claim,web-dashboard,web-timeline --skip-nx-cache`                                                                                                                                                           | All 8 app suites passed (16/16 tasks). Synthetic screenshot matrix generated and passed responsive/layout assertions: 230 PNGs across 8 apps × `desktop-chrome`/`ipad-gen-7`/`pixel-7` × light/dark states under `dist/.playwright/screenshots` (local verification artifacts, not committed).                                                                                                                                                                                                                                                                                            |
| Go CLI                                       | `pnpm exec nx run-many -t lint,test,test:coverage -p memwell-cli --skip-nx-cache`                                                                                                                                                                                                                                                                       | Passed (4/4 tasks); covers provision/publish runtime-config validation, no linked backend/SWA SKU fallback, seed/verify-seed, backup verify without PostgreSQL, validate probes and infra wiring guard.                                                                                                                                                                                                                                                                                                                                                                                   |
| CI CLI                                       | `pnpm exec nx run ci-cli:setup-tools` once, then `pnpm exec nx run-many -t lint,test,test:coverage -p ci-cli --skip-nx-cache`                                                                                                                                                                                                                           | Passed (4/4 tasks; 379 Python tests + Vitest, coverage XML, complexity/TypeScript evaluator checks). Note: local workspace must have no leftover `dist/.playwright` JUnit before the no-op report test; generated E2E artifacts are cleaned before running this check.                                                                                                                                                                                                                                                                                                                    |
| Bicep                                        | `pnpm exec nx run infra:build`, `pnpm exec nx run infra:lint`, `pnpm exec nx run infra:format:check`                                                                                                                                                                                                                                                    | Passed; target templates compile/lint/format with one BFF host, SWA Free default, target containers/backups and no retired Workers/Event Grid/queues/PostgreSQL/vector modules.                                                                                                                                                                                                                                                                                                                                                                                                           |
| Documentation/format                         | `pnpm docs:dup`, `pre-commit run --files <changed files>`                                                                                                                                                                                                                                                                                               | Passed; 0 documentation clones and clean whitespace/format/JSON/YAML hooks.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| SWA/static/media source checks               | Included in BFF/readiness, Go CLI, API-client/UI tests                                                                                                                                                                                                                                                                                                  | Runtime config explicit HTTPS API origin + issuer/client/redirect/logout/scopes fail-closed; no linked `/api` proxy or `/.auth`; private media fetched with bearer headers into cached `blob:` URLs (never token query params), ranges + private cache headers supported, CORS exposes required headers to allowlisted origins only, object URLs revoked on logout/identity switch.                                                                                                                                                                                                       |

## Historical #581 remote CI/Sonar evidence and residual candidate gate

Historical #581 PR heads were reviewed on 2026-12-29 and independently shown to
pass Required and SonarCloud Code Analysis; all three were subsequently
human-merged into `main` at `0c7cc03`:

| PR                                                           | Final reviewed head                        | Base           | Required                                                                                         | SonarCloud Code Analysis                                                               |
| ------------------------------------------------------------ | ------------------------------------------ | -------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| [#578](https://github.com/peterjokumsen/memorywell/pull/578) | `444105dd27719e55593fdf41814e7da4489aafb2` | `main@1391e60` | [SUCCESS](https://github.com/peterjokumsen/memorywell/actions/runs/52616032249/job/162820389254) | [SUCCESS](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&pullRequest=578) |
| [#579](https://github.com/peterjokumsen/memorywell/pull/579) | `016a2fae64976b5af3a8cd8c5609afc4dc8853ff` | `#578@444105d` | [SUCCESS](https://github.com/peterjokumsen/memorywell/actions/runs/52616353736/job/162825552854) | [SUCCESS](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&pullRequest=579) |
| [#580](https://github.com/peterjokumsen/memorywell/pull/580) | `73b6e13ae3885393c9f46f220f4b35430e717762` | `#579@016a2fa` | [SUCCESS](https://github.com/peterjokumsen/memorywell/actions/runs/52618345955/job/162828949006) | [SUCCESS](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&pullRequest=580) |

Those results are historical stack evidence, not acceptance of the residual
findings. The single residual PR targets `main`; local verification above does
not replace exact current-head `Required` and `SonarCloud Code Analysis` runs
on its pushed candidate. The implementing agent watches and remediates those
checks within the repository three-attempt cap; exact candidate SHA, check
links and remediation records are maintained in the PR/#545/#554 handover
comments. Human review and merges remain owner-only.

### Open offline/owner-gated acceptance items

The following remain explicitly unverified or require owner approval and are not
claimed as complete:

- Live Entra External ID tenant/app registrations (`ENTRA_EXTERNAL_ID_ISSUER`,
  `ENTRA_API_CLIENT_ID`, `ENTRA_SPA_CLIENT_ID`, `ENTRA_TENANT_ID`,
  `INTEGRATION_ALLOWED_CLIENT_IDS`), real browser/MSAL-compatible login, consent,
  MCP harness OAuth/tool smoke and legacy identity `(iss, sub)` export/
  reconciliation. Source tests use synthetic JWKS/tokens/headers and documented
  standards-compliant OIDC implementation.
- Owner-approved dev then staging provisioning/deployment, real CORS/ingress/
  redirect verification, SWA Free quota/TLS/custom-domain/staging-environment
  validation (or recorded Standard fallback with exact blocker/cost), and live
  synthetic acceptance.
- Live isolated Cosmos/Blob/Key Vault restore drill, measured RPO/RTO, backup/
  export verification and rollback rehearsal.
- Actual resource inventory and owner-approved cleanup/retirement of legacy
  Workers, Event Grid, queues/DLQ, PostgreSQL, vector indexes/obsolete
  containers/fields and legacy Container App/ACR; Bicep omission is not
  deletion. Existing dev/staging data and backups remain untouched.
- Measured before/after billing (`memwell cost --days 30 --format json`) and
  actual savings statement; cost figures remain directional projections.
- Current-head remote GitHub `Required` and `SonarCloud Code Analysis` results
  for the pushed residual PR candidate. Local validation above does not replace
  those checks; the implementing agent watches and remediates current-head CI/
  Sonar within the repository three-attempt cap before handover.

## Cutover runbook and rollback

1. **Human review and merge** the residual PR after current-head
   Required/Sonar checks pass (no agent merges). #581 is already merged; keep
   the documented rollback and owner approval boundaries.
2. **Owner provisions External ID per environment** (dev first, staging next):
   dedicated external tenant, public SPA PKCE client with exact
   `https://<web-host>/` redirect/logout URIs, API audience/scopes with
   `access_as_user` and contributor scopes, configured integration client IDs,
   no client secrets/paid M2M. Set variables in
   [AUTH_IDENTITY.md](AUTH_IDENTITY.md) and [CI_TEARDOWN.md](CI_TEARDOWN.md).
3. **Pre-cleanup inventory and baseline:** run read-only `memwell cost --days 30
--format json`, `memwell validate resources`, `memwell backup verify` and
   resource inventory. Export/reconcile legacy identity mappings and required
   legacy data; retain backups/exports. Existing unbound grants must be
   re-consented and are never widened automatically.
4. **Owner-approved dev cutover:** provision with `SWA_SKU=Free` default, deploy
   BFF/web and verify direct OIDC login/logout/redirect, generated runtime
   config, CORS allow/deny and spoofed-header rejection, manual capture/
   timeline/private media playback (blob URLs, ranges, cleanup on signout)/
   report/review, invite/membership/role downgrade, cross-household/private
   denial, `/api/v1` DTO/idempotency/conflict/audit/rate-limit behavior,
   transcript media linkage, MCP protocol/request-ID/ETag/grants/revocation and
   `/api/health`/`/api/ready`. Validate SWA Free assets/federation/SPA/PWA and
   domain/TLS constraints.
5. **Owner-approved staging validation:** run staging lifecycle dry-run then
   provision/deploy with protected synthetic validation; preserve private
   Cosmos/Blob networking, BFF VNet integration, backups/soft-delete, Key Vault
   protections and budget alerts. If SWA Free has a reproducible blocking
   limit, set `SWA_SKU=Standard` and record exact blocker/cost/next steps in
   #553 before proceeding.
6. **Owner-approved cleanup and cost capture:** follow
   [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md) stages
   (inventory/export/verify → dev → staging → cleanup). Capture matching
   before/after cost windows and restore-drill evidence; never report projected
   savings as measured.
7. **Rollback:** redeploy the previous validated template/artifact revision,
   retain the single-BFF bearer path (or temporarily restore prior revision),
   preserve canonical Cosmos data, media originals and backups. Source cutover
   does not delete live retired resources, so rollback does not require
   recreating Workers/Event Grid/queues/PostgreSQL. If destructive cleanup has
   occurred, restore from verified backup/export first.

## Safe dev data cleanup and recovery

- Dev is disposable/synthetic (`Lifecycle=disposable`, `DataClass=synthetic`);
  use `./tools/shims/memwell teardown --dry-run --purge-vault`, then approved
  teardown or targeted cleanup. Never delete production/family data, original
  media or backups to hit a cost target.
- `memwell seed` writes deterministic Cosmos fixtures for target containers;
  `memwell verify-seed` checks fields/counts and rejects obsolete AI/cadence
  fields without PostgreSQL. Existing legacy containers/data remain until
  owner-approved export/cleanup per [DB_SCHEMA_CURRENT.md](DB_SCHEMA_CURRENT.md)
  and [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).
- Recovery follows [BACKUP_RESTORE.md](BACKUP_RESTORE.md): Cosmos continuous/
  periodic backup, Blob versioning/soft delete, Key Vault soft delete/purge
  protection; legacy PostgreSQL backup validation is removed from `memwell
backup verify` because the target no longer depends on it.

## Benchmark, cost and issue reconciliation

- **#522 performance work:** deferred until after secured BYOAI dev validation;
  existing benchmark docs/harness remain intact. No runtime container,
  always-ready instance, paid inference, queue or Event Grid dependency was
  added. Live cold/warm startup and authenticated API benchmarks require
  owner-approved deployed dev and are not claimed here. Rebaseline #522 after
  secure dev cutover rather than reviving the stale stack.
- **#237/#239 cost:** target removes Workers, Event Grid, application queues,
  optional PostgreSQL and paid AI inference; SWA defaults to Free and Entra
  External ID core is free within published MAU limits (no paid add-ons). No
  live billing baseline exists in the repository; capture real 30-day
  `memwell cost --format json` before/after windows and update #237/#239 only
  with observed evidence.
- **#89 (quality control):** human report/review, retained manual moderation
  and alias conflict review are source/offline verified; AI Guardian scoring is
  intentionally retired by #545/#547.
- **#282 (production readiness):** source packaging, backups, protected
  profiles, keyless RBAC, monitoring and offline readiness are validated; live
  staging/production acceptance, External ID setup and owner approvals remain
  open.
- **#394/#141 (profiles/teardown):** deployment profile contracts, staged
  allowlists, fail-closed private networking and teardown guards remain in
  force and offline tests pass; no live profile/network/resource change is
  claimed.
- **#487–#493 (Python migration):** Python 3.11 single runtime and Core/BFF
  workspace are preserved; `backends/workers` and obsolete queue/Event Grid/
  PostgreSQL/pgvector packages are retired by #552. Historical evidence remains
  in [PYTHON_MIGRATION.md](PYTHON_MIGRATION.md) and ADR 0007.

## Remaining blockers / next owner approvals

- Approve and configure Entra External ID dev/staging tenants, SPA/API clients,
  redirect/logout URIs, CORS origins, integration client allowlist and
  contributor scopes; complete live identity/consent/MCP harness verification.
- Approve dev then staging provisioning/deployment and run live acceptance,
  including SWA Free quota/domain/TLS verification or recorded Standard
  fallback.
- Approve legacy identity/grant export reconciliation and re-consent, backup/
  export verification, isolated restore drill and rollback rehearsal.
- Approve live retirement/cleanup of obsolete Azure resources and capture
  actual before/after billing; no savings claim until measured.
- Watch and resolve any current-head PR Required/Sonar findings without
  weakening gates within the three-attempt remediation limit; human merges
  remain owner-only.
