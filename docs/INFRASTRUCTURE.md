# Infrastructure and provisioning

Azure resource definitions live in the subscription-scoped Bicep files under
`infra/`. Provisioning behavior is implemented by the Go CLI in
`tools/memwell-cli`; check those files for current parameters and ordering.

## Bicep entry points

- `infra/shared.bicep` — shared resource group and Azure Container Registry
- `infra/foundation.bicep` — environment identity, VNet/subnets/private DNS,
  storage, and monitoring foundation
- `infra/databases.bicep` — Key Vault, Cosmos DB, and PostgreSQL
- `infra/functions.bicep` — Service Bus, background Functions, and the web BFF
- `infra/eventgrid.bicep` — Event Grid domain and event subscriptions
- `infra/containerapp.bicep` — Container Apps environment/API and Static Web App

Reusable resource definitions are in `infra/modules/`. The deployment commands
create the environment resource group before deploying templates that declare
it as an existing group.

## Private networking topology

`infra/modules/network.bicep` (deployed by `foundation.bicep`) creates one VNet
per environment with parameterized address prefixes and three subnets:

- `snet-containerapps` (`/23`, delegated to `Microsoft.App/environments`) for
  the Container Apps environment.
- `snet-private-endpoints` (`/24`) for private endpoints.
- `snet-functions` and `snet-bff-functions` (`/24` each, delegated to
  `Microsoft.Web/serverFarms`) for the core Functions and BFF VNet integration.

Private DNS zones for Cosmos DB (`privatelink.documents.azure.com`),
PostgreSQL (`privatelink.postgres.database.azure.com`), Service Bus
(`privatelink.servicebus.windows.net`), Key Vault
(`privatelink.vaultcore.azure.net`) and Blob storage
(`privatelink.blob.core.windows.net`) are linked to the VNet.

- Cosmos DB gets a private endpoint (`Sql` group) by default and its
  `publicNetworkAccess` is disabled when the private endpoint is configured
  (`DISABLE_COSMOS_PUBLIC_NETWORK_ACCESS`, default `true`).
- PostgreSQL, Service Bus and Key Vault private endpoints are implemented with
  the same reusable `infra/modules/private-endpoint.bicep` module but are
  opt-in (`ENABLE_POSTGRES_PRIVATE_ENDPOINT`,
  `ENABLE_SERVICEBUS_PRIVATE_ENDPOINT`, `ENABLE_KEYVAULT_PRIVATE_ENDPOINT`,
  default `false`) so existing public firewall/managed-identity paths and cost
  stay controlled until an owner approves the extra endpoints. Enabling a
  service's private endpoint disables its public network access.
- The Container Apps environment uses the infrastructure subnet; the API and
  both Function Apps use their delegated subnets for outbound private endpoint
  resolution.

### Private network cost notes

Planning estimates vary by region; validate current Azure pricing before
enabling optional endpoints:

| Item                                              | Approximate monthly cost                | Notes                                                                                 |
| ------------------------------------------------- | --------------------------------------- | ------------------------------------------------------------------------------------- |
| VNet, subnets, DNS links                          | $0                                      | Azure does not charge for the VNet/subnet resources                                   |
| Private endpoint                                  | ~$0.01/hour (~$7.30/month) per endpoint | Billed hourly plus data processed (~$0.01/GB)                                         |
| Private DNS zone                                  | ~$0.50/month per zone                   | Plus a small query charge; five zones are created                                     |
| Cosmos DB private endpoint                        | ~$7.30/month                            | Required for the default private Cosmos topology                                      |
| Postgres/Service Bus/Key Vault optional endpoints | ~$7.30/month each                       | Enable only when the service must be isolated; keep RBAC/Entra auth and TLS otherwise |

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
   Foundation outputs include the VNet/subnet and private DNS zone IDs passed
   to databases, Functions/BFF, and Container Apps templates.
   The environment-only entry point is `./tools/shims/provision env` when the
   shared ACR already exists.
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

`./tools/shims/memwell provision env` provisions the foundation, databases, Functions/BFF,
Event Grid, and Container Apps/SWA layers, and publishes the containers,
Functions, BFF, and web projects on a normal create run. `./tools/shims/memwell provision` first provisions
the shared ACR, builds the manifest-declared API image with a unique tag, and
passes that image to the environment deployment. When running `provision env`
directly, set `IMAGE` to a previously published image to avoid the template's
sample-image default. Deployment modes are `all`, `container-apps`, and
`databases`; the container-apps mode expects existing database outputs.

The background Functions app and BFF run on the .NET 10 isolated worker.
Their Flex Consumption runtime is declared as `dotnet-isolated` in the
corresponding Bicep modules; `./tools/shims/memwell publish functions` and
`./tools/shims/memwell publish bff` publish the matching .NET projects.

## Validation and teardown

- Validate all Bicep and parameter files with `./tools/shims/validate bicep`.
- Run read-only resource validation with `./tools/shims/validate resources`
  (includes Application Insights configuration and recent telemetry ingestion),
  or telemetry-only probes with `./tools/shims/validate telemetry`. See
  [`OBSERVABILITY.md`](OBSERVABILITY.md).
- Provisioning runs preflight checks by default; use `--skip-preflight` to bypass.
- Post-deploy smoke validation runs automatically; use `--skip-verify` to opt out.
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

- The shared ACR (`acr<base>`, Basic SKU) carries a flat ~$5/month fee even
  with no environment deployed. It is **optional** (`deployAcr` param on
  `shared.bicep`, default `true`; provisioned `false` when `REGISTRY=ghcr`)
  and teardownable via `teardown --shared`, so an idle (no-environment) state
  can incur zero ACR cost. `publish containers` supports `REGISTRY=ghcr`
  (`ghcr.io/<owner>/<image>`) with Key Vault-backed pull credentials; see
  [`HOSTING.md`](HOSTING.md) for auth, hygiene and rollback.
- Postgres Flexible Server (B1ms) and Service Bus (Standard, topics) are
  retained at current tiers because Service Bus topics/subscriptions require
  Standard; Postgres is kept at B1ms for the built-in pooler. Storage is kept
  at 32 GB.
- SWA stays on the Standard SKU because bringing your own Functions requires
  Standard.
- Expected idle cost when no environment is deployed: **$0** (with ACR
  removed/teardown and no always-on resources); with ACR retained, ~$5/month.
- Budget notifications are wired via `infra/modules/budget.bicep` with
  configurable `budgetAmount`, `budgetContactEmails`, `budgetContactRoles`,
  `budgetThresholds` (default 50/80/100%) and `budgetForecastThresholds`
  (default 100%) on the shared deployment. Budgets are alerts, not spending
  caps; see [`HOSTING.md`](HOSTING.md).
- Log Analytics daily cap and scale-to-zero settings are defined in the
  monitoring module; verify with `./tools/shims/validate resources`.
