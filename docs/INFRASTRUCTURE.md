# Infrastructure and provisioning

Azure resource definitions live in the subscription-scoped Bicep files under
`infra/`. Provisioning behavior is implemented by the Go CLI in
`tools/memwell-cli`; check those files for current parameters and ordering.
The target BYOAI topology is defined in
[ADR 0008](adr/0008-byoai-cutover.md); retirement/cleanup rules for existing
live resources are in [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).

## Bicep entry points

- `infra/shared.bicep` — shared resource group and budget
- `infra/foundation.bicep` — environment identity, VNet/subnets/private DNS
  (private profiles), storage and monitoring foundation
- `infra/databases.bicep` — Key Vault and Cosmos DB
- `infra/functions.bicep` — single Python BFF Function App (keyless Flex
  Consumption) and Static Web App (Free SKU default; explicit `SWA_SKU=Standard`
  fallback with recorded blocker)

Reusable resource definitions are in `infra/modules/`. The deployment commands
create the environment resource group before deploying templates that declare
it as an existing group. There is one Functions API deployable; background
Workers, Event Grid, queue/DLQ, PostgreSQL/pgvector and optional Secret modules
were removed from the target templates by #552.

## Deployment profiles

`ENVIRONMENT` selects the centrally resolved profile (`infra/_types.bicep` and
`tools/memwell-cli/internal/config/profile.go`):

- `dev` — low-cost networkless profile: no VNet, subnets, Cosmos private
  endpoint, private DNS zone/link or BFF VNet integration. The foundation emits
  explicit empty network outputs and dev rejects private-network overrides.
  Public endpoints still use managed identity, Cosmos `disableLocalAuth: true`,
  least-privilege data-plane RBAC, TLS, no anonymous blob access, explicit
  application CORS and authenticated BFF/API authorization. Dev grants the
  configured `DEVELOPER_OBJECT_ID` scoped Cosmos DB Data Contributor access for
  operator tooling; staging/test/prod do not. Synthetic/disposable tags apply.
- `staging` — production-parity private networking with synthetic
  `protected`/`synthetic` tags and on-demand lifecycle. Cosmos public access is
  disabled and missing/invalid private outputs fail closed, never falling back
  to public. Deletion requires explicit `staging` allowlist approval, dry-run
  inventory and a protected operator identity scoped to staging.
- `prod` — persistent `persistent`/`family` profile with private networking;
  never disposable or auto-torn down.
- `test` — legacy compatibility only; keeps private networking and
  `persistent`/`family` tags. Existing test/family resources are never
  automatically reclassified or treated as disposable.

`ENABLE_DEV_SYNTHETIC_USERS` is the #393 deployment capability contract: default
off, valid only on the dev disposable/synthetic profile, rejected by Go for
other profiles and forced `false` in staging/test/prod. Non-dev authentication
uses Entra External ID bearer-token validation configured through
`ENTRA_EXTERNAL_ID_ISSUER`, `ENTRA_API_CLIENT_ID`, `ENTRA_TENANT_ID`,
`ENTRA_JWKS_URI`, `ENTRA_DISCOVERY_URL`, `MCP_RESOURCE_URL`,
`MCP_AUTHORIZATION_SERVERS`, `INTEGRATION_ALLOWED_SCOPES` and
`INTEGRATION_ALLOWED_CLIENT_IDS`; see
[AUTH_IDENTITY.md](AUTH_IDENTITY.md). Changes to these values invalidate the
functions provisioning cache fingerprint.

See [ADR 0007](adr/0007-deployment-profiles.md) for the profile decision,
migration and rollback policy.

## Private networking topology

`infra/modules/network.bicep` is conditionally deployed by `foundation.bicep`
only when the resolved profile enables networking (staging/test/prod). It
creates one VNet per environment with parameterized address prefixes and two
active subnets:

- `snet-private-endpoints` (`/24`) for private endpoints.
- `snet-bff-functions` (`/24`, delegated to `Microsoft.App/environments`) for
  the single BFF Function VNet integration.

Previously deployed environments may still contain retired subnets such as
`snet-functions` or `snet-containerapps`; omission does not delete them. Retain
until owner-approved cleanup.

Private DNS zones are created only for enabled private endpoints inside private
profiles; dev creates none:

- Cosmos DB (`privatelink.documents.azure.com`) is always created with its
  private endpoint in staging/test/prod.
- Key Vault (`privatelink.vaultcore.azure.net`) is created only when
  `ENABLE_KEYVAULT_PRIVATE_ENDPOINT=true`.
- Historical PostgreSQL/Service Bus/Blob DNS zone IDs are no longer consumed by
  the target topology. Any existing zones in live resource groups are left
  untouched by deployments (ARM omission does not delete resources) and can be
  retired only with owner approval after confirming no endpoint depends on them.

- In staging/test/prod, Cosmos DB gets a private endpoint (`Sql` group) and its
  `publicNetworkAccess` is disabled. In dev no endpoint or DNS zone is created,
  public access remains enabled and `disableLocalAuth: true` keeps keyless
  scoped RBAC mandatory. Supplying private inputs or disabling public access in
  dev fails the template.
- Private-profile templates fail closed when required subnet/DNS outputs are
  missing or a public Cosmos fallback is configured; the CLI validates the same
  invariants before mutation.
- Key Vault private endpoint is opt-in in private profiles
  (`ENABLE_KEYVAULT_PRIVATE_ENDPOINT`, default `false`) using the shared
  `infra/modules/private-endpoint.bicep` module; Key Vault DNS follows the flag.
  Dev rejects it.
- In private profiles the BFF Function uses `snet-bff-functions` for outbound
  private endpoint resolution; dev passes an empty subnet ID and creates no VNet
  integration.

### Private network cost notes

Planning estimates vary by region; validate current Azure pricing before
enabling optional endpoints:

| Item                        | Approximate monthly cost                | Notes                                                                                 |
| --------------------------- | --------------------------------------- | ------------------------------------------------------------------------------------- |
| VNet, subnets, DNS links    | $0                                      | Azure does not charge for the VNet/subnet resources                                   |
| Private endpoint            | ~$0.01/hour (~$7.30/month) per endpoint | Billed hourly plus data processed (~$0.01/GB)                                         |
| Private DNS zone            | ~$0.50/month per zone                   | Plus a small query charge; only zones for enabled endpoints are created               |
| Cosmos DB private endpoint  | ~$7.30/month                            | Required in default private profiles (staging/test/prod); omitted in dev              |
| Key Vault optional endpoint | ~$7.30/month                            | Enable only when the service must be isolated; keep RBAC/Entra auth and TLS otherwise |

At continuous dev uptime the networkless default avoids the Cosmos endpoint +
DNS pair, a planning baseline of **~$7.80/month** (~$0.01/hour per endpoint for
730 hours + ~$0.50/month DNS). Each independently enabled optional endpoint +
zone pair can add up to ~$7.80/month. VNet/subnets are free; regional rates,
actual deployed duration, DNS/data charges and staging's added private topology
change the actual bill, and nightly dev teardown further reduces dev hours.
These are planning assumptions, not measured billing or promise of provisioning
duration; record real spend with `./tools/shims/memwell cost --days 30 --format
json` when authorized and available. No deployment is run by validation checks.

## Provisioning flow

1. Copy `.env.example` to the ignored `.env` and fill in the required
   subscription, environment and location values (plus Entra/MCP identifiers
   when validating delegated auth). `tools/memwell-cli/internal/config` owns
   resource naming and loads this file.
2. Run `./tools/shims/provision all` for the shared and environment resources.
   Foundation outputs include the VNet/subnet and private DNS zone IDs, the
   StorageV2 account and the BFF deployment container. The environment-only
   entry point is `./tools/shims/provision env` when shared resources already
   exist.
3. Use `--action what-if` to preview Bicep deployments without publishing code
   or container images. Dependent environment templates use
   `.provision-outputs.json`, so a full what-if cascade requires outputs from a
   previous successful foundation deployment. `--bicep-only` applies Bicep but
   skips code publication.
4. `./tools/shims/memwell provision env` writes deployment outputs to the
   isolated `.memwell/<subscription>/<base>/<environment>/outputs.json` (or
   `PROVISION_OUTPUTS_FILE`) with subscription/base/environment/profile
   provenance; subsequent publish commands consume matching outputs only.
   Legacy `.provision-outputs.json` and `.publish-cache.json` files are never
   silently reused across environments; re-provision to migrate.

Provisioning caches successful step results under
`~/.cache/memorywell/memorywell-<subscription>-<base>-<env>-provision-cache.json`
(override with `PROVISION_CACHE_FILE`). Publish caches live under
`.memwell/<subscription>/<base>/<env>/publish-cache.json` (override with
`PUBLISH_CACHE_FILE`). Fingerprints include profile/network flags and
dependency outputs; cache hits are rejected if the resource group is missing
and a failed write never records success. Re-runs skip steps whose templates and
effective profile inputs are unchanged, printing `[cache-hit]`. Use
`--ignore-cache` (aliases `--no-cache`, `--skip-cache`, `--force`) or set
`IGNORE_PROVISION_CACHE=1` to force a full re-run. Caching is bypassed for
`--action what-if` and `--bicep-only`.

`./tools/shims/memwell provision env` provisions the foundation, databases and
Functions/BFF/SWA layers in that order, then publishes the BFF and web projects
on a normal create run. `./tools/shims/memwell provision` first provisions
shared resources (shared resource group and budget; no runtime registry) and
then the environment. Deployment modes are `all` and `databases`. No Docker
build, GHCR/ACR token, worker Function App, Event Grid deployment, PostgreSQL
deployment or API container image is required.

The single BFF runs on the Python 3.11 Functions v2 runtime from `backends/bff`;
shared deterministic logic lives in the `memorywell-core` Python wheel built
from `backends/core`. Its Flex Consumption runtime is declared as `python`
`3.11` in `infra/modules/bff-function.bicep`. `./tools/shims/memwell publish
bff` and `./tools/shims/memwell publish web` produce clean Linux staging
artifacts (pinned `requirements.txt`, shared Core wheel and package manifest)
and deploy with Core Tools remote build (`--build remote`) and Static Web App
deployment, preserving keyless identities, VNet integration and direct bearer/
CORS/Entra configuration. Retired `publish functions` and `--only eventgrid`
paths fail validation rather than silently no-oping.

The Static Web App target uses the Free SKU (`infra/modules/swa.bicep`) with
direct browser-to-API calls; see [HOSTING.md](HOSTING.md) for the Free feasibility
decision and any recorded Standard fallback blocker.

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
lint,build,format:check,test:coverage`).
- Run read-only resource validation with `./tools/shims/validate resources`
  (includes Application Insights configuration and recent telemetry ingestion),
  or telemetry-only probes with `./tools/shims/validate telemetry`. See
  [`OBSERVABILITY.md`](OBSERVABILITY.md).
- Provisioning runs preflight checks by default; use `--skip-preflight` to bypass.
- Post-deploy smoke validation runs automatically after environment provisioning; shared-only provisioning does not probe environment resources. Use `--skip-verify` to opt out.
- `./tools/shims/teardown` deletes the environment resource group; the shared
  group is retained unless explicitly requested. Scheduled teardown targets
  dev only. Staging deletion requires an explicit `staging` allowlist entry,
  protected/synthetic tags and an owner/scoped identity; production is never
  disposable. Key Vault purge behavior is documented in the CLI and
  [`CI_TEARDOWN.md`](CI_TEARDOWN.md).
- Use `./tools/shims/cost --days N [--format text|json|markdown]` for
  read-only cost visibility grouped by environment, resource, service/meter
  and cost type. See [`HOSTING.md`](HOSTING.md) for baseline assumptions,
  unavailable/stale data handling and the before/after report template.
- Use `./tools/shims/memwell backup verify` for read-only verification of
  Cosmos continuous/periodic backup policy, Key Vault soft-delete/purge
  protection and Blob versioning/soft-delete; see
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
- Workers, Event Grid, Storage queues/DLQ, Cosmos leases/consumer-ledger and
  PostgreSQL/pgvector are retired from the target source and templates. Existing
  live instances are left untouched unless explicitly torn down/cleaned up under
  owner approval; no new defaults provision them.
- Storage remains StorageV2/LRS and keeps private originals/derivatives,
  temporary-upload lifecycle, soft delete/versioning and the BFF deployment/host
  container (`bff-deployment`).
- Static Web App defaults to the Free SKU target for static hosting of the
  shell/remotes; it does not host the API. If an owner-approved validation finds
  a blocking Free limit, retain Standard and record the exact reproducible
  blocker, cost and next steps.
- Expected idle cost when no environment is deployed: **$0** compute with no
  always-on resources; a retained legacy ACR or other retired live resources may
  still incur historical fixed fees until owner-approved retirement. Actual
  baseline/after spend must be captured with `memwell cost`; planning figures
  are not measured savings.
- Budget notifications are wired via `infra/modules/budget.bicep` with
  configurable `budgetAmount`, `budgetContactEmails`, `budgetContactRoles`,
  `budgetThresholds` (default 50/80/100%) and `budgetForecastThresholds`
  (default 100%) on the shared deployment. Budgets are alerts, not spending
  caps; see [`HOSTING.md`](HOSTING.md).
- Log Analytics daily cap and scale-to-zero settings are defined in the
  monitoring module; verify with `./tools/shims/validate resources`.
