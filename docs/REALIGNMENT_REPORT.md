# Realignment report (Phase 10)

> **Historical report:** this captures an earlier realignment baseline. The
> BYOAI cutover (#545/#547–#552) later retired `backends/workers`, Event Grid,
> queues, PostgreSQL/pgvector and internal AI agents; see
> [ADR 0008](adr/0008-byoai-cutover.md).

> Historical audit snapshot. The repository-owned .NET backend runtime was
> later migrated to Python 3.11 by ADR 0007 (#487–#493).

## Inventory

- Frontends: `apps/web`, `apps/web-angular`
- Services: `backends/workers`, `backends/bff`, `backends/core` (the legacy `backends/api` host was retired in #366)
- Shared types: `libs/ts-lib-api-types`
- Operations: `scripts/`, `infra/`, `.github/workflows/`, and `bruno/`
- Documentation: `docs/` and the repository `README.md` / `AGENTS.md`

## Documentation drift findings

- The root README and roadmap carried obsolete phase status and process
  descriptions. `PLAN.md` now owns the roadmap/phase contract and no longer
  duplicates task status.
- Workspace, infrastructure, BFF, and data-store docs named old paths or
  services (including a .NET backend and Redis) not present in the current
  workspace/templates. These were reconciled against package metadata, source,
  Bicep, and scripts.
- Event, media, and observability docs described planned end-to-end flows as
  implemented. They now distinguish provisioned resources from handlers that
  remain stubs.
- Detailed UX, as-built architecture, hosting/cost, and verification material
  was separated from `PLAN.md` into focused documents.
- Exam-oriented wording was removed from the project overview and roadmap.

## Process audit and fixes

- CI previously omitted the existing Functions tests and React lint check. A
  test-only Functions requirements file and CI job were added; the web job now
  runs oxlint.
- The Functions test imported a removed `http_admin` module. It now tests the
  current invite-claim stub.
- Publish scripts referenced obsolete `web/`, `bff/`, and `functions/` paths.
  They now target `apps/web`, `backends/bff`, and `backends/workers`.
- Container discovery once searched top-level directories; the runtime
  container/API host and discovery path were retired in #366.
- Provisioning now deploys Workers, BFF and SWA without a runtime container
  image (the API Container App path was retired in #366); Bicep-only and
  what-if runs skip code publication.
- Seed and test comments referenced Redis and phase-step documents that no
  longer exist. They now describe the Cosmos/PostgreSQL implementation and its
  current verification docs.
- The CI teardown instructions now match the workflow's `SHARED_LOCK` default
  and current naming/configuration behavior.

## Validation

- API pytest: **31 passed, 1 skipped**
- BFF pytest: **1 passed**
- Functions pytest: **2 passed**
- Scripts pytest: **44 passed**
- React Vitest: **26 passed**; build passed; oxlint passed with two existing
  fast-refresh warnings
- Angular Vitest: **2 passed**; build passed
- Bicep validation: **34 files compiled**
- `pre-commit run --all-files`: passed
- Bash syntax, ShellCheck, and `scripts/check logging`: passed
- Documentation duplication check: **0 clones**
- Local Markdown link check and `git diff --check`: passed

## Follow-ups

- `apps/web-angular` has local tests/builds but no dedicated CI job.
- Several event-driven Functions handlers and Event Grid routes are still
  stubs; see `EVENTS.md` and `VOICE_PHOTO_PIPELINE.md`. The docs do not claim
  those flows are end-to-end.
- The BFF currently allows anonymous HTTP access and wildcard CORS. Production
  authorization and an explicit CORS policy remain requirements.
- Direct `provision env` runs use the configured `IMAGE` or the template's
  sample-image default. The full `provision` (all) path builds and supplies the
  API image.
- A full `--action what-if` cascade depends on `.provision-outputs.json` from a
  prior foundation deployment; a clean environment cannot preview every
  dependent template in one pass yet.
- Live Azure verification remains manual because it requires credentials and
  billable resources.
