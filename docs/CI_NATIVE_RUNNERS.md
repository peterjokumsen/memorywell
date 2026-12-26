# Native CI runners and pinned toolchains

All CI workflows (`ci.yml`, `sonar.yml`, `release.yml`, `teardown.yml`,
`nightly-e2e.yml`, `publish-pr-screenshot-report.yml`) execute
directly on pinned `ubuntu-24.04` runners. The former universal workspace
container and image validation/publish workflows were retired after parity
validation; see [`CI_WORKSPACE_IMAGE.md`](CI_WORKSPACE_IMAGE.md) for the
owner-only cleanup/rollback record. The `Required` aggregate job is a
lightweight native gate job.

## Pinned versions and ownership

Version files checked into `.github/toolchains/` are the single source of
truth for native CI tools:

- `node-version`: Node.js 24
- `pnpm-version`: pnpm 12.21.0 (kept equal to `packageManager` in
  `package.json`)
- `uv-version`: pinned `uv` 0.13.0 used to sync the locked `backends/` Python
  workspace
- `go-version`: Go 1.27.4 minimum (compatible 1.27.x patches accepted; satisfies
  `tools/memwell-cli/go.mod` and matches the preinstalled runner tool-cache)
- `python-version`: Python 3.11
- `coverage-version`: Python `coverage` 7.18.0
- `pre-commit-version`: pre-commit 4.7.0
- `ruff-version`: Ruff 0.12.3 (pinned local/CI Python complexity lint)
- `complexipy-version`: complexipy 9.0.0 (pinned local/CI cognitive estimate;
  see [`PYTHON_QUALITY.md`](PYTHON_QUALITY.md))
- `bicep-version` and `bicep-linux-x64.sha256`: Bicep CLI 0.48.1 and its
  verified Linux x64 binary checksum
- `functions-version`: Azure Functions Core Tools 4.16.1 (installed only for
  jobs that run `func start`, including `bff-e2e` and nightly BFF E2E; Playwright
  runs `func start --port 7071` with `FUNCTIONS_WORKER_RUNTIME=python`)
- `java-version`: JDK 21 (prefer runner `JAVA_HOME_21_X64`, fallback Zulu via
  `actions/setup-java`)
- `sonarscanner-version` and `sonarscanner-sha256`: official generic
  SonarScanner CLI 8.5.0.16571 with verified download checksum; scanner uses
  JDK 21

`.github/actions/setup-native-toolchain/action.yml` installs only missing or
incompatible tools a consumer requests, preferring compatible preinstalled
runner tooling: Node major 24, exact pnpm, compatible Go 1.27.x patch
(>=1.27.4), Python 3.11, JDK 21 (including runner `JAVA_HOME_21_X64`),
compatible preinstalled Bicep (same major >=0.48.1), exact Functions Core Tools,
pinned `uv` and Chromium shell. It skips
`actions/setup-*` and tool downloads when the runner path already satisfies
the compatibility policy, while still verifying every resolved version and
failing closed on mismatch. Cached or downloaded Bicep binaries are
SHA-256-verified before execution; a checksum mismatch removes/redownloads the
cache entry and fails on a bad download. Downloads of Go, `uv` and cached
Bicep/Functions/SonarScanner are avoided when compatible preinstalled/cached
copies exist; the SonarScanner checksum and tool versions are verified before
execution. Every
third-party action is pinned to a full commit SHA. Standard Ubuntu runner tools
(`git`, `gh`, `jq`, `az`, `shellcheck`) are used only where a job already
required them; the action does not install Azure CLI or browsers globally.

## Job matrix

| Job                  | Native tools                                                                                                                                                                               | Removed container-only work                                           |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------- |
| `preflight`          | Node/pnpm + frozen install, Go, Python for graph construction only; no uv sync/build/test/browser/Functions/Bicep/coverage/pre-commit/java                                                 | Universal toolchain image                                             |
| `validate`           | Node/pnpm + frozen install, Go, Python + pre-commit + coverage, locked `uv` backend sync, Bicep; Ruff/complexipy when `needs_python_lint`/`needs_python_coverage` is planned               | Universal toolchain image                                             |
| `web-e2e`            | Node/pnpm + frozen install, Go (Nx graph and CLI build), Playwright Chromium shell with OS dependencies                                                                                    | Universal toolchain image                                             |
| `bff-e2e`            | Node/pnpm + frozen install, Go (Nx graph), Python + locked `uv` backend sync, Functions Core Tools for Playwright `func start`                                                             | Universal toolchain image                                             |
| `sonar`              | Go, Python, JDK 21, pinned generic SonarScanner CLI (checksum-verified)                                                                                                                    | Node/pnpm not needed                                                  |
| `sonar.yml` coverage | Node/pnpm + frozen install, Go modules, Python + coverage and locked `uv` backend sync; full workspace `test:coverage`                                                                     | Sonar scanner/tools not needed                                        |
| `sonar.yml` scan     | Go, Python, JDK 21, pinned generic SonarScanner CLI; verifies same-candidate coverage provenance before scanning                                                                           | Node/pnpm not needed                                                  |
| `release`            | Node/pnpm + frozen install, Go, Python where the release CLI runs                                                                                                                          | Universal toolchain image                                             |
| `release` cleanup    | Preinstalled `gh` and a GitHub App token only                                                                                                                                              | All language toolchains                                               |
| `teardown`           | Go for the CLI, preinstalled `az` and standard runner tools                                                                                                                                | Node/Python image                                                     |
| `nightly`/reports    | Parallel full Web E2E (Node/pnpm, Go, Playwright) and full BFF E2E (Node/pnpm, Go, Python + locked `uv` backend sync, Functions, checks write); report publisher uses Node/pnpm/Go only    | Browser/unused tools in report job                                    |
| `e2e.yml` parallel   | Per-project isolated runners install node/pnpm/deps/Go plus only the suite's Playwright or Python+Functions tools; fan-in aggregation installs Go only (no browser/Python/Functions setup) | Repeated full-stack toolchains and CLI builds on every project runner |
| `Required`           | Checkout at depth 1, preinstalled Python 3.11+ and shell utilities only                                                                                                                    | Container init (~83% of job)                                          |

Playwright browsers and Playwright versioned cache keys are handled only by
jobs that run browser tests. `validate` and the PR/merge-group `sonar` job keep
their separate boundaries; standalone `.github/workflows/sonar.yml` runs full
workspace coverage then the pinned generic SonarScanner CLI scan and
exact-candidate quality-gate verification on main. Ordinary main `ci.yml` runs
no scanner setup, coverage artifact download or E2E. Main `Required` reports the external Sonar job as verified
`not-applicable` under the `main-external-sonar` policy; PR/merge-group
`Required` still requires same-repo Sonar and fails closed for forks, skips,
missing and failed checks. Coverage artifacts, structured `ci-report-*` JSON
and the exact `SonarCloud Code Analysis` gate remain enforced. The `ci-image`
job was removed from the gate once no consumer required candidate image
validation.

## Caches and trust

The setup action restores only safe dependency/tool locations:

- pnpm store keyed by OS, architecture, resolved Node/pnpm versions and
  `pnpm-lock.yaml`, with compatible restore keys and a frozen
  `pnpm install --frozen-lockfile`
- Go module/build cache keyed by OS, architecture, resolved Go version and
  `tools/memwell-cli/go.sum`, with compatible restore keys
- uv package cache keyed by OS, architecture, pinned uv version and
  `backends/uv.lock`/`backends/**/pyproject.toml`, with compatible restore
  keys, followed by `uv sync --frozen --all-packages --all-groups --no-build`; `validate`,
  `sonar.yml` coverage and BFF/nightly E2E request `python-backend: true` when
  Python backend tasks are planned.
- pip download cache keyed by OS, architecture, resolved Python version and
  tool version files; pre-commit hook cache keyed by OS/architecture/resolved
  Python and `.pre-commit-config.yaml`; pre-commit virtualenv keyed by
  OS/architecture/resolved Python and pinned pre-commit version; Python
  coverage package cache at the user site path keyed by OS/architecture/
  resolved Python/coverage version so warm jobs skip pip installation; Python
  lint virtualenv (`~/.cache/memorywell/python-lint-venv`) keyed by
  OS/architecture/resolved Python, pinned Ruff/complexipy versions and both
  `tools/ci-cli/requirements-dev.in`/`.txt`, installed with
  `--require-hashes --no-deps` and exposed only via ruff/complexipy symlinks
- Playwright Chromium cache keyed by OS, architecture and the installed
  `@playwright/test` package version, never by unrelated lockfile changes;
  OS dependencies are checked with `playwright install-deps --dry-run
chromium-headless-shell` and installed only when packages are missing
- Bicep binary keyed by OS/architecture, pinned version and checksum and
  skipped when compatible preinstalled Bicep exists; cached/downloaded copies
  are checksum-verified before execution
- Functions Core Tools binary cache keyed by OS/architecture and pinned
  version/architecture, used only when not preinstalled
- SonarScanner CLI distribution cache (`~/.local/share/memorywell/sonarscanner`)
  keyed by version/SHA pins; cache hits require the recorded checksum to match
  and a mismatch forces verified redownload. `~/.sonar/cache` retains the
  scanner's own engine cache.

No credentials, `obj`/`bin`, generated coverage reports, `dist` or other
generated outputs are cached. Caches contain only dependency/tool data that
the frozen install/restore steps verify against checked-out inputs; action
cache scoping keeps PR and protected-branch cache namespaces separate. Cache
keys use the resolved preinstalled/tool version where relevant so runner
toolchain updates invalidate stale caches rather than reusing them. Pre-commit
runs from an isolated virtualenv exposed only via a `pre-commit` symlink, so
it cannot shadow the Python interpreter used for coverage. Existing Nx cache
and Nx Cloud token boundaries are unchanged; fork PRs still receive no token.

## Mandatory preflight gate and E2E event policy

`.github/workflows/ci.yml` starts every supported event with a read-only
`preflight` job (`Validate Nx affected dependencies`) with read-only
`contents: read` and `actions: read` permissions (the latter only to read prior
successful main CI run SHAs for main-push affected scope; no write APIs, no
protected environment, no secrets, no Nx Cloud token and `NX_NO_CLOUD=true`). It installs
only pinned tools needed to build the full Nx graph with all language plugins
enabled (Node/pnpm frozen install, Go, Python), without uv sync, build/test
execution, browser, Functions, Bicep CLI, coverage, pre-commit or Java setup.

Its steps run in order:

1. **Affected dependency contracts** — `./tools/shims/ci test-affected` runs the
   real Nx contract suite directly and unconditionally (the uncached
   `ci-cli:test-affected` target is local convenience only). The normal path
   invokes one single-process TypeScript/Node evaluator that initializes one Nx
   project graph and reuses it for all contract cases; the per-case Nx CLI
   implementation remains an explicit `--engine reference-cli` diagnostic
   parity harness and is not run in normal preflight. Contract failure,
   graph-initialization/API/malformed/timeout errors fail closed and prevent
   downstream jobs from starting.
2. **Resolve CI scope once** — `.github/actions/resolve-ci-scope` resolves the
   exact candidate head and both stack-aware bases
   (`incremental_base=merge-base(immediate PR target, head)`,
   `cumulative_base=merge-base(origin/main, head)`), preserving conservative
   full fallbacks for shallow/ambiguous history, non-PR and manual runs. Main
   pushes read prior successful main `ci.yml` runs with the read-only token,
   select the newest validated ancestor of the candidate through git, and fall
   back to full with explicit evidence reasons when unavailable/stale.
3. **Centralized dual-scope candidate planning** — `./tools/shims/ci
candidate-plan` consumes the resolved scope outputs and batches all
   incremental validation/E2E and cumulative coverage queries into one
   single-graph evaluator invocation (one graph initialization for both
   scopes, no Nx subprocesses) from Nx's real task graphs (see below). It
   writes bounded explicit `incremental_*` / `cumulative_*` `GITHUB_OUTPUT`
   values plus the detailed schema-v2 `ci-plan` JSON artifact
   (`ci-reports/ci-plan.json`, uploaded as `ci-plan`) with bounded evaluator
   provenance/metrics. Synthetic contract results and candidate evidence remain
   separate; graph state is never cached across candidates/worktrees.
   `validate`, `web-e2e` and `bff-e2e` have job-level `needs: [preflight]` and no
   longer re-resolve scope or re-plan tasks; they consume `needs.preflight.outputs`.
   Preflight also validates `e2e_execution_mode`/`e2e_max_parallel` and emits
   bounded `web_e2e_matrix`/`web_e2e_manifest` and counterpart BFF outputs;
   opt-in parallel jobs pass those exact inputs to the reusable
   `.github/workflows/e2e.yml`, while serial remains the default and rollback
   path. Nightly parallel mode uses `ci e2e-plan` for full-inventory matrices,
   `ci e2e-matrix` for fail-closed per-project evidence validation, and
   `ci e2e-benchmark` for hosted timing/cost/parity evidence (see
   `docs/CI_BENCHMARKS.md` for the serial-default rollout decision).
   `validate` first compares incremental and cumulative scopes: when modes and
   bases match it runs one unified `ci nx-validate`
   (`lint,build,format:check,test:coverage` reporting into `ci-reports`), while
   stacked PRs with distinct parent/cumulative bases keep incremental and
   cumulative phases reporting into `ci-reports/incremental` and
   `ci-reports/cumulative`. A bounded `ci test-only-validate` pass uses Nx
   `show projects --with-target` to run `test` only for projects without
   `test:coverage`, and both paths feed structured validation evidence. Formatting
   checks use incremental scope; mandatory coverage verification uses cumulative
   scope. E2E jobs consume incremental scope and each consolidate their runtime
   setup into one toolchain action. SonarCloud analysis depends on both
   `preflight` and `validate` on PR/merge-group runs; the cancellation-aware
   `Required` job runs after and needs all five jobs, evaluates the preflight
   result explicitly and fails closed. A preflight failure blocks downstream jobs
   without starting their runners/toolchains; Required reports the single root
   preflight failure rather than a wall of missing downstream artifacts.

E2E applicability is derived from `nx affected/run-many -t e2e` graphs for
`tag:platform:angular` and `tag:platform:python`, never from project-name
prefixes, changed-path matching or arbitrary web project presence:

- Normal CI on `main` (`push` or `workflow_dispatch` targeting
  `refs/heads/main`) explicitly excludes both complete E2E jobs before runner
  allocation with `not-applicable-main-policy`/`main-ci-e2e-excluded`;
  validation, coverage, Sonar and Required still run.
- PRs and stacked PRs compute E2E applicability/execution from the incremental
  scope and run only applicable affected suites; cumulative scope still drives
  coverage and Sonar. Merge-group and non-main dispatch keep conservative
  planning. Full E2E ownership belongs to `nightly-e2e.yml`. That workflow
  also triggers on `main` pushes behind a lightweight read-only, no-cloud
  `gate` job (`ci nightly-gate`, full-history checkout and pinned Node/pnpm
  setup only for push events). A push qualifies only when Nx selects
  `ci-dashboard` as affected over the exact `before` → `after` range;
  verified unaffected pushes skip `web-screenshots`, `bff-e2e` and
  `ci-dashboard` (including Pages deployment) before runner setup.
  Scheduled and authorized manual-dispatch runs bypass scope selection and
  always run the full suites; invalid ranges, graph failures and malformed
  output fail closed with summary evidence. Existing workflow/Pages
  concurrency, baseline ordering and publication/no-capture behavior remain
  unchanged.
- An explicitly verified no-task result skips the entire corresponding E2E job
  before checkout, toolchain, browser, Functions or CLI setup. Unknown,
  missing, malformed or conservative planning output fails closed or runs the
  relevant E2E job conservatively (`has_web_e2e`/`has_bff_e2e=true`) and is
  never interpreted as no tasks. Main policy skips E2E even if validation
  planning falls back conservatively.
- `Required` accepts a skipped E2E job only when the preflight job succeeded,
  the exact candidate/output metadata matches and the explicit verified
  not-applicable status/reason is present; unexpected skips, missing outputs,
  invalid data or a failed/cancelled preflight remain blocking. Required
  aggregation synthesizes a minimal structured `not-applicable` producer
  record from the preflight plan/aggregate instead of relying on an artifact
  from a job that never started.
- When `web-e2e` runs, Playwright and CLI setup execute only inside the
  already-scheduled affected/required job.

## Centralized candidate planning

`./tools/shims/ci candidate-plan` resolves the stack-aware candidate scope
(when invoked locally) or consumes the pre-resolved scope outputs from the
separate scope step, then computes distinct incremental and cumulative Nx
project/task plans from the real graphs. It invokes the same version-checked
single-process TypeScript/Node graph evaluator as the contract runner
(`--engine evaluator`, default), batching both scopes' project, validation,
and E2E queries into one evaluator process with one `createProjectGraphAsync()`
and zero Nx subprocesses; `--engine nx-cli` keeps the prior CLI planner as a
reference/parity harness. Root PR/full scopes that coincide reuse equivalent
queries; synthetic contract scenarios never participate in candidate
scheduling. The command emits bounded `key=value` GitHub Actions outputs and,
with `--plan-file`, writes the detailed schema-v2 JSON plan artifact with
explicit `scope.incremental`/`scope.cumulative` mode/base/head/reason/status,
per-scope `affectedProjects`/certainty/targets/validation task plans/counts,
scope comparison overlap and bounded evaluator provenance/metrics.

Outputs cover explicit `incremental_base`, `cumulative_base`, `head`,
`incremental_*` and `cumulative_*` project lists (each sorted JSON, omitted
with `<scope>_affected_projects_truncated=true` when over the inline size limit
and `<scope>_affected_projects_known=false` when the query is unavailable),
project/task counts, target plans, validation toolchain flags
(including `cumulative_has_python_tasks`, `has_python_tasks`,
`needs_python_backend` and combined conservative toolchain flags for setup),
and incremental per-suite E2E applicability
(`has_web_e2e`/`has_bff_e2e`, statuses `applicable`,
`not-applicable-no-tasks`, `not-applicable-main-policy` and
`conservative-applicable`, and reasons).

The same plan now records bounded, deterministic E2E project matrices and
manifests derived from actual selected Nx projects with an `e2e` target
(`web_e2e_matrix`/`web_e2e_manifest` and `bff_e2e_matrix`/`bff_e2e_manifest`,
plus project counts/status). Each manifest carries the exact suite/platform,
scope mode/base/head/candidate, run/attempt, toolchain metadata and sorted
expected project identities; invalid, duplicate, unknown or oversized input
fails closed or falls back to explicit conservative serial execution. The
`ci e2e-plan` command emits the same validated full-inventory matrices for
nightly selection, `ci e2e-config` validates bounded serial/parallel
configuration, and `ci e2e-matrix` validates manifests/matrices and per-project
run evidence. `.github/workflows/e2e.yml` is a `workflow_call`-only reusable
execution foundation that runs one Nx project target per isolated native
runner (`max-parallel` default 3, `fail-fast: false`) with a serial fallback;
caller opt-in integration and fan-in remain staged follow-up layers.

E2E applicability comes from incremental `nx affected/run-many -t e2e` graph
planning for `tag:platform:angular` and `tag:platform:python` rather than
project-name or changed-path matching. Normal CI on `main` (`push` or
`workflow_dispatch` with `refs/heads/main`) explicitly excludes both E2E
suites with `not-applicable-main-policy`/`main-ci-e2e-excluded`; PRs and
stacked PRs execute incrementally applicable suites while cumulative coverage
retains parent changes, and merge-group/non-main dispatch keep full
conservative E2E planning. Any planning failure, malformed/missing graph or
unknown affected-project list returns conservative scope evidence with all
relevant validation/E2E flags conservative (`has_web_e2e`/`has_bff_e2e=true`
unless main policy excludes E2E), so unknown output is never interpreted as no
tasks.

## Narrow Nx cache inputs

`nx.json` no longer has a broad `sharedGlobals` input. Its `default` input is
only the project's own files (excluding generated output directories), and
platform inputs are explicit named inputs composed from pinned toolchain
fingerprints and actual configuration:

- `nodeShared`: root Node/pnpm config, lockfile/workspace/tsconfig/ESLint/
  Vitest config, Node/pnpm version pins
- `webTooling`: the local web Nx executor plugin
- `pythonShared`: Python, coverage, pre-commit, Ruff and complexipy version
  pins plus `tools/ci-cli/complexity.toml` and pinned requirements files
- `pythonBackend`: `pythonShared` plus `backends/pyproject.toml`,
  `backends/uv.lock`, `backends/ruff.toml`, `backends/pyrightconfig.json`,
  `backends/**/pyproject.toml` and the uv version pin
- `goShared`: `tools/memwell-cli/go.mod` and `go.sum` plus the Go version pin
- every platform shared input includes `nativeToolchain` (the setup action)
  so a genuine native-toolchain implementation change invalidates hashes

Each project target declares the shared input matching its platform; Angular
targets also include `webTooling` and `^production`, Python backend targets use
`pythonBackend` (BFF/Workers also `^production`), Go uses `goShared`, CI CLI
uses `pythonShared`, and inferred Bicep targets keep #347's plugin/tool/
Bicep-runtime inputs. Workspace-image environment variables and unrelated
lockfile/Go binaries/manifests are not global inputs, while transitive
`^production` and target `dependsOn` relationships remain.

## Regression tests

`tools/ci-cli/tests/test_workflows.py` verifies runner pinning, absence of
containers or `WORKSPACE_IMAGE` in every CI workflow, pinned setup actions,
exact version files, per-job minimal tool requests, Required shallow checkout,
scope/preflight/no-op wiring, cache keys and the workflow/Sonar/coverage/report
contract. `test_nx_inputs.py` asserts platform input boundaries and IDs,
`test_preflight.py` covers graph summaries, filtering, temporary cleanup and
conservative fallback, and `test_reports_noop.py` covers explicit E2E no-op
reports. Run:

```sh
pnpm exec nx run ci-cli:test
```
