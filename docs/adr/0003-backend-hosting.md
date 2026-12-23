# ADR 0003: Backend hosting consolidation and zero-idle compute

- Status: superseded by [ADR 0006](0006-consolidate-bff-retire-api.md) — originally accepted to keep hosting separation; consolidated BFF topology approved in #366
- Issue: #243 (epic #237)
- Date: 2026-12-21

## Current topology

| Component                                 | Hosting                                                                               | Scale-to-zero                                          | Cost driver                                                                                                          | Auth / boundary                                                                                     |
| ----------------------------------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| API (`backends/api`)                      | Container App (`ca-<base>-<env>`)                                                     | `minReplicas: 0`, `maxReplicas: 1`, 0.25 CPU / 0.5 GiB | Per-second active vCPU/memory + requests when awake; zero idle replicas                                              | Principal auth middleware; explicit CORS; public ingress `/health`, `/ready`, `/openapi.json`       |
| Web BFF (`backends/bff`)                  | Flex Consumption (`FC1`)                                                              | No always-ready instances, max 5 instances             | Per-execution active time/memory + requests; zero idle instances                                                     | Easy Auth (`authsettingsV2` returns 401), OpenAPI, BFF authorization/CORS; linked to SWA as backend |
| Background Functions (`backends/workers`) | Flex Consumption (`FC1`)                                                              | No always-ready instances, max 5 instances             | Per-execution active time/memory + requests; Event Grid/Storage Queue/Storage/Cosmos operations; zero idle instances | Authenticated invite HTTP trigger; managed identity for Cosmos/Storage Queue/Storage/Event Grid     |
| Web frontend                              | Static Web App Standard (`swa.bicep`)                                                 | Static hosting                                         | Standard SKU fixed fee; required for linked Functions/BYO backend                                                    | SWA Easy Auth roles/invites; CORS/redirect configuration                                            |
| Supporting                                | Log Analytics/App Insights, Cosmos, PostgreSQL, Storage/Queues, Key Vault, Event Grid | n/a                                                    | Measured separately via #239                                                                                         | Managed identities and least-privilege roles                                                        |

There are no always-on replicas or always-ready Functions instances in the
current templates. The Container App API can cold-start when idle; Functions
Cold start and SWA linked-backend constraints are part of the acceptance
checks before any change.

## Options compared

| Option                                                                                     | Expected fixed/variable effect                                                                                             | Tradeoffs / blockers                                                                                                                                                                                                                                                                                                                     | Decision                                                                           |
| ------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| **Keep current separation** (API Container App + BFF/Functions Flex + SWA Standard)        | Near-zero idle compute; pay only while active plus durable data/safeguards                                                 | Cold-start latency for first API request; separate deployments to operate                                                                                                                                                                                                                                                                | **Keep**                                                                           |
| Consolidate API and BFF into one Container App / one Function app                          | Potentially fewer deployment surfaces; small fixed/request savings only while topologies overlap                           | API is ASP.NET Core Container App (HTTP proxy/persona); BFF is isolated .NET Function app with Easy Auth/OpenAPI and separate authorization/CORS; merging requires rewriting auth/invite/role/CORS boundaries, health/readiness and independent scaling, and entangles failure domains. No measured savings yet (#239 baseline pending). | Reject for now; revisit if #239 shows material fixed cost with no operational risk |
| Link background Functions to SWA / use SWA managed functions instead of separate Flex apps | Could remove separate Flex plan objects, but Flex consumption has no fixed plan fee when idle; only execution costs remain | Risk to timer/Storage Queue/Cosmos triggers, identity/RBAC boundaries, long-running event work and independent deploy/scale; SWA-managed Functions constraints may not preserve all triggers/identities                                                                                                                                  | Reject; keep Flex Consumption for background and BFF                               |
| Replace SWA Standard with a lower-tier alternative                                         | Saves a fixed SWA fee if another static host is used                                                                       | Standard is required for linked backend/auth integration; must demonstrably preserve linked-backend auth, invite/roles, Easy Auth, CORS and operational safeguards. Static alternatives would need equivalent auth/redirect/CORS/proxy behavior and new operational work.                                                                | Reject unless a measured saving and parity proof justify it; keep SWA Standard     |
| Disable backups/private networking to cut cost                                             | Reduces safeguards                                                                                                         | Violates #88/#141/#237 guardrails                                                                                                                                                                                                                                                                                                        | Never                                                                              |

## Cost model (assumptions; verify #239 baseline)

- **Idle/no environment:** $0 compute when the environment is torn down; shared
  optional ACR is avoided via GHCR (#128); budget/static resources do not keep
  compute warm.
- **Active API:** Container App consumption while at least one replica is awake
  (per-second vCPU/memory) + outbound/requests; `maxReplicas: 1` bounds runaway
  cost but cold-starts after idle. Verify cold-start p95 during active smoke
  tests and measure compute duration/requests via #239.
- **Active BFF/Functions:** Flex Consumption execution time/memory + request
  charges; no always-ready baseline. Verify no hidden polling/traffic keeps
  instances warm (timer runs once daily at 08:00 UTC; no continuous pollers).
- **Storage/network:** deployment packages, logs (daily ingestion cap), and
  storage/blob egress billed separately; retain required safeguards and
  monitoring.
- Expected figures are planning assumptions only. Observed spend must come from
  `memwell cost --days 30` and the #239 report; do not present expected values
  as observed.

## Verification plan

- **Templates:** Bicep compiles with Container App `minReplicas: 0` and Flex
  apps without always-ready instances; validate with
  `BICEP_MODE=bicep ./tools/shims/validate bicep`.
- **Cold start / health:** API `/health` and `/ready` contract tests
  (`ApiParityTests`); smoke probe checks readiness after scale-from-zero and
  records cold-start latency in controlled live validation (owner-approved).
- **Triggers/concurrency/failure recovery:** existing API/BFF/Functions tests
  cover HTTP/auth, timer cadence, Event Grid routes, Storage Queue consumers and
  publish/retry behavior; verify concurrency limits (`maximumInstanceCount: 5`)
  and failed-delivery/DLQ paths under synthetic load; `memwell validate
resources` checks runtime state.
- **Permission boundaries:** managed identity role assignments for Cosmos,
  Storage Queue receiver, Event Grid sender, Storage; Easy Auth 401 on BFF and
  principal auth/CORS on API must remain unchanged; SWA linked-backend auth,
  invite/roles, CORS and redirects are acceptance gates for any future SWA
  change.
- **Cost validation:** compare a representative active/idle 30-day window via
  #239 before/after report. Conditional implementation scope if consolidation
  is later justified: single bounded follow-up issue/PR only after auth parity,
  trigger coverage, failure isolation and measured net savings pass; keep
  existing hosting otherwise.
