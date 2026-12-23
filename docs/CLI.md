# MemoryWell CLI (`memwell`)

`tools/memwell-cli` provides the `memwell` automation CLI and the shims under
`tools/shims/` (`provision`, `publish`, `validate`, `check`, `cost`, `teardown`,
and related release helpers). This document covers the commands plus the
progress, dry-run, cache-hit, diagnostic, log-discovery, and non-TTY behavior
shared by provisioning and publishing.

## Commands

| Command                                                              | Purpose                                                                                                                |
| -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `memwell provision [all\|shared\|env]`                               | Deploy shared and/or environment infrastructure. `all` provisions shared resources and then the environment hierarchy. |
| `memwell publish [all\|containers\|functions\|bff\|web]`             | Build/push containers and publish Functions, the BFF, and web artifacts.                                               |
| `memwell validate [bicep\|...]`                                      | Validate templates and probes.                                                                                         |
| `memwell check <target>`                                             | Inspect deployed state and logging.                                                                                    |
| `memwell teardown`                                                   | Inventory or tear down environments with existing confirmation safeguards.                                             |
| `memwell cost`, `seed`, `verify-seed`, `generate-env`, `clear-cache` | Operational helpers with their existing flags and cache semantics.                                                     |

Common flags include `--dry-run`, `--yes`/`-y`/`--non-interactive`/`--ci`,
`--verbose`, and `--help`. Provision adds `--action create|what-if`,
`--deployment-mode`, `--only`, `--bicep-only`, `--ignore-cache` (aliases
`--no-cache`, `--skip-cache`, `--force`), `--skip-verify`,
`--skip-preflight`, and `--clear-cache`. Publish adds `--tag`,
`--update-apps`, `--only`, `--list`, `--outputs`, `--ignore-cache`, and
`--clear-cache`.

## Provisioning experience

`provision all`, `provision env`, and `provision shared` render a concise
structured provisioning view instead of raw diagnostic streams:

- A header lists the environment, subscription name, region, registry,
  requested action, cache behaviour, and the resolved diagnostic log path
  before work starts. Verbose mode adds identifiers such as subscription ID,
  resource groups, base name, deployment mode, and skip/only flags.
- Phases come from the actual execution plan for the selected target,
  deployment mode, `--only` filter, and validation settings. TTY runs show
  pending phases as upcoming stages and update the active phase in place;
  non-TTY runs print a deterministic `Plan:` line and append phase transitions.
- Each phase owns an ordered collection of persistent operations with stable
  identities, parent relationships, lifecycle state, start/completion
  timestamps, elapsed duration, optional diagnostic details, and nested child
  operations. Completed operations remain visible while subsequent operations
  run; starting a new operation never infers success for an earlier one.
- Deployment stages (preparing/validating, submitting, waiting for acceptance,
  resource provisioning, terminal outcome) are lifecycle operations with
  explicit start/update/succeed/fail/skip/cancel events. Observed Azure
  resource operations are reconciled by stable Azure resource/deployment
  operation identity under their deployment operation, so repeated polling
  updates state in place instead of duplicating rows and completed resources
  are retained. Default output uses concise resource names; verbose output and
  diagnostic logs retain full Azure resource names, types and identifiers.
  Unknown or insufficient Azure state stays pending/unknown rather than being
  marked successful. Percentages are not fabricated and static `0%` bars are
  not shown for indeterminate Azure work.
- While a phase is active it shows completed, running and known pending
  operations. When a phase succeeds it collapses to its duration and operation
  counts (verbose mode keeps the complete history visible); failed/warning
  phases stay expanded with their failed/skipped operations and reasons.
  Operation lifecycle events are also recorded in the run log.
- Running phases show an indeterminate spinner plus elapsed time. A lightweight
  renderer timer (~125ms) advances spinner frames and repaints elapsed time
  independently of provisioning events or Azure polling, so silent or blocked
  subprocesses never freeze the live board; elapsed labels use whole-second
  granularity and default timing uses monotonic time. Waiting updates are
  throttled and concise; unchanged state is not flooded. When detailed
  operation data is unavailable, the view says so explicitly rather than
  treating it as success, and waiting for Azure is always distinct from a
  failure.
- The refresh loop only repaints while a phase is running and is stopped
  cleanly on completion, failure, cancellation, or interruption. Verbose
  subprocess output is written through the logger so it suspends/redraws the
  live region instead of corrupting it.
- Visual indicators are consistent: pending `○`, running spinner, succeeded
  `✓`, skipped `–`, warning `⚠`, failed `✗`, canceled `⊘`, not run `·` (ASCII
  fallbacks are used when Unicode is disabled). Non-TTY/CI uses textual state
  labels such as `[pending]`, `[running]`, `[succeeded]`, `[skipped]`,
  `[warning]`, `[failed]`, `[canceled]`, and `[not-run]`, and keeps the
  append-only operation history without cursor manipulation.
- Output respects terminal width: an explicit override wins, then `COLUMNS`,
  then the terminal size via the output descriptor, falling back to 80
  columns. Live rows are also capped to the terminal height. Live rows truncate
  cleanly and header/failure/summary text wraps with indentation. Interactive
  prompts suspend and restore the live region. The concise log path is shown
  relative to the repository when practical; verbose header output and failure
  summaries retain the full resolved path.
- The header's `Cache:` field distinguishes normal caching
  (`enabled (unchanged phases reused)`), `--ignore-cache`, `--clear-cache`
  invalidation before the run, and dry-run behaviour where `--clear-cache` is
  not applied.
- Completion prints a summary with completed/skipped/failed/not-run phase
  counts, skipped/not-run phase names, total elapsed time, safe deployment
  outputs, and the log location. Failure prints the failed phase and operation,
  structured Azure code/message and details, next step, safe investigation
  commands, the non-zero exit code, and the resolved log path.
- PostgreSQL provisioning is opt-in with `ENABLE_POSTGRES=true` (default
  `false`); when disabled, the resolve-client-IP operation is skipped with the
  Postgres-disabled reason, no Postgres/DSN-secret resource is managed, and
  Functions/BFF omit `POSTGRES_CONNECTION_STRING`.
- Requested action (`Action: create (requested)`), observed existing resource
  state (`existing state: ...`), and actual deployment outcomes (phase state
  and Azure provisioning state) are labelled distinctly.

Verbose provisioning adds deployment identifiers, context lines, command
traces, and full observation details to the console while still recording
complete diagnostics in the run log. Default mode keeps those details in the
run log only. Non-interactive/CI output is append-only and deterministic: no
cursor movement, animations, colours, or ANSI escape sequences.

## TTY progress and action lifecycle

For standalone `publish` commands, interactive terminals render live nested
progress bars:

- Nested `ProgressSteps` blocks render child bar rows under their parent bar.
  Every completed child step advances all ancestor bars proportionally. For
  example, a 4-step child inside a 5-step environment phase inside a 2-step
  `Provisioning all` bar moves the environment bar by `1/5` of a step and the
  overall bar by `1/40`.
- Child rows stay visible while running; a completed child does not replace
  its parent row.
- Early child exit keeps only the fraction actually completed (no invented
  completion).
- Sequential children that share one parent step rebalance that step's
  remaining share so later children are not starved and the step boundary is
  never exceeded.
- `ProgressWait` renders a spinner-style wait row without bar columns and
  never advances bars. A `ProgressSteps` block nested under a wait renders its
  own bar row below the wait row; the wait row remains.
- `Action` blocks show a start header (`▼`) and exactly one completion line:
  success (`✓ ... (elapsed: ...)`) or failure
  (`✗ ... — <reason> (elapsed: ...)`), with nested indentation and no duplicate
  generic error line.
- Phase summaries report completed, skipped, failed, and (when applicable)
  not-run counts plus elapsed time.

Example TTY output shape (colors/width vary):

```text
Publishing all
[████████████████████] 100% Publishing all
  [██████████░░░░░░░░░░]  50% Publishing containers
    [████████████████████] 100% Building and pushing container images
✓ Publishing all: 4 completed, 0 skipped, 0 failed (elapsed: 1.2s)
```

## Cache hits and skips

Provision and publish cache hits are explicit skips, not failures and not
completions:

- Cache-hit deployment work prints `[cache-hit]`. When no publication step
  depends on it (or `--bicep-only` is active), the phase is counted under
  `skipped` in the summary and `Skipped phases:` line without fake deployment
  stages or child actions.
- Functions and Container App Bicep cache hits still continue to their code
  or container/web publication operations on create runs; the skipped Bicep
  prepare operation is shown without pretending deployment ran, and publish
  caches independently skip unchanged artifacts.
- Phases excluded from the selected plan (`--only`/`--deployment-mode`) are
  omitted from the plan; phases after a failure are shown as `not run`, which
  is distinct from cache-hit skips.
- `--dry-run` never reads or writes cache state. Provision/publish cache
  formats and semantics are unchanged.

## Dry-run expectations

`--dry-run` walks the real command hierarchy with mocked command responses:

- Mutating commands are logged as mocked commands rather than executed; no
  Azure mutations, file writes, cache writes, or run-log writes occur.
- `provision all --dry-run` walks shared + foundation/databases/eventgrid/
  functions/containerapp with nested publishes, including deployment
  progression lines for each mocked deployment.
- `publish all --dry-run` walks containers (build/push and app-update loops),
  functions, BFF, and web phases.
- `publish containers --dry-run` walks both the build/push loop and the
  Container App update loop even without `--update-apps`, logging planned
  `az`/`docker` commands so the hierarchy and summaries can be inspected
  safely.
- `DRY_RUN_DELAY` controls only the simulated delay per mocked command.

## CI and non-TTY output

When stderr is not a terminal, or when GitHub Actions/CI output is active:

- Output is plain lines: provisioning uses deterministic state labels
  (`[running]`, `[succeeded]`, `[skipped]`, `[warning]`, `[failed]`,
  `[not-run]`); other commands keep their `OK:`/`WARN:`/`ERROR:` markers, and
  GitHub Actions workflow commands remain compatible.
- No progress bars, spinners, cursor movement, or ANSI control sequences are
  emitted.
- Phase summaries and failure details remain present as plain lines.

Example non-TTY view (provisioning is deterministic and append-only; publish
uses the same plain-line contract):

```text
$ ./tools/shims/provision env --dry-run --bicep-only --skip-verify | cat
MemoryWell provisioning - environment
  Environment:  dev
  Subscription: Learning Stuff
  Region:       westeurope
  Registry:     acr (acrmemwell.azurecr.io)
  Action:       create (requested)
  Cache:        enabled (unchanged phases reused)
  Log:          unavailable (run logging disabled)
  Plan: Provisioning foundation -> Provisioning databases
[running] Provisioning foundation — Deploying foundation.bicep
  Preparing/validating template foundation.bicep (Provisioning foundation)
  Submitting deployment request (Provisioning foundation)
  Deployment succeeded (dry-run) (Provisioning foundation)
[succeeded] Provisioning foundation (0s)
Provisioning complete
  Completed: 1  Skipped: 0  Failed: 0
  Elapsed: 0s
  Outputs:
    (dry-run) deployment outputs were not written
  Log: unavailable (run logging disabled or not initialized)
```

Publish plain-line example:

```text
$ ./tools/shims/publish containers --dry-run | cat
Discovered 1 container(s): api
Publishing containers
  (cd backends/api && az acr build -r acrmemwell --file Dockerfile -t api:latest -t api:dev-20261222-120000-publish .)
OK: Building and pushing container images: 1 completed, 0 skipped, 0 failed (elapsed: 0s)
OK: Updating container apps: 1 completed, 0 skipped, 0 failed (elapsed: 0s)
OK: Publishing containers: 2 completed, 0 skipped, 0 failed (elapsed: 0s)
```

## Deployment progression states

Subscription/group deployments built by `internal/deploy` report distinct
states rather than implying acceptance before it happens:

1. `preparing/validating` — deployment name, scope, subscription, resource
   group, environment (when known), template basename, and action.
2. `submitting` — the deployment command has been started.
3. `accepted/waiting` — a status query has observed the named deployment.
4. `resource provisioning` — elapsed time, last successful status-check time,
   latest Azure provisioning state, and observed resource operation counts
   (succeeded/running/failed/pending/unknown) nested under the deployment
   stage. Unchanged-state heartbeats are throttled, and operation inventories
   are queried as part of the existing bounded polling lifecycle rather than
   adding separate polling loops.
5. Terminal `succeeded`, `failed`, `timed out`, or `canceled` state.

Polling keeps the existing 15-second lifecycle with bounded timeout (30
minutes by default), elapsing/last-check timestamps, throttled unchanged-state
heartbeats, and cancellation (`130`). Timeouts return `124`. Unknown or empty
operation inventories are reported as incomplete, not success. Unavailable
operation queries (permissions/transient errors) are reported as unavailable
or stale without changing the deployment result or resubmitting.

## Failure diagnostics and safe next steps

Failed deployments and publish/provision phases produce consistent summaries:

- Exit code, elapsed time, failed step/phase, completed steps, not-run phases,
  and an actionable next step/retry hint.
- The resolved combined run-log path, or `Full log: unavailable (run logging
disabled or not initialized)` when logging is unavailable.
- Structured Azure/ARM errors are extracted even when prefixed with `ERROR:`,
  including nested `error`/`details`/operation-status payloads and
  `additionalInfo`. Root and leaf codes/messages, resource type/name, template
  path, line/column, correlation/deployment identifiers, and operation
  statuses are shown with duplicate messages suppressed.
- Rejected template validation/submission failures do not trigger polling for
  a nonexistent deployment and do not suggest deployment lookup commands; the
  next step points to template/required parameter investigation instead.
- Accepted failures include scope-correct, shell-quoted read-only hints such as
  `az deployment sub show --name '<deployment>' --query properties.provisioningState`
  (or `az deployment group show --resource-group '<group>' --name '<deployment>' ...`)
  and `az deployment operation sub|group list ...` with safe field selection.
- No diagnostic path automatically retries, redeploys, deletes resources,
  changes account context, or bypasses confirmations.
- Credentials, tokens, connection strings, SAS query strings, private keys,
  and sensitive parameter values are redacted from terminal output, GitHub
  Actions commands, persistent logs, and copyable diagnostics.

Illustrative rejected-template output:

```text
MemoryWell provisioning - all
  Action:       create (requested)
  Log:          /repo/logs/20261222/120000-provision-all.log
  Plan: Provision shared infrastructure -> Provisioning foundation -> ...
[running] Provision shared infrastructure — Checking cache and shared resource group state
  Preparing/validating template shared.bicep (Provision shared infrastructure)
  Submitting deployment request (Provision shared infrastructure)
[failed] Provision shared infrastructure — template validation failed (2s)
[not-run] Provisioning foundation
Provisioning failed
  Completed: 0  Skipped: 0  Failed: 1  Not run: 1
  Elapsed: 2s
  Failure: Provision shared infrastructure / Deploy shared.bicep — template validation failed
    InvalidTemplate: The name property cannot be null or empty.
    Resource type: Microsoft.Resources/resourceGroups
    Template path: properties.template.resources[0] (line 1, column 1332)
    Next step: inspect the required resource-group name and template parameter mapping
    Provisioning failed (exit code: 1; elapsed: 2s).
  Failed step: Provision shared infrastructure
  Full log: /repo/logs/20261222/120000-provision-all.log
```

## Run-log discovery

`memwell` creates a combined run log under `logs/<YYYYMMDD>/<HHMMSS>-<name>.log`
relative to the repository root (or honors `RUN_LOG`/`COMMAND_LOG`/`STDOUT_LOG`/
`STDERR_LOG` when set). Failures print the actual resolved path. In dry-run
mode no run-log file is created, and failures say logging was unavailable.
`--verbose` also prints `Logs: <path>` for the active run.

## Related documentation

- [`PLAN.md`](PLAN.md) — planning entry point and documentation map.
- [`TESTING.md`](TESTING.md) — cross-cutting verification scenarios.
- [`CI_TEARDOWN.md`](CI_TEARDOWN.md) and [`REMEDIATION.md`](REMEDIATION.md) —
  CI lifecycle and remediation rules.
