# ADR 0006: Consolidate HTTP into the BFF and retire the standalone API

- Amended by ADR 0008: BFF consolidation retained; Workers host and SWA-linked/edge-auth assumptions replaced by single API + delegated bearer auth. Original decision retained as historical evidence.
- Original status: accepted — supersedes [ADR 0003](0003-backend-hosting.md)
- Issue: #366 (parent #279 cost wave; coordinates #108, #109, #341, #146)
- Date: 2026-12-23

## Context

ADR 0003 retained a standalone ASP.NET Core API Container App alongside the
Web BFF and background Functions. Since then:

- Browser traffic already uses relative `/api/*` calls terminated by the BFF
  behind Static Web App; no in-repo frontend dependency on the API remains.
- The BFF already owns CRUD, shared Core memory processing, invite claim,
  review and authorization/OpenAPI. The API duplicated orchestration and proxy
  routes.
- The API Container App had public ingress that trusted unsigned principal
  headers, creating a spoofing risk. Container image builds also referenced a
  sibling Core project outside their Docker context and required a separate
  GHCR/ACR runtime lifecycle.
- Expected benefits are fewer deployables, one HTTP contract/contract
  generator, fewer credentials and less maintenance; no guaranteed Azure
  savings are claimed (record actual changes through #239).

## Decision

Consolidate product HTTP behavior into the existing .NET isolated Web BFF on
Flex Consumption and retain the background Workers host and shared Core:

- `backends/bff` (`MemoryWell.Bff`) — SWA-linked HTTP API/BFF: CRUD, invite
  claim, review, prompt generation, upload metadata/event, memory
  compatibility, health/OpenAPI; Easy Auth + explicit CORS + server-side
  authorization.
- `backends/workers` (`MemoryWell.Workers`) — background timer, Cosmos
  change-feed and Storage Queue processing, keyless managed identity.
- `backends/core` (`MemoryWell.Core`) — shared domain, persistence, agents,
  events, security and invite logic; not deployable.
- Static Web App remains Standard and SWA-linked; its module ownership moves
  into `infra/functions.bicep` so SWA is deployed with the app layer rather
  than the retired Container App template.
- Retire the standalone API project, its Dockerfile/container manifest,
  Container Apps environment/subnet, runtime GHCR/ACR pull/publish plumbing
  and redundant API probes from the repository. ARM omission does not delete
  any existing live Azure resource; live retirement requires owner approval.

Canonical Nx project names are path-aligned kebab-case (`backends-bff`,
`backends-bff-tests`, `backends-workers`, `backends-workers-tests`,
`backends-core`, `backends-core-tests`) while .NET assemblies, namespaces and
project files remain `MemoryWell.Bff`, `MemoryWell.Workers`,
`MemoryWell.Core` and their tests. Deployed Azure resource names, identities,
function trigger names and queue names are preserved.

## Security and compatibility gates

- Public API Container App spoofing path is removed. BFF/Workers remain behind
  Easy Auth; CORS is an explicit allowlist and never authentication.
- BFF enforces role, household/chronicle scope, author/privacy visibility and
  invite/review atomicity; negative tests cover unauthenticated, roleless,
  cross-household and cross-chronicle access.
- Prompt/upload/memory compatibility and status contracts (200/201/400/401/
  403/422/429, cancellation, quota and event behavior) are mapped in
  [`../API_CONSOLIDATION.md`](../API_CONSOLIDATION.md).
- No new always-ready/paid services; no runtime container registry or image
  pipeline; the former CI workspace image workflow was later retired by #379 and shared safeguards remain.

## Rollout, rollback and verification

1. Validate local .NET/Go/Nx/Bicep/docs gates and BFF endpoint parity.
2. For an existing environment, deploy the updated Functions/SWA layer and
   verify BFF auth, cold starts, queues/change-feed recovery and SWA linkage;
   confirm any unknown external legacy API consumers before live retirement.
3. Retire the Container App/managed environment/subnet and obsolete registry
   credentials only with explicit owner approval after staging verification;
   never delete shared data, backups, identity, network or monitoring.
4. Rollback restores the previous validated template/CLI revision; failures
   propagate and are never cached as success. Live cost evidence is tracked in
   #239 rather than assumed.

See [`../API_CONSOLIDATION.md`](../API_CONSOLIDATION.md) for the full route and
consumer inventory and the issue #366 acceptance evidence.
