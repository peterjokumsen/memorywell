# MemoryWell

MemoryWell is a family chronicle for preserving text, photos, and voice notes
for children to revisit later.

## Documentation

- [`docs/PLAN.md`](docs/PLAN.md) — phase roadmap and execution contract
- [`docs/UX.md`](docs/UX.md) — product roles and experience intent
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — as-built component map
- [`docs/TESTING.md`](docs/TESTING.md) — cross-cutting verification scenarios
- Focused implementation docs: `docs/INFRASTRUCTURE.md`,
  `docs/DB_SCHEMA_CURRENT.md`, `docs/WEB_API_BFF.md`, `docs/EVENTS.md`,
  `docs/FRONTEND.md`, `docs/VOICE_PHOTO_PIPELINE.md`, `docs/OBSERVABILITY.md`,
  and `docs/HOSTING.md`
- [`AGENTS.md`](AGENTS.md) — agent commands and repository guardrails

## Local development

- Install JavaScript dependencies: `pnpm install`
- Start the local stack: `pnpm dev:all`
- Run the primary web app build/tests/lint: `cd apps/web && npm run build`,
  `npm test`, and `npm run lint`
- Run the Angular transition app: `cd apps/web-angular && npm test` or
  `npm run build`
- Python service tests and infrastructure checks are listed in `AGENTS.md`

## Continuous integration

`.github/workflows/ci.yml` runs pre-commit, API/BFF/Functions/web/scripts tests,
the web build and lint, Bicep validation/formatting, shell checks, and
documentation duplication checks. The Angular transition app currently has
local test/build commands but no dedicated CI job.

`.github/workflows/teardown.yml` manages scheduled Azure teardown; see
[`docs/CI_TEARDOWN.md`](docs/CI_TEARDOWN.md) for setup and operation.
