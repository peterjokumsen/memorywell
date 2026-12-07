# AGENTS.md — MemoryWell

MemoryWell is a family memory and knowledge platform. The product roadmap and
phase execution contract live in `docs/PLAN.md`; UX intent is in `docs/UX.md`;
the as-built system overview is in `docs/ARCHITECTURE.md`; and cross-cutting
verification scenarios are in `docs/TESTING.md`. Phase scope and execution
status live in `docs/phase-<n>/_brief.md` and the corresponding step documents.
Detailed implementation and operations guidance lives in the focused topic
documents under `docs/`. Update the authoritative document rather than
duplicating its status or rules here.

## Stack & Layout

- **Stack:** Nx monorepo using pnpm 12.21 and Node 24. React 19 + Vite primary
  PWA, Angular 22 transition PWA, Azure Functions Python BFF and admin workers,
  FastAPI/Python AI backend, OpenAPI-generated TypeScript types, and Azure
  infrastructure in Bicep.
- **Paths:** `apps/web` (React PWA), `apps/web-angular` (Angular PWA),
  `libs/api-types` (generated API types), `bffs/web-bff` (Python Azure
  Functions BFF), `backends/api` (FastAPI AI backend), `backends/functions`
  (admin/background functions), `infra/` (Bicep), `scripts/` (seeding and
  utilities), and `bruno/` (API collection).
- See `docs/ARCHITECTURE.md` for the system map and topic documents such as
  `docs/INFRASTRUCTURE.md`, `docs/DB_SCHEMA_CURRENT.md`, and
  `docs/WEB_API_BFF.md` for further detail.

## Commands

- **Install:** `pnpm install` at the repository root. Install Python
  dependencies from each service's requirements file.
- **Web:** `cd apps/web && npm run build` (`tsc -b && vite build`);
  `cd apps/web && npm test` (single file:
  `npx vitest run src/components/Chat.test.tsx`);
  `cd apps/web && npm run lint`.
- **Angular:** `cd apps/web-angular && npm run build`;
  `cd apps/web-angular && npm test`.
- **API:** `cd backends/api && pytest -q` (single file:
  `pytest -q tests/test_api.py`).
- **BFF:** `cd bffs/web-bff && pytest -q`.
- **Functions:** From `backends/functions`, run
  `pip install -r requirements-test.txt && pytest -q`.
- **Scripts:** From `scripts`, run
  `pip install -r seed-requirements.txt && pytest -q`.
- **API types:** `cd libs/api-types && npm run generate` (requires the BFF on
  port `7071`).
- **Python lint/format:** Run `ruff check .` and `ruff format .` from the
  relevant Python service.
- **Docs:** `pnpm docs:dup`.
- **Pre-commit:** `pre-commit run --all-files`.
- **Phase checks:** Run affected tests and builds, `ruff check .`,
  `./scripts/validate-bicep.sh`, `bash -n` on shell scripts,
  `shellcheck --severity=warning scripts/*.sh`,
  `./scripts/check-logging.sh`, and `pnpm docs:dup`.
- **Development:** `pnpm dev:all` (Cosmos, Azurite, BFF, and web); or
  `pnpm dev:cosmos`, `pnpm dev:azurite`, `pnpm dev:bff`, and `pnpm dev:web`.

## Phase Workflow

Follow the phase execution contract in `docs/PLAN.md` and `docs/AGENTS.md`.
Before implementation, review the active phase brief and its ordered step
documents; do not extend scope to undocumented or later-phase work. Implement
the documented phase one step at a time on its
`phase-<n>-<brief-description>` branch. Validate each step, record the
`## What changed`, `## Why`, `## ELI5`, and `## Validate` sections in its step
document, and run the applicable phase checks before opening one PR for the
phase. Stop for human validation; the agent does not merge.

## Guardrails & Gotchas

- **Generated types:** Do not hand-edit `apps/web/src/api/types.generated.ts`,
  `libs/api-types/src/generated.ts`, or other generated files; regenerate them
  from the BFF OpenAPI document.
- **OpenAPI flow:** BFF `/api/openapi.json` → `libs/api-types`.
- **Python tests:** Run pytest from the relevant service directory; tests may
  add that service directory to `sys.path`.
- **Testing:** Python uses pytest; React and Angular use Vitest. Run affected
  service tests and the relevant build/lint checks before finishing.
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
