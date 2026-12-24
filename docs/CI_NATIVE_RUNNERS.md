# Native CI runners and pinned toolchains

All CI workflows (`ci.yml`, `release.yml`, `teardown.yml`,
`nightly-web-screenshots.yml`, `publish-pr-screenshot-report.yml`) execute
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
- `dotnet-version`: .NET SDK 10.0.x, with root `global.json` pinning the
  .NET 10 SDK band (`version 10.0.100`, `rollForward: latestFeature`) so a
  runner's preinstalled newer SDK (for example 11.x) is not selected
- `go-version`: Go 1.27.4 minimum (compatible 1.27.x patches accepted; satisfies
  `tools/memwell-cli/go.mod` and matches the preinstalled runner tool-cache)
- `python-version`: Python 3.11
- `coverage-version`: Python `coverage` 7.18.0
- `pre-commit-version`: pre-commit 4.7.0
- `bicep-version` and `bicep-linux-x64.sha256`: Bicep CLI 0.48.1 and its
  verified Linux x64 binary checksum
- `functions-version`: Azure Functions Core Tools 4.16.1 (installed only for
  `bff-e2e`, whose Playwright `webServer` runs
  `func start --port 7071 --dotnet-isolated`; other jobs do not install it)
- `java-version`: JDK 21 (prefer runner `JAVA_HOME_21_X64`, fallback Zulu via
  `actions/setup-java`)
- `sonarscanner-version`: `dotnet-sonarscanner` 12.2.0

`.github/actions/setup-native-toolchain/action.yml` installs only missing or
incompatible tools a consumer requests, preferring compatible preinstalled
runner tooling: Node major 24, exact pnpm, compatible Go 1.27.x patch
(>=1.27.4), .NET SDK band 10.0 selected through `global.json`, Python 3.11,
JDK 21 (including runner `JAVA_HOME_21_X64`), compatible preinstalled Bicep
(same major >=0.48.1), exact Functions Core Tools and Chromium shell. It skips
`actions/setup-*` and tool downloads when the runner path already satisfies
the compatibility policy, while still verifying every resolved version and
failing closed on mismatch. Cached or downloaded Bicep binaries are
SHA-256-verified before execution; a checksum mismatch removes/redownloads the
cache entry and fails on a bad download. Downloads of .NET SDK, Go and cached
Bicep are avoided when the runner already provides compatible tools. Every
third-party action is pinned to a full commit SHA. Standard Ubuntu runner tools
(`git`, `gh`, `jq`, `az`, `shellcheck`) are used only where a job already
required them; the action does not install Azure CLI or browsers globally.

## Job matrix

| Job               | Native tools                                                                                              | Removed container-only work  |
| ----------------- | --------------------------------------------------------------------------------------------------------- | ---------------------------- |
| `validate`        | Node/pnpm + frozen install, .NET restore, Go, Python + pre-commit + coverage, Bicep                       | Universal toolchain image    |
| `web-e2e`         | Node/pnpm + frozen install, Go (Nx graph and CLI build), Playwright Chromium shell with OS dependencies   | Universal toolchain image    |
| `bff-e2e`         | Node/pnpm + frozen install, .NET restore, Go (Nx graph), Functions Core Tools for Playwright `func start` | Universal toolchain image    |
| `sonar`           | .NET restore, Go modules, Python, JDK 21, pinned SonarScanner for .NET                                    | Node/pnpm not needed         |
| `release`         | Node/pnpm + frozen install, .NET SDK for Nx graph, Go, Python where the release CLI runs                  | Universal toolchain image    |
| `release` cleanup | Preinstalled `gh` and a GitHub App token only                                                             | All language toolchains      |
| `teardown`        | Go for the CLI, preinstalled `az` and standard runner tools                                               | Node/.NET/Python image       |
| `nightly`/reports | Node/pnpm + frozen install, Go; Playwright only for nightly capture; `NX_DOTNET_DISABLE=true`             | .NET/unused tools and image  |
| `Required`        | Checkout at depth 1, preinstalled Python 3.11+ and shell utilities only                                   | Container init (~83% of job) |

Playwright browsers and Playwright versioned cache keys are handled only by
jobs that run browser tests. `validate` and `sonar` keep their separate
boundaries: `sonar` still runs the instrumented build, scanner `begin`/`end`
lifecycle and exact-candidate quality-gate verification. Coverage artifacts,
structured `ci-report-*` JSON, `Required` aggregation and the exact
`SonarCloud Code Analysis` gate remain unchanged. The `ci-image` job was
removed from the gate once no consumer required candidate image validation.

## Caches and trust

The setup action restores only safe dependency/tool locations:

- pnpm store keyed by OS, architecture, resolved Node/pnpm versions and
  `pnpm-lock.yaml`, with compatible restore keys and a frozen
  `pnpm install --frozen-lockfile`
- Go module/build cache keyed by OS, architecture, resolved Go version and
  `tools/memwell-cli/go.sum`, with compatible restore keys
- NuGet packages keyed by OS, architecture, resolved .NET SDK version and
  `global.json`/`Directory.Build.props`/solution/project dependency
  definitions, with compatible restore keys, followed by `dotnet restore`
  verification
- pip download cache keyed by OS, architecture, resolved Python version and
  tool version files; pre-commit hook cache keyed by OS/architecture/resolved
  Python and `.pre-commit-config.yaml`; pre-commit virtualenv keyed by
  OS/architecture/resolved Python and pinned pre-commit version; Python
  coverage package cache at the user site path keyed by OS/architecture/
  resolved Python/coverage version so warm jobs skip pip installation
- Playwright Chromium cache keyed by OS, architecture and the installed
  `@playwright/test` package version, never by unrelated lockfile changes;
  OS dependencies are checked with `playwright install-deps --dry-run
chromium-headless-shell` and installed only when packages are missing
- Bicep binary keyed by OS/architecture, pinned version and checksum and
  skipped when compatible preinstalled Bicep exists; cached/downloaded copies
  are checksum-verified before execution
- Functions Core Tools binary cache keyed by OS/architecture and pinned
  version/architecture, used only when not preinstalled

No credentials, `obj`/`bin`, generated coverage reports, `dist` or other
generated outputs are cached. Caches contain only dependency/tool data that
the frozen install/restore steps verify against checked-out inputs; action
cache scoping keeps PR and protected-branch cache namespaces separate. Cache
keys use the resolved preinstalled/tool version where relevant so runner
toolchain updates invalidate stale caches rather than reusing them. Pre-commit
runs from an isolated virtualenv exposed only via a `pre-commit` symlink, so
it cannot shadow the Python interpreter used for coverage. Existing Nx cache
and Nx Cloud token boundaries are unchanged; fork PRs still receive no token.

## Scope-first bootstrap and no-op evidence

`validate`, `web-e2e` and `bff-e2e` call the shared
`.github/actions/resolve-ci-scope` action immediately after checkout, before
any toolchain or dependency setup. It uses the existing stack-aware resolver
and keeps `main`/manual pushes, merge groups, shallow/ambiguous history and
`fresh-validation` on the full path; PRs use the cumulative affected range.

After only the tools needed to build the Nx project graph are installed,
`./tools/shims/ci plan` asks Nx itself to produce the affected/full task graph
without executing tasks (`--graph`, `--skipSync`, `NX_NO_CLOUD=true`). The Nx
project/target graph is the sole authority on applicability; the command
never reimplements a changed-file matcher. Its key=value output records
`has_tasks`, task count, projects, platforms, targets and whether .NET restore,
Bicep CLI setup or Python coverage setup is needed. Any planning failure is conservative:
`has_tasks=true` and all tool setup runs so validation can never be skipped by
a preflight error.

- `validate` skips NuGet restore when no `platform:dotnet` task is affected,
  skips Bicep CLI setup when no `platform:bicep` task is planned (Bicep
  `build`/`lint`/`format:check` run through the unified Nx graph), and skips
  Python coverage installation when `ci-cli:test:coverage` is not planned.
  Pre-commit, formatting, conformance, shell/logging, mandatory coverage
  verification, Sonar and the full `Required` gate run on every active
  (non-cancelled) run; workflow cancellation yields the native `cancelled`
  conclusion instead of running reporting/cleanup work except Nx worker cleanup.
- `web-e2e` disables the .NET graph analyzer (`NX_DOTNET_DISABLE=true`, which
  is an explicit supported option of `@nx/dotnet`) and skips Playwright
  browser/dependency setup and E2E execution when no `platform:angular` `e2e`
  task is planned.
- `bff-e2e` skips .NET restore and E2E execution when no `platform:dotnet`
  `e2e` task is planned.
- Unaffected E2E jobs emit an explicit `not-applicable`/`not-run` report entry
  with the preflight reason instead of failing or fabricating test counts.
  The jobs still succeed and register in `Required`; visual comparison is
  `not-applicable` when no web E2E tasks run.

## Centralized candidate planning

`./tools/shims/ci candidate-plan` resolves the stack-aware candidate scope and
plans actual candidate validation/E2E applicability once from Nx's real task
graphs. It preserves the immediate/cumulative bases, exact head, scope and
validation mode/reason, and does not use synthetic contract scenarios for
scheduling. The command emits bounded `key=value` GitHub Actions outputs and,
with `--plan-file`, writes the detailed schema-v1 JSON plan artifact.

Outputs cover resolved scope/validation fields, `plan_status`
(`planned`, `empty`, `full` or `conservative`), `affected_projects` as a sorted
JSON array (omitted with `affected_projects_truncated=true` when over the
inline size limit, with `affected_projects_known=false` when the project query
is unavailable), project/task counts, validation toolchain flags
(`has_dotnet_tasks`, `has_bicep_tasks`, `needs_python_coverage`), and per-suite
E2E applicability (`has_web_e2e`/`has_bff_e2e`, statuses
`applicable`, `not-applicable-no-tasks`, `not-applicable-main-policy` and
`conservative-applicable`, and reasons).

E2E applicability comes from `nx affected/run-many -t e2e` graph planning for
`tag:platform:angular` and `tag:platform:dotnet` rather than project-name or
changed-path matching. Normal CI on `main` (`push` or `workflow_dispatch` with
`refs/heads/main`) explicitly excludes both E2E suites with
`not-applicable-main-policy`/`main-ci-e2e-excluded`; PRs and stacked PRs use
their cumulative affected scope, and merge-group/non-main dispatch keep full
conservative E2E planning. Any planning failure, malformed/missing graph or
unknown affected-project list returns `plan_status=conservative` with all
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
- `dotnetShared`: `global.json`, `Directory.Build.props`, `.editorconfig`,
  `MemoryWell.slnx`, `.NET` version pin and the local API executor plugin
- `goShared`: `tools/memwell-cli/go.mod` and `go.sum` plus the Go version pin
- `pythonShared`: Python, coverage and pre-commit version pins
- every platform shared input includes `nativeToolchain` (the setup action)
  so a genuine native-toolchain implementation change invalidates hashes

Each project target declares the shared input matching its platform; Angular
targets also include `webTooling` and `^production`, .NET targets use
`dotnetShared`, Go uses `goShared`, CI CLI uses `pythonShared`, and inferred
Bicep targets keep #347's plugin/tool/Bicep-runtime inputs
paths, workspace-image environment variables and unrelated lockfile/Go
manifests are not global inputs, while transitive `^production` and target
`dependsOn` relationships remain.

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
