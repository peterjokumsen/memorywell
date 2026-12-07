# Phase 11 — Migrate Python APIs to .NET with REPR

## Goal

Replace the repository's Python API services with .NET implementations that
preserve current externally observable behavior and Azure integrations. Organize
HTTP use cases using REPR (Request–Endpoint–Response) vertical slices.

## Status

Planned; implementation starts after Phase 10 is merged.

## Target

- ASP.NET Core on .NET 10 for `backends/api`.
- .NET 10 Azure Functions isolated worker for `bffs/web-bff` and
  `backends/functions`.
- REPR endpoints: a request/contract, an endpoint handler, and a response for
  each use case. Use constructor-injected dependencies for Cosmos, HTTP clients,
  telemetry, and other integrations; avoid adding a generic controller/service
  layer without a concrete need.
- Keep `scripts/` and its seed/verification tools on Python 3.11; they are
  utilities, not API services.

## Scope and compatibility

- Migrate all HTTP, timer, Service Bus, Event Grid, and Cosmos change-feed
  handlers currently hosted by the Python services.
- Preserve existing routes, methods, status codes, request/response shapes,
  OpenAPI schemas, Cosmos data shape, Function trigger names, and configuration
  keys unless a contract change is separately approved.
- Keep the BFF OpenAPI generation flow compatible with `libs/api-types` and
  regenerate generated client types through their existing generators.
- Do not silently change the current anonymous-access/CORS behavior during the
  framework migration. Document the production authorization and CORS follow-up
  separately.
- Remove the Python API implementations and their runtime dependencies only
  after parity tests pass and CI/deployment no longer references them.

## Prerequisites

- Phase 10 is merged.
- The current API surface and event/trigger status in
  `docs/WEB_API_BFF.md`, `docs/EVENTS.md`, and `docs/VOICE_PHOTO_PIPELINE.md`
  have been reviewed as the migration baseline.

## Checklist

- [ ] Record route, payload, status-code, OpenAPI, and trigger contracts for
      `backends/api`, `bffs/web-bff`, and `backends/functions`.
- [ ] Establish the .NET 10 solution/project layout, isolated Functions
      configuration, logging/telemetry, dependency injection, and test conventions.
- [ ] Migrate the web BFF CRUD/OpenAPI routes to .NET isolated Functions and
      verify Cosmos behavior and generated TypeScript compatibility.
- [ ] Migrate FastAPI endpoints and Prompter/Curator/Guardian/RAG modules to
      ASP.NET Core REPR endpoints with parity tests.
- [ ] Migrate Functions HTTP and event triggers to the .NET isolated worker,
      preserving bindings, schedule, identity-based settings, and current stub
      behavior where business logic is not implemented.
- [ ] Update CI, local development, provisioning/publish scripts, and service
      documentation for .NET builds and tests.
- [ ] Remove superseded Python API code, requirements, and CI jobs; keep Python
      scripts and their tests intact.
- [ ] Run the migration validation gates and document any remaining parity or
      Azure integration gaps.

## Ordered steps

1. Capture current API and trigger contracts, including known stubs and gaps.
2. Add the .NET solution, per-service projects, dependency injection,
   configuration, telemetry, and test setup.
3. Migrate the BFF and verify its OpenAPI and Cosmos CRUD contract.
4. Migrate the FastAPI endpoints and AI modules using REPR slices.
5. Migrate the HTTP, timer, Service Bus, and Cosmos-trigger Functions.
6. Switch CI, local commands, provisioning/publishing, and documentation to
   .NET.
7. Remove superseded Python API projects after parity checks and complete the
   phase validation.

## File outline

- `backends/api/` — ASP.NET Core API and tests
- `backends/functions/` — .NET isolated Functions and tests
- `bffs/web-bff/` — .NET isolated Functions BFF and tests
- .NET solution/build configuration and `.github/workflows/ci.yml`
- `scripts/` publish/provisioning updates
- `docs/ARCHITECTURE.md`, `docs/WEB_API_BFF.md`, `docs/EVENTS.md`,
  `docs/TESTING.md`, `docs/INFRASTRUCTURE.md`, and repository `AGENTS.md`
- Regenerated API types through existing generation commands; do not hand-edit
  generated files

## Demo before proceeding

Show the React client using the migrated BFF with unchanged generated API
contracts, exercise a migrated API REPR endpoint, and demonstrate the migrated
Functions host indexing its triggers. Human reviews the parity results and
validation report before merging the phase PR.
