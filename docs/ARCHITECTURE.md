# Architecture (as built)

This document describes repository components and boundaries that exist in the
current codebase after the BYOAI cutover ([ADR 0008](adr/0008-byoai-cutover.md),
#545–#552). Implementation details belong in the focused documents linked
below.

## Components

| Component                     | Location                        | Responsibility                                                                                                                                                                                                                                                                      |
| ----------------------------- | ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Web host shell                | `apps/web-shell`                | Angular 22 Native Federation host; non-blocking session startup, navigation, Entra External ID OIDC/PKCE sign-in, host-only federation bootstrap with lazy manifest/remote routing and hashed shell asset caching.                                                                  |
| Web feature remotes           | `apps/web-*`                    | 7 independently deployable Angular 22 micro-frontends (`dashboard`, `timeline`, `capture`, `integrations`, `review`, `admin`, `admin-invite-claim`). `web-integrations` ("Connect AI") manages delegated scopes/grants and revocation.                                              |
| Mobile app (planned)          | _(future)_                      | React Native mobile client consuming shared framework-agnostic libraries.                                                                                                                                                                                                           |
| Shared web & core libs        | `libs/*`                        | Framework-agnostic (`ts-lib-api-types`, `ts-lib-domain`, `ts-lib-api-client`) and Angular (`web-lib-auth`, `web-lib-ui`).                                                                                                                                                           |
| Web BFF / single HTTP API     | `backends/bff`                  | Python 3.11 Azure Functions (v2 programming model) app; authoritative HTTP surface: manual CRUD, invite claim, human review/report, private media, session/bootstrap, versioned `/api/v1` contributor API, `/api/mcp` adapter, grants, health and OpenAPI.                          |
| Shared backend Core           | `backends/core`                 | Non-deployable Python 3.11 package with deterministic domain services (memory/alias), persistence, deterministic media, invites, owner bootstrap, authorization, JWT/JWKS verification, grants/audit/rate limiting, telemetry. No AI/model, worker, queue or Event Grid dependency. |
| Shared API types              | `libs/ts-lib-api-types`         | TypeScript types generated from the BFF OpenAPI document.                                                                                                                                                                                                                           |
| Contributor skill             | `skills/memorywell-contributor` | Portable harness-agnostic skill describing safe MCP/API use of the contributor integration contract.                                                                                                                                                                                |
| Infrastructure                | `infra`                         | Azure resources described with Bicep (single Flex Consumption BFF Functions API, Static Web App Free target, Cosmos/Storage/Key Vault, identity/network/monitoring).                                                                                                                |
| Automation and API collection | `tools/memwell-cli`, `bruno`    | Azure automation CLI, seeding, validation, cost/backup tooling and BFF HTTP requests including `/api/v1`.                                                                                                                                                                           |

## Platform

The infrastructure code targets Azure and is authored in Bicep. The repository
contains definitions for the app, data, identity, network and monitoring layers.
A resource definition does not by itself mean that the resource is deployed in
every environment; consult `INFRASTRUCTURE.md` and `HOSTING.md` for deployment
and hosting details. The former standalone API/Container App was retired by
#366 (ADR 0006); repository-owned backends were migrated from .NET to Python by
#487–#493; the BYOAI cutover (#545/#547–#552) retired the background Workers
host, Event Grid, application queues/DLQ, Cosmos change-feed/vector indexing and
optional PostgreSQL mirror. No product runtime container image, AI provider
capacity or legacy SDK/build tooling is required.

## Integration boundaries

- The BFF publishes `/api/openapi.json`; `libs/ts-lib-api-types` generates shared
  TypeScript API types from it.
- The Python backend workspace lives under `backends/` (`uv` lock, Ruff,
  Pyright, pytest/pytest-cov) with canonical Nx projects `backends-core` and
  `backends-bff` tagged `platform:python`. Public Nx targets are `lint`,
  `build`, `format:check`, `format`, `test`, `test:coverage`, `typecheck` and
  `package`; BFF depends on Core. CI planning/coverage/Sonar selects these
  projects from Nx metadata.
- The web application and BFF are separate projects. The browser authenticates
  with Entra External ID (Authorization Code + PKCE) and calls the BFF directly
  with delegated bearer tokens and explicit CORS; it does not rely on a
  SWA-linked `/api` proxy or platform identity headers in non-dev mode. See
  [`WEB_API_BFF.md`](WEB_API_BFF.md), [`AUTH_IDENTITY.md`](AUTH_IDENTITY.md)
  and [`API_V1.md`](API_V1.md).
- Shared deterministic domain, persistence, media, invite, authorization,
  grant/audit and telemetry logic lives in `backends/core` and is consumed as a
  workspace dependency (and Core wheel during artifact publish) by BFF so web
  and contributor API/MCP authorization rules cannot diverge.
- Contributor AI access is bring-your-own-provider: external harnesses use
  `/api/v1` or the thin `/api/mcp` adapter with explicit scoped grants and
  `confirm: true` mutations. See [`MCP_INTEGRATIONS.md`](MCP_INTEGRATIONS.md)
  and [`skills/memorywell-contributor/SKILL.md`](../skills/memorywell-contributor/SKILL.md).
- Manual memory/alias/invite/media/review writes execute synchronously in the
  request path with no event publisher, queue or background consumer. See
  [`EVENTS.md`](EVENTS.md) for the retired messaging map.
- Azure resource definitions, provisioning and owner-gated cleanup are
  maintained in [`INFRASTRUCTURE.md`](INFRASTRUCTURE.md),
  [`HOSTING.md`](HOSTING.md) and
  [`INFRASTRUCTURE_RETIREMENT.md`](INFRASTRUCTURE_RETIREMENT.md).

## Focused architecture references

- Data stores and schema: [`DB_SCHEMA_CURRENT.md`](DB_SCHEMA_CURRENT.md)
- Events and messaging: [`EVENTS.md`](EVENTS.md)
- Web API boundary: [`WEB_API_BFF.md`](WEB_API_BFF.md)
- Contributor API: [`API_V1.md`](API_V1.md)
- Identity and grants: [`AUTH_IDENTITY.md`](AUTH_IDENTITY.md)
- MCP integration: [`MCP_INTEGRATIONS.md`](MCP_INTEGRATIONS.md)
- BYOAI usage/cost boundary: [`AI_USAGE.md`](AI_USAGE.md)
- Voice and photo processing: [`VOICE_PHOTO_PIPELINE.md`](VOICE_PHOTO_PIPELINE.md)
- Observability: [`OBSERVABILITY.md`](OBSERVABILITY.md)
- Hosting and cost controls: [`HOSTING.md`](HOSTING.md)
- Cutover readiness/rollback: [`BYOAI_RELEASE_READINESS.md`](BYOAI_RELEASE_READINESS.md)

These references contain implementation details and may point to historical
phase/ADR records. Use the code and infrastructure definitions to verify current
behavior.
