# Phase 11 — Migrate Python APIs to .NET with REPR

> **Historical phase brief:** the later BYOAI cutover (#545/#547–#552) retired
> `backends/workers`, messaging/event/queue processing, PostgreSQL/pgvector and
> internal AI agents. See [ADR 0008](../adr/0008-byoai-cutover.md) for the
> current architecture; this file preserves the #487–#493 migration record.

> Historical phase record. The backend layout was consolidated in #366: the
> standalone API was retired and projects now live under `backends/bff`,
> `backends/workers` and `backends/core` (see ADR 0006 and
> `docs/API_CONSOLIDATION.md`).

## Goal

Replace the repository's Python API services with .NET implementations that
preserve current externally observable behavior and Azure integrations. Organize
HTTP use cases using REPR (Request–Endpoint–Response) vertical slices.

## Status

Implementation and local validation are complete on `phase-11-migration`.
Phase 10 is merged; awaiting human review.

## Target

- ASP.NET Core on .NET 10 for `backends/bff`/`backends/workers`.
- .NET 10 Azure Functions isolated worker for `backends/bff` and
  `backends/workers`.
- REPR endpoints: a request/contract, an endpoint handler, and a response for
  each use case. Use constructor-injected dependencies for Cosmos, HTTP clients,
  telemetry, and other integrations; avoid adding a generic controller/service
  layer without a concrete need.
- Register every .NET service and test project in Nx with the official
  `@nx/dotnet` plugin; verify inferred targets and project references through
  the Nx project graph.
- Keep `scripts/` and its seed/verification tools on Python 3.11; they are
  utilities, not API services.

## Scope and compatibility

- Migrate all HTTP, timer, Service Bus, Event Grid, and Cosmos change-feed
  handlers currently hosted by the Python services.
- Preserve existing routes, methods, status codes, request/response shapes,
  OpenAPI schemas, Cosmos data shape, Function trigger names, and configuration
  keys unless a contract change is separately approved.
- Keep the BFF OpenAPI generation flow compatible with `libs/ts-lib-api-types` and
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

## Contract baseline

- **AI API:** `GET /health`, `GET /ready`, `POST /uploads`, `POST /prompts`,
  `POST /memories`, `GET /memories/{chronicle_id}`, plus the nine entity proxy
  collections/items and `POST /invites/claim`. The conversation memory routes
  take precedence over the generic entity proxy at `/memories` and
  `/memories/{id}` in the existing FastAPI route order. JSON request and
  response property names use snake_case; prompt and memory operations are
  single-shot and in-memory as currently implemented.
- **BFF:** collection and item CRUD for households, chronicles, contributors,
  invites, prompts, memories, transcripts, flags, and aliasHistory. Preserve
  `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, and `OPTIONS`; list filters,
  required-field checks, Cosmos partition keys, soft deletion, anonymous
  access, wildcard CORS, and `/api/openapi.json`.
- **Background Functions:** preserve `timer_cadence`, `cosmos_changefeed`,
  `sb_guardian`, `sb_transcription`, `http_invite_claim`, and `event_logger`,
  including schedules, bindings, names, configuration prefixes, and existing
  logging/stub behavior. The trigger catalog in `docs/EVENTS.md` remains the
  source for known unimplemented business flows.

## Checklist

- [x] Record route, payload, status-code, OpenAPI, and trigger contracts for
      `backends/bff`/`backends/workers`, `backends/bff`, and `backends/workers`.
- [x] Establish the .NET 10 solution/project layout, isolated Functions
      configuration, logging/telemetry, dependency injection, test conventions,
      and Nx C# project discovery.
- [x] Migrate the web BFF CRUD/OpenAPI routes to .NET isolated Functions and
      verify Cosmos behavior and generated TypeScript compatibility.
- [x] Migrate FastAPI endpoints and Prompter/Curator/Guardian/RAG modules to
      ASP.NET Core REPR endpoints with parity tests.
- [x] Migrate Functions HTTP and event triggers to the .NET isolated worker,
      preserving bindings, schedule, identity-based settings, and current stub
      behavior where business logic is not implemented.
- [x] Update CI, local development, provisioning/publish scripts, and service
      documentation for .NET builds and tests.
- [x] Remove superseded Python API code, requirements, and CI jobs; keep Python
      scripts and their tests intact.
- [x] Run the migration validation gates and document any remaining parity or
      Azure integration gaps.

## Ordered steps

1. Capture current API and trigger contracts, including known stubs and gaps.
2. Add the .NET solution, per-service projects, Nx C# plugin, dependency
   injection, configuration, telemetry, and test setup.
3. Migrate the BFF and verify its OpenAPI and Cosmos CRUD contract.
4. Migrate the FastAPI endpoints and AI modules using REPR slices.
5. Migrate the HTTP, timer, Service Bus, and Cosmos-trigger Functions.
6. Switch CI, local commands, provisioning/publishing, and documentation to
   .NET.
7. Remove superseded Python API projects after parity checks and complete the
   phase validation.

## File outline

- `backends/bff/` — ASP.NET Core API and tests
- `backends/workers/` — .NET isolated Functions and tests
- `backends/bff/` — .NET isolated Functions BFF and tests
- `MemoryWell.sln`, `@nx/dotnet` setup in `nx.json`/`package.json`, and
  `.github/workflows/ci.yml`
- `scripts/` publish/provisioning updates
- `docs/ARCHITECTURE.md`, `docs/WEB_API_BFF.md`, `docs/EVENTS.md`,
  `docs/TESTING.md`, `docs/INFRASTRUCTURE.md`, and repository `AGENTS.md`
- Regenerated API types through existing generation commands; do not hand-edit
  generated files

## What changed

- Replaced the three Python API services with .NET 10 projects: an ASP.NET Core
  REPR API and two isolated-worker Functions apps.
- Added parity tests for API agent logic/routes, BFF CRUD/OpenAPI behavior, and
  Function stub contracts. Preserved the existing trigger metadata and names.
- Added the official `@nx/dotnet` plugin. Nx discovers all six application/test
  projects and infers build, test, publish, and run targets from their `.csproj`
  files and project references.
- Updated Flex runtime declarations, CI, publish/dev scripts, local settings
  templates, API container build, service docs, and regenerated shared API
  types. Removed only service Python implementations/dependencies; Python
  seeding and verification utilities remain.

## Why

The migration removes Python runtime services while keeping existing contracts
and known stubs stable. Nx now provides one project graph and affected build/test
workflow across the TypeScript and C# parts of the monorepo.

## ELI5

The backend services now run on .NET instead of Python. The web-facing routes
and background triggers keep their existing names and behavior, and Nx can see
and build/test all of the new C# projects.

## Validate

- Baseline Python tests passed before removal: API 31 passed / 1 skipped, BFF 1
  passed, Functions 2 passed.
- `dotnet test MemoryWell.sln --no-restore`: 22 passed (BFF/Workers/Core
  Functions).
- `pnpm exec nx run-many -t build test -p "backends-bff,backends-bff-tests,backends-workers,backends-workers-tests,backends-core,backends-core-tests" --parallel=3`: 9 tasks
  succeeded. `nx show projects` confirmed all six .NET projects are discovered;
  the Nx project graph includes test-to-application references.
- Nx-inferred publish targets succeeded for the ASP.NET Core API and both
  isolated Functions apps.
- `dotnet format MemoryWell.sln --verify-no-changes --no-restore`: passed.
- A running BFF host served the 18-path OpenAPI contract; the existing
  `libs/ts-lib-api-types` generator regenerated `libs/ts-lib-api-types/src/generated.ts`.
- A running Functions host loaded all six triggers and returned the unchanged
  invite-claim stub response. The ASP.NET Core API served health and OpenAPI.
- Cosmos CRUD also passed a local emulator round-trip for create, read, list,
  patch, and soft delete using an isolated temporary database, which was then
  removed. No Azure resource deployment or live-cloud integration was run.
- `pnpm install --frozen-lockfile`, `pre-commit run --all-files`,
  `pnpm docs:dup`, `./scripts/validate bicep` (34 files), shell syntax,
  ShellCheck, logging self-check, React tests/build, and the 44 Python script
  tests passed. No vulnerable NuGet packages were reported.
- Production authorization/CORS remains a documented follow-up; no Azure
  resource deployment was performed.

## Demo before proceeding

Show the React client using the migrated BFF with unchanged generated API
contracts, exercise a migrated API REPR endpoint, and demonstrate the migrated
Functions host indexing its triggers. Human reviews the parity results and
validation report before merging the phase PR.
