# Hosting & Cost

## Goal

Reduce idle hosting cost and variable cost per active household while keeping
the application available, private and recoverable. Idle compute should
approach zero, excluding durable data and necessary safeguards.

## Hosting configuration

- `infra/containerapp.bicep` defines the Static Web App and Container App. The
  Container App scales from zero to one replica (`minReplicas: 0`).
- `infra/functions.bicep` deploys the Functions and BFF apps on Flex
  Consumption with no always-ready instances. Background consumers are
  Storage Queue triggers on the existing environment StorageV2 account; no
  always-ready or warm-up instances are provisioned.
- The Log Analytics workspace has a configurable daily ingestion cap (default
  1 GB/day) and retention (30 days dev / 90 days non-dev where configured);
  keep it aligned with measured telemetry.
- Cosmos DB defaults to **serverless**; `COSMOS_MODE=provisioned` with optional
  `COSMOS_FREE_TIER=true` / `COSMOS_SHARED_THROUGHPUT` (>= 400 RU/s) is
  parameterized for eligible deployments. See
  [ADR 0001](adr/0001-cosmos-hosting-mode.md) for eligibility checks, expected
  vs observed cost assumptions, benchmark thresholds and migration/rollback
  requirements.
- PostgreSQL remains the default vector mirror for now: #238 evaluation found
  local scoped-vector tests but requires live Cosmos/PostgreSQL benchmark and
  #88 restore evidence before any cutover; see
  [ADR 0004](adr/0004-cosmos-only-persistence.md).
- Storage keeps blob versioning/soft delete enabled and separates canonical
  originals (`photos`, `voice-notes`) from regenerable `media-derived` and
  short-lived `temporary-uploads`. Lifecycle policies tier only derivatives and
  expire only temporary uploads; see
  [VOICE_PHOTO_PIPELINE.md](VOICE_PHOTO_PIPELINE.md) and #245.
- Backend hosting keeps the API Container App (`minReplicas: 0`, max 1),
  BFF/background Functions on Flex Consumption with no always-ready instances,
  and SWA Standard for linked-backend auth/roles; consolidation/SWA
  alternatives were evaluated and retained in
  [ADR 0003](adr/0003-backend-hosting.md).
- The current Bicep deployment does not define Redis. The Phase 2 roadmap's
  Redis entry was not implemented in the current templates.
- New defaults provision Event Grid Basic → Storage Queue → Flex Consumption
  without a Service Bus namespace, webhook endpoints or Function keys. Existing
  Standard Service Bus namespaces (if deployed in a subscription) keep their
  base fee until owner-approved drain/reconciliation and decommission; other
  workloads retaining Standard namespaces are unaffected. Historical ~$10/month
  (~$120/year) base-fee planning estimates are not measured savings; record
  observed 30-day evidence via `./tools/shims/cost --days 30 --format json`.
  See [`adr/0005-direct-storage-queue-delivery.md`](adr/0005-direct-storage-queue-delivery.md).
- Budget notifications are deployed by `infra/shared.bicep` through
  `infra/modules/budget.bicep`.

The templates describe configuration, not the live state of every Azure
environment. `./tools/shims/memwell publish web` deploys the frontend to Static
Web Apps; `./tools/shims/memwell provision env` applies the environment Bicep
templates.

## Container image registry (GHCR migration, #128)

- Registry selection is `REGISTRY` or `IMAGE_REGISTRY` (**`ghcr` default for new
  environments**, `acr` explicit rollback). `GHCR_OWNER` or
  `GITHUB_REPOSITORY` supplies the owner; `GHCR_TOKEN` or `GITHUB_TOKEN`
  supplies the publish PAT. Tokens are sent to `docker login` via stdin and
  `--password` values are redacted from command logs; never commit them or
  echo them in outputs. Preflight/provision fails before mutation if the GHCR
  owner or token is missing.
- With `REGISTRY=ghcr` (default), `publish containers` builds locally with
  `docker build` and pushes to `ghcr.io/<owner>/<image>:<tag>` using immutable
  `<env>-<timestamp>-publish` and mutable tags, then updates Container Apps
  with `az containerapp registry set` and immutable image references.
- Runtime pulls use a private GHCR read PAT stored in Key Vault
  (`GHCR_TOKEN_SECRET_NAME`, default `ghcr-token`) and wired through databases
  outputs into the Container App secret/registry configuration. Public GHCR
  packages can use anonymous pulls only after confirming image contents/scans
  contain no `.env`, secrets, seed data or private family data; private GHCR
  with a least-privilege read token is the safer default. Use a publish token
  scoped to `write:packages` for the repository and a separate read-only token
  for runtime pulls.
- `deployAcr` is **optional and false by default** (`shared.bicep` and
  `shared.bicepparam`); shared provisioning passes `DEPLOY_ACR=false` for the
  GHCR default so new environments provision no ACR. Explicit `REGISTRY=acr`
  (and `DEPLOY_ACR=true`) preserves ACR publish/pull and rollback compatibility.
  Existing shared ACR resources remain until owner-approved retirement after
  confirming no environment/tag depends on them; ARM omission is not deletion.
  Record the observed registry saving via #239 rather than assuming a fixed
  monthly amount.
- Image hygiene: `.dockerignore` excludes `.env*`, tests, `.git` and publish
  metadata; verify image layers/config and scan before any public visibility.
  Publish, pull, health/readiness and rollback are validated with immutable
  image references.

## Cost and safety guardrails

- Cost strategy favors Cosmos DB serverless, scale-to-zero compute, Functions
  Flex Consumption without always-ready instances, direct Storage Queue
  messaging without a Standard Service Bus default, and a Log Analytics daily
  cap. Redis is not part of the current Bicep deployment.
- Cosmos mode expected costs (planning assumptions only; verify current
  regional pricing) are recorded in
  [ADR 0001](adr/0001-cosmos-hosting-mode.md): serverless per-RU/storage vs
  provisioned 400 RU/s fixed charge vs eligible provisioned free tier.
  Observed costs remain pending #239 capture; never present expected numbers
  as observed.
- The earlier **~$50–90/month while running** figure is a planning estimate,
  not measured or guaranteed current spend. Use Azure cost data and the budget
  alerts for current estimates.
- `./tools/shims/memwell teardown` is the teardown path between study sessions;
  teardown is allowlisted, classification-gated and fail-closed. See
  [CI_TEARDOWN.md](CI_TEARDOWN.md).
- Keep secrets out of the repository. Use ignored local environment files and
  the configured Azure secret-management path for deployed resources.
- Backups are a safeguard, not a cost-cutting target: Cosmos uses continuous
  backup by default, PostgreSQL retains >= 7 days while present, and Blob
  keeps versioning/soft delete. Verify with
  `./tools/shims/memwell backup verify`; see
  [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md).
- AI model calls are measured by pseudonymous household/agent with versioned
  cost estimates, configurable household/agent quotas and embedding/
  transcription caches; see [`AI_USAGE.md`](AI_USAGE.md). Quota exhaustion
  preserves memory capture and flags deferred safety review rather than
  dropping data.
- Configure explicit CORS origins with `CORS_ALLOWED_ORIGINS` (for example the
  Static Web App URL). The API and BFF reject or omit wildcard/any-origin CORS
  policies.
- ACR is optional (`deployAcr` param, default `false`; GHCR is the default
  registry) and teardownable via `teardown --shared --allow-shared-delete`;
  explicit `REGISTRY=acr` preserves the rollback path. Idle cost target is $0
  when no ACR is provisioned or an existing one is retired; see #128 for the
  GHCR migration.
- Foundation creates a VNet with Container Apps, Function App integration and
  private endpoint subnets. Cosmos DB uses a private endpoint and has public
  network access disabled by default. Private DNS zones are created only for
  enabled endpoints: Cosmos by default, PostgreSQL only with
  `ENABLE_POSTGRES=true` and `ENABLE_POSTGRES_PRIVATE_ENDPOINT=true`, Key Vault
  only with `ENABLE_KEYVAULT_PRIVATE_ENDPOINT=true`. Unused Service Bus and Blob
  DNS zones are no longer provisioned by default; existing live zones remain
  untouched. See [`INFRASTRUCTURE.md`](INFRASTRUCTURE.md) for topology and
  ~$7.30/month per endpoint cost notes. Live changes require owner approval
  (#141).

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
when no environment is deployed and the optional ACR is removed; small active
household target **$10–20/month** excluding durable data and safeguards where
possible. Keep durable data, backups, monitoring and security safeguards.

## Resource inventory and retention classes

Inventory deployed resources with `./tools/shims/validate resources` (read-only
probes) and inspect the teardown dry-run inventory with
`./tools/shims/teardown --dry-run --purge-vault` (requires classification tags).
"Read-only cost workflow" script:

1. Confirm no orphaned/always-on resources: Container App `minReplicas: 0`,
   Flex Consumption without always-ready instances, no unused shared ACR or
   stale storage, and no extra revisions/replicas.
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

## Before/after report template

Copy this table into the #237 follow-up comment or PR description after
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
