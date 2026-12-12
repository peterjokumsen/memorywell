# AGENTS.md — MemoryWell

MemoryWell is a family memory and knowledge platform. The product roadmap and
phase execution contract live in `docs/PLAN.md`; UX intent is in `docs/UX.md`;
the as-built system overview is in `docs/ARCHITECTURE.md`; and cross-cutting
verification scenarios are in `docs/TESTING.md`. Phase scope, ordered steps,
execution notes, and status live in `docs/phase-<n>/_brief.md`; phases do not
use separate step documents. Detailed implementation and operations guidance
lives in the focused topic documents under `docs/`. Update the authoritative
document rather than duplicating its status or rules here.

## Stack & Layout

- **Stack:** Nx monorepo using pnpm 12.21, Node 24, and the official
  `@nx/dotnet` C# plugin. React 19 + Vite primary PWA, Angular 22 transition
  PWA, .NET 10 ASP.NET Core API, .NET 10 Azure Functions isolated-worker BFF
  and background Functions, OpenAPI-generated TypeScript types, and Azure
  infrastructure in Bicep. Repository utility scripts remain Python 3.11.
- **Paths:** `apps/web` (React PWA), `apps/web-angular` (Angular PWA),
  `libs/api-types` (generated API types), `bffs/web-bff` (.NET isolated Azure
  Functions BFF), `backends/api` (.NET 10 ASP.NET Core AI API),
  `backends/functions` (.NET isolated background Functions), `infra/` (Bicep),
  `scripts/` (Python seeding and utilities), and `bruno/` (API collection).
- See `docs/ARCHITECTURE.md` for the system map and topic documents such as
  `docs/INFRASTRUCTURE.md`, `docs/DB_SCHEMA_CURRENT.md`, and
  `docs/WEB_API_BFF.md` for further detail.

## Commands

- **Install:** `pnpm install` at the repository root and install the .NET 10
  SDK. Python dependencies remain only for `scripts/`.
- **Nx/.NET:** `pnpm exec nx show projects`; run
  `pnpm exec nx run-many -t build test -p "MemoryWell.*"`. Restore with
  `dotnet restore MemoryWell.sln`.
- **API:** `pnpm dev:api` starts the ASP.NET Core service on port `8000`.
- **Web:** `cd apps/web && npm run build` (`tsc -b && vite build`);
  `cd apps/web && npm test` (single file:
  `npx vitest run src/components/Chat.test.tsx`);
  `cd apps/web && npm run lint`.
- **Angular:** `cd apps/web-angular && npm run build`;
  `cd apps/web-angular && npm test`.
- **Scripts:** From `scripts`, run
  `pip install -r seed-requirements.txt && pytest -q`.
- **API types:** `cd libs/api-types && npm run generate` (requires the BFF on
  port `7071`).
- **Python scripts:** Run Ruff and pytest from `scripts/`.
- **Docs:** `pnpm docs:dup`.
- **Pre-commit:** `pre-commit run --all-files`.
- **Phase checks:** Run affected Nx/.NET tests and builds, Python script tests,
  `./scripts/validate-bicep.sh`, `bash -n` on shell scripts,
  `shellcheck --severity=warning scripts/*.sh`,
  `./scripts/check-logging.sh`, and `pnpm docs:dup`.
- **Development:** `pnpm dev:all` (Cosmos, Azurite, BFF, and web); or
  `pnpm dev:cosmos`, `pnpm dev:azurite`, `pnpm dev:bff`, `pnpm dev:api`, and
  `pnpm dev:web`.

## Phase Workflow

Follow the phase execution contract in `docs/PLAN.md` and `docs/AGENTS.md`.
Before implementation, review the active phase brief; do not extend scope to
undocumented or later-phase work. Implement the documented phase one step at a
time on its `phase-<n>-<brief-description>` branch. Validate each step and
record the `## What changed`, `## Why`, `## ELI5`, and `## Validate` sections in
the phase brief. Run the applicable phase checks before opening one PR for the
phase. Stop for human validation; the agent does not merge.

## Guardrails & Gotchas

- **Generated types:** Do not hand-edit `apps/web/src/api/types.generated.ts`,
  `libs/api-types/src/generated.ts`, or other generated files; regenerate them
  from the BFF OpenAPI document.
- **OpenAPI flow:** BFF `/api/openapi.json` → `libs/api-types`.
- **Testing:** .NET services use `dotnet test` through Nx; Python scripts use
  pytest; React and Angular use Vitest. Run affected service tests and relevant
  build/lint checks before finishing.
- **Formatting:** Python uses Ruff (E/F/I/UP/B), 100 columns, double quotes,
  and four-space indentation. TS/JS uses Prettier, 100 columns, two-space
  indentation, double quotes, and trailing commas; line endings are LF.
- **Infrastructure:** Validate Bicep changes with
  `./scripts/validate-bicep.sh`.

## Git & Safety Boundaries

- **Branching:** Never commit to `main`; use feature branches or the phase
  branch defined by the phase workflow.
- **Commits:** Conventional Commits, imperative, at most 72 characters
  (for example, `feat(scope): add feature`, `fix: correct behavior`, or
  `docs: clarify setup`).
- **Do not edit manually:** `pnpm-lock.yaml`, `package-lock.json`, generated
  types, `__pycache__`, build artifacts, or `.env` files.
- **Secrets:** Use `.env.example` as the template; never commit `.env` or
  secrets.

<!-- nx configuration start-->
<!-- Leave the start & end comments to automatically receive updates. -->

## General Guidelines for working with Nx

- For navigating/exploring the workspace, invoke the `nx-workspace` skill first - it has patterns for querying projects, targets, and dependencies
- When running tasks (for example build, lint, test, e2e, etc.), always prefer running the task through `nx` (i.e. `nx run`, `nx run-many`, `nx affected`) instead of using the underlying tooling directly
- Prefix nx commands with the workspace's package manager (e.g., `pnpm nx build`, `npm exec nx test`) - avoids using globally installed CLI
- You have access to the Nx MCP server and its tools, use them to help the user
- For Nx plugin best practices, check `node_modules/@nx/<plugin>/PLUGIN.md`. Not all plugins have this file - proceed without it if unavailable.
- NEVER guess CLI flags - always check nx_docs or `--help` first when unsure

## Scaffolding & Generators

- For scaffolding tasks (creating apps, libs, project structure, setup), ALWAYS invoke the `nx-generate` skill FIRST before exploring or calling MCP tools

## When to use nx_docs

- USE for: advanced config options, unfamiliar flags, migration guides, plugin configuration, edge cases
- DON'T USE for: basic generator syntax (`nx g @nx/react:app`), standard commands, things you already know
- The `nx-generate` skill handles generator discovery internally - don't call nx_docs just to look up generator syntax

<!-- nx configuration end-->
