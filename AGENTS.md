# AGENTS.md — MemoryWell

MemoryWell is a family memory and knowledge platform. The product roadmap and
phase execution contract live in `docs/PLAN.md`; UX intent is in `docs/UX.md`;
the as-built system overview is in `docs/ARCHITECTURE.md`; and cross-cutting
verification scenarios are in `docs/TESTING.md`. Phase scope, ordered steps,
execution notes, and status live in `docs/phase-<n>/_brief.md`; phases do not
use separate step documents. Detailed implementation and operations guidance
lives in the focused topic documents under `docs/`. Update the authoritative
document rather than duplicating its status or rules here.

## Coding Workflow

Every AI coding session must follow this four-step workflow:

1. **Discover & Plan First (No Edits Yet):**
   - Inspect relevant files, existing architectural patterns (Nx project
     boundaries, BFF/API/frontend contracts, OpenAPI type generation), and test
     setups before proposing changes.
   - Output a concise, phased implementation plan listing the exact files to
     modify or create and edge cases to handle.
   - Wait for explicit user approval before modifying files unless instructed
     to execute immediately.

2. **Minimal, Idiomatic Implementation:**
   - Strictly match this repository's detected conventions, naming, types, and
     architecture.
   - Keep diffs small and focused—do not refactor unrelated code or add
     unrequested dependencies.
   - Never leave `TODO` placeholders, stubbed logic, or commented-out dead code.

3. **Verify Before Finishing:**
   - Run the exact lint, type-check, build, and test commands configured in
     this repository for the affected stack(s) after making changes (and run
     `pre-commit run --all-files` or phase checks when applicable).
   - Diagnose and fix any failures before reporting completion.

4. **Concise Summary:**
   - Conclude with a brief bulleted summary of what changed, why, and the
     exact verification commands executed.

## Stack & Layout

- **Stack:** Nx 24 monorepo using pnpm 12.21, Node 24, and the official
  `@nx/dotnet` C# plugin. Angular 22 Native Federation micro-frontends for web
  (with React Native mobile planned), .NET 10 ASP.NET Core API, .NET 10 Azure
  Functions isolated-worker BFF and background Functions, OpenAPI-generated
  TypeScript types, and Azure infrastructure in Bicep. Repository utility
  scripts use Python 3.11.
- **Paths:** `apps/web-shell` (host) and `apps/web-*` (7 remote MFEs),
  `libs/ts-lib-api-types`, `libs/ts-lib-domain`, `libs/ts-lib-api-client`,
  `libs/web-lib-auth`, `libs/web-lib-ui`, `bffs/web-bff` (`MemoryWell.WebBff`,
  .NET isolated Azure
  Functions BFF), `backends/api` (`MemoryWell.Api`, .NET 10 ASP.NET Core AI
  API), `backends/functions` (`MemoryWell.Functions`, .NET isolated background
  Functions), `infra/` (Bicep), `scripts/` (Python seeding and shell
  utilities), and `bruno/` (API collection).
- See `docs/ARCHITECTURE.md` for the system map and topic documents such as
  `docs/INFRASTRUCTURE.md`, `docs/DB_SCHEMA_CURRENT.md`, and
  `docs/WEB_API_BFF.md` for further detail.

## Commands

- **Install:** `pnpm install` at the repository root and install the .NET 10
  SDK (`dotnet restore MemoryWell.slnx`). Python dependencies live in
  `scripts/seed-requirements.txt`.
- **Nx / .NET:** `CI=true pnpm exec nx show projects`; build and test all .NET
  projects with `pnpm exec nx run-many -t build test -p "MemoryWell.*"`.
- **Web MFEs (`apps/web-*` & `libs/*`):**
  - Build all: `pnpm build:web` (`nx run-many -t build -p web-shell,web-*`)
  - Test all: `pnpm test:web` (`nx run-many -t test`)
  - Single app: `CI=true pnpm exec nx build web-shell` / `CI=true pnpm exec nx test web-shell`
- **API Types (`libs/ts-lib-api-types`):** `cd libs/ts-lib-api-types && npm run generate`
  (requires BFF running on port `7071`).
- **Python (`scripts/`):**
  - Lint & format: `ruff check scripts` and `ruff format --check scripts`
  - Test: `cd scripts && pytest -q`
- **Infra, Shell & Docs:**
  - Bicep: `./scripts/validate bicep`
  - Python scripts: `ruff check scripts` and `ruff format --check scripts`
  - Shell (shims only): `bash -n scripts/*` and
    `shellcheck --severity=warning scripts/*` (where applicable)
  - Logging & Docs: `./scripts/check logging` and `pnpm docs:dup`
  - Pre-commit: `pre-commit run --all-files`
- **Development:** `pnpm dev:all` (Cosmos, Azurite, BFF, and web); or
  `pnpm dev:cosmos`, `pnpm dev:azurite`, `pnpm dev:bff` (port `7071`),
  `pnpm dev:api` (port `8000`), and `pnpm dev:web`.

## Guardrails & Gotchas

- **Generated types:** Do not hand-edit `apps/web/src/api/types.generated.ts`,
  `libs/ts-lib-api-types/src/generated.ts`, or other generated files; regenerate them
  from the BFF OpenAPI document.
- **OpenAPI flow:** BFF `/api/openapi.json` → `libs/ts-lib-api-types`.
- **Testing:** .NET services use `dotnet test` through Nx (`MemoryWell.*`);
  Python scripts use `pytest`; React and Angular use Vitest. Run affected
  service tests and relevant build/lint checks before finishing.
- **Formatting:** Python uses Ruff (`E`/`F`/`I`/`UP`/`B`), 100 columns, double
  quotes, and four-space indentation (`pyproject.toml`). TS/JS/Markdown/JSON
  use Prettier, 100 columns, two-space indentation, double quotes, and trailing
  commas; line endings are LF.
- **Infrastructure:** Validate Bicep changes with
  `./scripts/validate-bicep.sh`.

## Git & Safety Boundaries

- **Branching:** Never commit to `main`; use feature branches or the phase
  branch (`phase-<n>-<brief-description>`) defined by `docs/PLAN.md`.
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
