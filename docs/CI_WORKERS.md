# Nx Cloud Workers and no-Cloud fallback

GitHub Actions remains the CI orchestrator and merge gate. Nx Cloud Workers are
used only for the unified cacheable `lint build format:check test:coverage` Nx graph, and
only when explicitly enabled for a bounded pilot/benchmark run. E2E
(Playwright), SonarCloud analysis/gate and privileged/publishing operations
remain on GitHub Actions.

## Worker configuration

- `.nx/pipelines/ci.yaml` defines the polyglot launch template
  `memorywell-polyglot`:
  - Nx base image `ubuntu24.04-node24.22-v3`, `docker_linux_amd64/medium`;
    its Node major is checked against `.github/toolchains/node-version` (24)
  - pnpm, Python, `uv`, coverage, Ruff/complexipy (hash-locked
    `tools/ci-cli/requirements-dev.txt`), Go and Bicep versions read from the
    same checked-out `.github/toolchains/*` pin files used by native runners;
    Python 3.11, `uv` 0.13.0, compatible Go 1.27.x (>=1.27.4), Bicep 0.48.1
    verified against its checksum; worker toolchain identity stays aligned
    without forwarding a workspace-image variable
  - checkout, toolchain install, `install-node-modules`, locked Python backend
    workspace sync (`uv sync --frozen --all-packages --all-groups --no-build`) and Go
    module download init steps
- Worker templates:
  - `pilot` (dynamic): `small: 1`, `medium: 2`, `large: 3` medium polyglot
    workers. Dynamic task packing is enabled at the workspace level and is
    taken advantage of by leaving the Nx command without a fixed `--parallel`
    when distributed; the maximum is three workers.
  - `benchmark-1`, `benchmark-2`, `benchmark-3`, `benchmark-4`: fixed counts
    for controlled dispatch benchmarks only.
  - All entries stop after `lint`, `build`, `format:check` and `test:coverage` and use
    `fail-after: 0` so one failing task does not truncate the rest of the
    diagnostics; the Nx command exit code still fails the job.
- No self-healing CI (`fix-ci`, `fix-tasks`, `auto-apply`) and no custom
  launch-template secrets are configured. PR runs keep the isolated
  `nx-cloud-read` token environment; protected `main` keeps the existing
  write token environment. No new credentials or plan upgrades are added.

The mandatory `preflight` gate always runs with `NX_NO_CLOUD=true` and no
Nx Cloud credentials, so contract validation and candidate planning never
depend on Cloud availability or workers. E2E jobs skipped by verified
not-applicable applicability or main CI event policy never allocate runners or
start workers; nightly full E2E remains separate from worker distribution.
All other Nx jobs also default to no-cloud and require explicit
`NX_CLOUD_ENABLED=true`/`enable-nx-cloud` opt-in; opt-in cloud failures use the
first-failure circuit breaker, while GitHub Actions restores a read-only
content-addressed `.nx/cache` from trusted main validation runs (see
`docs/STACKED_PRS.md`).

## Enabling, benchmarking and rollback

Distribution is **off by default**. Enable only for controlled `workflow_dispatch`
trials with:

- input `distribute-workers: true`
- optional `worker-template: pilot|benchmark-1|benchmark-2|benchmark-3|benchmark-4`
- optional `fresh-validation: true` (always local and cache-bypassed)

Repository-variable opt-in (`vars.NX_DISTRIBUTE_WORKERS == 'true'`) is supported
for later owner-approved rollout after the benchmark gate; it is not set by
this change. Rollback is immediate: dispatch without `distribute-workers`, or
remove/disable `NX_DISTRIBUTE_WORKERS`, and/or revert
`.nx/pipelines/ci.yaml`/the workflow wrapper. Forks and `no-cloud` always stay
local.

## Execution, lifecycle and safe fallback

`validate` runs `./tools/shims/ci nx-validate`:

1. **Local default** (`distribute=false`): existing `nx affected`/`run-many`
   command with the configurable `NX_PARALLEL` value (default 4; previously 3)
   and normal cache policy. No workers start.
2. **Fresh validation** (`fresh-validation`): local command with
   `--skip-nx-cache`; no workers, no Cloud resource report.
3. **Explicit no-Cloud** (`no-cloud` dispatch input,
   `vars.NX_NO_CLOUD == 'true'`, forks, or a missing token): local command with
   `NX_NO_CLOUD=true`; no worker provisioning or Cloud-only steps. Local cache
   may be used; fresh adds `--skip-nx-cache`. This switch applies to all Nx
   invocations in `ci.yml`, including the E2E jobs' `nx build memwell-cli` and
   `nx-affected` action.
4. **Distributed pilot**: `nx-cloud start-workers --workers <template>`,
   then the unified Nx invocation (no fixed `--parallel`), then
   `nx-cloud stop-all-workers` and best-effort
   `nx-cloud cleanup` in all completion/failure/cancellation paths. The
   workflow also has an always-evaluated `ci nx-stop-workers` cleanup step.
   SIGTERM/SIGINT are converted to cleanup before exit.

Known failure handling (never swallows a task failure):

- If any recorded Nx task failed (`nx-profile.json`/`nx-run.json`), that
  failure is authoritative: workers are stopped, the job returns the original
  failure and **no local fallback runs**.
- If `start-workers` fails, or a distributed invocation fails with no recorded
  task failure and a confirmed Cloud infrastructure/auth/quota/worker-startup
  classification, workers are stopped/cleaned, generated outputs are removed
  (`coverage`, `dist`, `.cache/native-federation`, backend Python caches and
  build metadata), and a
  bounded clean coordinator-local run of the same intended scope/targets runs
  with `NX_NO_CLOUD=true --skip-nx-cache`. A failing fallback still fails the
  job.
- If a non-zero distributed failure has no recorded task failure and no
  confirmed Cloud classification, it fails closed with no fallback and an
  explicit reason. It is never reinterpreted as quota exhaustion.
- Coverage verification, artifact upload and the exact Sonar/`Required` gates
  are unchanged; fallback runs produce the same required coverage outputs.

Worker CPU/memory timelines are collected by Nx Cloud per-agent resource
reports. Raw worker metrics are not available on the coordinator; the
validation report records observed worker lifecycle/template/counts/wall time
and links to the Nx Cloud run, leaving worker CPU/memory as unavailable unless
a supported read-only source is available. No privileged API token is added.
Accessing the Nx Cloud Public API from CI remains best-effort only and is not a
reporting requirement. The consolidated `Required` dashboard renders the
execution mode, worker lifecycle, local fallback classification, resource
availability and measured/estimate credit separation for each run.

## Credit safeguards and measurements

Owner-confirmed settings (2026-12-23): Hobby plan, 50,000 credits/month;
distributed and non-distributed resource usage reports enabled; dynamic task
packing enabled. Snapshot at confirmation: 1,500 consumed, 48,500 remaining
(97%). This is a dated snapshot, not live headroom or spending authorization.
No plan upgrade, paid worker pack, additional infrastructure or owner setting
change is made.

Published BYO CI reference rates used for clearly labelled estimates only:
500 credits per CIPE; 5/10/20 credits per small/medium/large Linux AMD64
worker-minute (our template uses medium = 10/min); 10 credits per resource
report (each worker). Actual credit consumption is measured by the owner in
Nx Cloud; CI reports keep `measured` credits unavailable and an upper-bound
`estimate` (example: `500 + ceil(maxWorkers × NxWallMinutes) × 10 + 10 ×
maxWorkers`, excluding startup/idle/other runs). Estimates are not billed
amounts. Remain within the free allowance and reserve headroom; default
enablement requires measured parity, reliability and affordability evidence.

### Benchmark evidence

Controlled benchmark results from the PR 2 pilot/benchmark dispatches are
recorded on issue #349 alongside the latest-candidate Required/Sonar evidence.
Until the benchmark gate is satisfied, distribution remains opt-in only.
