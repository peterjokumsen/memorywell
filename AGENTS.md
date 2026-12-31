# AGENTS.md — MemoryWell

MemoryWell is a family memory and knowledge platform. All active planning and
work items live in **GitHub Issues** (`peterjokumsen/memorywell`). Architecture,
UX intent, testing, and workflow details live under `docs/` (`docs/PLAN.md`,
`docs/ARCHITECTURE.md`, `docs/UX.md`, `docs/TESTING.md`). Update the
authoritative document rather than duplicating rules here.

## Communication & Brevity

- Keep responses brief unless the user asks for more detail.
- End every turn with a concise bulleted summary of actions done (and
  verification commands executed, if any).

## Coding Workflow

1. **Discover & Plan:**
   - Inspect relevant files, architectural patterns, and test setups first.
   - Post the ordered step plan (files to change and edge cases) as a comment
     on the target GitHub issue, then proceed immediately unless blocked.
2. **Minimal, Idiomatic Implementation:**
   - Match repository conventions, naming, types, and architecture.
   - Keep diffs small and focused; never leave `TODO` placeholders, stubs, or
     commented-out dead code.
3. **Verify Before Finishing:**
   - Run affected lint, type-check, build, and test commands (plus
     `pre-commit run --all-files` when applicable) and fix all failures.
4. **Action Summary:**
   - Conclude with a brief bulleted summary of actions done and verification
     commands run.

## Agent Workflows

Canonical, tool-neutral playbooks for issue-driven sessions live under
[`.agents/workflows/`](.agents/workflows/README.md). Use that index for shared
argument, safety, validation, traceability, and handover rules; existing
skills, sub-agents, and authoritative documents linked there remain the source
of their concerns. Thin OpenCode adapters under `.opencode/commands/` expand
arguments and point to these playbooks rather than duplicating instructions.

| Operation    | OpenCode command           | Playbook                                                                 |
| ------------ | -------------------------- | ------------------------------------------------------------------------ |
| Plan         | `/plan #issue`             | [`.agents/workflows/plan.md`](.agents/workflows/plan.md)                 |
| Implement    | `/implement #issue`        | [`.agents/workflows/implement.md`](.agents/workflows/implement.md)       |
| Validate     | `/validate [scope]`        | [`.agents/workflows/validate.md`](.agents/workflows/validate.md)         |
| Review       | `/review #PR` or `#issue`  | [`.agents/workflows/review.md`](.agents/workflows/review.md)             |
| Resolve      | `/resolve #PR` or `#issue` | [`.agents/workflows/resolve.md`](.agents/workflows/resolve.md)           |
| Housekeeping | `/housekeeping [targets]`  | [`.agents/workflows/housekeeping.md`](.agents/workflows/housekeeping.md) |
| Next         | `/next [--implement]`      | [`.agents/workflows/next.md`](.agents/workflows/next.md)                 |

Use `/resolve` and the existing `ci_pr-watch`/`ci_pr-diagnose`/`ci_attempts`
shims for authoritative current-candidate validation and remediation.
`/monitor-ci` remains Nx Cloud-specific observation/self-healing and cannot
bypass those gates, the three-attempt cap, or no-cloud behavior.

Other coding agents (including Codex) use the plain-language path fallback
documented in [`.agents/workflows/README.md`](.agents/workflows/README.md),
for example `Read .agents/workflows/plan.md and follow it for #477.` Codex
slash-command support is not verified; do not claim it without testing.

## Issue Traceability & Session Accountability

GitHub issues are the shared record of significant work, decisions, and
delivery status. Agents MUST keep the relevant issues current; a chat or
session transcript is not a substitute. This applies to implementation,
investigation, planning, reviews, and operational or configuration work,
including work that produces no code or PR.

- **Before work:** Identify the linked issues and relevant delivery epics;
  review their current scope, acceptance criteria, comments, dependencies,
  and active PRs. Reuse existing issues and PRs where appropriate, coordinate
  overlapping work, and follow the plan-comment requirement above and the
  issue execution contract in [`docs/PLAN.md`](docs/PLAN.md). Create a scoped
  issue when significant work has no existing tracker.
- **During work:** Post concise issue comments at meaningful milestones,
  not just at session end. Record completed work, material technical or
  scope decisions and their rationale, significant failures and resolutions,
  validation/CI results, PRs and stack relationships, infrastructure or cost
  implications, blockers, and dependencies. Record blockers promptly. Link
  evidence rather than duplicating logs; distinguish verified facts from
  plans, estimates, and unverified results.
- **Scope and parallel delivery:** When discovering out-of-scope work, search
  for an existing issue before creating a linked follow-up with context,
  evidence, dependencies, and next actions. Do not silently expand scope or
  change priorities. Reconcile affected delivery epics when progress, scope,
  sequencing, blockers, or dependencies change; link issue updates rather
  than duplicating feature scope or overwriting concurrent work. Stack only
  genuine dependencies and follow the existing PR and CI guardrails below.
- **Session handover:** Before completing, pausing, or handing over significant
  work, post a consolidated progress comment in each affected implementation
  issue (cross-link shared evidence). Include the following as applicable:
  - **Status:** in progress, blocked, ready for review, or completed.
  - **Completed work and decisions:** outcomes and decision rationale.
  - **Validation:** commands, results, CI/Sonar run links, and unverified checks.
  - **PRs:** links, branch/stack dependencies and current candidate identifiers;
    for CI remediation include the persisted attempts and remaining budget
    per [`docs/REMEDIATION.md`](docs/REMEDIATION.md).
  - **Outstanding work, blockers, risks, and next steps:** actionable
    continuation details and any owner approval or verification needed.
- **Issue status and checklists:** When actively working on an issue, move it
  to `In progress` if it is not already (including out of `Backlog`), and to
  `In review` when waiting for review. Move it to `Closed` only after changes
  are merged and acceptance criteria are met; if changes are merged but
  criteria or choices remain unresolved, keep it open and highlight the
  outstanding choices for the owner. Agents may update checklist(s) in the
  implementation issue and related issues (including delivery epics) as
  verified work lands; mark items complete only with verified evidence, not
  solely because code is local or a PR is open/green.
- **Completion:** Review acceptance criteria and record implementation and
  validation evidence, linked PRs, and outstanding follow-ups. Verify required
  reviews, merges into the default branch, and applicable deployment or
  operational evidence; record owner-approved deferrals explicitly. Keep
  delivery epic checklists aligned with verified completed/closed issues. Human
  review, merge, and owner-approval boundaries remain unchanged.
- **Communication and access:** Use milestone-based updates, not per-command
  logs or duplicate status posts. Preserve existing requirements and decisions;
  redact secrets, credentials, personal data, and sensitive diagnostics. If
  GitHub is unavailable or read-only, include the pending issue updates and
  links in the handover, explicitly state they were not published, and
  reconcile when access returns.

Significant work is not fully handed over until it is traceable in GitHub.
An interrupted session's latest milestone should be sufficient to resume
without its conversation history.

## Stack & Layout

- **Stack:** Nx 24 monorepo (`pnpm` 12.21, Node 24), Angular 22 Native
  Federation MFEs, Python 3.11 Azure Functions v2 single API (`backends/bff`),
  shared Python Core package (`backends/core`) managed as a locked `uv`
  workspace with Ruff/Pyright/pytest/pytest-cov, Bicep (`infra/`), Go 1.27
  automation CLI (`tools/memwell-cli`), and Python CI CLI (`tools/ci-cli`).
- **Layout:** `apps/web-shell`, `apps/web-*`, `libs/*`, `backends/bff`,
  `backends/core`, `skills/memorywell-contributor`, `tools/*`, `infra/`,
  `scripts/` (Cosmos emulator launcher), `bruno/`. See `docs/ARCHITECTURE.md`
  for details, `docs/CI_REPORTING.md` for structured CI reports/report
  contract/baseline, `docs/SONAR.md` for PR analysis and the standalone main
  `sonar.yml` coverage/scan workflow, `docs/STACKED_PRS.md` for stack-aware
  scopes and main validated-ancestor fallback, and `docs/CI_WORKERS.md` for
  the opt-in Nx Cloud worker pilot, no-Cloud switch and safe fallback.

## Engineering and Pre-Review Guidance

- Follow the domain and ownership boundaries in `docs/ARCHITECTURE.md`.
  Prefer typed, deterministic domain decisions separated from Azure, storage,
  network, filesystem and subprocess effects where useful. Compose existing
  services and adapters rather than introducing parallel abstractions.
- Keep authorization, household isolation, stable identities and data
  contracts explicit. Design writes, handlers and background work for safe
  retries, idempotency, concurrency and recovery when applicable; never
  infer success from missing or partial evidence.
- Reproduce defects with behavior-focused regression tests where practical.
  Use deterministic synthetic fixtures and appropriate unit, contract,
  integration and browser coverage; include conflicts and failure paths.
- Before opening or updating a PR, review the complete diff for correctness,
  privacy/security, concurrency, compatibility, coverage, accessibility,
  performance, cost and documentation. Resolve actionable findings under the
  existing complexity, validation and remediation rules without weakening
  gates or expanding scope. Preserve the three-attempt limit and no-Cloud
  defaults.

## Local Sonar Preflight

- `./tools/shims/sonar-local` (also `./tools/shims/ci sonar-local`) is a thin
  wrapper around the pinned standalone `ci-reporting` `sonar-local v0.7.0`
  binary documented in
  [`docs/SONAR.md`](docs/SONAR.md#local-developer-preflight-sonar-local). The
  wrapper verifies pinned release archive/binary checksums and exact
  `--version`; no `ci-reporting` checkout or Go compiler is required and no
  local scanner/API/contract implementation is duplicated here.
- Default invocation is read-only offline preflight: it requires no live
  credential, runs fresh full-scope native Nx `test:coverage --skip-nx-cache`
  for current Python, Go and TypeScript targets configured in
  `sonar-local.json`, and emits canonical `sonar-local-result` v1 JSON with
  stable exit statuses. Offline capability, gate and findings are
  `not-evaluated`; preflight `passed` is readiness only and never evidence of
  cloud analysis. Validate results with the released `sonar-scan/v1.0.1`
  evaluator when available. Wrapper bootstrap failures report a bounded stderr
  diagnostic, write no result JSON and exit `3`; never reuse a stale result
  file as evidence for a failed run.
- Run `./tools/shims/sonar-local` before publishing when the entry point is
  available and local preflight is authorized. Never claim affected-only or
  partial coverage is full parity. Report `blocked`, `unavailable`, `invalid`,
  `gate-failed`, `findings` and advisory status explicitly; never present a
  local advisory result as authoritative PR evidence.
- Use `--submit` only with explicit cloud-upload consent, a clean committed
  candidate, a developer-supplied `SONAR_TOKEN` from the environment (never a
  CLI argument, tracked file, output or log) and a fresh reserved isolated
  target. The shared CLI verifies plan/capability/analysis-mode immediately
  before upload; never target production/main, official PR analysis or
  fabricate an SCM revision/PR ID. Never create projects, change settings,
  plans or secrets, delete branches/analyses or perform live scans without
  owner authorization. If branch isolation is unavailable (including Free,
  unknown or automatic-analysis states), report `blocked` and use IDE Connected
  Mode.
- Preserve CI's secretless OIDC authentication, `Required` and
  `SonarCloud Code Analysis` check names/semantics, coverage thresholds, report
  paths and `ci-report-sonar` reporting. After publishing, still verify
  exact-head `Required` and `SonarCloud Code Analysis` checks. Keep offline
  tests credential-free and do not run full scans in commit hooks.

## Maintainability & Cognitive Complexity

Treat automation, CI utilities, CLI scripts and infrastructure tooling as
production code, regardless of language. Apply these guidelines to new and
changed functions during implementation, not only after a Sonar failure.

- Target cognitive complexity of 8 or less per function; never exceed the
  configured Sonar threshold (historically 15 for Python S3776). Prefer at
  most two levels of control-flow nesting. Review functions exceeding roughly
  30 executable lines for decomposition. These are design heuristics, not
  reasons to fragment cohesive logic or obscure the control flow.
- Give functions and modules one clear responsibility; separate orchestration,
  validation, decisions, I/O, error handling and presentation where useful.
  Prefer guard clauses/early returns, named predicates for complex conditions
  and declarative mappings or dispatch when clearer than branching. Reuse
  existing helpers; avoid speculative abstractions or metric-only extraction.
- **Python:** Keep CLI entry points thin; place reusable logic in the owning
  project's modules per Script Ownership & CI Integration below. Type function
  parameters and return values; prefer typed data structures over loosely
  structured dictionaries when appropriate. Isolate subprocess, Azure,
  network and filesystem interactions from independently testable decision
  logic; preserve behavior, error/exit contracts and useful diagnostics.
  Run `pnpm exec nx run ci-cli:setup-tools` once then
  `pnpm exec nx run ci-cli:lint`; policy/thresholds live in
  `tools/ci-cli/complexity.toml` and local/Sonar limits are documented in
  [`docs/PYTHON_QUALITY.md`](docs/PYTHON_QUALITY.md).
- Before opening or updating a PR, review added/changed functions against
  these budgets and run the owning project's configured Nx lint, complexity
  and test checks where available. Fix violations at the root cause and report
  checks that could not be performed. Cyclomatic complexity and local
  cognitive-complexity estimates are not equivalent to Sonar S3776; the
  configured Sonar gate remains authoritative. Never suppress rules, relax
  thresholds, exclude files or reduce coverage to obtain a green gate.

## Script Ownership & CI Integration

- Every reusable script must have an identifiable owning Nx project. Colocate
  project-specific scripts, configuration, and tests under that project's root.
  Group shared helpers in an existing appropriate tooling project rather than
  creating a project per script or adding standalone workflow scripts.
- Keep shared CI logic in `tools/ci-cli`, provisioning and operational logic in
  `tools/memwell-cli`, and infrastructure or image-specific scripts with the
  owning infrastructure or image project. Existing public shims may remain as
  thin compatibility delegates; do not duplicate implementation logic.
- Expose reusable operations as Nx targets where practical. Model their actual
  inputs, outputs, and dependencies so affected detection and caching remain
  correct. Use appropriate existing executors/plugins before inventing custom
  orchestration; keep side-effecting operations non-cacheable.
- GitHub Actions owns triggers, runner/toolchain setup, permissions, protected
  publishing, required status checks, and reporting; prefer invoking Nx targets
  over embedding reusable validation or business logic in workflow YAML.
  Preserve necessary bootstrap and trusted execution boundaries.
- When moving scripts, migrate callers, CI triggers, graph inputs, tests,
  documentation, and local entry points together or provide a documented
  transition. Retain working scripts where suitable; do not rewrite solely for
  relocation. Address existing standalone scripts incrementally within scoped
  work, not as unrelated changes.

## Commands

- **Install:** `pnpm install` and `(cd backends && uv sync --frozen --all-packages --all-groups)`
- **Python backends:** `pnpm exec nx run-many -t lint build format:check test:coverage -p "backends-bff,backends-core"`
  (individual targets: `lint`, `typecheck`, `build`, `package`, `format:check`,
  `format`, `test`, `test:coverage`). Non-mutating formatting check is cached;
  use `pnpm exec nx run <project>:format` to write. Details in
  `docs/NX_WORKSPACE.md` and `docs/PYTHON_MIGRATION.md`.
- **Web:** `pnpm build:web` / `pnpm test:web` /
  `CI=true pnpm exec nx test <project>`
- **API Types:** `cd libs/ts-lib-api-types && npm run generate` (BFF on `:7071`)
- **Go CLI (`tools/memwell-cli`):** `pnpm exec nx build memwell-cli`,
  `pnpm exec nx test memwell-cli`, `pnpm exec nx lint memwell-cli`,
  `pnpm exec nx run memwell-cli:test:coverage`
- **CI CLI (`tools/ci-cli`):** `pnpm exec nx run ci-cli:setup-tools` once per
  checkout, then `pnpm exec nx run ci-cli:test`,
  `pnpm exec nx run ci-cli:test:coverage`, `pnpm exec nx run ci-cli:lint`;
  lint runs AST syntax checks, pinned Ruff/complexipy complexity checks from
  `tools/ci-cli/complexity.toml` and the TS evaluator `tsc` check (details and
  Sonar limits in [`docs/PYTHON_QUALITY.md`](docs/PYTHON_QUALITY.md));
  workflow and PR validation helpers live here, not under `.github/scripts`;
  use the shims `./tools/shims/ci_resolve-scope`,
  `./tools/shims/ci verify-coverage`, `./tools/shims/ci_pr-watch --pr <n>`,
  `./tools/shims/ci_pr-diagnose --pr <n>`, and
  `./tools/shims/ci_attempts status|record --pr <n>`.
  Core CI jobs use native pinned toolchains documented in
  [`docs/CI_NATIVE_RUNNERS.md`](docs/CI_NATIVE_RUNNERS.md).
  CI requires the `Required` aggregate and `SonarCloud Code Analysis` checks to
  register and succeed on the latest candidate (including stack branches);
  PR/merge-group Sonar stays in `ci.yml`, while standalone `.github/workflows/sonar.yml`
  owns full workspace coverage and comprehensive main analysis. See
  `docs/STACKED_PRS.md`, `docs/SONAR.md`, `docs/CI_NATIVE_RUNNERS.md` and
  `docs/CI_WORKSPACE_IMAGE.md` for cache, toolchain and owner ruleset rules.
- **Bicep (`infra`):** `pnpm exec nx run infra:build`, `pnpm exec nx run infra:lint`, `pnpm exec nx run infra:format:check`, `pnpm exec nx run infra:format` (manifest/target/cache/dependency details in `docs/NX_WORKSPACE.md`)
- **Infra, Shell & Docs:** `./tools/shims/validate bicep` (legacy), `./tools/shims/check logging`,
  `./tools/shims/cost`, `pnpm docs:dup`, `pre-commit run --all-files`
- **Dev:** `pnpm dev:all` (or `dev:cosmos`, `dev:azurite`, `dev:bff`,
  `dev:web`)

## Guardrails & Safety

- **Generated types:** Never hand-edit `libs/ts-lib-api-types/src/generated.ts`
  or `apps/web/src/api/types.generated.ts`; regenerate from BFF
  `/api/openapi.json`.
- **Formatting:** Python backend sources use Ruff formatting/linting and
  Pyright strict type checking through Nx `lint`/`typecheck`/`format:check`/
  `format` targets (`uv run --frozen`); Go uses gofmt; Bicep uses
  `nx run infra:format:check`; TS/JS/Markdown/JSON use Prettier (100 cols,
  2-space indent, LF). See [`docs/PYTHON_QUALITY.md`](docs/PYTHON_QUALITY.md).
- **Branching & PRs:** Never commit to `main`. Fetch the latest base branch and
  create `feat/<n>-<slug>` or `fix/<n>-<slug>` from the latest `origin/main`
  for independent work, or from the parent branch head for a genuine stack
  dependency. Use the `gh stack` extension to track, link, and restack stacks
  (`gh stack init --base main`, `add`, `submit`/`link`, `sync`/`rebase`,
  `push`); never plain `git push --force` or `gh stack merge`. Record
  dependency, stack position, base/head SHA and verification evidence in the
  PR description. Intermediate stack PRs use `Refs #<n>`; closing references
  (`Closes #<n>`) apply only when work reaches the default branch. Open one
  issue-scoped PR per documented phase/stack step for human validation and
  merge. Never merge PRs yourself or bypass protection. Full stack, CI, Sonar,
  and owner-config rules live in [`docs/STACKED_PRS.md`](docs/STACKED_PRS.md).
- **Commits:** Conventional Commits, imperative, max 72 chars.
- **Dependencies:** Install packages with the package manager (`pnpm add`,
  `pnpm add -D`, `nx add <plugin>`) and commit `package.json` with the resulting
  `pnpm-lock.yaml` change in the same PR. Never hand-edit lockfiles. If a task
  seems to need a new dependency or tool, install it properly or stop and ask -
  never silently work around it (e.g. replacing a plugin executor with
  `nx:run-commands`).
- **Do not edit/commit:** generated types, `__pycache__`, build artifacts,
  `.env` / secrets, or lockfile changes unrelated to a dependency change.
- **PR validation & CI remediation:** the implementing agent remains
  responsible for its PR until the aggregate `Required` check and the explicit
  SonarCloud quality gate (`SonarCloud Code Analysis`) both register and
  succeed on the current head/base/run. For a planned stack, locally validate
  each phase and complete all dependent layers before blocking on remote CI;
  let CI run asynchronously and defer non-blocking remote findings to the
  stack-wide remediation pass. See the stack-wide delivery rules in
  [`docs/STACKED_PRS.md`](docs/STACKED_PRS.md). Then use blocking
  `./tools/shims/ci_pr-watch --pr <n>` (wraps
  `gh pr checks --watch --fail-fast` and rejects empty/missing/skipped/neutral
  required checks) or `gh run watch <run> --exit-status`;
  retrieve actionable failure logs with `./tools/shims/ci_pr-diagnose`, fix
  root causes, push and revalidate. Limit remediation to three attempts per PR
  across commits and session handovers with `./tools/shims/ci_attempts`; stop
  and hand over with evidence when exhausted. No additional AI API keys, GitHub Apps, secrets or
  remediation workflows are required or allowed. Preserve quality gates and
  human review/merge; see [`docs/REMEDIATION.md`](docs/REMEDIATION.md) and the
  `agent-ci-validation` skill. Nx cache policy, candidate validation and
  owner ruleset steps are documented in [`docs/STACKED_PRS.md`](docs/STACKED_PRS.md),
  [`docs/CI_NATIVE_RUNNERS.md`](docs/CI_NATIVE_RUNNERS.md) and
  [`docs/CI_WORKSPACE_IMAGE.md`](docs/CI_WORKSPACE_IMAGE.md).

## Sub-Agent Delegation (OpenCode)

Sub-agent definitions live in `.opencode/agents/<name>.md`. Any agent defined there is available
to new sessions and agents: invoke it as `@<name>` or through the `subagent` tool. Each file's
frontmatter `description` explains its specialty. When adding or removing an agent in
`.opencode/agents/`, update this catalog.

- Keep code edits (Python, Angular, Go, Bicep) in the primary `build` agent.
- Use `@nx-explorer` only when tracing cross-project dependencies or DTO contracts across
  multiple apps/libs.
- Use `@nx-verifier` after multi-file changes to run `nx affected` checks.
- Use `@bicep-checker` whenever `.bicep` or `.bicepparam` files are added or modified.

### Available Sub-Agents

Repo-specific agents:

- `@nx-explorer`, `@nx-verifier`, `@bicep-checker`, `@reviewer`, `@ci-monitor-subagent`
  (CI helper for `/monitor-ci`).

General specialists:

- **Architecture & planning:** `@agent-organizer`, `@api-designer`, `@architect-reviewer`,
  `@cloud-architect`, `@microservices-architect`, `@product-manager`, `@ux-researcher`
- **Backend & data:** `@backend-developer`, `@golang-pro`,
  `@postgres-pro`, `@python-pro`, `@database-administrator`, `@security-engineer`
- **Frontend & mobile:** `@angular-architect`, `@frontend-developer`, `@javascript-pro`,
  `@mobile-developer`, `@react-specialist`, `@typescript-pro`, `@websocket-engineer`
- **Infrastructure & operations:** `@azure-infra-engineer`, `@build-engineer`,
  `@chaos-engineer`, `@devops-engineer`, `@docker-expert`, `@dx-optimizer`,
  `@git-workflow-manager`, `@tooling-engineer`
- **Quality, testing & docs:** `@code-reviewer`, `@docs-writer`, `@error-detective`,
  `@test-automator`, `@test-writer`
- **Full-stack & coordination:** `@cli-developer`, `@fullstack-developer`,
  `@multi-agent-coordinator`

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
