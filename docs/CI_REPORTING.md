# CI structured reports

CI jobs write small, versioned JSON producer reports alongside the existing
native checks, job logs and artifacts. The cancellation-aware `Required` job
validates them, writes one aggregated workflow report artifact and renders the
failure-first consolidated Markdown dashboard as the single CI job-summary
panel. Existing per-job logs, native checks, coverage/E2E/Playwright/Pages
artifacts and the authoritative `Required` and `SonarCloud Code Analysis` gates
are unchanged; the duplicate Required summary table and the other CI job
summary panels (scope, coverage, E2E results, visual diff, Sonar gate and image
scope/candidate) are removed because the same evidence is in the structured
reports and artifacts.

## Contract v1

Contract version: `schemaVersion: 1`.

- **Producer report** (`kind: "ci-producer-report"`): written by `preflight`,
  `validate`, `web-e2e`, `bff-e2e`, `sonar` and `required` as artifact
  `ci-report-<producer>` (file `<producer>.json`). The `preflight` job also
  publishes the separate detailed candidate plan artifact `ci-plan`; its
  producer report carries a bounded `plan` summary. Scanner-mode planning
  artifacts (`ci-sonar-plan`) are historical only after #436 retained the full
  supported .NET scanner path without conditional orchestration; #493 removed
  the .NET scanner path and now uses the pinned generic SonarScanner CLI.
  Historical `ci-image` reports remain readable for archived runs/fixtures;
  current CI neither produces nor requires them. On main pushes and main-only
  manual dispatch, `sonar` is not part of `ci.yml`; `Required` records it as
  verified `not-applicable` under the `main-external-sonar` policy and
  aggregation synthesizes the same explicit not-applicable `sonar` producer
  evidence without a scanner artifact. The standalone `.github/workflows/sonar.yml`
  publishes its own `ci-report-sonar` artifact.
- **Workflow report** (`kind: "ci-workflow-report"`): written by the `required`
  job as artifact `ci-report-workflow` (`ci-report.json` and rendered
  `ci-report.md`). It validates and aggregates compatible producer reports for
  the exact current repository/run/attempt/candidate.

Every report records `generatedAt`, run identity (`repository`, `workflow`,
`runId`, `runAttempt`, `event`, `url`), candidate identity (`sha`, `ref`,
`baseRef`, `baseSha`, `pullRequest`) and scope (`mode`, `reason`,
`validationMode`, `validationReason`, bases and head, plus explicit nested
`incremental`/`cumulative` mode/base/head/reason/status fields where supplied).
Producer reports also record:

- `status`: `success`, `failure`, `cancelled`, `skipped`, `not-run`,
  `not-applicable`, `blocked`, `unavailable` or `unknown`.
- `checks`: each check `id`, `label`, `required`, `status`,
  `durationSeconds` (when available) and `reason`. Expected no-op/no-affected
  runs may be `not-applicable` with an explicit reason; missing or unavailable
  evidence is `unknown`/`unavailable`, never `success`. Bicep and Python
  backend validation outcomes are reported through the `nx-validation` check
  rather than legacy standalone entries.
- Owned `evidence` sections:
  - `preflight`: `plan` (schema-v2 status, exact-candidate head, explicit
    incremental/cumulative scope mode/base/reason/status, per-scope
    affected-project certainty/count, targets, validation task plans/toolchain
    flags including cumulative `hasPythonTasks`/`needsPythonBackend`,
    incremental per-suite Angular/Python E2E applicability/status/reason and
    scope overlap;
    `unavailable` when the detailed plan artifact is missing, malformed or
    for another candidate; the producer artifact includes bounded planning
    engine provenance/metrics such as graph initialization count, Nx
    subprocess count, Nx version and evaluator duration where available).
  - `validate`: `nx` (execution mode/reason, Cloud state, either one unified
    validation invocation or incremental and cumulative invocations/phases
    depending on whether scopes coincide, aggregate cache metrics, resource
    usage and credits), `coverage` (cumulative verification result and
    per-platform groups) and `tests` (a bounded workspace test record parsed
    from existing JUnit reports when available, otherwise explicit
    `not-collected` with null counts and a reason). The optional
    `test-only-targets` check records Nx-selected projects with `test` but no
    `test:coverage`; when no such projects exist it is a verified no-op or
    omitted in historical fixtures. Empty dual-phase environment keys from a
    unified invocation are ignored, not treated as missing dual evidence.
  - `web-e2e`: `tests` (JUnit XML counts) and `visual` (capture, baseline,
    provenance and comparison evidence).
  - `bff-e2e`: `tests`.
  - `sonar`: exact analysis metadata and quality-gate outcome from
    `ci verify-sonar-gate --report .sonarqube/sonar-verify.json`, plus an
    optional `scanner` object (absent in historical fixtures) recording the
    pinned generic SonarScanner CLI evidence: `scannerTool`
    (`sonarscanner-cli`/`unknown`), `scannerVersion`, `mode`
    (`full-sonarscanner-cli`/`unknown`), `classification`
    (`full-scope`/`unknown`), `reason`, `metadataPath` and bounded `proof`
    (event name/ref, candidate/base SHA and PR number). Missing/malformed input
    yields explicit `unknown` evidence, never a passing optimization claim.
    It also carries bounded timing telemetry: `phaseTimings` (`status`
    `available`/`partial`/`not-collected`, optional `reason`, ordered `phases`
    with `id`/`label`/`durationSeconds` for `prepare`, `scanner-install`,
    `scan`, `verify`, and measured `totalSeconds` from preparation start
    through gate verification) and `verifierTimings`
    (`ceTaskWaitSeconds`, `pollCount`, `gateQuerySeconds`, `totalSeconds` from
    the exact gate verifier). Timing values are informational, sanitized and
    bounded, never affect check status or the gate, and missing/malformed or
    oversized values are omitted or reported as `partial`/`not-collected`.
  - `ci-image` (legacy read-only compatibility): applicability decision,
    matched inputs, build/smoke outcome, candidate reference and image ID when
    available.
  - `required`: authoritative dependency gate results, including verified
    `not-applicable` E2E results (with applicability/reason evidence),
    verified `not-applicable` Sonar results for ordinary main CI under the
    explicit `main-external-sonar` policy (with `policy` evidence; PR,
    merge-group, missing, failed and fork skips remain blocking), and
    `blocked` downstream results caused by a preflight failure.
- `links`: only `http(s)` links with `run`, `job`, `artifact`, `cloud`,
  `report`, `docs`, `check` or `pages` kinds.
- `diagnostics`: bounded, sanitized `error`/`warning`/`info` entries.
- `provenance`: producer/job/collector metadata, including `fixture: true` for
  checked-in regression fixtures.

Arrays, strings and diagnostic excerpts are bounded. Secret/token patterns
and private keys are redacted before writing; raw Nx output is never embedded
in report artifacts.

## Local advisory preflight contract

`./tools/shims/sonar-local` wraps the pinned shared `ci-reporting v0.7.0`
`sonar-local` binary and emits the separate canonical `sonar-local-result` v1
contract (`schemaVersion: 1`; statuses and exit codes are documented in
[`docs/SONAR.md`](SONAR.md#local-developer-preflight-sonar-local)). It is developer
advisory tooling only: local output stays in stdout and `dist/sonar-local/`,
never becomes a CI producer report, `ci-report-sonar`, workflow
aggregate/dashboard input or `Required` evidence, and never overwrites official
PR/main Sonar analysis. CI keeps its own `ci-report-sonar` scanner, timing and
gate evidence, secretless OIDC authentication and exact-head `Required` /
`SonarCloud Code Analysis` checks. A wrapper bootstrap failure exits `3` with
no result JSON; stale result files are never evidence. Validate fresh local
results with the released `sonar-scan/v1.0.1` evaluator and still verify
exact-head checks after publishing.

## Nx tasks and cache metrics

Structured Nx data comes from Nx's own machine-readable outputs for the
installed Nx version, not from rendered Markdown:

- `NX_PROFILE=ci-reports/nx-profile.json` (Chrome trace task timings/statuses)
- Nx's `run.json` (`nx-run.json`, copied from Nx's cache directory after the
  unified invocation), which distinguishes remote/local cache hits and misses.
- `nx.json` `targetDefaults` and project configs for cacheability.

Each invocation records task `id`, `project`, `target`, `status`, `cache`
(`local-hit`, `remote-hit`, `miss`, `non-cacheable`, `none` or `unknown`),
`cacheable`, duration (when available), start/finish timestamps (when Nx
provides them), hash and invocation summaries plus the workflow aggregate count:

- `total`, `passed`, `failed`, `skipped`, `cancelled`, `unknown`
- `localCacheHits`, `remoteCacheHits`, `cacheMisses`, `nonCacheable`,
  `unknownCache`
- `cacheableObserved` = `localCacheHits + remoteCacheHits + cacheMisses`
- `cacheHitRatePercent` = hits / `cacheableObserved` × 100, or `null` when
  there are no cacheable observed tasks.
- `availableInvocations`, `unavailableInvocations` and `incompleteInvocations`
  (invocation had partial/malformed Nx profile or run metadata), plus
  `tasksAvailable` (`availableInvocations > 0`).

Non-cacheable and unknown-cache tasks are excluded from the hit-rate
denominator and counted separately; skipped/cancelled tasks are not cache
hits. The Nx CLI's displayed "cache hit percentage" may use a different
denominator (for example all tasks including non-cacheable ones). Comparable
invocation arrays are aggregated once per invocation ID; duplicate identical
reports do not double-count, and conflicting duplicate IDs are flagged as
incompatible data. When no invocation supplied task metadata, aggregate count
and cache fields are `null` (not zero) and `tasksAvailable` is `false`; mixed
available/incomplete data keeps valid partial totals but sets
`incompatibleData` and does not imply complete coverage.

Genuine no-affected reports require a successful gate, affected scope, complete
trustworthy task metadata (no unavailable/incomplete/conflicting invocations),
and a recorded empty task graph. Missing or malformed Nx metadata yields
`noAffected: null` (unknown) rather than claiming no work.

Each invocation also records an explicit `timeline`, `criticalPath` and
bounded `cliSummary`:

- `timeline` is `available` only when measured task start/finish timestamps
  exist, with `spanSeconds` (first task start to last task finish),
  `peakConcurrency`, `summedTaskSeconds`, `overlapRatio`, invocation wall time
  and `unaccountedWallSeconds`; otherwise `unavailable` with a reason.
- `criticalPath` is `available` only from a real `nx-task-graph.json` artifact
  (`basis: nx-task-graph`, longest dependency chain of measured task durations)
  or, when that artifact is absent, from Nx's numeric CLI performance summary
  (`basis: nx-cli-summary`, bounded numeric parsing only); otherwise
  `unavailable` with a reason. Missing evidence is never fabricated as a zero.
- `cliSummary` records only parsed numeric `Run duration`/`Critical path`
  values and task count; raw CLI output is never stored in the report.
- The aggregate `slowestTasks` and `failedTasks` entries include `cache`,
  `status` and timestamps when available (bounded arrays).

A concise, sanitized static summary is printed to the Validate job log via
`ci report summarize --report ci-reports/validate.json --max-slowest 10`:
execution mode/reason, Nx Cloud state/reason, cache fallback classification and
reason when present, invocation wall/exit, task counts, cache hit/miss/
non-cacheable counts, task timeline, critical path, top 10 slowest tasks and
failed tasks. The same fields are rendered in the consolidated dashboard
(`timeline`/`criticalPath`/fallback lines) and remain in the structured
validate and workflow report artifacts.

Nx Cloud state is explicit: `enabled`, `disabled` (`NX_NO_CLOUD=true`),
`bypassed` (`--skip-nx-cache`), `auth-failed`, `quota-exhausted`,
`cloud-outage`, `worker-startup-failed`, `unavailable` (no token) or `unknown`.
Cloud error classification requires Nx Cloud-specific context (or trusted
output from an `nx-cloud` command), so task logs containing generic words such
as credit, quota, 403 or network error are not misclassified. A Cloud failure
never changes a task result or turns a failed task into success.

CI defaults to no-cloud (`NX_NO_CLOUD=true`); opting in requires
`NX_CLOUD_ENABLED=true` or the `enable-nx-cloud` dispatch input. For opt-in
cloud runs, a first-failure circuit breaker records `fallback.circuitBreaker:
true`, `fallback.classification`, `fallback.reason` and
`fallback.retriedLocally`: cloud failures classified on a command that
completed locally preserve its exit code, disable Cloud for later commands in
the same job (`GITHUB_ENV`) and retry once locally only when the command failed
without recorded task failures or ambiguous task metadata. Task failures stay
authoritative and are never retried into success.

## Distribution, workers and fallback

`validate` calls `ci nx-validate` (see [`CI_WORKERS.md`](CI_WORKERS.md)).
`nx-exec.json` records the selected execution mode and lifecycle; the report
exposes it under `evidence.nx`:

- `executionMode`: `local`, `distributed`, `local-fallback`, `no-cloud`,
  `cache-only`, `no-op` or `unknown`, with `executionReason`.
- `cloud.state`: as above, including `worker-startup-failed`.
- `workers`: template, bounded counts (`dynamic` small/medium/large or fixed),
  `requested`, `started`, `cleanupAttempted`, `cleanupSucceeded`, `stopReason`
  (`completed`, `cancelled`, `task-failure`, quota/auth/outage/startup labels)
  and the ordered attempts/timing list.
- `fallback`: `used`, `classification` (`quota-exhausted`, `auth-failed`,
  `cloud-outage`, `worker-startup-failed`, `task-failure` or
  `unclassified-failure`), normalized sanitized reason, cleaned output paths
  and for first-failure circuit-breaker events `circuitBreaker: true` and
  `retriedLocally` (boolean).
- `resourceUsage.mode` is `distributed` for worker runs. Worker CPU/memory
  timelines stay in Nx Cloud worker resource reports; raw worker metrics are
  not available on the coordinator and are explicitly `unavailable` with the
  Nx Cloud run link. Distributed credit estimates are labelled upper-bound
  `estimate`s using the worker template maximum and measured Nx duration; they
  are not billed amounts and never replace owner-observed credit usage.

## Non-distributed resource baseline

Nx Cloud resource usage reports are enabled for both distributed and
non-distributed runs in the owner-confirmed workspace settings (2026-12-23).
The validation wrapper sets `NX_CLOUD_METRICS_DIRECTORY=ci-reports/nx-metrics`
for the Nx invocation; Nx Cloud writes raw process NDJSON there when collection
is active in CI. The collector parses it locally (no new credentials or API
calls) and records:

- mode (`non-distributed` or `distributed`), source
  `nx-cloud-local-metrics`, sample count, first/last timestamps and duration
- tracked CPU as cores (raw CPU `100` = one fully used core, divided by 100)
  with average and peak, plus per-group metrics
- tracked RSS memory in MiB (bytes / 1,048,576) with average and peak
- process groups by `groupId`/`groupType` (`Task`, `Batch`, `MainCLI`,
  `Daemon`, unattributed). Batch tasks are not divided equally; command lines,
  paths and other sensitive process metadata are never emitted.

Missing, disabled, malformed or empty metrics are reported as `unavailable`
or `invalid` with a reason. Resource metrics are optional and never fail an
otherwise valid validation. Reports link to the Nx Cloud CIPE (`runUrl`) when
captured; raw CPU/memory timelines remain in Nx Cloud.

Credits are not exposed reliably to CI tokens: `credits.measured` stays
`null`/`unavailable`. The report may include a clearly labelled `estimate`
using the published BYO CI pricing snapshot (2026-12-23: 500 credits per CIPE
plus 10 credits per non-distributed resource report on one machine, so 510 for
one local run). Estimates exclude other runs, provisioning/idle/shutdown and
unmeasured usage, and are never presented as billed amounts. The owner checks
the actual balance in Nx Cloud; the dated snapshot (Hobby 50,000/month;
1,500 consumed; 48,500 remaining at confirmation) is not a live balance and
does not authorize paid upgrades.

Owner handoff for the baseline: open the CIPE in Nx Cloud and verify the
**Resource usage** view for a new non-distributed run; use the organization
usage/billing view to compare credit consumption. Do not change plan, add-ons
or other live settings from CI/repository code.

## Test, coverage and visual evidence

- Coverage JSON comes from `memwell summarize-coverage --json <path>` (the
  existing Go Cobertura/Istanbul/LCOV parsers), including per-report and total
  line/branch percentages, or `null` when unavailable. Go statement coverage
  is captured from `go tool cover -func`. Glob inputs with wildcard parent
  directories resolve against their static ancestor before symlink-safe path
  checks; empty or malformed JSON summaries are `unavailable`/`invalid`, never
  `available` with fabricated zero totals. Mandatory output verification status
  and messages are recorded separately; a no-project affected run is
  `not-applicable`, not zero coverage, and its empty groups are also
  `not-applicable`.
- E2E test counts come from Playwright JUnit XML. `empty` (zero tests),
  `not-collected` (no report produced), `unavailable`/`invalid` and genuine
  `passed`/`failed` results are distinct. Malformed reports stay `invalid`
  even when the E2E step also failed. On non-PR runs screenshot capture and
  comparison are intentionally `not-applicable` and do not emit a
  baseline-not-comparable warning.
- E2E test records may include an optional bounded `projects` array with each
  project's JUnit status and counts (backward-compatible additive field). The
  public projection allowlists it and the dashboard quality view shows it as a
  per-project breakdown. Reusable parallel execution's fail-closed fan-in
  validates exact expected projects/evidence and emits the same canonical
  `ci-report-web-e2e`/`ci-report-bff-e2e` producer artifacts; missing, extra,
  stale, duplicate or malformed project evidence fails the job instead of
  producing a passing report or duplicate check annotations.
- Screenshot evidence comes from the existing `report-metadata.json` and
  `results.json` plus baseline selection outputs. Baseline status is `valid`,
  `awaiting-baseline`, `unavailable`, `incompatible`, `invalid` or `unknown`.
  A baseline reported `available` without run/commit provenance is `invalid`.
  Comparison counts are only present when baseline is `valid`, comparison is
  `compared` with `complete: true`, and results are valid; otherwise counts are
  `null` and a reason is recorded. Missing baselines are informational and do
  not fail the build. Current-run, baseline-run and comparison provenance are
  preserved; PR #225's verification is unchanged.

Verified unaffected E2E suites skip the entire job before runner allocation,
so they have no producer artifact. `Required` accepts a skipped `web-e2e` or
`bff-e2e` result only when `preflight` succeeded, the exact candidate/run
outputs match and the explicit preflight applicability is verified
`not-applicable` (`not-applicable-no-tasks`/`no-tasks` or
`not-applicable-main-policy`/`main-ci-e2e-excluded`; no-task skips cannot come
from a conservative plan). Aggregation then synthesizes a minimal
`not-applicable` producer record from the preflight plan/required evidence:
the required E2E check is `not-applicable`, the test record is `not-run` with
the explicit reason (never fabricated zero counts), and web visual evidence is
`not-applicable` with no comparison counts. Unexpected skips with missing,
unknown, conservative or mismatched applicability remain blocking failures and
are never synthesized as passing.

## Aggregation, reruns and missing data

`required` downloads `ci-report-*` artifacts, writes its own report, and runs:

```sh
./tools/shims/ci report collect validate --output ci-reports/validate.json
./tools/shims/ci report aggregate \
  --input-dir ci-reports/artifacts \
  --report ci-reports/required.json \
  --output ci-reports/ci-report.json \
  --repository "$GITHUB_REPOSITORY" \
  --run-id "$GITHUB_RUN_ID" \
  --run-attempt "$GITHUB_RUN_ATTEMPT" \
  --candidate-sha "$CANDIDATE_SHA" \
  --fetch-run-timings
./tools/shims/ci report validate --report ci-reports/ci-report.json
./tools/shims/ci report render \
  --report ci-reports/ci-report.json \
  --output ci-reports/ci-report.md \
  --summary-file "$GITHUB_STEP_SUMMARY"
```

The aggregator checks repository, run ID, run attempt and candidate SHA.
Malformed, duplicate, stale or mismatched producer reports are rejected into
`invalidProducers` with `diagnostics`; missing reports are listed in
`missingProducers`. Current runs require the `preflight` producer (historical
reference fixtures without an expected preflight gate remain readable without
retroactively requiring it), while a preflight failure marks downstream jobs
`blocked` so only the root preflight failure is reported rather than a wall of
missing downstream artifacts. `reportingStatus` is `complete`, `partial` or
`invalid`. The aggregated `status` mirrors the authoritative `Required` gate;
missing evidence never fabricates success. On partial GitHub reruns, only
reports matching the current run attempt/candidate are accepted.

When requested, `--fetch-run-timings` uses the existing read-only GitHub token
with `actions: read` to capture job URLs/durations and elapsed time through
report generation (not final workflow wall time). If the API is unavailable or
unauthorized, `timings.status` is `unavailable` with a reason and reporting
continues. `required` failures are never hidden by reporting errors.

## Commands and fixtures

- `./tools/shims/ci required-gate` (fail-closed Required dependency decision;
  exits nonzero for any non-success, including cancellation, skipped, missing or
  fork-Sonar cases)
- `./tools/shims/ci report collect <producer> --report-dir ci-reports --output <file>`
- `./tools/shims/ci report validate --report <file>`
- `./tools/shims/ci report aggregate ...`
- `./tools/shims/ci report render --report <workflow.json> [--output <md>] [--summary-file <file>]`
- `./tools/shims/ci nx-validate ...` / `./tools/shims/ci nx-stop-workers ...`
  (worker pilot, safe fallback, explicit no-Cloud switch)
- `./tools/shims/ci test-only-validate --mode affected|full ...`
  (Nx `show projects --with-target test` minus `test:coverage`; runs `test`
  only for test-only projects and reports `test-only-targets`)
- `./tools/shims/ci sonar-coverage write --output coverage/sonar-provenance.json`
  / `./tools/shims/ci sonar-coverage verify --provenance coverage/sonar-provenance.json`
  (standalone main workflow full-coverage provenance bound to candidate SHA,
  run ID/attempt, event/ref and SHA-256 report digests; missing, empty, stale,
  partial or tampered reports fail before scanning)
- Contract/regression fixtures: `tools/ci-cli/tests/fixtures/reports/`
  (`reference-51279026798` captures the reference run's task/cache list,
  coverage totals, visual provenance/counts, exact Sonar analysis, image
  validation and gate evidence; the legacy `failure-image-sonar-green` fixture
  proves historical green Sonar results cannot mask a failing mandatory report)
  and
  `tools/ci-cli/tests/fixtures/dashboard/`.
- Dashboard snapshots: `passing.md` is the single comprehensive golden
  dashboard snapshot. Other scenarios reuse the shared reference workflow
  fixture with minimal overrides and snapshot only their focused sections
  (`failure-image-sonar-green.attention.md`, `fork-limited-auth.reporting.md`,
  `no-affected.nx.md`, `no-cloud-fallback.workers.md`,
  `distributed.workers.md`, `unavailable-baseline.visual.md`,
  `scope-refs.context.md`, `unavailable-nx-metadata.nx.md`) alongside
  targeted assertions. Snapshot mismatches print a unified diff and a
  regeneration hint.
- Regenerate dashboard snapshots deliberately after an intended renderer
  change, then inspect the diff before committing:

  ```sh
  cd tools/ci-cli
  UPDATE_DASHBOARD_SNAPSHOTS=1 python3 -m unittest tests.test_dashboard.DashboardGoldenTests
  python3 -m unittest tests.test_dashboard
  ```

  Do not set `UPDATE_DASHBOARD_SNAPSHOTS` in CI; normal test runs are
  read-only and fail on mismatches.

- Tests: `pnpm exec nx run ci-cli:test` and `test:coverage`.

## Consolidated dashboard

`./tools/shims/ci report render` consumes a validated workflow report and emits
one deterministic, bounded Markdown dashboard. It never recalculates or
overrides the authoritative `Required` gate:

- **Failure-first:** overall gate result and diagnostics appear before success
  information; failed, missing, cancelled or unexpected mandatory checks list
  their reason and job link, upstream-blocked checks (for example Sonar after a
  failed validate, or downstream jobs blocked by a preflight failure) are
  distinguished from missing artifacts, and failed Nx tasks are called out.
  Required diagnostic commands point to `gh run view --log-failed` and the #286
  `ci_pr-watch` / `ci_pr-diagnose` helpers.
- **Run context:** candidate/base SHAs and refs, PR/run/attempt links, scope and
  validation reason, exact scope base/head, incremental base and cumulative
  base (or explicit full-validation fallback), true/unknown/unavailable
  no-affected status, candidate plan status, explicit incremental/cumulative
  scope ranges/modes/reasons/targets/task counts/project counts/overlap and
  affected project names, Angular/Python E2E applicability statuses, and measured
  elapsed time when available (explicitly unavailable otherwise).
- **Check matrix:** required checks, including expected not-applicable and
  no-op outcomes, with status, duration when collected, and direct job links;
  the authoritative gate decision remains the `Required` check result.
- **Nx execution and cache:** per-invocation task/cache/duration evidence with
  partial/truncated metadata notes, aggregate task-metadata availability
  (available/partial/unavailable), slowest/failed tasks and target/project
  breakdowns, cache hit rate with the documented denominator, and explicit
  Cloud disabled/bypassed/outage/auth/quota/unavailable states. Missing or
  incompatible metadata renders unknown/unavailable values, never zero, and
  remains distinct from a verified empty task graph.
- **Workers, resources and credits:** explicit local, distributed, no-cloud or
  local-fallback mode, worker template/counts/lifecycle, local-fallback reason,
  measured CPU/memory metrics or unavailable reason with the Nx Cloud resource
  link, and measured versus clearly labelled estimate credits.
- **Tests, coverage, visual and Sonar evidence** (plus legacy image evidence
  when reading historical reports): structured counts per
  platform/producer including workspace test records, or explicit
  unavailable/not-collected/not-applicable states without fabricated zero
  counts; coverage totals and verification messages; valid baseline
  provenance or explicit unavailable/incomparable status with comparison counts
  withheld; exact Sonar analysis/gate outcome.
- **Drill-down:** compact direct-links bullets, diagnostic details and
  report/artifact names. Untrusted text is sanitized/redacted and escaped for
  Markdown/HTML, unsafe URLs are rendered as text, and output is bounded by
  `--max-chars` (compact default 20,000 chars, failure-first so important
  failure context is preserved).
- **Compact detail policy:** healthy runs lead with gate/reporting status,
  authoritative required checks and essential totals. Per-invocation,
  per-project, per-task, resource-group and verification-message detail is
  collapsed and capped (10 rows/messages, failed Nx tasks/targets/projects
  first, resource groups ordered by peak memory), with notes pointing to the
  complete `ci-report-workflow` JSON. Failure diagnostics stay at the top and
  are summarized with bounded counts/notes rather than dropping detail; the
  complete diagnostics are in JSON.

## Public CI dashboard projection and GitHub Pages publication

`./tools/shims/ci report public-projection --report <ci-report.json> --output
<dashboard.json> [--pr-title <title>] [--run-conclusion <conclusion>]`
projects a validated workflow report to the versioned public
`ci-dashboard-report` contract (`schemaVersion: 1`) consumed by the
`apps/ci-dashboard` Angular app. The projection is a strict allowlist:

- Raw logs, shell commands, filesystem paths, source artifact names and
  unbounded diagnostic text are never copied. Strings are sanitized/redacted,
  bounded and rendered as text by Angular; only safe GitHub/Pages/Nx Cloud/
  SonarCloud `http(s)` links are retained (userinfo and non-allowlisted hosts
  are dropped).
- Run/candidate/attempt/base/stack context, authoritative gate results and
  check matrix (required vs informational, explicit unavailable/unknown
  states), incremental/cumulative scope modes, bases, targets, task counts,
  affected-project names/known/truncation/empty/full-fallback states, Nx
  task/cache/timeline/critical-path/resource/worker/credit evidence (missing
  or incompatible metadata stays unavailable, never fabricated zero), test and
  coverage groups, exact Sonar analysis/gate outcome, visual baseline/capture/
  comparison provenance with counts withheld unless a valid comparable
  baseline exists, timings, diagnostics and links are projected.
- Invalid source contracts, symlinks, oversized reports (>5 MB source / >2 MB
  dashboard) and missing required fields fail closed. The static app validates
  the public contract again at load time and shows explicit loading, error,
  legacy/unavailable and dashboard-only states.
- Synthetic fixtures cover green, failed, no-affected, no-screenshot and
  partial/incompatible evidence. The app keeps the existing legacy
  `manifest.json` screenshot report and `/nightly/`, `/pr/<n>/` URLs intact;
  `dashboard.json` is optional and legacy manifest-only directories still
  render the original screenshot experience.

`publish-pr-screenshot-report.yml` remains the trusted default-branch
`workflow_run` publisher (no `pull_request_target`, no new credentials or
Pages permissions). Eligibility is still limited to current same-repo open PRs
targeting `main`; fork PRs, cancelled runs, non-main targets and stacked
`feat/**`/`fix/**`/`chore/*` PRs keep artifact-only behavior.

- A lightweight read-only precheck validates current PR/head/run/attempt,
  rejects superseded runs and newer attempts, validates the non-expired
  `ci-report-workflow` artifact against the source contract and exact
  repository/run/attempt/candidate/PR identity, and treats `web-screenshots`
  and `web-screenshot-diff` as optional. Eligible successful **and failed**
  main-targeted PR reports publish even when no screenshots exist; legacy
  screenshot-only reports remain eligible when no workflow report artifact was
  produced. Invalid/mismatched canonical reports fail closed; an invalid
  optional screenshot artifact falls back safely to a dashboard-only report.
- The publisher rechecks PR/run/attempt currentness before setup and again
  before deploy/comment, serializes publication on `screenshot-report-pages`,
  reuses the built static app snapshot cache, copies only the allowlisted
  projection plus optional generated screenshot assets, and keeps nightly
  publication (`/nightly/`), pruning and retention unchanged.
- The assembled landing page lists the latest nightly and recent PR dashboards
  with safe PR title/number, candidate/run attempt, conclusion/freshness and
  explicit “screenshots not included” state instead of fabricated counts.
  One sticky PR comment (`<!-- memorywell-screenshot-report -->`) links the
  dashboard and run, records current gate/candidate/affected-project context
  and includes screenshot counts only when a manifest exists. No success is
  claimed for an unpublished or superseded candidate.
- Troubleshooting: inspect the precheck job outputs (`eligible`, `reason`,
  `screenshots`, `report_available`, `report_status`), the workflow report
  artifact and `report public-projection` diagnostics; if Pages is unavailable
  the native checks, logs and structured artifacts remain authoritative.

## Job summaries and annotations

- The `Required` consolidated dashboard (titled `## CI Dashboard — **PASS/FAIL**`)
  is the only CI-workflow writer to
  `$GITHUB_STEP_SUMMARY`; it includes affected project names when plan evidence
  is available. Scope, coverage, E2E result, visual-diff, Sonar gate
  and candidate steps keep structured JSON, native checks, logs
  and artifacts but do not write competing panels. Standalone workflows
  (`nightly-e2e`, `publish-pr-screenshot-report`, `teardown`, `release`) keep
  their own summaries because
  they have no aggregated dashboard.
- `dorny/test-reporter` (`v3.3.1`, pinned) runs with
  `use-actions-summary: 'false'` (no step-summary duplication),
  `only-summary: 'true'` and `list-files: 'failed'` (native check shows only
  failed result-file rows, so green runs have no file-table summary or
  repeated passing/skipped test detail), `max-annotations: '10'` (bounded
  failure annotations; identical failure errors across multiple JUnit files
  are merged by the reporter), `fail-on-error: 'true'` (failed tests produce a
  failing native check and step, never a misleading green check) and
  `fail-on-empty: 'false'` (missing/empty reports stay explicit
  `not-collected`/warning evidence in the structured report). Successful and
  skipped tests never create annotations; only actionable failed-test
  file/line annotations remain.
- Matching coverage summary Markdown is redirected to files under
  `ci-reports/` and uploaded with `ci-report-validate` for diagnostics; only
  the structured JSON is consumed by the report/dashboard. Coverage summary
  commands no longer mask exit failures with `|| true`; the authoritative
  mandatory-coverage verification remains separate.
- `check logging` runs with `LOG_FORMAT=local` in the validation job so its
  level-exercise self-check does not create fake `::error::`/`::warning::` or
  duplicate success annotations on green runs; it still validates logging
  output in the job log.

If the aggregated workflow report is missing, malformed or fails contract
validation, the renderer writes an explicit `UNKNOWN` diagnostic dashboard with
a nonzero exit status to the summary/output and never implies success. A
cancelled workflow or runner setup failure may prevent the final job from
running at all; existing logs and native checks remain authoritative in that
case. Reporting failures never make a failing or missing required check green.

## Cancellation semantics and limitations

- The `Required` job uses `if: ${{ !cancelled() }}` (not `always()`), so GitHub's
  workflow cancellation re-evaluation records the native `cancelled` conclusion
  with zero steps for manual cancellation and superseding pushes. A shell exit
  code or CLI command cannot request `cancelled`; `ci required-gate` exits 1 for
  every non-success result (including failed/cancelled/missing preflight and
  unverified E2E skips) so an active run remains fail-closed. Never change the
  job to skip on cancellation: GitHub treats `skipped` required checks as
  passing, while `cancelled` remains blocking; if preflight is cancelled,
  downstream blocked jobs stay classified cancelled and Required remains
  cancelled/non-passing.
- Coverage summaries, coverage upload/marker, Playwright/test-result
  publication, structured report collection and Required aggregation/rendering
  use `if: ${{ !cancelled() }}`. They still run best-effort after genuine test
  or validation failures, but skip during cancellation to avoid misleading
  missing-artifact/coverage errors and reporting overhead. The validate job's
  `Ensure Nx Cloud workers are stopped` cleanup deliberately keeps
  `if: always()`.
- Required report builders/aggregation classify a dependency set whose
  non-success results are all `cancelled` as `cancelled` (warnings, not error
  diagnostics), while any genuine failure/skip/missing/unknown outcome stays
  `failure`. The consolidated dashboard renders `CANCELLED` separately from
  `FAIL` and `UNKNOWN`; mixed failure/cancellation remains a blocking failure.
