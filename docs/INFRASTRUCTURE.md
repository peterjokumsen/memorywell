# Infrastructure and provisioning

Azure resource definitions live in the subscription-scoped Bicep files under
`infra/`. Provisioning behavior is implemented by the Go CLI in
`tools/memwell-cli`; check those files for current parameters and ordering.

## Bicep entry points

- `infra/shared.bicep` — shared resource group and budget
- `infra/foundation.bicep` — environment identity, VNet/subnets/private DNS,
  storage, and monitoring foundation
- `infra/databases.bicep` — Key Vault, Cosmos DB, and optional PostgreSQL
- `infra/functions.bicep` — background Workers, web BFF and Static Web App (keyless Flex Consumption + SWA Standard)
- `infra/eventgrid.bicep` — Event Grid Basic domain, direct Storage Queue subscriptions, DLQ/poison alerts

Reusable resource definitions are in `infra/modules/`. The deployment commands
create the environment resource group before deploying templates that declare
it as an existing group.

## Private networking topology

`infra/modules/network.bicep` (deployed by `foundation.bicep`) creates one VNet
per environment with parameterized address prefixes and three active subnets:

- `snet-private-endpoints` (`/24`) for private endpoints.
- `snet-functions` and `snet-bff-functions` (`/24` each, delegated to
  `Microsoft.App/environments`) for the Workers and BFF VNet integration.
- The retired `snet-containerapps` subnet is no longer provisioned by the
  template; an existing live subnet remains until owner-approved retirement.

Private DNS zones are created only for enabled private endpoints:

- Cosmos DB (`privatelink.documents.azure.com`) is always created with its
  private endpoint by default.
- PostgreSQL (`privatelink.postgres.database.azure.com`) is created only when
  both `ENABLE_POSTGRES=true` and `ENABLE_POSTGRES_PRIVATE_ENDPOINT=true`.
- Key Vault (`privatelink.vaultcore.azure.net`) is created only when
  `ENABLE_KEYVAULT_PRIVATE_ENDPOINT=true`.
- Service Bus (`privatelink.servicebus.windows.net`) and Blob
  (`privatelink.blob.core.windows.net`) zones are not provisioned by default:
  the current topology has no Service Bus or Storage private endpoints. Any
  existing zones in live resource groups are left untouched by deployments
  (ARM omission does not delete resources) and can be retired only with owner
  approval after confirming no endpoint depends on them.

- Cosmos DB gets a private endpoint (`Sql` group) by default and its
  `publicNetworkAccess` is disabled when the private endpoint is configured
  (`DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS`, default `true`).
- PostgreSQL (when `ENABLE_POSTGRES=true`) and Key Vault private endpoints are
  implemented with the same reusable `infra/modules/private-endpoint.bicep`
  module but are opt-in
  (`ENABLE_POSTGRES_PRIVATE_ENDPOINT`, `ENABLE_KEYVAULT_PRIVATE_ENDPOINT`,
  default `false`) so existing public firewall/managed-identity paths and cost
  stay controlled until an owner approves the extra endpoints. PostgreSQL DNS
  also requires `ENABLE_POSTGRES=true`; Key Vault DNS follows
  `ENABLE_KEYVAULT_PRIVATE_ENDPOINT`. No Service Bus private endpoint or DNS
  zone is provisioned by default.
- The Workers and BFF Function Apps use their delegated subnets for outbound
  private endpoint resolution.

### Private network cost notes

Planning estimates vary by region; validate current Azure pricing before
enabling optional endpoints:

| Item                                  | Approximate monthly cost                | Notes                                                                                 |
| ------------------------------------- | --------------------------------------- | ------------------------------------------------------------------------------------- |
| VNet, subnets, DNS links              | $0                                      | Azure does not charge for the VNet/subnet resources                                   |
| Private endpoint                      | ~$0.01/hour (~$7.30/month) per endpoint | Billed hourly plus data processed (~$0.01/GB)                                         |
| Private DNS zone                      | ~$0.50/month per zone                   | Plus a small query charge; only zones for enabled endpoints are created               |
| Cosmos DB private endpoint            | ~$7.30/month                            | Required for the default private Cosmos topology                                      |
| Postgres/Key Vault optional endpoints | ~$7.30/month each                       | Enable only when the service must be isolated; keep RBAC/Entra auth and TLS otherwise |

The chosen default keeps only the Cosmos DB endpoint (the data store flagged
by Sonar) always enabled, retains independent authorization/CORS/TLS on all
services, and makes the other endpoints configurable for stricter network
isolation. Live changes require owner approval; no deployment is run by
validation checks.

## Provisioning flow

1. Copy `.env.example` to the ignored `.env` and fill in the required
   subscription, environment, and location values. `tools/memwell-cli/internal/config` owns
   resource naming and loads this file.
2. Run `./tools/shims/provision all` for the shared and environment resources.
   Foundation outputs include the VNet/subnet and private DNS zone IDs, the
   StorageV2 account and the Storage Queue route names. PostgreSQL is optional
   and disabled by default; set `ENABLE_POSTGRES=true` and
   `POSTGRES_ADMIN_PASSWORD` before provisioning when the mirror is required.
   The environment-only entry point is `./tools/shims/provision env` when
   shared resources already exist.
3. Use `--action what-if` to preview Bicep deployments without publishing code
   or container images. Dependent environment templates use
   `.provision-outputs.json`, so a full what-if cascade requires outputs from a
   previous successful foundation deployment. `--bicep-only` applies Bicep but
   skips code/image publication.
4. `./tools/shims/memwell provision env` writes deployment outputs to the ignored
   `.provision-outputs.json`; subsequent publish commands consume those outputs.

Provisioning caches successful step results under
`~/.cache/memorywell/memorywell-<base>-<env>-provision-cache.json` (override
with `PROVISION_CACHE_FILE`). Re-runs skip steps whose templates are unchanged
and whose resource group still exists, printing `[cache-hit]`. Use
`--ignore-cache` (aliases `--no-cache`, `--skip-cache`, `--force`) or set
`IGNORE_PROVISION_CACHE=1` to force a full re-run. Caching is bypassed for
`--action what-if` and `--bicep-only`.

`./tools/shims/memwell provision env` provisions the foundation, databases,
Event Grid and Functions/BFF/SWA layers in that order so publisher endpoints
and queue subscriptions exist before publication, and publishes the Workers,
BFF and web projects on a normal create run. `./tools/shims/memwell provision`
first provisions shared resources (shared resource group and budget; no
runtime registry) and then the environment. Deployment modes are `all` and
`databases`. No Docker build, GHCR/ACR token or API container image is
required.

The background Workers app and BFF run on the .NET 10 isolated worker from
`backends/workers` and `backends/bff`; shared logic lives in `backends/core`.
Their Flex Consumption runtime is declared as `dotnet-isolated` in the
corresponding Bicep modules; `./tools/shims/memwell publish functions` and
`./tools/shims/memwell publish bff` publish the matching .NET projects.

### Direct messaging provisioning

- `infra/modules/storage.bicep` creates the eight logical queues (`cadence`,
  `transcription`, `memory-writer`, `memory-digest`, `guardian-review`,
  `owner-review`, `alias-requested`, `alias-updated`), their `<queue>-poison`
  partners and the existing `eventgrid-dlq` blob container in the environment
  StorageV2 account. Foundation outputs `messagingQueueNamesCsv`.
- `infra/modules/eventgrid.bicep` creates the Event Grid Basic domain with a
  system-assigned managed identity, explicit domain topics, one StorageQueue
  subscription per consumed route using
  `deliveryWithResourceIdentity`/`deadLetterWithResourceIdentity`, least-
  privilege queue-sender/blob roles on the environment storage account and
  30-attempt/24h retry. There are no
  webhook destinations, Function keys or handshake routes; `invite.claimed` is
  provisioned with no consumer.
- `infra/modules/functions.bicep` removes Service Bus settings and grants the
  Function identity Storage Queue Data Message Processor on the consumed and
  poison queues; the existing account-level queue role remains for keyless
  `AzureWebJobsStorage` host state. `infra/modules/dlqalert.bicep` alerts on
  poison queue depth and Event Grid delivery failures/dead letters.
- Provisioning fails before creating Event Grid subscriptions if the
  foundation's queue route output is missing/incomplete. Provision cache
  fingerprints include all `infra/` templates/modules and route inputs so
  transitive template changes cannot be skipped. Event Grid deployment retries
  transient RBAC-propagation failures a bounded number of times and returns
  permanent failures immediately.
- No Function keys are read and no app-setting patch step is performed:
  Event Grid is provisioned before Functions/API so `EVENT_GRID_DOMAIN_ENDPOINT`
  is applied directly by the templates. No live Service Bus namespace is
  deleted by provisioning or teardown automation; owner-approved drain,
  reconciliation and legacy cleanup are tracked in #341. See
  [`EVENTS.md`](EVENTS.md) and
  [`adr/0005-direct-storage-queue-delivery.md`](adr/0005-direct-storage-queue-delivery.md).

## Validation and teardown

- Validate all Bicep and parameter files with `./tools/shims/validate bicep`
  (legacy all-files compile; `BICEP_MODE=az|bicep|auto` is preserved).
- The inferred `infra` Nx targets wrap the same `memwell validate bicep`
  implementation:
  - `pnpm exec nx run infra:build` compiles every owned `.bicep` and
    `.bicepparam` file, including referenced modules, into an ephemeral
    temporary directory (no source-side JSON).
  - `pnpm exec nx run infra:lint` runs static analysis and fails on diagnostics.
  - `pnpm exec nx run infra:format:check` checks formatting without modifying
    sources.
  - `pnpm exec nx run infra:format` writes formatted files in place and is not
    cached.
  - Nx targets require the standalone `bicep` CLI (`>= 0.48.1`, matching the
    workspace toolchain pin `0.48.1`; newer versions are accepted with a warning)
    and depend on `memwell-cli:build`. All validation targets are cacheable
    except `format`; the Bicep CLI version is a runtime cache input.
- Local module/import/`using`/load references create Nx project dependency
  edges and cache inputs; immutable external `br:`/`ts:` references are
  restored before build/lint, while mutable or unresolved references are
  reported and disable caching conservatively. See
  [`NX_WORKSPACE.md`](NX_WORKSPACE.md) for the supported syntax and cache
  contract.
- CI runs the inferred `build`, `lint` and `format:check` targets inside the
  unified `ci nx-validate` affected/full graph (`--targets
lint,build,format:check,test:coverage`); the legacy standalone Bicep steps
  and `build/bicep` GitHub Actions cache were removed after parity was
  verified. `format` remains an explicit local, non-cacheable target.
- Run read-only resource validation with `./tools/shims/validate resources`
  (includes Application Insights configuration and recent telemetry ingestion),
  or telemetry-only probes with `./tools/shims/validate telemetry`. See
  [`OBSERVABILITY.md`](OBSERVABILITY.md).
- Provisioning runs preflight checks by default; use `--skip-preflight` to bypass.
- Post-deploy smoke validation runs automatically after environment provisioning; shared-only provisioning does not probe environment resources. Use `--skip-verify` to opt out.
- `./tools/shims/teardown` deletes the environment resource group; the shared
  group is retained unless explicitly requested. Key Vault purge behavior is
  documented in the CLI and [`CI_TEARDOWN.md`](CI_TEARDOWN.md).
- Use `./tools/shims/cost --days N [--format text|json|markdown]` for
  read-only cost visibility grouped by environment, resource, service/meter
  and cost type. See [`HOSTING.md`](HOSTING.md) for baseline assumptions,
  unavailable/stale data handling and the before/after report template.
- Use `./tools/shims/memwell backup verify` for read-only verification of
  Cosmos continuous/periodic backup policy, PostgreSQL retention, Key Vault
  soft-delete/purge protection and Blob versioning/soft-delete; see
  [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md) for RPO/RTO, restore drill and
  reconciliation evidence.
- The scheduled GitHub teardown workflow and its OIDC setup are documented in
  [`CI_TEARDOWN.md`](CI_TEARDOWN.md).

Do not treat a Bicep resource definition as proof that it is deployed in every
environment. See [`HOSTING.md`](HOSTING.md) and live Azure state for deployment
status.

## Cost guardrails and idle cost

- Runtime container registries/ACR are no longer provisioned or required by
  product provisioning/publish paths. Existing live ACR resources in
  `rg-<base>-shared` are not deleted by template omission and remain until
  owner-approved retirement; see [`HOSTING.md`](HOSTING.md) and ADR 0006.
  The shared resource group, budget alerts and other safeguards remain.
- PostgreSQL Flexible Server (B1ms) is optional via `ENABLE_POSTGRES=true`
  (default `false`); when disabled, no server/DSN secret is managed and apps
  omit `POSTGRES_CONNECTION_STRING` and use the in-memory mirror fallback.
  Existing servers are left untouched unless explicitly torn down. New
  defaults provision no Service Bus namespace (direct Event Grid → Storage
  Queue delivery replaces the Standard base fee); existing live namespaces are
  retained until owner-approved drain/reconciliation. Storage remains
  StorageV2/LRS rather than adding a dedicated messaging service.
- SWA stays on the Standard SKU because bringing your own Functions requires
  Standard.
- Expected idle cost when no environment is deployed: **$0** compute with no
  always-on resources; a retained legacy ACR may still incur its historical
  fixed fee until owner-approved retirement.
- Budget notifications are wired via `infra/modules/budget.bicep` with
  configurable `budgetAmount`, `budgetContactEmails`, `budgetContactRoles`,
  `budgetThresholds` (default 50/80/100%) and `budgetForecastThresholds`
  (default 100%) on the shared deployment. Budgets are alerts, not spending
  caps; see [`HOSTING.md`](HOSTING.md).
- Log Analytics daily cap and scale-to-zero settings are defined in the
  monitoring module; verify with `./tools/shims/validate resources`.
