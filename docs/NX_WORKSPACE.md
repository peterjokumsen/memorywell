# Nx workspace

The repository is a pnpm/Nx workspace. Nx discovers the JavaScript/TypeScript
projects, .NET services and the Go CLI; infrastructure templates and the Cosmos
emulator launcher remain alongside them but are not Nx projects.

## Nx projects

The current project list is:

- `web-shell` — Angular 22 Native Federation host in `apps/web-shell`
- `web-dashboard`, `web-timeline`, `web-capture`, `web-chat`, `web-review`, `web-admin`, `web-admin-invite-claim` — Angular 22 remote micro-frontends in `apps/web-*`
- `@memorywell/ts-lib-api-types`, `ts-lib-domain`, `ts-lib-api-client`, `web-lib-auth`, `web-lib-ui` — shared libraries in `libs/`
- `backends-bff` / `backends-bff-tests` — isolated Functions BFF and tests in `backends/bff`
- `backends-workers` / `backends-workers-tests` — background Functions and tests in `backends/workers`
- `backends-core` / `backends-core-tests` — shared Core library and tests in `backends/core`
- `memwell-cli` — Go automation CLI in `tools/memwell-cli` with `build`, `test`, `test:coverage`, `lint`, `serve`, and `tidy` targets
- `ci-cli` — Python CI automation CLI in `tools/ci-cli` with `test`, `test:coverage`, and `lint` targets (scope resolution, Sonar gate verification, release orchestration, agent-driven PR validation/diagnostics, versioned structured report collection/validation/aggregation, and the bounded Nx Cloud worker/fallback wrapper; shims under `tools/shims/ci*`)
- `@memorywell/web-plugin` — workspace-local Nx plugin in `tools/web-plugin` with the `build`, `serve`, `test`, and `check-web-deps` executors
- `test:coverage` is the standard coverage target used by CI across Angular,
  .NET, agnostic TS, Go and Python projects; each declares its coverage output
  directory or file so Nx can restore reports and `ci verify-coverage` can
  fail on missing mandatory output. E2E targets are intentionally not cached.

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
- `infra/` — Bicep templates

Package manager and Nx target defaults are configured in the root
`package.json`, `pnpm-workspace.yaml`, and `nx.json`.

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
