# Nx workspace

The repository is a pnpm/Nx workspace. Nx discovers the JavaScript/TypeScript
projects, .NET services, Go CLI, Bicep infrastructure project and workspace
tooling alongside them.

## Nx projects

The current project list is:

- `web-shell` — Angular 22 Native Federation host in `apps/web-shell`
- `web-dashboard`, `web-timeline`, `web-capture`, `web-chat`, `web-review`, `web-admin`, `web-admin-invite-claim` — Angular 22 remote micro-frontends in `apps/web-*`
- `@memorywell/ts-lib-api-types`, `ts-lib-domain`, `ts-lib-api-client`, `web-lib-auth`, `web-lib-ui` — shared libraries in `libs/`
- `backends-bff` / `backends-bff-tests` — isolated Functions BFF and tests in `backends/bff`
- `backends-workers` / `backends-workers-tests` — background Functions and tests in `backends/workers`
- `backends-core` / `backends-core-tests` — shared Core library and tests in `backends/core`
- `memwell-cli` — Go automation CLI in `tools/memwell-cli` with `build`, `test`, `test:coverage`, `lint`, `serve`, and `tidy` targets
- `ci-cli` — Python CI automation CLI in `tools/ci-cli` with `test`, `test:coverage`, `lint`, `setup-tools`, `test-affected`, and `benchmark-parallel` targets (scope resolution, Sonar gate verification, release orchestration, agent-driven PR validation/diagnostics, versioned structured report collection/validation/aggregation, and the bounded Nx Cloud worker/fallback wrapper; `lint` enforces AST syntax, pinned Ruff/complexipy complexity policy in `tools/ci-cli/complexity.toml` per [`PYTHON_QUALITY.md`](PYTHON_QUALITY.md), and TypeScript evaluator checking; `setup-tools` installs the hash-pinned local tool venv; shims under `tools/shims/ci*`)
- `@memorywell/web-plugin` — workspace-local Nx plugin in `tools/web-plugin` with the `build`, `serve`, `test`, and `check-web-deps` executors
- `@memorywell/nx-bicep` — workspace-local Nx plugin in `tools/nx-bicep` that infers Bicep infrastructure projects from `bicep.project.json` manifests and their validation targets (`build`, `lint`, `format:check`, `format`)
- `infra` — the repository Bicep project rooted at `infra/` (templates, shared modules, `shared.bicepparam`, and `workbook.json`), tagged `platform:bicep` and excluded from Nx release versioning
- `test:coverage` is the standard coverage target used by CI across Angular,
  .NET, agnostic TS, Go and Python projects; each declares its coverage output
  directory or file so Nx can restore reports and `ci verify-coverage` can
  fail on missing mandatory output. A separate Nx-selected `test-only-validate`
  CI step runs `test` only for affected/full projects that declare `test`
  without `test:coverage` (using `nx show projects --with-target`), so
  test-only targets are never skipped or duplicated. E2E targets are
  intentionally not cached.

The official `@nx/dotnet` plugin discovers `.csproj` files, infers .NET targets,
and maps MSBuild project references into the Nx graph. Use `pnpm nx show
projects` to inspect the project list and `pnpm nx show project <name>` to
inspect a project's configured targets.

Run `pnpm nx run-many -t build test -p "backends-bff,backends-bff-tests,backends-workers,backends-workers-tests,backends-core,backends-core-tests"`
to build and test the .NET projects. Available targets differ by project; do
not assume every project has build, test, and lint targets. `nx.json` keeps
`affected.legacy: true` so a shared Core change selects the BFF/Workers hosts
and their test projects (and a host-only change selects that host and its
tests). Test projects are excluded from release/versioning by explicit
project/path checks rather than broad namespace globs.

## Other workspace areas

- `backends/bff` — .NET isolated Azure Functions backend-for-frontend
- `backends/workers` — .NET isolated Azure Functions background workers
- `backends/core` — shared .NET domain/application library and tests
- `scripts/` — Cosmos emulator launcher
- `tools/` — Go/Python automation CLIs, workspace-local Nx plugins, and shims
- `infra/` — Bicep templates discovered through `infra/bicep.project.json`

Package manager and Nx target defaults are configured in the root
`package.json`, `pnpm-workspace.yaml`, and `nx.json`.

## Local .NET formatting (CSharpier)

CSharpier is pinned as a repository-local .NET tool in
`.config/dotnet-tools.json`; do not install it globally or use a floating
version. After checking out the repository, restore the pinned tool once:

```sh
dotnet tool restore
```

Root `.csharpierrc.json` owns the formatting policy (100-column width, spaces,
LF line endings, strict XML whitespace, C# 4-space/XML 2-space defaults), and
`.csharpierignore` excludes generated/build/dependency output. CSharpier owns
checked-in C# and .NET project/solution/shared XML (`*.cs`, `*.csx`, `*.csproj`,
`*.props`, `*.targets`, `MemoryWell.slnx`). Editor integration is available via
the official CSharpier extension for VS Code, Visual Studio, Rider and other
LSP-capable editors; select CSharpier as the C# formatter and keep
`dotnet tool restore` in your checkout setup so the editor uses the pinned
1.4.3 tool.

All six `.NET` projects declare project-scoped Nx targets through
`@memorywell/api-plugin:format`:

- `format:check` runs `dotnet tool run csharpier -- check <project files>`,
  never mutates files, performs no restore/build, and is cached.
- `format` runs the same scoped invocation with `format`, writes files in
  place, and is explicitly non-cacheable.

The executor owns only the project's supported source/project files, excludes
nested Nx project roots such as the test projects under `backends/*/tests`,
skips generated/build/dependency directories, and invokes CSharpier from the
workspace root so the local tool manifest and root config/ignore files apply.
A dedicated `dotnet-workspace` project at `backends/workspace` owns the root
`Directory.Build.props` and `MemoryWell.slnx` XML explicitly. Target inputs
include `default`, `dotnetShared` (SDK pin, shared props/solution, editor
config, native setup, API executor plugin) and the `dotnetFormatting` named
input (`.config/dotnet-tools.json`, `.csharpierrc.json`, `.csharpierignore`
and gitignore policy). Root-only formatter/tool/config changes therefore
invalidate the relevant targets and do not select unrelated languages.

Typical commands:

```sh
dotnet tool restore
pnpm exec nx run backends-core:format:check
pnpm exec nx run backends-core:format
pnpm exec nx run dotnet-workspace:format:check
pnpm exec nx run-many -t format:check -p "dotnet-workspace,backends-bff,backends-bff-tests,backends-workers,backends-workers-tests,backends-core,backends-core-tests"
```

CI's unified Nx validation (`lint,build,format:check`) runs these project targets;
there is no standalone `dotnet format` step or API-plugin format call. If the
local tool is missing, run `dotnet tool restore` and retry; restore/build are
never implicit in formatter tasks.

## Bicep project discovery (`@memorywell/nx-bicep`)

Bicep files are **not** turned into Nx projects automatically. A directory
becomes a Bicep Nx project only when it contains a `bicep.project.json`
manifest; directories without a manifest are never given inferred Bicep
targets. This keeps one stable `infra` project for all current templates,
modules and parameter files without creating a project per `.bicep` file.

`bicep.project.json` schema:

```json
{
  "name": "infra",
  "include": ["**/*.bicep", "**/*.bicepparam"],
  "exclude": ["legacy/**"],
  "tags": ["scope:infra"]
}
```

- `name` is required and must be non-empty; it is the stable Nx project name.
- `include` defaults to `**/*.bicep` and `**/*.bicepparam`; `exclude` is
  additive to default ignores for `node_modules`, `dist`, `build`, `coverage`,
  `bin`, `obj`, `vendor`, `.git`, and `.nx`.
- `tags` are optional; the plugin always adds `platform:bicep`.
- Unknown fields, invalid JSON, invalid globs, duplicate names, and a manifest
  at a root that already has an explicit Nx project config (`project.json`,
  `angular.json`, or a `package.json` with an `nx` block) fail graph
  construction with an actionable error.
- Nested manifests carve their subtrees out of the parent project's ownership.
  Explicit Nx project roots below a Bicep project are also left untouched.
- `infra/` projects must carry `platform:bicep`, enforced by the workspace
  conformance rule; `infra` is excluded from Nx release versioning.

The plugin constructs the graph from filesystem data only: it makes no Bicep
CLI, Azure login, or network calls during project discovery.

### Inferred Bicep targets

Each Bicep project gets these targets, all backed by the shared Go
`memwell-cli` validation implementation through thin TypeScript executors:

- `build` — compile every owned `.bicep` and `.bicepparam` file
  (module-only and parameter-only projects are supported). Cached; ephemeral
  compiled output is written to a temporary directory and removed; warnings and
  errors fail the target.
- `lint` — run Bicep static analysis over owned templates. Cached; warnings and
  errors fail.
- `format:check` — non-mutating formatting comparison using the workspace
  formatting flags (`Space`, size `2`, final newline). Cached.
- `format` — explicitly writes formatted files in place; never cached.

Target inputs include the project and dependency sources (via `default` and
`^default`), `nx.json`, plugin source, Go validator source and go.mod/go.sum,
plus a runtime `bicep --version` input so toolchain changes invalidate cache
entries. Validation targets depend on `memwell-cli:build`. The executors
require standalone `bicep >= 0.48.1` (workspace toolchain pin `0.48.1`; newer is
allowed with a warning and changes the runtime cache input), no `az` fallback,
and fail with an actionable error when the CLI is missing, too old, or
unparseable. Compilation and checks never write JSON beside Bicep sources or
into the cached Nx output; parallel invocations use isolated temporary
directories.

Typical local commands:

```sh
pnpm exec nx run infra:build
pnpm exec nx run infra:lint
pnpm exec nx run infra:format:check
pnpm exec nx run infra:format
./tools/shims/validate bicep # legacy all-files compile, preserved
```

The pre-commit `bicep-format` hook uses the standalone `bicep format` command
with the same flags.

### Bicep dependencies, cache inputs and conservative fallbacks

`createDependencies` builds project-level graph edges without invoking Azure,
Bicep, or the network:

- Local references are parsed from module declarations, `import ... from`
  (including multi-line imports and extension imports), `.bicepparam`
  `using` declarations, and compile-time loads (`loadTextContent`,
  `loadJsonContent`, `loadFileAsBase64`, `loadYamlContent`). Comments and
  string literals are ignored; relative paths are normalized and resolved
  against the referencing file. References inside a project remain file inputs
  (the project's `default` input includes them, e.g. `modules/workbook.json`);
  references into another Bicep project create `static` project dependencies
  with the referencing file recorded as `sourceFile`.
- Files referenced outside every Bicep project root (for example a shared JSON
  config) are added explicitly to the consuming project's target inputs, and
  transitively to consumers of that project.
- Ancestor `bicepconfig.json` paths (up to the workspace root) are target
  inputs so inherited compiler configuration changes invalidate caches.
- External `br:` references with an `@sha256:` digest or exact semver tag and
  `ts:` references with an explicit version are treated as immutable pinned
  inputs. `build`/`lint` restore files with external references via
  `bicep restore` before delegating to the validator; restore failures fail
  clearly. Mutable tags (`latest`, non-semver), versionless `ts:` refs,
  interpolated paths, dynamic load arguments, unresolved local references and
  unsupported schemes are reported as diagnostics and disable caching for the
  project and every dependent consumer. Unresolved/unsupported local references
  fail the executor before invoking Bicep; dynamic references are reported but
  left to Bicep to diagnose.
- All cacheable Bicep targets include `default` and `^default` (project and
  dependency sources), `nx.json`, local plugin source, Go validator source and
  `go.mod`/`go.sum`, shared file inputs, `bicepconfig.json` paths, and a
  runtime `bicep --version` input. `format` is never cached. Dependency cycles
  are handled deterministically and uncacheable status propagates through them.

### CI integration

`.github/workflows/ci.yml` runs Bicep validation through the same unified
`ci nx-validate` step as the rest of the workspace, with targets
`lint,build,format:check,test:coverage`. Affected and full/main runs therefore
schedule `infra:build`, `infra:lint` and `infra:format:check` through Nx, and
the shared default no-cloud mode (opt-in via `NX_CLOUD_ENABLED` or
`enable-nx-cloud`), first-failure circuit breaker and read-only GitHub Actions
`.nx/cache` restore behavior apply to every project. CI pins
`NX_CACHE_DIRECTORY=.nx/cache` and `NX_WORKSPACE_DATA_DIRECTORY=.nx/workspace-data`;
only trusted `main` `ci.yml` validation runs save the cache, while PRs, forks
and other workflows restore from the main-scoped `nx-cache-<runner.os>-`
prefix, with `NX_DB_NAME=ci-nx-cache` so Nx does not derive the DB filename
from each hosted runner's `/etc/machine-id` (the post-merge #419 warm run
restored the archive but opened a new machine-id DB and reported 0 hits). The
cache archive holds Nx's content-addressed task outputs (validated against
task inputs/outputs hashes) plus only the deterministic SQLite cache index
files `.nx/workspace-data/ci-nx-cache-v6.db*` (Nx 24 indexes outputs in its
`cache_outputs` DB; restoring outputs without the DB cannot produce hits). It
never includes daemon logs/locks, project-graph caches, credentials,
`node_modules` or coverage/report artifacts; GitHub's 10 GB repository cache
LRU bounds retention, misses execute normally, and `fresh-validation` skips
restore/save plus `--skip-nx-cache`, and
`NX_PARALLEL` (workflow_dispatch input `nx-parallel` or `vars.NX_PARALLEL`,
default 4 selected from the calibrated local cold-run series (see `CI_BENCHMARKS.md`)) overrides Nx parallelism across
`ci nx-validate` and `.github/actions/nx-affected` after positive-integer
validation. Local benchmark harness:
`./tools/shims/ci benchmark-parallel` (see [`CI_BENCHMARKS.md`](CI_BENCHMARKS.md)).
The real-Nx fresh-runner regression test
(`tools/ci-cli/tests/test_nx_cache.py`) strips inherited
`NX_SKIP_NX_CACHE`/`NX_DISABLE_NX_CACHE` before nested Nx invocations because
an outer fresh-validation run exports `NX_SKIP_NX_CACHE=true` to child tasks;
it asserts cold and outputs-only misses, deterministic
`ci-nx-cache-v6.db*` naming, the `cache_outputs` index row and an indexed
`local-cache-hit` with the same task hash.
The legacy standalone Bicep compile/format steps and the `actions/cache`
`build/bicep` cache were removed after equivalent validation and cache behavior
was verified; `bicep-format` stays skipped in the CI pre-commit step because
`format:check` covers it. `format` is intentionally not part of CI and is
never cached.

### Troubleshooting Bicep Nx targets

- **`Bicep CLI is required` / version rejected**: Nx targets require standalone
  `bicep >= 0.48.1` on `PATH` and do not fall back to `az`. Use the workspace
  image or install the pinned CLI; the legacy `./tools/shims/validate bicep`
  command still supports `BICEP_MODE=az|bicep|auto`.
- **Unexpected cache misses**: inspect `pnpm exec nx show project <name> --json`
  for `metadata.bicep.diagnostics`. Mutable external tags, dynamic load paths,
  unresolved references or unsupported schemes disable caching deliberately;
  pin external references or resolve the reported file paths to restore it.
- **Unresolved reference errors in an executor**: fix the local path relative
  to the referencing file, or add the missing file. Paths escaping the workspace
  and unsupported URL schemes are rejected; external modules must use `br:`
  digest/exact-semver or `ts:` explicit-version references.
- **Missing `memwell-cli` binary**: run `pnpm exec nx build memwell-cli`; inferred
  Bicep targets depend on that build target automatically.
- **Formatting failures**: run `pnpm exec nx run <project>:format` locally (not
  cached) and commit the result; CI only runs non-mutating `format:check`.
- **Manifest/discovery errors**: unknown fields, missing `name`, invalid globs,
  duplicate names, or a `bicep.project.json` at the same root as
  `project.json`/`angular.json`/an `nx` package block fail graph construction
  with the manifest path in the message.

## Affected dependency contracts

`tools/ci-cli/memwell_ci/affected_contracts.py` owns a declarative suite of real
Nx selection contracts in
`tools/ci-cli/tests/fixtures/affected-contracts.json`. The normal path invokes
the project-owned single-process TypeScript/Node evaluator
`tools/ci-cli/memwell_ci/affected_graph_evaluator.ts`: it initializes one Nx
project graph with `createProjectGraphAsync()` and reuses the project graph,
file map, workspace configuration and Nx adapter context across every case. It
uses Nx 24's own affected/task-planning implementation behind a version-checked
adapter (`filterAffected`, `calculateFileChanges`, `selectTasksForProjects`,
and legacy-affected selection checks); it does not spawn a Nx CLI process per
case, reimplement path matching/dependency traversal/task planning, mutate the
working tree, or execute tasks. Missing/renamed adapter symbols or a different
Nx major fail closed with `incompatible-nx-api`/`unsupported-nx-major` and
require adapter/parity review.

The original per-case CLI implementation remains available as the explicit
reference/diagnostic harness (`--engine reference-cli` or `--reference-cli`)
for parity checks and troubleshooting; normal preflight never runs the full
expensive reference suite. `--json` emits machine-readable outcome and
provenance metrics (engine, graph initialization count, Nx subprocess count,
per-case and graph timings).

Each case simulates the same tracked file changes as the reference CLI and
asserts inclusion/exclusion and task selection/prerequisite closure from Nx's
real graph. Nx remains the only authority for affected matching; expected
assertions are independent and never regenerated from observed output.

Run it locally (offline from Nx Cloud, with remote cache disabled and without
being part of the affected/default validation task set):

```sh
NX_NO_CLOUD=true ./tools/shims/ci test-affected
NX_NO_CLOUD=true ./tools/shims/ci test-affected --json
# explicit diagnostic reference implementation:
NX_NO_CLOUD=true ./tools/shims/ci test-affected --engine reference-cli
# or the uncached workspace target:
pnpm exec nx run ci-cli:test-affected
```

Cases validate meaningful IDs, actual tracked representative file paths,
required projects, deliberate forbidden-isolation projects and optional
required `project`/`target` pairs. Unknown/stale paths or project/target names,
overlapping required/forbidden expectations, malformed fixture JSON, malformed
or empty Nx results, Nx command failures and timeouts fail nonzero with
failure-first diagnostics including files, missing/unexpected projects/tasks,
actual selected projects/tasks, duration and a reproducible local command.
Pure docs behavior requires the explicit `expectNoProjects` flag.

The task-selection checks distinguish affected projects from prerequisite
tasks and preserve prerequisite edges: for example, an `infra` Bicep change
selects only the `infra` project while its graph includes the
`memwell-cli:build` prerequisite, and an Angular dashboard change selects only
`web-dashboard` while its E2E graph includes prerequisite builds. Existing
local plugin tests keep the synthetic two-manifest Bicep cross-project
dependency coverage; do not add artificial production projects for that
contract. Parity tests compare evaluator and reference CLI actual project sets,
task identities and prerequisite edges for every fixture case, deleted/renamed
file paths, root-config changes, identical/empty ranges, real
incremental/cumulative candidate plans, deliberate broken expectations,
case-order isolation, and Nx API/version failure paths.

Add or update cases only when an architectural graph/dependency contract
changes or a new representative boundary is needed, not for every new project
or file. Keep assertions to required inclusion and deliberate isolation
boundaries rather than exact full project lists. Workspace-wide toolchain or
root input changes may conservatively select many projects; verify that
intended consumers/tasks and toolchain flags are included rather than pinning a
brittle full list. `tools/ci-cli/tests/test_affected_contracts.py` covers the
schema, evaluations, failure/timeout paths and real Nx integration including a
controlled failing expectation.

`.github/workflows/ci.yml` runs the contract suite unconditionally in the first
read-only `preflight` job on every supported event before any heavy runner,
toolchain or Nx validation work. After contracts pass, that job resolves the
exact candidate head and both scope bases once and runs `ci candidate-plan`,
which invokes the same single-graph evaluator with all incremental/cumulative
candidate project/task/E2E queries in one evaluator batch (one graph
initialization for both scopes, no Nx subprocesses) and publishes separate
incremental/cumulative affected-project and task plans, including incremental
Angular/.NET E2E applicability and cumulative `.NET` coverage applicability.
Synthetic contract state and candidate evidence remain separate, and graph
state is never reused across changed candidates/worktrees or cached for the
mandatory gate. Downstream validation runs incremental `lint/build/format:check`
and cumulative `test:coverage` phases; E2E consumes incremental scope, while
coverage verification/Sonar consume cumulative scope.
Normal main CI explicitly skips both complete E2E jobs
(`main-ci-e2e-excluded`), PR/stacked runs execute only verified incrementally
applicable affected E2E suites, and nightly `nightly-e2e.yml` owns full Web and
BFF E2E coverage. See [`CI_NATIVE_RUNNERS.md`](CI_NATIVE_RUNNERS.md) and
[`CI_REPORTING.md`](CI_REPORTING.md).

`screenshot-report` declares explicit `screenshotReport` named-input
dependencies for actual report rebuild inputs: shared theme/generator assets
under `tools/memwell-cli/internal/screenshotreport`, transitive `visualdiff` Go
sources, CLI command wiring (`internal/cli/cli.go`, `cmd/memwell/main.go`) and
Go module files, plus the report-specific GitHub actions
(`publish-screenshot-report`, `write-screenshot-provenance`,
`download-screenshot-baseline`). This keeps task hashes correct and makes
`nx show projects --affected` select `screenshot-report` for generator and
publication-action changes without a broad implicit dependency on all of
`memwell-cli`; unrelated dashboard/docs changes do not select it. The
`nightly-e2e.yml` main-push gate queries this Nx selection over the exact push
range instead of using path filters.

## Web build preflight and stale legacy directories

Angular apps use Native Federation, which scans directories under `apps/` for
barrel files during `build` and `serve`. Broken symlinks under `apps/` (often
leftover `node_modules` from the pre-Native-Federation `apps/web` or
`apps/web-angular` directories) make that scan fail with an error such as:

```text
FsPath: .../apps/web/node_modules/@testing-library/jest-dom does not exist
```

Each web project's `build` and `serve` targets use the local
`@memorywell/web-plugin` executors (`tools/web-plugin`), which run that check
before launching Angular. Run the check directly with `pnpm check:web-deps`.

If it reports broken symlinks:

- For stale legacy directories, move any files you still need (for example
  `.env`) out, then remove the stale directory (`apps/web`, `apps/web-angular`).
- Otherwise run `pnpm install` to refresh workspace links.

Native Federation's dependency scan also walks `apps/` and `libs/` for barrel
files, so every app sets its Angular build and serve `cachePath` to
`../../.cache/native-federation/<app>` (outside those scanned trees). Keep new
apps on that pattern so parallel builds do not churn files under a directory
another build is traversing.
