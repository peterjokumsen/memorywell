# MemoryWell CLI (`memwell`)

`tools/memwell-cli` provides the `memwell` automation CLI and the shims under
`tools/shims/` (`provision`, `publish`, `validate`, `check`, `cost`, `teardown`,
and related release helpers). This document covers the commands plus the
progress, dry-run, cache-hit, diagnostic, log-discovery, and non-TTY behavior
shared by provisioning and publishing.

## Commands

| Command                                                              | Purpose                                                                                                                            |
| -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `memwell provision [all\|shared\|env]`                               | Provision shared/infrastructure, identity (explicit), runtime settings, publish and validate in one deterministic invocation.      |
| `memwell identity bootstrap\|reconcile\|status`                      | Idempotently configure Entra External ID via Microsoft Graph, reconcile SWA redirect/logout URLs, or inspect local identity state. |
| `memwell publish [all\|bff\|web]`                                    | Publish the single BFF API and web artifacts (`functions` is retired).                                                             |
| `memwell validate [bicep\|...]`                                      | Validate templates and probes.                                                                                                     |
| `memwell check <target>`                                             | Inspect deployed state and logging.                                                                                                |
| `memwell teardown`                                                   | Inventory or tear down environments with existing confirmation safeguards.                                                         |
| `memwell owner bootstrap\|status\|repair`                            | Manage the explicit initial-owner bootstrap record and guarded recovery.                                                           |
| `memwell cost`, `seed`, `verify-seed`, `generate-env`, `clear-cache` | Operational helpers with their existing flags and cache semantics.                                                                 |

Commands load `.env` from the repository root and expose its entries to
runtime configuration lookups (for example `ENTRA_*`, `MEMWELL_*`,
`CORS_ALLOWED_ORIGINS` and `INTEGRATION_ALLOWED_*`); values already present in
the process environment take precedence.

Common flags include `--dry-run`, `--yes`/`-y`/`--non-interactive`/`--ci`,
`--verbose`, and `--help`. Provision adds `--action create|what-if`,
`--deployment-mode`, `--only`, `--bicep-only`, `--ignore-cache` (aliases
`--no-cache`, `--skip-cache`, `--force`), `--skip-verify`,
`--skip-preflight`, `--initial-owner-provider`, `--initial-owner-user-id`,
`--bootstrap-identity` (explicitly authorize idempotent identity bootstrap;
requires `--admin-consent` and, for web publishing, `--reconcile-identity`),
`--admin-consent` (separate administrator-consent authorization),
`--reconcile-identity` (explicitly reconcile Entra redirect/logout URLs before
publish; CORS/runtime settings are always reconciled from verified outputs),
`--rotate-operator-certificate` (explicit operator certificate rotation during
bootstrap), and `--clear-cache`. Publish adds `--outputs`, `--ignore-cache`,
and `--clear-cache`. Identity adds `--dry-run`, `--authorize` (required
explicitly; `--yes`/`--ci`/non-interactive never authorize identity
mutations), `--admin-consent`, `--rotate-operator-certificate`, `--web-origin`,
`--outputs`, and `--json` for status.

## Single-invocation provisioning

A fresh environment is fully provisioned through one authorized CLI invocation
without manual steps between phases or a second full run:

```sh
./tools/shims/memwell provision all --action create \
  --bootstrap-identity --admin-consent --reconcile-identity --yes
```

After a disposable dev teardown, reprovision the same persistent identity in
one invocation using the verified identity outputs that survived teardown:

```sh
./tools/shims/memwell provision all --action create \
  --reconcile-identity --yes
```

`provision all` and `provision env` share one orchestration and execute in this
order:

1. Validate configuration, environment, authorization and persisted identity
   provenance/subscription/tenant boundaries before any mutation.
2. Bootstrap or reuse the persistent Entra External ID identity (`--bootstrap-identity`
   requires explicit `--admin-consent`; existing tenant and approved credentials
   are prerequisites and no tenant/billing resource is created implicitly).
3. Provision shared and environment infrastructure (foundation, databases,
   functions/BFF/SWA) without publishing yet.
4. Discover authoritative SWA and BFF endpoints from verified deployment
   outputs (never guessed hostnames), reconcile backend CORS/runtime settings
   through targeted app-setting updates, BFF platform CORS (with credential
   support) and Storage `$web` blob CORS for cross-origin MFE remotes, and—when
   `--reconcile-identity` is explicit—reconcile SPA redirect/logout URLs and
   identity outputs before publishing. Exact managed SWA origins are tracked;
   obsolete managed origins are removed while explicitly approved origins and
   owner URLs are preserved, never wildcarded.
5. Reload refreshed identity/runtime outputs, publish BFF and web artifacts
   with the reconciled runtime configuration, optionally bootstrap the initial
   owner (`--initial-owner-provider` + `--initial-owner-user-id`), then validate
   deployed resources.

If infrastructure or publish work is cached, cached outputs are refreshed and
runtime reconciliation still runs before publish; failures stop the run before
publishing and report partial state without recording stale reconciled
configuration. `--bootstrap-identity`/`--admin-consent`/`--reconcile-identity`
are explicit operation authorizations and are never inferred from `--yes`,
`--ci` or non-interactive mode. Partial (`--only`/`--deployment-mode`),
`--bicep-only`, `--dry-run` and `--action what-if` runs perform no identity
Graph mutations; bootstrap is rejected in read-only/partial modes and routine
provisioning never calls Microsoft Graph unless `--reconcile-identity` is set.

## Entra External ID provisioning

`memwell identity` extends provisioning with idempotent Microsoft Graph
configuration using secretless Azure CLI tenant tokens (no stored client
secrets) and mocked-response tests in CI:

- `identity bootstrap` (privileged, requires `--authorize --admin-consent`
  unless `--dry-run`) validates the Graph token tenant/audience and saved
  environment/subscription boundaries, discovers OIDC metadata, reuses or
  creates the API registration with delegated scopes and v2 access tokens,
  ensures service principals, creates/reuses the public SPA registration
  (authorization code + PKCE, implicit grant disabled, `access_as_user`
  delegated permission), verifies the `AllPrincipals` administrator consent
  grant, verifies the `EmailOTP` provider and creates/reconciles the email-only
  user flow using supported v1.0 attribute add/remove and settings/page PATCH
  operations, then saves non-secret `identity.*` configuration into the
  provenance-checked environment outputs. API/SPA/operator applications carry
  verified environment/subscription/base/role ownership tags; untagged
  display-name matches, ambiguous/unrelated apps, API/SPA ID equality and
  recorded service-principal conflicts fail closed before writes. Deliberate
  adoption of the owner's existing API registration is allowed only when its
  explicit ID and identifier URI/display name verify; a legacy untagged
  environment-scoped SPA is adopted only when verified bound to the intended
  API registration via `requiredResourceAccess`, then tagged; a legacy
  untagged operator app is adopted only with verified local/registered
  credential or recorded/role-access provenance, then tagged; new/changed apps
  are tagged for safe partial-failure retry without duplicates.
- When the Azure CLI token lacks the required delegated Graph permissions but
  has app-management scopes (`Application.ReadWrite.All` and
  `AppRoleAssignment.ReadWrite.All`), an authorized bootstrap creates/reuses a
  dedicated `<env>` operator app registration with Microsoft Graph application
  permissions, generates a local certificate stored beside outputs with mode
  `0600`, and uses an app-only token. Repeated runs reuse the recorded
  `identity.operatorClientId` and certificate; dry-run remains read-only and
  reports the missing permissions instead of mutating. Pre-provisioned
  credentials may also be supplied with `ENTRA_OPERATOR_CLIENT_ID` and
  `ENTRA_OPERATOR_CERTIFICATE`. Unrelated owner key credentials are always
  preserved; certificate/key match, expiry, file permissions and credential
  identity are validated, and missing/invalid/expired operator material or
  explicit rotation requires `--rotate-operator-certificate` (or the matching
  provision flag) with an authorized principal. Rotation replaces only
  MemoryWell-managed credentials, writes atomically, and reports credential
  identity/revocation guidance without leaking secrets.
- `identity reconcile` (requires `--authorize` unless `--dry-run`, only
  requires `Application.ReadWrite.All` for writes / `Application.Read.All` for
  dry-run) reads the current SWA origin from `--web-origin`,
  `MEMORYWELL_WEB_ORIGIN`, or provisioning outputs, updates only SPA
  redirect/logout URLs and MCP resource output, removes only previously
  tracked obsolete managed URLs, and preserves owner/unrelated `.azurestaticapps.net`
  and custom URLs (a generic suffix never proves ownership). Provision
  `--reconcile-identity` runs this before publish; routine provisioning never
  mutates Graph without the flag.
- `identity bootstrap` and `identity reconcile` apply `SUBSCRIPTION_ID` from
  `.env` with `az account set --subscription` before Microsoft Graph calls;
  `az login --tenant <external-tenant-id>` is still required so the tenant
  token matches `ENTRA_TENANT_ID`. `--dry-run` and `identity status` do not
  change the active subscription.
- `identity status [--json]` reads local persisted identity state only (no
  Graph calls).
- Dry runs still perform read-only token/discovery/Graph inspection with
  operation-specific read permissions but fail closed on any mutation attempt
  and never write outputs. Identity outputs are consumed automatically by
  `provision`/`publish web` when explicit ENTRA environment values are absent.
  Create provisioning runs that will publish web validate these identity
  prerequisites before any Azure mutation and fail fast with
  bootstrap/override guidance instead of deploying and then failing at web
  publish; `--bootstrap-identity` performs that bootstrap in the same
  invocation.

Required Graph permissions, initial owner setup and lifecycle/teardown rules
live in [AUTH_IDENTITY.md](AUTH_IDENTITY.md); teardown refuses resource groups
containing persistent `Microsoft.AzureActiveDirectory/*` identity resources and
never deletes Entra tenants, app registrations, consent, user identities or
user flows.

`ENVIRONMENT` selects the deployment profile (`dev`, `staging`, `prod`; legacy
`test` is compatibility-only and persistent). Dev is networkless and
disposable/synthetic; staging/prod require private networking and fail closed
on missing network outputs. Unsupported environments fail before mutation.
`generate-env --environment` accepts `dev`, `staging`, `prod` or legacy `test`.
State is isolated per subscription/base/environment in
`.memwell/<subscription>/<base>/<environment>/` with provenance-checked
outputs; use `ENABLE_DEV_SYNTHETIC_USERS=true` only for the separately
implemented #393 dev capability.

## Initial-owner bootstrap and recovery

The BFF authorization model is membership-only: a verified Entra External ID
bearer token (or explicit dev-disposable synthetic principal) supplies the
verified identity (`identityProvider` + `userId`, where provider is the verified
issuer), while roles and household scope come from Cosmos contributor documents.
A freshly provisioned instance has no household or contributors until the
operator records an explicit initial-owner bootstrap.

```sh
./tools/shims/memwell owner bootstrap \
  --identity-provider '<verified issuer or dev synthetic identityProvider>' \
  --user-id '<verified token sub or dev synthetic userId>'
```

- `owner bootstrap` creates a `pending` singleton record in the Cosmos
  `instance` container (`id: owner`) only when no owner record and no
  household documents exist. It is idempotent for the same identity, refuses
  a different owner identity, and refuses instances that already have
  households (use guarded repair instead). The provider is normalized to
  lowercase; `userId` is not an email login guess and must be copied from the
  verified bearer token `sub` mapped to the issuer identity provider (or the dev synthetic fixture `userId`).
- `owner status [--json]` is read-only and reports `unconfigured`, `pending`,
  `initialized`, or `needs_repair` from Cosmos state. It exits `0` only for
  `initialized`. It verifies recorded Cosmos state only — it does not prove
  live authenticated-owner access; confirm actual owner sign-in and
  permissions with owner approval before declaring authenticated readiness.
- `owner repair` requires `--identity-provider`, `--user-id`, and `--yes` for
  mutations (use `--dry-run` to preview without writing):
  - When households exist with no active Owner, `--household <id>` is required
    and the command adds or restores an Owner membership for that identity
    (updating an existing matching contributor document or a single legacy
    unbound Owner record without a `userId`, without discarding unrelated
    fields, or creating a deterministic UUIDv5 contributor).
  - It never overwrites another active Owner, never moves a claimed owner to a
    different household, and leaves unrelated memberships/data untouched.
  - Mutations use versioned Cosmos CAS reservations (`claimToken` /
    `claimStartedAt` / ETag), conditional contributor writes and compensating
    rollback. Contributor plans are bound to the validated identity, role and
    deletion snapshot and revalidated against the exact versioned document and
    active reservation before CAS. Concurrent repair attempts, pending-identity
    replacement and membership edits fail closed: the losing/cancelled path
    restores or removes its contributor write and never leaves an extra Owner
    membership.
  - Ambiguous write responses are reconciled by re-reading the singleton and
    exact contributor version: confirmed matching commits count as success,
    only demonstrably uncommitted operation-owned writes are compensated, and
    uncertain/superseded states are preserved for safe operator reconciliation
    rather than guessed away.
  - Replacing a pending identity or reconciling a claimed record that has no
    household requires `--replace` plus `--yes`.
  - Interrupted or stale `initializing` records are reconciled with the
    guarded repair path: `--stale-after <duration>` controls the minimum age
    (default `2m`) before an initialization may be treated as interrupted.
    Recent/active initialization is refused; a record with no valid timestamp
    requires explicit `--replace --yes`. Reconciliation is dry-run capable,
    confirms with `--yes`, fences the record with a fresh operation token,
    inspects actual households/contributors, and either finalizes a matching
    owner, restores a missing founder/membership for the recorded identity,
    resets setup back to `pending` when no household was created, or refuses
    conflicting active Owners without touching their data. Conflicting writes
    are compensated; retries are idempotent.
  - `owner status` reports initialization mode, start time and active/stale
    state so operators can distinguish an active operation from a recoverable
    interruption before running repair.
- Owner commands use the same derived Cosmos endpoint/database as `seed`
  (`COSMOS_*` configuration and `DefaultAzureCredential`). They never print
  tokens or secret material.
- Dev provisioning grants `DEVELOPER_OBJECT_ID` the scoped Cosmos DB Data
  Contributor role on the `memorywell` database (set by `generate-env` from
  the signed-in user), so the operator CLI can manage the synthetic dev
  instance through the public endpoint. Re-run the databases phase with a
  populated `DEVELOPER_OBJECT_ID` (`./tools/shims/memwell provision env --only
databases --ignore-cache`) to repair an existing dev deployment. Staging
  and prod remain private and do not grant this operator role; run owner
  recovery there from an approved private-network operator identity with an
  explicit scoped Cosmos data role. Dev and staging now also grant the
  deployment principal (and the signed-in user on local runs) the scoped
  Cosmos DB Data Contributor role automatically during provisioning.

Safe existing-instance recovery:

1. Run `./tools/shims/memwell owner status` (optionally `--json`) and confirm
   the environment configuration/record state. Never delete resources to
   repair ownership.
2. Fresh instance (no owner, no households): run `owner bootstrap` above or
   re-run `./tools/shims/provision env --initial-owner-provider <provider>
--initial-owner-user-id <userId>`.
3. Existing household data with no active Owner: preview with
   `owner repair ... --household <id> --dry-run`, then apply with `--yes`.
4. Pending bootstrap with the wrong identity and no households: preview then
   apply `owner repair --identity-provider ... --user-id ... --replace --yes`.
5. Interrupted initialization (`status` shows `initializing`): confirm the
   original provisioner is no longer running and wait past `--stale-after`
   (default 2m), then preview and run `owner repair --identity-provider ...
--user-id ... [--household <id>] --yes`. If the timestamp is missing or
   invalid, pass `--replace --yes` after confirming interruption. A conflict
   error restores/removes this attempt's writes; re-run `owner status` and
   retry.
6. Sign in as the configured identity, check `GET /api/session` reports
   `ready` with the expected household role, and verify actual household
   administration with owner-approved live verification.

Provisioning integration: `provision env` (or `provision all`) accepts
`--initial-owner-provider` and `--initial-owner-user-id` together. They apply
only to full create deployments (`--deployment-mode all` without `--only`);
what-if, bicep-only, and dry-run runs skip owner writes with an explicit
message. The idempotent owner step runs after BFF/web publish and
before post-deploy resource validation; a failed owner bootstrap fails the
provisioning run. When the flags are omitted, provisioning still succeeds but
emits an actionable warning explaining how to run `memwell owner bootstrap`.
Existing phase caches are unchanged; owner bootstrap is re-evaluated
idempotently on each full create run, so existing owners/data are preserved.

## Provisioning experience

`provision all`, `provision env`, and `provision shared` render a concise
structured provisioning view instead of raw diagnostic streams:

- A header lists the environment, subscription name, region, requested
  action, cache behaviour, and the resolved diagnostic log path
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
- Warnings and errors emitted while an operation is running (for example
  output-fetch retries, busy-server retry attempts, or validation probe
  failures) are recorded under that operation in the live checklist and
  append-only history instead of printing above the checklist.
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
  counts, skipped/not-run phase names, total elapsed time, verified deployment
  outputs, and the log location. Failure prints a concise root-cause-first
  summary (heading, human-readable cause, failed phase/resource, code/status,
  recovery action, counts, concise log path, and exit code). Full error chains,
  identifiers, and diagnostic commands stay in verbose output and the run log.
- PostgreSQL, Workers, Event Grid and application queue/DLQ provisioning are
  retired; there is no `ENABLE_POSTGRES`, Postgres client-IP lookup or worker
  publish path. Only the single BFF and web artifacts are deployed/published.
- Deployment output collection preserves optional empty network/Key Vault DNS
  outputs (dev has no private network) without retry loops while still waiting
  for required outputs to appear.
- Requested action (`Action: create (requested)`), observed existing resource
  state (`existing state: ...`), and actual deployment outcomes (phase state
  and Azure provisioning state) are labelled distinctly.

Verbose provisioning adds deployment identifiers, context lines, command
traces, and full observation details to the console while still recording
complete diagnostics in the run log. Default mode keeps those details in the
run log only. Non-interactive/CI output is append-only and deterministic: no
cursor movement, animations, colours, or ANSI escape sequences.

## TTY progress and action lifecycle

For standalone `publish` commands (`bff`, `web`, or `all`),
interactive terminals render live nested progress bars:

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
  [██████████░░░░░░░░░░]  50% Publishing BFF
    [████████████████████] 100% Publishing BFF
  [████████████████████] 100% Publishing web
    [████████████████████] 100% Publishing web
✓ Publishing all: 2 completed, 0 skipped, 0 failed (elapsed: 1.2s)
```

## Cache hits and skips

Provision and publish cache hits are explicit skips, not failures and not
completions:

- Cache-hit deployment work prints `[cache-hit]`. When no publication step
  depends on it (or `--bicep-only` is active), the phase is counted under
  `skipped` in the summary and `Skipped phases:` line without fake deployment
  stages or child actions.
- A functions-phase Bicep cache hit still refreshes verified deployment
  outputs and continues through runtime/CORS reconciliation (and explicit
  identity reconciliation) before the BFF and web publication operations on
  create runs; the skipped Bicep prepare operation is shown without pretending
  deployment ran, and publish caches independently skip unchanged artifacts.
  Reconciled configuration is included in the recorded fingerprint so a cache
  hit can never retain stale identity or CORS configuration.
- Phases excluded from the selected plan (`--only`/`--deployment-mode`) are
  omitted from the plan; phases after a failure are shown as `not run`, which
  is distinct from cache-hit skips. Post-deploy validation runs only for full
  environment create deployments without `--only`/`--deployment-mode`; partial
  runs omit that phase and direct operators to `validate resources`.
- If the environment resource group is missing (for example after teardown),
  the CLI invalidates all stale `env:*` phase cache entries rather than
  skipping phases against a recreated group; creating a new foundation group
  clears dependent caches. Publish outputs remain provenance-isolated per
  subscription/base/environment.
- `--dry-run` never reads or writes cache state. Provision/publish cache
  formats and semantics are unchanged.

## Dry-run expectations

`--dry-run` walks the real command hierarchy with mocked command responses:

- Mutating commands are logged as mocked commands rather than executed; no
  Azure mutations, file writes, cache writes, or run-log writes occur.
- `provision all --dry-run` walks shared + foundation/databases/functions with
  nested BFF/web publishes, including deployment progression lines for each
  mocked deployment.
- `publish all --dry-run` walks BFF and web phases.
- `teardown --dry-run` performs a real read-only Azure inventory and
  classification check (not mocked commands); it reports the classified
  resources that would be deleted and never mutates Azure.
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
$ ./tools/shims/publish all --dry-run | cat
Publishing all
OK: Publishing BFF: 1 completed, 0 skipped, 0 failed (elapsed: 0s)
OK: Publishing web: 1 completed, 0 skipped, 0 failed (elapsed: 0s)
OK: Publishing all: 2 completed, 0 skipped, 0 failed (elapsed: 0s)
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

Provisioning and deployment failures put the most actionable cause first. The
default hierarchy is:

1. Prominent failure heading with elapsed time.
2. Human-readable root cause (for example a transient resource-busy conflict).
3. Failed phase and concise resource/resource type.
4. Specific error code and status (for example `ServerIsBusy` / `Conflict`).
5. Recommended recovery action (plus a safe retry command when appropriate).
6. Concise completed/failed/skipped/not-run summary.
7. Concise, resolvable run-log path.
8. Non-zero exit code.

Error extraction recursively inspects nested deployment errors, resource
operation errors, `details`, and inner errors. Generic wrappers such as
`DeploymentFailed` and `ResourceDeploymentFailure` do not hide a specific
underlying cause; when multiple independent root causes exist each is
presented. If no specific cause can be extracted, the summary says the root
cause could not be determined instead of inventing a reason.

A reusable classification layer distinguishes potentially transient resource
conflicts, throttling/rate limits, authentication failures, authorization or
permission failures, invalid configuration, invalid deployment templates,
quota/capacity limits, network/connectivity failures, timeouts, cancellation,
and unknown failures. It provides matching guidance, for example:

- `ServerIsBusy`: legacy/transient resource conflict; wait for the current
  operation to complete before retrying (PostgreSQL diagnostics remain for
  compatibility with older deployments but PostgreSQL is retired).
- Template/configuration errors: fix the template or configuration before
  retrying.
- Authentication/authorization: repair the Azure session or roles before
  retrying.
- Throttling/conflicts: wait for the in-progress operation or throttle to clear
  before retrying.
- Unknown/malformed errors: inspect the complete diagnostic log rather than
  assuming a retry will resolve the problem. No retry command is suggested when
  a cause cannot be classified.

Default output intentionally omits full Azure resource IDs, repeated
subscription identifiers, generic deployment wrappers when a specific cause is
present, large JSON payloads, verbose context, and long Azure CLI diagnostic
commands. Those remain in `--verbose` output and the diagnostic run log.
Diagnostic commands remain scope-correct and shell-quoted; rejected
deployments do not suggest looking up a deployment that was never accepted.

Retry guidance never recommends clearing the provisioning cache by default and
does not promise that retrying will succeed. Presentation changes do not add
automatic retries, redeploys, deletes, account changes, or confirmation
bypasses.

Partial deployment outputs are never presented as proof of a successful run:
successful runs show verified outputs, while failure summaries omit outputs by
default and retain existing/unverified references only in verbose output and
the diagnostic log. Existing completed operations remain green in the
progression, failed operations/phases stay highlighted with their details,
unexecuted phases are marked not run, elapsed durations freeze, and all spinners
stop cleanly.

Representative before/after fixtures live at
`tools/memwell-cli/internal/provision/testdata/provision_failure_before_server_busy.txt`
and
`tools/memwell-cli/internal/provision/testdata/provision_failure_after_server_busy.txt`.

Before (noisy wrapper-first summary with full targets, identifiers, commands,
and unverified outputs):

```text
Provisioning failed

  Completed: 2  Skipped: 0  Failed: 1  Not run: 4
  Elapsed: 10m16s
  Failure: Provisioning databases / Deploy databases.bicep — deployment failed
    DeploymentFailed: At least one resource deployment operation failed. Please list deployment operations for details.
    Target: /subscriptions/<subscription>/providers/Microsoft.Resources/deployments/mw-d-databases
    ResourceDeploymentFailure: The resource write operation failed to complete successfully, because it reached terminal provisioning state 'Failed'.
    Target: /subscriptions/<subscription>/resourceGroups/rg-memwell-dev/providers/Microsoft.Resources/deployments/mw-d-databases-postgres
    ServerIsBusy: Cannot complete operation while server 'pg-memwell-dev' is busy processing another operation. Try again later.
    Investigate: az deployment sub show --name mw-d-databases --subscription <subscription> --query properties.provisioningState
    Investigate: az deployment operation sub list --name mw-d-databases --subscription <subscription> --query '...' -o json
  Provisioning failed (exit code: 1; elapsed: 10m16s).
  Failed step: Provisioning databases
  Full log: /repo/logs/20261223/072438-provision-all.log
```

After (root cause first, concise actionable summary):

```text
Provisioning failed (10m16s)

✗ PostgreSQL server is busy

  Phase:     Provisioning databases
  Resource:  pg-memwell-dev
  Code:      ServerIsBusy
  Status:    Conflict

  Another operation is currently being processed by the PostgreSQL server.

Recommended action:
  Wait for the existing operation to complete, then retry provisioning.

  ./tools/shims/provision all

Summary:
  ✓ 2 completed
  ✗ 1 failed
  · 2 not run

Log: logs/20261223/072438-provision-all.log
Exit code: 1
```

Illustrative rejected-template output:

```text
MemoryWell provisioning - all
  Action:       create (requested)
  Log:          logs/20261222/120000-provision-all.log
  Plan: Provision shared infrastructure -> Provisioning foundation -> ...
[running] Provision shared infrastructure — Checking cache and shared resource group state
  Preparing/validating template shared.bicep (Provision shared infrastructure)
  Submitting deployment request (Provision shared infrastructure)
[failed] Provision shared infrastructure — template validation failed (2s)
[not-run] Provisioning foundation
Provisioning failed (2s)

✗ Deployment template validation failed

  Phase:     Provision shared infrastructure
  Resource:  Microsoft.Resources/resourceGroups
  Code:      InvalidTemplate
  Status:    Bad Request
  Template path: properties.template.resources[0] (line 1, column 1332)

  The name property cannot be null or empty.

Recommended action:
  Fix the template or required parameter mapping, then retry provisioning.

  ./tools/shims/provision all

Summary:
  ✓ 0 completed
  ✗ 1 failed
  · 4 not run

Log: logs/20261222/120000-provision-all.log
Exit code: 1
```

Verbose output adds deployment context/identifiers, `Diagnostics:` with the
complete error chain, and `Investigate:` diagnostic commands. Run logs always
retain the full chain even when the terminal shows only the concise summary.

- Credentials, tokens, connection strings, SAS query strings, private keys,
  and sensitive parameter values are redacted from terminal output, GitHub
  Actions commands, persistent logs, and copyable diagnostics.

## Run-log discovery

`memwell` creates a combined run log under `logs/<YYYYMMDD>/<HHMMSS>-<name>.log`
relative to the repository root (or honors `RUN_LOG`/`COMMAND_LOG`/`STDOUT_LOG`/
`STDERR_LOG` when set). Default output prints the concise path relative to the
repository when practical; verbose output also shows the full resolved path. In
dry-run mode no run-log file is created, and failures say logging was
unavailable. `--verbose` also prints `Logs: <path>` for the active run.

## Related documentation

- [`PLAN.md`](PLAN.md) — planning entry point and documentation map.
- [`TESTING.md`](TESTING.md) — cross-cutting verification scenarios.
- [`CI_TEARDOWN.md`](CI_TEARDOWN.md) and [`REMEDIATION.md`](REMEDIATION.md) —
  CI lifecycle and remediation rules.
