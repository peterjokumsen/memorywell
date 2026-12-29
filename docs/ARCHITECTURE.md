# Architecture (as built)

This document describes repository components and boundaries that exist in the
current codebase. It is not a target-state design. Planned changes belong in
[`PLAN.md`](PLAN.md) and their phase briefs; implementation details belong in
the focused documents linked below.

> **Target cutover in progress (#545/#546):** [ADR 0008](adr/0008-byoai-cutover.md)
> defines the single-cutover BYOAI architecture (deterministic domain services,
> Entra External ID delegated auth, versioned contributor API, thin MCP adapter,
> single HTTP Functions host and SWA Free target). The inventory below records
> the baseline until each stacked implementation PR updates its owning docs.

## Components

| Component                     | Location                     | Responsibility                                                                                                                                                                                                                                                                                                    |
| ----------------------------- | ---------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Web host shell                | `apps/web-shell`             | Angular 22 Native Federation host; non-blocking session startup, navigation, Easy Auth, host-only federation bootstrap with lazy manifest/remote routing and immutable hashed shell asset caching.                                                                                                                |
| Web feature remotes           | `apps/web-*`                 | 7 independently deployable Angular 22 micro-frontends (`dashboard`, `timeline`, `capture`, `chat`, `review`, `admin`, `admin-invite-claim`).                                                                                                                                                                      |
| Mobile app (planned)          | _(future)_                   | React Native mobile client consuming shared framework-agnostic libraries.                                                                                                                                                                                                                                         |
| Shared web & core libs        | `libs/*`                     | Framework-agnostic (`ts-lib-api-types`, `ts-lib-domain`, `ts-lib-api-client`) and Angular (`web-lib-auth`, `web-lib-ui`).                                                                                                                                                                                         |
| Web BFF                       | `backends/bff`               | Python 3.11 Azure Functions (v2 programming model) app; authoritative HTTP API: CRUD, invite claim, review, prompt generation, upload metadata, memory compatibility, health and OpenAPI. Session/dashboard services assemble eagerly; AI, event, media and invite-claim services initialize lazily on first use. |
| Background Workers            | `backends/workers`           | Python 3.11 Azure Functions (v2 programming model) host for timer, Storage Queue, Cosmos change-feed and event-processing work.                                                                                                                                                                                   |
| Shared backend Core           | `backends/core`              | Non-deployable Python 3.11 package with domain agents, persistence, events, invites, security and telemetry shared by BFF and Workers.                                                                                                                                                                            |
| Shared API types              | `libs/ts-lib-api-types`      | TypeScript types generated from the BFF OpenAPI document.                                                                                                                                                                                                                                                         |
| Infrastructure                | `infra`                      | Azure resources described with Bicep (Flex Consumption BFF/Workers, Static Web App, data, messaging, identity, monitoring).                                                                                                                                                                                       |
| Automation and API collection | `tools/memwell-cli`, `bruno` | Azure automation CLI, seeding, and BFF HTTP requests.                                                                                                                                                                                                                                                             |

## Platform

The infrastructure code targets Azure and is authored in Bicep. The repository
contains definitions for the app, data, messaging, identity, and monitoring
layers. A resource definition does not by itself mean that the resource is
deployed in every environment; consult `INFRASTRUCTURE.md` and `HOSTING.md` for
deployment and hosting details. The former standalone API and Container App
were retired by #366 (ADR 0006); repository-owned backends were migrated from
.NET to Python by #487–#493 (ADR 0007). No product runtime container image or
legacy SDK/build tooling is required.

## Integration boundaries

- The BFF publishes `/api/openapi.json`; `libs/ts-lib-api-types` generates shared
  TypeScript API types from it.
- The Python backend workspace lives under `backends/` (`uv` lock, Ruff,
  Pyright, pytest/pytest-cov) with canonical Nx projects `backends-core`,
  `backends-bff` and `backends-workers` tagged `platform:python`. Public Nx
  targets are `lint`, `build`, `format:check`, `format`, `test`,
  `test:coverage`, `typecheck` and `package`; BFF and Workers explicitly depend
  on Core. CI planning/coverage/Sonar selects these projects from Nx metadata.
- The web application and BFF are separate projects. See
  [`WEB_API_BFF.md`](WEB_API_BFF.md) for the BFF endpoints, authentication and
  authorization rules, explicit CORS configuration, and local-development
  details.
- Shared domain agent, persistence, event, invite, security and telemetry logic
  lives in `backends/core` and is consumed as a workspace dependency (and Core
  wheel during artifact publish) by BFF and Workers so authorization and agent
  behavior do not diverge. Route/consumer mapping and
  retirement evidence live in [`API_CONSOLIDATION.md`](API_CONSOLIDATION.md)
  and [ADR 0006](adr/0006-consolidate-bff-retire-api.md).
- Background worker behavior is implemented in `backends/workers`. See
  [`EVENTS.md`](EVENTS.md) for the event catalog and documented message flows.
- Azure resource definitions and provisioning procedures are maintained in
  [`INFRASTRUCTURE.md`](INFRASTRUCTURE.md) and
  [`HOSTING.md`](HOSTING.md).

## Focused architecture references

- Data stores and schema: [`DB_SCHEMA_CURRENT.md`](DB_SCHEMA_CURRENT.md)
- Events and message flows: [`EVENTS.md`](EVENTS.md)
- Web API boundary: [`WEB_API_BFF.md`](WEB_API_BFF.md)
- API consolidation inventory: [`API_CONSOLIDATION.md`](API_CONSOLIDATION.md)
- Voice and photo processing: [`VOICE_PHOTO_PIPELINE.md`](VOICE_PHOTO_PIPELINE.md)
- Observability: [`OBSERVABILITY.md`](OBSERVABILITY.md)
- Hosting and cost controls: [`HOSTING.md`](HOSTING.md)

These references contain implementation details and may describe phase-specific
work. Use the code and infrastructure definitions to verify current behavior;
phase briefs indicate work status.
