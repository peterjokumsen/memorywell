# Native CI runners and pinned toolchains

GitHub-hosted `ubuntu-24.04` runners execute the core CI jobs directly:
`validate`, `web-e2e`, `bff-e2e`, `sonar` and the lightweight `Required`
aggregate gate. These jobs do not pull the prebuilt workspace container.
The remaining release, teardown, nightly screenshot, PR screenshot-report and
workspace-image consumers stay on the existing image until their migration is
validated; see [`CI_WORKSPACE_IMAGE.md`](CI_WORKSPACE_IMAGE.md).

## Pinned versions and ownership

Version files checked into `.github/toolchains/` are the single source of
truth for native CI tools:

- `node-version`: Node.js 24
- `pnpm-version`: pnpm 12.21.0 (kept equal to `packageManager` in
  `package.json`)
- `dotnet-version`: .NET SDK 10.0.x
- `go-version`: Go 1.27.4 minimum (compatible 1.27.x patches accepted; satisfies
  `tools/memwell-cli/go.mod` and matches the preinstalled runner tool-cache)
- `python-version`: Python 3.11
- `coverage-version`: Python `coverage` 7.18.0
- `pre-commit-version`: pre-commit 4.7.0
- `bicep-version` and `bicep-linux-x64.sha256`: Bicep CLI 0.48.1 and its
  verified Linux x64 binary checksum
- `functions-version`: Azure Functions Core Tools 4.16.1 (installed only for
  `bff-e2e`, whose Playwright `webServer` runs `func start --port 7071
--dotnet-isolated`; other jobs do not install it)
- `java-version`: JDK 21 (Zulu via `actions/setup-java`)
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

| Job        | Native tools                                                                                            | Removed container-only work  |
| ---------- | ------------------------------------------------------------------------------------------------------- | ---------------------------- |
| `validate` | Node/pnpm + frozen install, .NET restore, Go, Python + pre-commit + coverage, Bicep                     | Universal toolchain image    |
| `web-e2e`  | Node/pnpm + frozen install, Go (Nx graph and CLI build), Playwright Chromium shell with OS dependencies | Universal toolchain image    |
| `bff-e2e`  | Node/pnpm + frozen install, .NET restore, Go (Nx graph)                                                 | Universal toolchain image    |
| `sonar`    | .NET restore, Go modules, Python, JDK 21, pinned SonarScanner for .NET                                  | Node/pnpm not needed         |
| `Required` | Checkout at depth 1, preinstalled Python 3.11+ and shell utilities only                                 | Container init (~83% of job) |

Playwright browsers and Playwright versioned cache keys are handled only by
jobs that run browser tests. `validate` and `sonar` keep their separate
boundaries: `sonar` still runs the instrumented build, scanner `begin`/`end`
lifecycle and exact-candidate quality-gate verification. Coverage artifacts,
structured `ci-report-*` JSON, `Required` aggregation and the exact
`SonarCloud Code Analysis` gate remain unchanged.

## Caches and trust

The setup action restores only safe dependency/tool locations:

- pnpm store keyed by OS, architecture and `pnpm-lock.yaml`, then frozen
  `pnpm install --frozen-lockfile`
- Go module/build cache keyed by OS, architecture, pinned Go version and
  `tools/memwell-cli/go.sum`
- NuGet packages keyed by OS, architecture, pinned .NET version and project
  dependency definitions, followed by `dotnet restore`
- pip download cache and pre-commit hook/venv caches keyed by OS,
  architecture, pinned Python/tool versions and `.pre-commit-config.yaml`
- Playwright Chromium cache keyed by OS, architecture and the installed
  `@playwright/test` package version, never by unrelated lockfile changes;
  OS dependencies are checked with `playwright install-deps --dry-run
chromium-headless-shell` and installed only when packages are missing
- Bicep binary keyed by OS/architecture, pinned version and checksum and
  skipped when compatible preinstalled Bicep exists; cached/downloaded copies
  are checksum-verified before execution. Functions Core Tools binary cache is
  keyed by pinned version/architecture and used only when not preinstalled

No credentials, `obj`/`bin`, coverage reports, `dist` or other generated
outputs are cached. Existing Nx cache and Nx Cloud token boundaries are
unchanged; fork PRs still receive no token.

## Regression tests

`tools/ci-cli/tests/test_workflows.py` verifies runner pinning, absence of
containers or `WORKSPACE_IMAGE` in core jobs, pinned setup actions, exact
version files, per-job minimal tool requests, Required shallow checkout and
the workflow/Sonar/coverage/report contract. Run:

```sh
pnpm exec nx run ci-cli:test
```
