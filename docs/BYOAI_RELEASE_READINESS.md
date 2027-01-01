# BYOAI single-cutover release readiness (#554)

This document consolidates source implementation and offline validation
evidence for the coherent BYOAI cutover (#545/#546–#554), the post-#582
remediation follow-up and the owner-gated dev acceptance runbook. It separates
**verified source readiness** from **owner-approved live acceptance**. No live
Azure deployment, Entra tenant mutation, SKU change, destructive data cleanup,
production mutation or billing measurement is performed or claimed by this
work.

## Baseline and remediation layers

Historical #573 baseline after human merge is `main` commit `1391e60`
(PRs #564–#572). Historical stack #581 (#578–#580) was later human-merged to
`main` at `0c7cc03`, and #582 was human-merged at `6a2bffa` on 2026-12-30.
Remediation is delivered as focused layers, with human-only merges:

| Layer                           | Issues                 | Branch / head                                                                                                                                                                        | Scope                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| ------------------------------- | ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PR 1 (#578)                     | #547, #548, #549       | `fix/547-549-byoai-auth-data-integrity` (`444105d`)                                                                                                                                  | Verified OAuth client-bound grants and independent revocation, create-only memory integrity, target-level media authorization with conservative deferred cleanup, idempotency replay/audit recovery/transcript retry fixes                                                                                                                                                                                                                                                                                                   |
| PR 2 (#579)                     | #549, #550, #551, #553 | `fix/549-553-byoai-api-media-oidc` (`016a2fa`)                                                                                                                                       | Explicit DTOs, bounded partition-aware queries/counts, CAS-backed rate limiting, transcript media linkage/version validation, MCP request IDs/ETags/version negotiation, private media blob-URL retrieval, CORS header exposure/range support, integration UI binding/revocation/expiry, OIDC hardening, OpenAPI/generated contracts/docs                                                                                                                                                                                    |
| PR 3 (#580)                     | #546, #552, #554       | `fix/554-byoai-release-readiness` (`73b6e13`)                                                                                                                                        | ADR/readiness reconciliation, integrated regression/Bicep/CLI/Playwright-screenshot validation evidence and owner-gate documentation                                                                                                                                                                                                                                                                                                                                                                                         |
| #581/#582                       | #547–#554              | `fix/545-byoai-residual-findings` (head `179259d`, human-merged as `6a2bffa` on 2026-12-30)                                                                                          | Post-stack residual remediation: client-bound discovery, media failure cleanup safety, exclusive monotonic idempotency claims, historical-date fallback consistency, post-#582 findings below                                                                                                                                                                                                                                                                                                                                |
| Follow-up                       | #547, #549, #552, #554 | `fix/545-byoai-dev-readiness` (PR and exact final head recorded on #545/#554; avoid self-referential doc hashes)                                                                     | Delayed media recovery after newer replacement returns a durable audited `409 superseded` conflict without rewriting current media; full 00–23 timestamp validation; Entra/MCP/integration-client deployment settings wired through Bicep/CLI and functions cache fingerprint; offline dev-readiness evidence/runbook                                                                                                                                                                                                        |
| Identity provisioning follow-up | #545, #553, #492, #394 | PR [#592](https://github.com/peterjokumsen/memorywell/pull/592) `fix/545-identity-bootstrap-reliability` (exact final head recorded on #545/#592; avoid self-referential doc hashes) | Single-invocation `provision all`/`env` orchestration with explicit bootstrap/consent/reconcile flags, verified SWA/API endpoint discovery, pre-publish CORS/runtime and tracked-only redirect reconciliation, ownership-tagged API/SPA/operator apps, safe operator credential preservation/rotation, operation-specific Graph permission preflight, supported user-flow drift reconciliation, persistent identity/teardown guards for every selected RG, cache/fingerprint coherence and expanded regression coverage/docs |

No legacy/internal AI prompt, chat, cadence, Curator/Guardian model, RAG,
embedding, automatic transcription, application queue, Event Grid, change-feed
or PostgreSQL runtime path remains in the target source. Manual contribution,
private media, membership/role/privacy authorization, invite claim, owner
bootstrap, human moderation/reports, backups/versioning and a single Python 3.11
Functions API host are preserved. #522 remains deferred until secured BYOAI dev
validation and rebaselining.

## Offline validation evidence

Executed locally on 2026-12-30 against the follow-up branch from current `main`
(`6a2bffa`). No live Azure, Entra or billing calls were made:

| Check                                        | Command                                                                                                                                                                                                                                         | Verified result                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Backend lint/typecheck/build/format/coverage | `pnpm exec nx run-many -t lint,typecheck,build,format:check,test:coverage -p backends-core,backends-bff --skip-nx-cache`                                                                                                                        | Passed (10/10 tasks). 269 tests passed: 175 BFF + 94 Core. Coverage: BFF 87.67% lines / 76.88% branches, Core 89.10% lines / 73.58% branches. Ruff, Pyright, route-policy, complexity and format checks clean. New regressions cover delayed photo/audio retries after a different client replaces media, durable superseded conflict/audit/replay, late-day 20–23 `createdAt`, invalid 24+/minute/second/offset timestamps, Cosmos regex parity and integration-client allowlist enforcement. |
| BFF synthetic E2E                            | `CI=true pnpm exec nx run backends-bff:e2e --skip-nx-cache`                                                                                                                                                                                     | Passed (5/5 tasks).                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Targeted web auth/UI/media/build checks      | `CI=true pnpm exec nx run-many -t test -p web-lib-auth,web-lib-ui,web-shell,web-integrations --skip-nx-cache`; `pnpm exec nx run-many -t build -p web-shell,web-integrations --skip-nx-cache`; `pnpm exec nx run web-perf:test --skip-nx-cache` | Web unit suites 4/4 passed (OIDC issuer/ID-token/state/nonce/PKCE/logout, bearer direct API, private media blob-URL/cache/cleanup, integration grant UI); web-shell/web-integrations builds 2/2 passed; performance harness fixtures 1/1 passed.                                                                                                                                                                                                                                               |
| Go CLI, provisioning and packaging           | `pnpm exec nx run-many -t lint,test,test:coverage -p memwell-cli --skip-nx-cache`                                                                                                                                                               | Passed (4/4 tasks); includes provision/publish runtime-config fail-closed validation, Python Core wheel/requirements staging, source fingerprint invalidation for deployment settings, seed/verify/backup/validate and infra wiring guards.                                                                                                                                                                                                                                                    |
| Bicep                                        | `pnpm exec nx run infra:build`; `pnpm exec nx run infra:lint`; `pnpm exec nx run infra:format:check`                                                                                                                                            | Passed; one Python 3.11 BFF host, SWA Free default, target Cosmos containers/RBAC/private-media storage, no Workers/Event Grid/queues/PostgreSQL/vector modules; Entra discovery/MCP/integration-client settings wired.                                                                                                                                                                                                                                                                        |
| CI CLI / workflow contracts                  | `pnpm exec nx run ci-cli:setup-tools`; `pnpm exec nx run ci-cli:lint`; `pnpm exec nx run ci-cli:test --skip-nx-cache`                                                                                                                           | Lint passed; 379 Python unittest cases + Vitest passed after removing generated `dist/.playwright` JUnit from the local BFF E2E run (documented test-fixture sensitivity, not a source failure). Workflow edits remain valid.                                                                                                                                                                                                                                                                  |
| Documentation/format                         | `pnpm docs:dup`; `pre-commit run --files <changed files>`                                                                                                                                                                                       | 0 documentation clones; changed-file pre-commit hooks pass (re-run reported in PR/issue handover).                                                                                                                                                                                                                                                                                                                                                                                             |
| Packaging/runtime/dependency audit           | Source inspection plus CLI/packaging tests                                                                                                                                                                                                      | Single `backends/bff` Python 3.11 Functions v2 runtime (`host.json`, `function_app.py`, pinned `requirements.txt`, shared `memorywell_core` wheel). No `openai`, `azure-eventgrid`, `azure-storage-queue`, `psycopg` driver, pgvector or retired AI SDK in Core/BFF project manifests or BFF requirements; the only `psycopg2` string is Azure Monitor's transitive `opentelemetry-instrumentation-psycopg2` instrumentation package, not a database driver.                                   |
| SWA/static/media source checks               | Included in BFF/readiness, Go CLI, API-client/UI tests                                                                                                                                                                                          | Runtime config explicit HTTPS API origin + issuer/client/redirect/logout/scopes fail-closed; no linked `/api` proxy or `/.auth`; private media fetched with bearer headers into cached `blob:` URLs (never token query params), ranges + private cache headers supported, CORS exposes required headers to allowlisted origins only, object URLs revoked on logout/identity switch.                                                                                                            |

## Current-head remote CI/Sonar evidence

Historical stack candidates were watched on their exact pushed heads on
2026-12-29 with blocking `./tools/shims/ci_pr-watch`:

| PR                                                           | Candidate head                             | Base           | Required                                                                                         | SonarCloud Code Analysis                                                               |
| ------------------------------------------------------------ | ------------------------------------------ | -------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| [#578](https://github.com/peterjokumsen/memorywell/pull/578) | `444105dd27719e55593fdf41814e7da4489aafb2` | `main@1391e60` | [SUCCESS](https://github.com/peterjokumsen/memorywell/actions/runs/52616032249/job/162820389254) | [SUCCESS](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&pullRequest=578) |
| [#579](https://github.com/peterjokumsen/memorywell/pull/579) | `016a2fae64976b5af3a8cd8c5609afc4dc8853ff` | `#578@444105d` | [SUCCESS](https://github.com/peterjokumsen/memorywell/actions/runs/52616353736/job/162825552854) | [SUCCESS](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&pullRequest=579) |
| [#580](https://github.com/peterjokumsen/memorywell/pull/580) | `73b6e13ae3885393c9f46f220f4b35430e717762` | `#579@016a2fa` | [SUCCESS](https://github.com/peterjokumsen/memorywell/actions/runs/52618345955/job/162828949006) | [SUCCESS](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&pullRequest=580) |
| [#582](https://github.com/peterjokumsen/memorywell/pull/582) | `179259d5da6d72c77257deabb9f2f9723f4329c3` | `main@0c7cc03` | [SUCCESS](https://github.com/peterjokumsen/memorywell/actions/runs/52692387982/job/163073604100) | [SUCCESS](https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&pullRequest=582) |

PR #582 is human-merged into `main` (`6a2bffa`) and is the development baseline
only. Its remediation budget was exhausted and its reported local evidence
(264 backend tests, 8/8 BFF E2E) was reviewer-reported, not independently
rerun. The focused follow-up PR on `fix/545-byoai-dev-readiness` fixes the two
remaining narrow findings and wires/validates dev configuration; its exact
final head and current-head Required/SonarCloud links are recorded in the PR
and #545/#554 handover comments after push so this document does not require a
self-referential commit. Human review and merges remain owner-only; no gates
are weakened.

## Automated Entra External ID provisioning (2026-12-30)

The provisioning CLI now supports idempotent Microsoft Entra External ID
configuration through Microsoft Graph, separated from routine infrastructure
provisioning (`memwell identity bootstrap`, `reconcile`, `status`; see
[AUTH_IDENTITY.md](AUTH_IDENTITY.md) and [CLI.md](CLI.md)). It uses secretless
Azure CLI tenant tokens and injectable HTTP/Graph responses for credential-free
CI tests.

**Read-only verification of owner-provided dev resources (no mutations):**

- Tenant-scoped Graph access token verified against the provided External ID
  tenant; organization id matched and initial domain resolved; public OIDC
  discovery returned a valid issuer, authorization/token/end-session and JWKS
  endpoints (metadata issuer uses the tenant-id host form).
- Owner-provided API registration exists (`memorywell-dev-api`, single tenant,
  `api://<client-id>` identifier URI, `requestedAccessTokenVersion=2`, empty
  delegated scope collection, no password/key credentials) and its service
  principal exists. No SPA registration, no administrator consent grant and no
  authentication-events user flow existed at audit time.
- Email-OTP identity-provider verification requires delegated
  `IdentityProvider.Read.All`, which the current CLI token lacked; a live
  `identity bootstrap --dry-run` confirmed OIDC discovery and failed closed on
  that permission before any mutation or local outputs write. No workaround was
  applied and no live identity resource was modified.

**Single-invocation provisioning and PR #592 review remediation (offline):**

- Fresh environment provisioning is one authorized invocation:
  `memwell provision all --action create --bootstrap-identity --admin-consent
--reconcile-identity --yes` (or `provision env` when shared resources already
  exist). After disposable dev teardown, reprovision is
  `memwell provision all --action create --reconcile-identity --yes` with stable
  persistent identity IDs and new authoritative origins.
- Shared `provision all`/`provision env` orchestration validates
  config/environment/authorization, bootstraps/reuses persistent identity
  (explicit flags only; never inferred from `--yes`/`--ci`), reloads persisted
  identity outputs, provisions infrastructure, derives exact SWA/API origins
  from verified deployment outputs (never guessed hostnames), reconciles
  identity redirects, exact backend CORS/MCP runtime settings and web publish
  configuration **before** publish, publishes BFF/web, optionally bootstraps the
  initial owner, then validates. Cache hits refresh outputs and still run
  reconciliation; failures stop before publish and retain idempotent partial
  state. CORS preserves explicitly approved origins, removes only tracked
  obsolete managed origins and rejects wildcards; functions fingerprints include
  refreshed identity/CORS configuration.
- Graph ownership/credential/permission remediation: API/SPA/operator
  applications carry subscription/base/environment/role ownership tags;
  untagged display-name adoption, unrelated/ambiguous apps, API/SPA ID equality,
  recorded object/service-principal conflicts and cross-environment reuse fail
  closed before writes (deliberate verified adoption of the owner's existing API
  registration remains supported; legacy untagged environment SPA adoption
  requires verified API-scope binding; legacy untagged operator adoption
  requires verified local/registered credential or recorded/role-access
  provenance; both add ownership tags). Operator certificate handling preserves all
  unrelated owner `keyCredentials`, validates key/cert match, expiry, file mode
  and credential identity, writes atomically, requires explicit
  `--rotate-operator-certificate` for recovery/rotation, and reports
  identity/revocation guidance without secret leakage. Permissions are validated
  per operation (bootstrap write vs read-only dry-run vs reconcile
  `Application.ReadWrite.All` / dry-run `Application.Read.All`, configured and
  newly minted operator tokens) with bounded propagation retries; consent is
  verified explicitly. User-flow drift uses supported Graph v1.0 attribute
  `$ref` add/remove and targeted settings/page PATCH operations, verifies SPA
  binding/provider/attributes/page, rejects unrelated flows and reports partial
  write counts for deterministic retry.
- Teardown inventories every selected resource group (including `--shared` and
  `--dry-run`) before any deletion or Key Vault purge, fails non-zero on
  inventory errors and refuses any persistent `Microsoft.AzureActiveDirectory/*`
  identity/billing resource with zero mutations. Graph is never called by
  teardown; local identity outputs/operator credentials survive and the tenant,
  billing association, API/SPA/operator registrations, consent and user flow
  remain stable across dev teardown/reprovision.
- Regression coverage added: fresh single-invocation `provision all` ordering
  (bootstrap → shared/foundation/databases/functions deploy → CORS/runtime
  update → identity reconcile → publish BFF/web → owner → validate), existing
  identity reuse without Graph calls, changed-SWA-host reprovision and CORS
  reconciliation, reconciliation failure preventing publish with cached retry,
  cache-hit output refresh with reconciliation, explicit flag authorization and
  read-only/partial no-Graph safety, invalid ownership/ID/SPI conflicts,
  certificate preservation/rotation/invalid/expiry/permissions, operation-
  specific least-privilege reconcile/dry-run permissions, partial Graph failure
  reporting/retry, supported user-flow attribute operations/unrelated rejection,
  shared RG teardown guard/inventory failures (normal and dry-run) and explicit
  `--yes`/`--ci` non-authorization.
- Offline validation (2026-12-30): `memwell-cli` Nx
  `lint,test,test:coverage,build` passed (5/5 tasks) with all Go package tests
  and new regression suites; `go vet ./...` passed; `infra`
  `build,lint,format:check` passed (4/4 tasks); `pnpm docs:dup` reported 0
  clones; changed-file formatting/pre-commit passed. CI requires no credentials
  or live Graph/Azure access.

**Owner-gated remaining live actions (not performed):**

1. Grant the operator least-privilege Graph permissions/Entra roles in the
   target External ID tenant, sign in with `az login --tenant <tenant-id>`, and
   review read-only (`identity bootstrap --dry-run` or authorized provisioning
   dry-run with configured identity). Live bootstrap/consent requires separate
   explicit owner authorization and must use the verified existing tenant/API
   client IDs and EmailOTP provider (no SMS/premium features).
2. Confirm the existing API app is reused unchanged in client ID, confirm
   tagged SPA/operator/flow/consent IDs, verify `identity status` outputs and
   certificate safety (owner credentials preserved).
3. Owner-approved dev acceptance of the exact fresh command
   `memwell provision all --action create --bootstrap-identity --admin-consent
--reconcile-identity --yes` (or existing identity equivalent), real browser
   OIDC/PKCE login/logout, direct bearer API/CORS/private media checks, then
   authorized teardown and single-invocation reprovision
   `memwell provision all --action create --reconcile-identity --yes` with
   stable tenant/API/SPA/operator/flow IDs and new SWA origin; record actual
   SWA Free behavior, costs and any Standard fallback decision (#553/#492).
4. Verify single Python API host `/api/health`/`/api/ready`, telemetry, restart
   and rollback evidence for #492 after owner-approved dev deployment.
5. Live external MCP client allowlist/consent and harness verification remain
   owner-approved; #522 remains deferred until the secured dev baseline is
   available. Offline readiness is not live acceptance.

## Post-#582 dev readiness plan (owner-gated)

### Merge/deployment safety

No workflow automatically provisions or deploys dev on a `main` merge.
`.github/workflows/ci.yml`, `sonar.yml` and `release.yml` validate/release
source; `staging-lifecycle.yml` is manual and staging-only;
`performance-benchmark.yml` is manual/read-only; `teardown.yml` only removes
allowlisted disposable dev/synthetic staging resources. Follow-up merge
therefore does not deploy; live dev steps below require explicit owner approval.

### Entra External ID, MCP and browser configuration

Automated identity provisioning handles API/SPA registrations, scopes, service
principals, administrator consent, email OTP user flow, OIDC discovery and
redirect/logout/CORS/runtime reconciliation through one authorized invocation
(`memwell provision all --action create --bootstrap-identity --admin-consent
--reconcile-identity --yes`) or standalone `memwell identity bootstrap` /
`reconcile` maintenance commands. See [AUTH_IDENTITY.md](AUTH_IDENTITY.md) for
required permissions and commands. The owner actions below are still
owner-gated (not performed by source changes; no tenant creation/mutation or
secrets committed):

1. Create/confirm a dedicated **Entra External ID external tenant** per
   environment (separate from workforce/staging/prod; no premium add-ons, SMS,
   paid M2M or client secrets). Record `ENTRA_TENANT_ID` and keep the tenant
   billing resource outside the disposable `rg-<base>-<env>` group so daily
   teardown cannot affect it.
2. Reuse an existing API registration when present (set `ENTRA_API_CLIENT_ID`;
   `identity bootstrap` configures the identifier URI, delegated scopes
   `access_as_user`, `memory.read`, `memory.write`, `media.read`,
   `media.write`, `transcript.write`, and v2 access tokens without replacing
   the client ID).
3. Run the approved single-invocation provisioning command (or standalone
   `identity bootstrap`) to create/reuse the **public SPA client** (authorization
   code + PKCE S256, no secret, exact `https://<web-host>/` redirect/logout URI,
   `access_as_user` permission, `AllPrincipals` admin consent) and the
   email-OTP-only sign-up/sign-in user flow; verify email OTP is enabled (no
   SMS). Provisioning discovers the authoritative SWA/API outputs and reconciles
   tracked redirect/logout URLs, exact CORS and runtime settings before publish;
   unrelated/owner URLs are preserved and generic `.azurestaticapps.net` suffixes
   are never assumed owned.
4. Configure optional `INTEGRATION_ALLOWED_SCOPES` to the least-privilege
   subset for dev. For each external AI/MCP client to be granted access,
   register a public OAuth client supporting OAuth discovery/PKCE as supported
   by the harness and add its client ID to `INTEGRATION_ALLOWED_CLIENT_IDS`.
   The API token must target the MemoryWell audience; ID tokens, app-only
   tokens, wrong tenant/issuer/audience, unbound/legacy grants and spoofed
   `x-ms-client-principal` headers fail closed. Grant consent/revocation is
   managed only by the signed-in browser (`/api/v1/grants`), never by external
   clients.
5. `identity bootstrap` writes discovered non-secret
   `issuer`/`jwksUri`/`discoveryUrl`/`apiClientId`/`spaClientId`/`tenantId`
   into environment outputs; Bicep/CLI provisioning and web publish consume
   refreshed outputs automatically (explicit env values still override). Other
   deployment settings remain `MCP_RESOURCE_URL`, `MCP_AUTHORIZATION_SERVERS`,
   `INTEGRATION_ALLOWED_SCOPES`, `INTEGRATION_ALLOWED_CLIENT_IDS` and
   `CORS_ALLOWED_ORIGINS`. Changes to these values invalidate the functions
   provisioning fingerprint. Provisioning reconciles the exact current SWA HTTPS
   origin into backend CORS from verified outputs before publish and removes
   obsolete tracked managed origins; `CORS_ALLOWED_ORIGINS` lists only explicitly
   approved custom/foreign/localhost origins (never `*`).
   `MEMORYWELL_API_BASE_URL` / `MEMORYWELL_WEB_ORIGIN` are optional publish
   overrides that must match the deployed HTTPS origins; hostnames are never
   guessed from resource names. Keep `ENABLE_DEV_SYNTHETIC_USERS=false` for real
   Entra dev acceptance.

**Identity migration requirements:** existing/legacy dev data may use
workforce or synthetic identities. Export `contributors`, `integrationGrants`,
`instance/owner` and invites before any owner-approved migration/re-provision.
Map each person only to a verified Entra `(iss, sub)` pair
(`identityProvider`, `userId`); never match by email or display name. Legacy
claims or grants without a matching verified client/caller are rejected and
must be re-consented, never widened automatically. Owner bootstrap/repair must
use the verified issuer and token `sub`; existing invariant/single-owner
guards and explicit rollback/backups remain in force.

### Dev environment configuration and permissions

1. Copy `.env.example` to the ignored `.env` and set `BASE_NAME` (default
   `memwell`), `ENVIRONMENT=dev`, `LOCATION` (default `westeurope`),
   `SUBSCRIPTION_ID`, `DEVELOPER_OBJECT_ID` (signed-in user object ID; grants
   scoped Cosmos Data Contributor for operator tooling), the Entra/MCP values
   above, any explicitly approved `CORS_ALLOWED_ORIGINS` (the exact SWA origin
   is reconciled automatically; never `*`), and `SWA_SKU=Free`
   (default; only switch to `Standard` with a recorded owner-approved blocker).
   `COSMOS_MODE` defaults to `serverless`; `ENABLE_DEV_SYNTHETIC_USERS=false`.
2. Required permissions for the owner-authorized operator: permission to create
   the resource group and deploy subscription-scoped Bicep for dev (resource
   group, role assignments at the dev RG/shared scope, Storage, Cosmos,
   Key Vault, monitored resources, Flex Consumption Function App, SWA), Key
   Vault access to grant/read during dev provisioning, `az login` for the
   target subscription, `func` Azure Functions Core Tools for remote-build
   publish, and Go/pnpm toolchains for the repository CLI (`pnpm install`,
   `cd backends && uv sync --frozen --all-packages --all-groups`). No stored
   cloud secrets or paid M2M credentials are required. For read-only cost
   capture the identity also needs Cost Management Reader; telemetry ingestion
   checks need Log Analytics Reader.
3. Offline/binary checks before any mutation:
   `pnpm exec nx run memwell-cli:build`,
   `./tools/shims/memwell validate bicep`,
   `./tools/shims/memwell backup --help`/unit checks, read-only identity
   `--dry-run`, and `./tools/shims/memwell provision all --dry-run` (prints the
   planned actions without mutation; read-only/partial modes never perform
   identity Graph writes). For a fresh subscription run the foundation-only
   preview first (`./tools/shims/memwell provision env --only foundation
--action what-if`) because dependent what-if cascades need saved outputs; for
   an existing deployment use `./tools/shims/memwell provision all --action
what-if`. Stop if Azure reports unexpected replacement, destructive drift,
   paid SKU changes, narrowed security or a failed gate.

### Owner-approved dev provisioning, smoke and rollback

Run only after explicit authorization and the follow-up PR is human-merged:

1. **Provision/deploy from current `main`** (clean path, no manual workarounds):
   fresh identity/environment:
   `./tools/shims/memwell provision all --action create --bootstrap-identity --admin-consent --reconcile-identity --yes`;
   existing verified identity or post-teardown reprovision:
   `./tools/shims/memwell provision all --action create --reconcile-identity --yes`
   (optionally pass `--initial-owner-provider <issuer>
--initial-owner-user-id <sub>` when the verified dev owner identity is known;
   otherwise bootstrap after deploy with `memwell owner bootstrap
--identity-provider <issuer> --user-id <sub>`). This provisions shared
   budget/RG plus dev foundation/databases/functions, reconciles identity/CORS/
   runtime configuration before publish, publishes the single BFF and web
   artifacts, and runs post-deploy probes. `--ignore-cache` is the targeted
   re-run if a phase was changed. Provisioning must not require manual Cosmos
   tag repairs, manual SQL grants, retired Workers/queues/PostgreSQL, or
   out-of-band app settings.
2. **Read-only platform smoke:** `./tools/shims/memwell validate resources`,
   `./tools/shims/memwell validate telemetry` (may require recent traffic),
   `./tools/shims/memwell check state`, `./tools/shims/memwell backup verify`
   and `./tools/shims/memwell cost --days 30 --format json`. Verify `/api/health`
   returns `ok` and `/api/ready` returns available (or documented readiness),
   SWA root returns HTTP 200, BFF OpenAPI direct request returns 200/401 as
   configured, and `az staticwebapp show` reports `sku.name=Free` with no
   managed identity (SWA Free rejects managed service identities; an existing
   legacy Standard SWA identity must be removed or recreated with owner
   approval before switching to Free) and no linked backend `/api` assumption
   (an accidental SWA `/api/*` route returns
   404; the browser uses the direct HTTPS BFF base URL from generated
   `memorywell-config.js`). Verify telemetry connection/settings, Log Analytics
   daily cap (1 GB) and recent ingestion.
3. **Browser/auth/merge acceptance (synthetic data only):** sign in with the
   External ID owner via OIDC PKCE, confirm session `ready` after owner
   bootstrap/household setup, logout clears tokens/media object URLs; create a
   manual memory and confirm timeline/card rendering; upload synthetic photo
   and audio and verify private media renders through bearer-authenticated
   direct API (ranges/cache headers, cross-origin allowed origin, denied foreign
   origin/private/deleted/unauthenticated reads); report/review a memory and
   alias review; invite a second synthetic contributor, claim invite, verify
   membership/roles/observer limits, household isolation, role downgrade and
   owner-only administration. Confirm `x-ms-client-principal` spoofing without
   a valid token fails closed when synthetic users are disabled.
4. **Contributor API/MCP acceptance:** obtain a delegated external client token
   for a configured allowlisted client, verify
   `GET /api/.well-known/oauth-protected-resource` returns the expected
   resource/scopes and `401` challenge; call `get_my_chronicles` through REST
   and `/api/mcp` for client A and client B (disjoint grants), verify
   confirmation-required mutations, ETag/conflict/idempotency replay including
   media supersession, independent revocation of client A (client B unaffected),
   cross-household/private/role/scope denials and no unauthorized metadata.
   Record tested harness versions and unsupported/blocked harnesses honestly;
   no paid AI calls.
5. **Backup/restore and rollback:** preserve the last validated template and
   artifact revision; no live cleanup is required for rollback because source
   omission does not delete live resources. `memwell backup verify` checks
   Cosmos continuous/periodic backup retention, Key Vault soft delete (prod
   purge protection) and Blob versioning/soft delete. A destructive restore
   drill or cleanup requires separate explicit owner approval; see
   [BACKUP_RESTORE.md](BACKUP_RESTORE.md) and
   [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md). On live
   regression, redeploy the previous validated revision/artifacts or revert the
   template change; restore canonical Cosmos/originals from verified backup
   before any destructive cleanup. Never delete family data, originals or
   required backups for cost.
6. **Read-only performance baseline for #522:** after secured dev validation,
   run `PERF_BASE_URL=https://<dev-host> PERF_RUN_ID=<id>
PERF_DEPLOYMENT_REVISION=<sha> pnpm exec nx run web-perf:perf` (public; optional
   owner-provided auth state outside the repo for authenticated journeys) per
   [PERFORMANCE.md](PERFORMANCE.md). Cold/warm/idle-first cohorts, sanitized
   reports and telemetry gaps are recorded; #522 remains deferred until this
   secured baseline exists and the owner resumes it.

### Safe dev data cleanup and recovery

- Dev is disposable/synthetic (`Lifecycle=disposable`, `DataClass=synthetic`);
  use `./tools/shims/memwell teardown --dry-run --purge-vault`, then approved
  teardown or targeted cleanup. Never delete production/family data, original
  media or backups to hit a cost target.
- `memwell seed` writes deterministic Cosmos fixtures for target containers;
  `memwell verify-seed` checks fields/counts and rejects obsolete AI/cadence
  fields without PostgreSQL. Existing legacy containers/data remain until
  owner-approved export/cleanup per [DB_SCHEMA_CURRENT.md](DB_SCHEMA_CURRENT.md)
  and [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).
- Failed-upload recovery deliberately leaves unreferenced content-addressed
  blobs rather than risking deletion of linked/concurrently linked originals.
  Inventory orphan candidates read-only and record retention/cost impact before
  any separately owner-approved reference-aware cleanup (#552).
- Recovery follows [BACKUP_RESTORE.md](BACKUP_RESTORE.md): Cosmos continuous/
  periodic backup, Blob versioning/soft delete, Key Vault soft delete/purge
  protection; legacy PostgreSQL backup validation is removed from `memwell
backup verify` because the target no longer depends on it.

### Owner actions, permissions and potential costs

- **Owner-only/approval gates:** External ID tenant/app creation and secret/
  policy changes; `.env` values containing real tenant/client IDs; dev
  provisioning/deployment (may create Azure resources/billable consumption);
  any SKU change; backup/export restore drill or legacy resource cleanup;
  staging/production deployment; live harness/MCP verification; paid services.
- **Potential recurring dev cost drivers (directional only; no measured
  claim):** Cosmos serverless request/storage/backup overage, private Blob
  storage/soft-deleted versions, one Flex Consumption BFF with no always-ready
  instances (scale-to-zero; consumption billing), Log Analytics within the
  configured 1 GB/day cap/30-day retention, Application Insights/workbook,
  SWA Free (no fixed charge; no SLA, 2 custom domains, 3 staging envs, 250 MB
  app limit), Entra External ID core free up to published 50,000 MAU with no
  premium add-ons, shared budget alerts (default amount 50, alerts only—not a
  spending cap), and any retained legacy resources until owner-approved
  cleanup. Verify current Azure regional pricing and capture real 30-day
  `memwell cost --format json` before/after windows before citing savings.
- **Rollback artifacts:** retain the last validated source/template revision
  and generated outputs; no deployment is triggered by merging source. If a
  live dev step fails, stop before cleanup, preserve logs/telemetry and restore
  the prior revision/backup plan.

## Open offline/owner-gated acceptance items

The following remain explicitly unverified or require owner approval and are
not claimed complete:

- Live Entra External ID bootstrap/reconcile against the owner-provided tenant,
  real browser OIDC/PKCE login/logout, delegated token issuer/audience/tenant/
  scope checks, external MCP OAuth discovery/consent/revocation and supported
  harness smoke; legacy identity/grant export and re-consent mapping. Source
  automation, mock tests and read-only configuration verification are complete,
  but live privileged Graph mutations require explicit owner authorization and
  required operator permissions (email-OTP provider check requires
  `IdentityProvider.Read.All`).
- Owner-approved dev then staging provisioning/deployment, clean-provisioning
  evidence without manual workarounds, real CORS/ingress/redirect verification,
  SWA Free quota/TLS/custom-domain/multi-environment validation (or recorded
  Standard fallback with exact blocker/cost), and live synthetic acceptance.
- Live isolated Cosmos/Blob/Key Vault restore drill, measured RPO/RTO, backup/
  export verification and rollback rehearsal.
- Actual resource inventory and owner-approved cleanup/retirement of legacy
  Workers, Event Grid, queues/DLQ, PostgreSQL, vector indexes/obsolete
  containers/fields and legacy Container App/ACR; Bicep omission is not
  deletion. Existing dev/staging data and backups remain untouched.
- Measured before/after billing (`memwell cost --days 30 --format json`) and
  actual savings statement; cost figures remain directional projections, not
  measured savings.
- Current-head remote GitHub Required and SonarCloud Code Analysis results for
  the follow-up PR head; local validation above does not replace those checks.
  The implementing agent watches and remediates within the repository
  three-attempt cap before handover; no gates are weakened.

## Issue reconciliation

- **#522 performance work:** deferred until after secured BYOAI dev validation;
  existing benchmark docs/harness remain intact and offline fixture-tested. No
  runtime container, always-ready instance, paid inference, queue or Event Grid
  dependency was added. Live cold/warm startup and authenticated API benchmarks
  require owner-approved deployed dev and are not claimed here. Automated
  identity provisioning does not resume #522; it remains deferred until the
  secured dev baseline and owner approval.
- **#237/#239 cost:** target removes Workers, Event Grid, application queues,
  optional PostgreSQL and paid AI inference; SWA defaults to Free and Entra
  External ID core is free within published MAU limits (no paid add-ons). No
  live billing baseline exists in the repository; capture real 30-day
  `memwell cost --format json` before/after windows and update #237/#239 only
  with observed evidence.
- **#89 quality control:** human report/review, retained manual moderation and
  alias conflict review are source/offline verified; AI Guardian scoring is
  intentionally retired by #545/#547.
- **#282 production readiness:** source packaging, backups, protected profiles,
  keyless RBAC, monitoring and offline readiness are validated; live staged
  acceptance, External ID setup and owner approvals remain open.
- **#394/#141 profiles/teardown:** deployment profile contracts, staged
  allowlists, fail-closed private networking and teardown guards remain in
  force and offline tests pass; no live profile/network/resource change is
  claimed.
- **#487–#493 Python migration:** Python 3.11 single runtime and Core/BFF
  workspace are preserved; `backends/workers` and obsolete queue/Event Grid/
  PostgreSQL/pgvector packages are retired by #552. Historical evidence remains
  in [PYTHON_MIGRATION.md](PYTHON_MIGRATION.md) and ADR 0007.
