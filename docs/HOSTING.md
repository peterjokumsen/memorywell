# Hosting & Cost

## Goal

Reduce idle hosting cost and variable cost per active household while keeping
the application available, private and recoverable. Idle compute should
approach zero, excluding durable data and necessary safeguards.

## Hosting configuration

> **BYOAI cutover (#545/#546, implemented in source by #547–#552):**
> [ADR 0008](adr/0008-byoai-cutover.md) replaces the Workers/Event Grid/queue/
> PostgreSQL-vector topology with one HTTP Functions API, Entra External ID
> browser OIDC + delegated bearer auth and an SWA Free target using direct API
> calls (Standard fallback requires a recorded blocker). Live cleanup/SKU
> changes require explicit owner approval; incremental Bicep omission does not
> delete existing Azure resources.

- `infra/functions.bicep` deploys the single BFF Function App and the
  environment-scoped Static Web App (`web-<base>-<environment>`, Free SKU target
  in `infra/modules/swa.bicep`). Existing dev/prod deployments named
  `web-<base>` remain readable through a warning legacy lookup until
  owner-approved migration. The BFF runs on Flex Consumption with no
  always-ready instances and no application queue/background workers.
- The BFF owns all HTTP endpoints, including the versioned contributor API
  (`/api/v1`) and thin MCP adapter (`/api/mcp`), OpenAPI, session and manual
  product flows behind verified Entra External ID bearer tokens (dev-only
  explicit synthetic header mode remains gated by
  `ENABLE_DEV_SYNTHETIC_USERS`). See [AUTH_IDENTITY.md](AUTH_IDENTITY.md),
  [API_V1.md](API_V1.md) and [MCP_INTEGRATIONS.md](MCP_INTEGRATIONS.md).
- The Log Analytics workspace has a configurable daily ingestion cap (default
  1 GB/day) and retention (30 days dev/staging / 90 days prod where configured);
  keep it aligned with measured telemetry.
- Cosmos DB defaults to **serverless**; `COSMOS_MODE=provisioned` with optional
  `COSMOS_FREE_TIER=true` / `COSMOS_SHARED_THROUGHPUT` (>= 400 RU/s) is
  parameterized for eligible deployments. See
  [ADR 0001](adr/0001-cosmos-hosting-mode.md) for eligibility checks, expected
  vs observed cost assumptions, benchmark thresholds and migration/rollback
  requirements.
- Cosmos is the canonical data store (including invites, private media metadata,
  transcripts, flags, alias history, grants and audit/idempotency/rate-limit
  records). PostgreSQL/pgvector mirroring is retired from source; existing live
  servers/data require owner-approved export/verification/cleanup. See
  [DB_SCHEMA_CURRENT.md](DB_SCHEMA_CURRENT.md) and
  [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).
- Storage keeps blob versioning/soft delete enabled and separates canonical
  originals (`photos`, `voice-notes`) from regenerable `media-derived` and
  short-lived `temporary-uploads`, plus the `bff-deployment` package/host
  container. Lifecycle policies tier only derivatives and expire only temporary
  uploads; see [VOICE_PHOTO_PIPELINE.md](VOICE_PHOTO_PIPELINE.md) and #245.
  No application queues/DLQ are provisioned by the target template.
- Backend hosting is one Flex Consumption BFF with no always-ready instances;
  the standalone API Container App was retired in #366 and the Workers host was
  retired by #552. No product runtime container image is required.
- The current Bicep deployment does not define Redis. The Phase 2 roadmap's
  Redis entry was not implemented in the current templates.
- New defaults do not provision Event Grid, Storage queues, Service Bus,
  PostgreSQL or Azure OpenAI model deployments. Existing live resources from
  earlier deployments keep their cost until owner-approved drain/verification
  and decommission; ARM omission is not deletion. Historical Service Bus/AI
  planning estimates are not measured savings; record observed 30-day evidence
  via `./tools/shims/cost --days 30 --format json`.
- Budget notifications are deployed by `infra/shared.bicep` through
  `infra/modules/budget.bicep`.

The templates describe configuration, not the live state of every Azure
environment. `./tools/shims/memwell publish web` deploys the frontend to Static
Web Apps; `./tools/shims/memwell provision env` applies the environment Bicep
templates. Non-dev publishes ship the checked-in `robots.txt` that allows only
the public landing root (`Allow: /$`) and disallows all private/API/auth routes.
Dev publishes deploy from an isolated staging copy with `Disallow: /`,
`X-Robots-Tag: noindex, nofollow` and a `noindex, nofollow` meta robots tag, so
disposable dev is not indexed and dev-generated files can never mutate or carry
over into non-dev/production build output.

## Static Web Apps Free feasibility (#553)

Official Azure documentation reviewed 2026-12-29 confirms that SWA Free
supports static hosting, free TLS certificates, custom domains (2 per app), 3
staging environments, 250 MB app limit and preconfigured SWA authentication
providers. It does **not** support custom authentication registrations, custom
role functions, private endpoints, linked Bring-Your-Own Functions (Standard
required) or managed service identities, and has no SLA. The SWA module
therefore delegates to the pinned Azure Verified Module
(`avm/res/web/static-site:0.9.6`, telemetry disabled), which omits `identity`
when no managed identity is requested so Free deployments send no identity
block (Azure rejects any identity block for Free SKU, even `type: 'None'`)
while Standard preserves prior `SystemAssigned` behavior; none of the
browser-OIDC/direct-API flows need an SWA identity. Existing legacy Standard
SWAs with a managed identity must have the identity removed or be recreated
with owner approval before changing to Free.

The target architecture does not use SWA authentication, SWA roles, SWA linked
Functions or SWA private endpoints:

- Angular performs Entra External ID Authorization Code + PKCE in the browser.
- The browser calls the Functions API directly over HTTPS; the API base URL is
  provided at runtime through `window.__MEMORYWELL_CONFIG__.apiBaseUrl` (or the
  equivalent config/meta injection) rather than assuming a linked `/api` origin.
- The BFF validates bearer tokens against exact issuer/audience/tenant/expiry
  claims, enforces live membership/roles/privacy, and applies explicit CORS
  allowlists. Spoofed identity headers never grant access outside the explicit
  dev-disposable synthetic mode.
- Private Cosmos/Blob networking remains owned by the Functions/database layer;
  SWA hosts only shell/remote static assets and has no private endpoint
  requirement.

Implementation (#553): `infra/functions.bicep`/`infra/modules/swa.bicep`
default to `sku: Free`; `SWA_SKU=Standard` is an explicit validated fallback
(`Free`/`Standard` only) for an owner-approved recorded blocker. `publish web`
no longer calls `staticwebapp backends link` and generates environment-specific
`/memorywell-config.js` from provision outputs plus
`ENTRA_EXTERNAL_ID_ISSUER`, `ENTRA_API_CLIENT_ID`, `ENTRA_SPA_CLIENT_ID`
(optional `MEMORYWELL_API_BASE_URL`/`MEMORYWELL_WEB_ORIGIN` HTTPS overrides).
The SWA static config serves SPA/federation assets/routes with no `/api`
proxy or `/.auth` dependency (an accidental `/api/*` request returns 404), and
the SPA loads runtime config before bootstrap, uses direct bearer API calls and
provider end-session logout. Offline Go/BFF/Angular tests cover generated
config fail-closed validation, no backend link, OIDC PKCE login/callback/logout,
direct API base URL/bearer headers, CORS allow/deny, spoofed-header rejection,
invite/membership, role downgrade and cross-household denial. Live dev/staging
SKU switch, custom-domain/TLS/Free quota validation and deployed E2E acceptance
remain owner-approved work; no live SKU change is performed by source tests.

Therefore **source-level feasibility is confirmed for the default Free SKU**
with caveats: no SWA SLA, two-custom-domain limit, no SWA-hosted private
endpoint, and API ingress reachable by browsers while auth/CORS/origin controls
remain enforced. Owner-approved dev/staging validation must verify deployment,
routing/assets/PWA/federation reload behavior, CORS/redirect origins, TLS/custom
domain constraints and staging environment count before any live SKU change. If
a blocking Free limit is found, retain Standard and record the exact
reproducible blocker, added fixed cost and next steps in the issue/PR evidence.
No live SKU change is performed by source validation.

## Retired runtime container path (#366)

- No product Dockerfile, container manifest, runtime image publish path,
  Container Apps environment/subnet or GHCR/ACR pull/publish token is required
  for normal product provisioning. `memwell provision`/`provision env` and
  `memwell publish` cover the BFF and web only.
- The former immutable CI workspace image workflow was retired by #379 in
  favor of native pinned runners; see
  [`CI_NATIVE_RUNNERS.md`](CI_NATIVE_RUNNERS.md) and owner cleanup guidance in
  [`CI_WORKSPACE_IMAGE.md`](CI_WORKSPACE_IMAGE.md).
- Existing live Container App, Container Apps environment, dedicated subnet
  and shared ACR resources are not deleted by ARM omission. Retire them only
  after owner-approved staging verification, consumer checks and resource
  classification; record any observed cost effect via #239 rather than assuming
  a fixed saving.
- Failure of provisioning/what-if must propagate non-zero and must not record a
  cached success. Roll back to the last known valid template/CLI revision if a
  live compatibility regression is found; never delete family data or backups.

## Cost and safety guardrails

- Cost strategy favors Cosmos DB serverless, scale-to-zero compute, one
  Functions Flex Consumption BFF without always-ready instances, SWA Free for
  static hosting, no application queues/Event Grid/PostgreSQL, and a Log
  Analytics daily cap. Redis is not part of the current Bicep deployment.
- Entra External ID core up to 50,000 MAU is free per published pricing; no
  premium add-ons, SMS, ID Governance or paid M2M are required. External AI
  inference is out of MemoryWell's billing: contributors bring their own AI
  provider through the delegated API/MCP. Automated identity configuration
  (`memwell identity bootstrap`/`reconcile`, or one invocation of
  `memwell provision all --action create --bootstrap-identity --admin-consent
--reconcile-identity --yes`) uses the existing External ID tenant and
  email-OTP user flow only; it never enables SMS/premium features and preserves
  the tenant/app registrations across disposable dev resource-group teardown.
  After teardown, `memwell provision all --action create --reconcile-identity
--yes` reprovisions with stable identity IDs and new authoritative origins
  (see [AUTH_IDENTITY.md](AUTH_IDENTITY.md)).
- Cosmos mode expected costs (planning assumptions only; verify current
  regional pricing) are recorded in
  [ADR 0001](adr/0001-cosmos-hosting-mode.md): serverless per-RU/storage vs
  provisioned 400 RU/s fixed charge vs eligible provisioned free tier.
  Observed costs remain pending #239 capture; never present expected numbers
  as observed.
- The earlier **~$50–90/month while running** figure is a planning estimate,
  not measured or guaranteed current spend. Use Azure cost data and the budget
  alerts for current estimates. Projected savings from retiring Workers,
  Event Grid, queues and PostgreSQL require before/after `memwell cost` evidence
  before being reported as measured.
- `./tools/shims/memwell teardown` is the teardown path between study sessions;
  teardown is allowlisted, classification-gated and fail-closed. Dev is
  disposable/synthetic; staging is protected/synthetic and requires an explicit
  `staging` allowlist entry plus protected scoped identity; production is never
  disposable. See [CI_TEARDOWN.md](CI_TEARDOWN.md).
- Keep secrets out of the repository. Use ignored local environment files and
  the configured Azure secret-management path for deployed resources.
- Backups are a safeguard, not a cost-cutting target: Cosmos uses continuous
  backup by default, Key Vault soft delete/purge protection is retained, and
  Blob keeps versioning/soft delete. Verify with
  `./tools/shims/memwell backup verify`; see
  [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md).
- Configure explicitly approved CORS origins with `CORS_ALLOWED_ORIGINS` (for
  example custom domains or approved local development origins). Provisioning
  reconciles the exact current SWA HTTPS origin from verified deployment outputs
  before publish, removes obsolete tracked MemoryWell origins, preserves
  explicitly approved origins, and never uses wildcard/any-origin policies.
- Runtime registries are no longer part of product provisioning. Existing
  shared ACR resources, if present, remain until owner-approved retirement;
  idle cost target is $0 compute with no environment deployed.
- Deployment profiles (#394, see [ADR 0007](adr/0007-deployment-profiles.md)):
  `dev` omits VNet/subnets, Cosmos private endpoint and private DNS zones while
  keeping keyless scoped RBAC, TLS and authenticated BFF; `staging` and `prod`
  create the production-equivalent private topology and disable Cosmos public
  access (missing private outputs fail closed). Legacy `test` keeps private
  networking and persistent/family classification. Optional Key Vault private
  endpoint (`ENABLE_KEYVAULT_PRIVATE_ENDPOINT=true`) remains opt-in in private
  profiles and rejected in dev. Unused Service Bus/Blob/PostgreSQL DNS zones
  are not provisioned; existing live zones remain untouched. See
  [`INFRASTRUCTURE.md`](INFRASTRUCTURE.md) for topology and planning cost notes
  (~$7.80/month avoided per default Cosmos endpoint + DNS pair at continuous
  dev uptime; actual billing and staging cost require owner capture). Live
  changes require owner approval (#141).

## Read-only cost workflow

`./tools/shims/memwell cost` is read-only and requires only the Azure
**Cost Management Reader** role. It queries `az consumption usage list` for the
configured subscription and reports spend by environment, resource,
service/meter, period and recurring vs usage cost type:

```bash
./tools/shims/memwell cost --days 30
./tools/shims/memwell cost --days 30 --format json > /tmp/cost.json
./tools/shims/memwell cost --days 30 --format markdown
```

- Environment grouping derives the suffix from resource groups matching
  `rg-<base>-<env>` (for example `dev`, `test`, `shared`); resources outside
  that convention are reported as `unknown` with their resource group retained
  in the resource grouping.
- **Unavailable data is never fabricated as zero**: rows missing a usable
  `pretaxCost` are counted as unavailable and excluded from totals; if every
  row lacks cost the command exits non-zero. An empty result reports a
  zero-usage/delayed-data warning. Results whose latest usage is older than 48
  hours are marked stale/delayed and the latest usage timestamp is shown.
- Currencies are reported as returned by Azure; missing currency is shown as
  `unavailable`.
- The command does not deploy, delete or modify Azure resources.

## Baseline, targets and methodology

No live Azure billing baseline is available in this repository; do not
fabricate one. Capture the baseline with the read-only command above and record
it in the report template below before/after changes. Assumptions to record
with every report:

| Field           | Value / requirement                                                                        |
| --------------- | ------------------------------------------------------------------------------------------ |
| Region          | Configured `LOCATION` (default `westeurope`)                                               |
| Currency        | Billing currency returned by Azure; `USD` default display only when returned/empty         |
| Tax/credits     | Pretax cost only; exclude taxes, credits and refunds unless stated                         |
| Period          | Representative 30-day window, or available shorter period with reason                      |
| Methodology     | Same subscription, date window, filters and `cost --format json` grouping before and after |
| Baseline status | Pending owner capture with a Cost Management Reader identity                               |

Target budgets are hypotheses to validate, not guarantees: idle target **$0**
when no environment is deployed; small active household target **$10–20/month**
excluding durable data and safeguards where possible. Keep durable data, backups,
monitoring and security safeguards.

## Resource inventory and retention classes

Inventory deployed resources with `./tools/shims/validate resources` (read-only
probes) and inspect the teardown dry-run inventory with
`./tools/shims/teardown --dry-run --purge-vault` (requires classification tags).
See [`INFRASTRUCTURE_RETIREMENT.md`](INFRASTRUCTURE_RETIREMENT.md) for the full
target/retired resource map and owner-approved cleanup sequence.

1. Confirm no orphaned/always-on resources: one Flex Consumption BFF without
   always-ready instances, no stale storage, and any legacy Container
   App/Workers/Event Grid/PostgreSQL/ACR resources explicitly classified for
   owner-approved retirement.
2. Classify each resource before cleanup: disposable dev fixtures
   (`Lifecycle=disposable`, `DataClass=synthetic`) vs persistent family data,
   shared dependencies and backups (`Lifecycle=persistent`).
3. Never delete or expire family memories, original media or required backups
   to hit a budget; verify backups/restoration (#88) before destructive changes.

## Budget alerts (not a spending cap)

`infra/shared.bicep` deploys a monthly budget (`budgetAmount`, default 50;
default alert thresholds **50% / 80% / 100%** actual and **100%** forecasted)
through `infra/modules/budget.bicep`. Configure recipients with
`budgetContactEmails` and/or `budgetContactRoles`; Azure requires at least one
recipient, otherwise the deployment omits notifications. Verify deployed
notifications with:

```bash
az consumption budget list --query "[?contains(name, 'budget-')].{name:name,amount:properties.amount,notifications:properties.notifications}"
```

Budgets are **alerts, not a spending cap**: they do not block or stop spend.
Confirm at least one recipient receives test notifications in your tenant.

See [BYOAI_RELEASE_READINESS.md](BYOAI_RELEASE_READINESS.md) for the consolidated cutover validation evidence, rollback runbook and owner-approved live acceptance blockers.

## Before/after report template

Copy this table into the #237/#239 follow-up comment or PR description after
capturing matching windows:

```markdown
| Field                               | Baseline | After |
| ----------------------------------- | -------- | ----- |
| Period (start–end)                  |          |       |
| Days covered                        |          |       |
| Region / currency / tax basis       |          |       |
| Total known cost                    |          |       |
| Idle vs active usage                |          |       |
| By environment (dev/shared)         |          |       |
| By resource (top drivers)           |          |       |
| Recurring vs usage totals           |          |       |
| Unavailable/stale rows              |          |       |
| Retained cost drivers and tradeoffs |          |       |
| Baseline/target comparison          |          |       |
```
