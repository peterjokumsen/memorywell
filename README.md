# MemoryWell

[![CI](https://github.com/peterjokumsen/memorywell/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/peterjokumsen/memorywell/actions/workflows/ci.yml)
[![Nightly E2E](https://github.com/peterjokumsen/memorywell/actions/workflows/nightly-e2e.yml/badge.svg?branch=main)](https://github.com/peterjokumsen/memorywell/actions/workflows/nightly-e2e.yml)
[![Release](https://github.com/peterjokumsen/memorywell/actions/workflows/release.yml/badge.svg?branch=main)](https://github.com/peterjokumsen/memorywell/actions/workflows/release.yml)

MemoryWell is a family chronicle for preserving text, photos, and voice notes
for children to revisit later.

Browse the [MemoryWell CI Dashboard](https://peterjokumsen.github.io/memorywell/) for the
latest nightly visual report and recent eligible pull request CI dashboards.

## Documentation

- [`docs/PLAN.md`](docs/PLAN.md) — phase roadmap and execution contract
- [`docs/UX.md`](docs/UX.md) — product roles and experience intent
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — as-built component map
- [`docs/BYOAI_RELEASE_READINESS.md`](docs/BYOAI_RELEASE_READINESS.md) — cutover readiness, validation evidence and owner blockers
- [`docs/TESTING.md`](docs/TESTING.md) — cross-cutting verification scenarios
- Focused implementation docs: `docs/INFRASTRUCTURE.md`,
  `docs/DB_SCHEMA_CURRENT.md`, `docs/WEB_API_BFF.md`, `docs/API_CONSOLIDATION.md`, `docs/EVENTS.md`,
  `docs/FRONTEND.md`, `docs/VOICE_PHOTO_PIPELINE.md`, `docs/OBSERVABILITY.md`,
  `docs/API_V1.md`, `docs/AUTH_IDENTITY.md`, `docs/MCP_INTEGRATIONS.md`,
  `docs/INFRASTRUCTURE_RETIREMENT.md`, and `docs/HOSTING.md`
- [`AGENTS.md`](AGENTS.md) — agent commands and repository guardrails
- [`.agents/workflows/README.md`](.agents/workflows/README.md) — canonical
  issue-driven playbooks, OpenCode commands, and portable invocation guide

## Local development

- Install JavaScript dependencies: `pnpm install`
- Install Python backend dependencies:
  `(cd backends && uv sync --frozen --all-packages --all-groups)`
- Test the Python backends:
  `pnpm exec nx run-many -t lint,typecheck,build,format:check,test:coverage -p "backends-core,backends-bff"`
- Start the local stack: `pnpm dev:all` (or run the host and remotes separately
  with `pnpm dev:shell` and `pnpm dev:remotes`)
- Build all Angular apps: `pnpm build:web`
- Test the web workspace: `pnpm test:web`
- Check for stale broken symlinks under `apps/` using the local Nx plugin:
  `pnpm check:web-deps`
- Go CLI tests and infrastructure checks are listed in `AGENTS.md`

## Continuous integration

`.github/workflows/ci.yml` runs pre-commit, BFF/Core/web/tools tests,
the web build and lint, Bicep validation/formatting, shell checks, and
documentation duplication checks.

`.github/workflows/nightly-e2e.yml` runs the full Web and BFF E2E suites with
screenshot capture, comparison and report publication. It runs on its nightly
schedule and manual dispatch, and on main pushes only when Nx reports the
ci-dashboard project as affected.

`.github/workflows/release.yml` automates semantic versioning and GitHub releases
with Nx Release on push to `main` (and via manual dispatch); see
[`docs/RELEASE.md`](docs/RELEASE.md).

`.github/workflows/teardown.yml` manages scheduled Azure teardown; see
[`docs/CI_TEARDOWN.md`](docs/CI_TEARDOWN.md) for setup and operation.

## VS Code

Open the repository/worktree root with `code .`. Install the pinned Node/pnpm
toolchain, run `pnpm install` and `(cd backends && uv sync --frozen --all-packages --all-groups)`.
Install recommended extensions; select the workspace TypeScript version
and the Python interpreter in `backends/.venv` (Python 3.11).

- **Dev: Start** runs the existing local development stack. Follow the local
  prerequisites in the repository documentation, including Docker, Azure
  Functions Core Tools and synthetic local settings. Individual service tasks
  are available. Do not use live settings.
- Once the shell is ready, launch **Debug: Angular application**. For runtime
  BFF debugging, start the local BFF and select its Python Functions worker in
  **Debug: Attach to local Python worker** (OS process-attach permission required).
  **Debug: BFF unit tests** uses the selected uv interpreter. For Go, open a
  Go file and run **Debug: Go package tests** using Delve. These debug entries
  do not deploy or provision.
- Tasks under **Validate** delegate to existing Nx targets or scripts;
  fetch origin/main before affected validation, and use NX_NO_CLOUD=true
  when validating offline. They do not replace the documented quality gates.
- Fixed ports and emulator/container names are shared on the host. Stop
  other worktree services before starting the stack. Never copy secrets or
  local settings into .vscode. No task starts automatically.
