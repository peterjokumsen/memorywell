# ADR 0007: Deployment profiles for networkless dev and private staging/production

- Status: accepted
- Issue: #394 (Wave 2 #279, cost epic #237, production readiness #282)
- Date: 2026-12-24
- Coordinates: #141, #341, #366, #384, #393, #240/#88, #239, #347

- Amended by ADR 0008: optional PostgreSQL/Workers/DLQ details below are historical; the BYOAI target uses the single BFF and Cosmos-only data while preserving deployment profiles.

## Context

The previous template created a VNet, three delegated/private subnets and a
Cosmos private endpoint/private DNS zone in every environment, including
development. Each private endpoint is billed hourly (planning baseline
~$0.01/hour = $7.30 per 730-hour month) plus ~$0.50/month per private DNS zone,
about **$7.80/month per endpoint/zone pair** at continuous dev uptime. VNet and
subnet resources themselves are free. Development also recreated the full
private topology on every cold provision and had a repository-global outputs
file, publish cache and unscoped SWA name, allowing cross-environment state
confusion.

## Decision

Adopt one central profile contract in Bicep (`infra/_types.bicep`) and Go
(`tools/memwell-cli/internal/config/profile.go`), selected by `ENVIRONMENT`:

| Profile   | Network / private DNS         | Cosmos public access | Lifecycle / data class           | Notes                                                     |
| --------- | ----------------------------- | -------------------- | -------------------------------- | --------------------------------------------------------- |
| `dev`     | No VNet, subnets or endpoints | Enabled              | `disposable` / `synthetic`       | Keyless scoped RBAC stays mandatory; zero always-ready.   |
| `staging` | Full private topology         | Disabled             | `protected` / `synthetic`        | Production-like networking; on-demand; approved teardown. |
| `prod`    | Full private topology         | Disabled             | `persistent` / `family`          | Never disposable; never auto-torn down.                   |
| `test`    | Full private topology         | Disabled             | `persistent` / `family` (legacy) | Compatibility for existing deployments; not disposable.   |

The Go CLI defaults/overrides are resolved centrally. Conflicting overrides
fail before any Azure mutation: dev rejects private-endpoint flags and
attempts to disable Cosmos public access; staging/prod/test reject public
Cosmos fallback and missing network outputs. Bicep mirrors these invariants with
checked inputs that fail the deployment rather than silently creating public
resources. `test` is documented as legacy compatibility and is never
automatically reclassified as disposable or synthetic.

### Dev-only network exception

Dev is the explicit low-cost exception: no VNet, delegated subnets, Cosmos
private endpoint, private DNS zone/link, or Function VNet integration. The
foundation emits explicit empty network outputs; dependent templates ignore
stale network outputs in dev and never pass private endpoint IDs or flags.
Existing live network resources are not deleted by ARM omission; retiring them
requires a separate owner-approved inventory, detach verification and cleanup.

Residual dev risk: Cosmos and Storage retain public endpoints. This is accepted
only because dev is disposable/synthetic and still enforces managed identity,
`disableLocalAuth: true`, least-privilege data-plane RBAC, TLS, no anonymous
blob access, explicit application CORS and authenticated BFF/owner membership
authorization. No real family data is permitted in dev or staging.

### Staging production parity

Staging has the same network/auth topology as production: VNet, delegated
Function subnets, Cosmos private endpoint and private DNS, Functions outbound
integration, Cosmos public access disabled, explicit private DNS checks and
linked SWA/BFF auth. Optional PostgreSQL/Key Vault private endpoints are only
created when their flag and DNS output are present. Staging uses synthetic
fixtures only and is tagged `protected`/`synthetic`; deletion requires an
explicit `staging` teardown allowlist entry and a protected operator identity
scoped to the staging resources. Scheduled nightly teardown targets dev only.

### Isolation, provenance and publishing

Outputs, publish cache, provision cache, deployment state and resource names
are isolated by subscription, base name and environment. Outputs include
provenance `{subscriptionId, baseName, environment, profile}`; mismatched
files and explicit override files without provenance are rejected. Legacy
repository-global `.provision-outputs.json` / `.publish-cache.json` files are
never silently consumed; re-provisioning writes the isolated path.

Static Web App names are environment-scoped (`web-<base>-<environment>`). A
read-only legacy lookup (`web-<base>`) remains only for existing dev/prod
deployments with a warning. Staging/prod publish uses the signed-in deployment
identity for storage and SWA operations, omits interactive role grants/waits,
and validates storage data access, manifest rendering and BFF/SWA linkage.

### Dev-only capability contract for #393

`ENABLE_DEV_SYNTHETIC_USERS` defaults off and is valid only when the resolved
profile is dev with disposable/synthetic classification. Go validation rejects
it elsewhere; Bicep passes `DEV_SYNTHETIC_USERS_ENABLED=false` outside dev and
fails closed on conflicting inputs. #393 remains separately implemented.

## Lifecycle, migration and rollback

- **Existing dev deployments:** a fresh deploy creates a new environment-scoped
  SWA and omits network resources without deleting existing ones. Confirm any
  old SWA usage; retire old network resources only with owner approval.
- **Existing `test` deployments:** remain `persistent`/`family` with private
  networking; no tag or data-class relabeling occurs automatically.
- **Staging:** provision/teardown only via protected manual workflow or CLI with
  explicit confirmation, explicit `staging` allowlist, dry-run inventory and
  resource/tag classification. Never delete prod/shared/family/unknown or
  mixed-tag groups.
- **Rollback:** restore the previous validated template/CLI revision; failures
  propagate non-zero and are never cached as success. No deployment, cleanup
  or production migration is authorized by this decision alone.

## Cost and validation evidence

- Planning estimate avoided at continuous dev uptime: **~$7.80/month** for the
  default Cosmos endpoint + DNS pair; each optional independently enabled
  endpoint + zone pair can add up to ~$7.80/month. Regional prices, actual
  uptime, DNS query/data charges and staging added costs change the bill.
  Nightly dev teardown further reduces dev hours; staging is on demand.
- Capture actual spend only with read-only
  `./tools/shims/memwell cost --days 30 --format json`; read-only inventory via
  `./tools/shims/memwell validate resources` and teardown dry-run. Cold
  provisioning timings (network, databases, Functions, publish) and cached
  reruns must be recorded from real runs; "several minutes" is a hypothesis,
  not measured evidence.
- Verification covers Bicep build/lint/format, Go profile/provision/publish/
  teardown tests, mocked create/cache/what-if/retry flows, and fetch-only
  template checks. Live owner-approved staging/cost timing validation remains
  outstanding; no fabricated billing or timing numbers are claimed.
