# Stacked pull requests and CI quality gates

This document is the authoritative workflow for stacked pull requests and the
CI/Sonar checks that gate them. `AGENTS.md`, `docs/PLAN.md`,
`docs/TESTING.md`, and `docs/SONAR.md` link here rather than copying these
rules.

## Prerequisites

Stack creation, linking, and restacking use GitHub's official `gh stack` CLI
extension:

```sh
gh extension install github/gh-stack
gh extension upgrade stack
```

This requires GitHub CLI 2.90.0+, Git 2.36+, an authenticated `gh auth login`,
and stacked pull requests enabled for the repository. Stack tracking is stored
per clone and works across linked worktrees.

## Stack model and branch convention

- **Root PR:** `feat/<issue>-<slug>` or `fix/<issue>-<slug>` targeting `main`.
- **Dependent child PR:** branch from the parent branch head and target the
  parent branch (`feat/<issue>-<slug>` or `fix/<issue>-<slug>`).
- **Independent work:** branch from the latest `origin/main`; do not base
  unrelated work on another feature/fix branch.
- Supported CI base branches are `main`, `feat/**`, `fix/**`, and `chore/*`.
  Other base branches do not get the CI gate.
- **One issue per PR**, except documented phased exceptions where an issue is
  explicitly split into ordered PRs. Every PR comments its ordered
  implementation plan on the issue before coding (see `docs/PLAN.md`).
- Identify the dependency, stack position (`root`, `child of #<n>`, or rolling
  main), base/head branch and base/head SHA, and verification evidence (CI run
  links and commands) in the PR description.
- Use `Refs #<n>` on intermediate PRs whose merge does not complete the issue.
  Use a closing reference (`Closes #<n>`) only when the work reaches the
  default branch; GitHub does not close issues on a merge into a parent
  feature/fix branch.
- Never commit to `main`, merge your own PRs, or bypass protection. A rolling
  main-targeted stack (one PR to `main` at a time, descendants restacked after
  each merge) remains a supported fallback.

## Creating and updating stacks with `gh stack`

Start from the latest trunk and initialize or adopt the root branch:

```sh
git fetch origin --prune
git switch main
git pull --ff-only
gh stack init --base main feat/<root-issue>-<slug>
```

`gh stack init` adopts branches that already exist and creates missing ones.
To adopt an existing stack of branches in order, pass all of them:

```sh
gh stack init --base main feat/<root-issue>-<slug> feat/<child-issue>-<slug>
```

Commit the root work, then add each child on top of the current stack head:

```sh
gh stack add feat/<child-issue>-<slug>
# commit child work; repeat `gh stack add` for deeper layers
```

Push branches and create/update the pull requests and GitHub stack together:

```sh
gh stack submit
```

`gh stack submit` uses an interactive editor to draft PR titles/descriptions.
In non-interactive or agent runs use `gh stack submit --auto --open` (then
update each PR with `gh pr edit` so the required stack metadata and references
are present), or push/PR manually and link the existing PRs:

```sh
gh stack push
gh pr create --base main ...
gh pr create --base feat/<root-issue>-<slug> ...
gh stack link <root-pr> <child-pr>
```

`gh stack link` takes PR numbers, URLs, or branches from bottom to top,
corrects their base chain, and creates/updates the GitHub stack without
changing local tracking. Append to an existing stack with
`gh stack link <stack-number> <new-pr-or-branch>`.

Inspect and navigate the stack with:

```sh
gh stack view
gh stack view --short
gh stack view --json
gh stack checkout <stack-number|pr-number|branch>
gh stack up | down | top | bottom | trunk | switch
```

`gh stack checkout <stack-number>` fetches a remote stack and reconstructs
local tracking/branches when they are not checked out locally.

## Stack-wide implementation and validation

For documented multi-PR delivery, the default is to implement the complete
stack before blocking on remote CI. This changes the timing of validation,
not the definition of merge readiness.

1. Plan and implement each coherent layer, run its applicable local checks
   and fix local failures before advancing. Keep every layer independently
   deliverable, with its own scope, tests, and PR metadata. Do not knowingly
   leave broken dependency contracts or unsafe changes in a parent.
2. Prefer building the planned branches locally and submitting/linking them
   together when practical. If PRs are already open or early review is useful,
   push each coherent layer and let its CI run asynchronously while building
   the next. Use drafts or clear under-implementation status until the stack
   is ready for review. Do not block on remote CI between layers; defer
   non-blocking remote findings until the whole stack has been implemented.
   Interrupt implementation only for a proven blocker that makes further
   work invalid or unsafe (e.g. a broken required contract, security or data
   integrity defect), and document why.
3. When all planned layers exist, sync and snapshot their current head/base
   pairs. Run the stack-wide remediation pass described in
   [REMEDIATION.md](REMEDIATION.md). Diagnose shared cumulative failures once
   in the earliest owning layer, restack affected descendants, and revalidate
   all changed candidates. Prefer a single coherent corrective push over
   repeating the same fix in multiple PRs. Do not wait for the owner to merge
   before resolving CI findings.
4. A stack is ready for human review/merge only when every open layer has
   independently passed its exact current Required and SonarCloud Code
   Analysis checks and the relevant acceptance criteria. A green tip cannot
   substitute for parent checks. The owner alone merges; after a merge,
   rebase or retarget, verify the new head/base pairs before reporting the
   remaining layers ready. Record current evidence and remaining blockers
   on the linked issue; use the handover procedure if validation is blocked.

This sequencing also applies to issue-scoped multi-PR delivery already in
progress. A rolling main-targeted fallback still requires a fresh verified
candidate after each owner merge; do not bypass that dependency.

## Restacking, retargeting, and conflicts

Use `gh stack` instead of manual force-pushes:

1. Run `gh stack sync` for the normal update path: it fetches `origin`,
   fast-forwards trunk, cascade-rebases when trunk moved, pushes active
   branches atomically with per-branch `--force-with-lease`, syncs PR/stack
   state, and can prune merged branches (`--prune`). In non-interactive runs
   use `gh stack sync --accept-base-change` when a merged/retargeted base
   requires rebasing onto the new base; otherwise it aborts safely.
2. For an explicit cascade rebase use `gh stack rebase` (options
   `--downstack`, `--upstack`, `--no-trunk`). Resolve conflicts, stage with
   `git add`, then run `gh stack rebase --continue`; `gh stack rebase --abort`
   restores all branches.
3. After updating a parent or retargeting a child, use `gh stack push` to push
   active branches atomically with per-branch `--force-with-lease`. Avoid
   `--no-atomic` unless partial updates are explicitly needed; never use plain
   `git push --force`.
4. Update the child PR's stack metadata (dependency, stack position, base/head
   SHA, verification evidence) after syncing/retargeting. Retrieve a remote
   stack locally with `gh stack checkout <stack-number>` when needed.
5. Restructure with `gh stack modify` (interactive), or unstack with
   `gh stack unstack [--local]` and recreate with `gh stack init`/`submit`.
   Resolve diverged stacks by reconciling remote/local state before pushing.
6. Never run `gh stack merge` or merge stacked PRs on the owner's behalf.
   Agents never merge or bypass protection; the owner merges after
   verification. For a rolling main-targeted stack, run `gh stack sync` after
   each parent merge.

CI runs on `opened`, `synchronize`, `reopened`, and `edited` pull request
events, so pushing a rebased head, retargeting the base branch, or reopening a
PR starts a fresh run on the current base/head pair. Previous green statuses
are not treated as evidence for the new candidate. Agent-driven PR validation
and blocking CI remediation are documented in
[`REMEDIATION.md`](REMEDIATION.md): the implementing agent stays responsible
until required checks and the explicit Sonar pass on the latest head and base,
without additional workflows, secrets or GitHub Apps.

## CI scope resolution and fallback

`.github/workflows/ci.yml` checks out the actual pull request head commit
(`github.event.pull_request.head.sha`), not the synthetic merge commit. The
mandatory read-only `preflight` job runs the affected dependency contracts
first, then resolves the exact candidate head and both scope bases once through
`.github/actions/resolve-ci-scope`:

- `incremental_base`: merge-base of the immediate PR target (`base.sha`) and
  the candidate head.
- `cumulative_base`: merge-base of `origin/main` and the candidate head, which
  contains parent and child changes for a stacked PR.
- `head`: the exact resolved candidate head SHA.

`./tools/shims/ci candidate-plan` then computes separate incremental and
cumulative Nx project/task plans from the real graphs (reusing the equivalent
project query when the bases coincide, as on root PRs) and publishes bounded
explicit `incremental_*` / `cumulative_*` outputs plus the detailed schema-v2
`ci-plan` artifact:

- **Incremental PR targets:** `lint`, ordinary `build`, `format:check` and
  Web/BFF E2E applicability/execution use incremental mode/base/head. The
  incremental plan carries its own affected-project list, certainty, target
  plans/counts and platform flags.
- **Cumulative PR targets:** `test:coverage` selection, required coverage
  artifact verification and Sonar analysis use cumulative mode/base/head
  (including parent-only changes). The cumulative plan carries its own
  affected-project list, target plan/counts and explicit `hasPythonTasks`/
  `needsPythonBackend` applicability; it never substitutes for incremental E2E
  proof.
- **Main push affected range:** for `push` on `refs/heads/main`, the resolver
  reads successful `ci.yml` runs on `main` via the read-only GitHub Actions API
  (`actions: read`) and selects the newest successful pushed/manual-dispatch
  `main` commit that is a git ancestor of the checked-out candidate head. It
  ignores PR runs, failed/cancelled predecessor runs, non-`main` branches,
  unverifiable/deleted commits, non-ancestor force-pushed history and an
  already-validated same head; missing evidence or no validated ancestor falls
  back to full validation with explicit reasons (`main-validation-evidence-unavailable`,
  `main-no-validated-ancestor`, `main-validated-ancestor-unavailable`,
  `main-head-already-validated`). `event.before` is never trusted unless it is
  proven successfully validated by that evidence. Manual dispatch remains a
  conservative full diagnostic run.
- **Full fallback / main / manual:** when the head/base is missing or
  unavailable, history is shallow, a merge-base fails, a direct base is not an
  ancestor, or the cumulative base is not an ancestor of the immediate base
  merge-base, both scopes use full (`run-many`) plans. Main push affected plans
  use the validated ancestor as both incremental and cumulative base; manual
  dispatches and unresolved main pushes run full validation. Sonar is owned by
  the standalone `.github/workflows/sonar.yml` on main; ordinary main CI skips
  Sonar and both complete E2E jobs by event policy. Full Web and BFF E2E
  execution is owned by scheduled/manual `nightly-e2e.yml`. E2E project
  execution can reuse the serial-safe `.github/workflows/e2e.yml` foundation
  behind explicit opt-in (`E2E_EXECUTION_MODE=parallel` or
  `e2e-execution-mode=parallel`, initial `max-parallel=3`, `fail-fast=false`);
  serial remains default until the hosted benchmark threshold in
  `CI_BENCHMARKS.md` is met and approved. Parallel jobs never bypass preflight
  matrix validation, per-project evidence completeness or canonical fan-in
  report/screenshot assembly. Merge-group/
  non-main dispatch keeps conservative full validation and PR Sonar behavior.
  The candidate plan's Nx project/task graph (never a separate file matcher) is
  authoritative; planning errors conservatively run validation/E2E and are
  never interpreted as no tasks.
- **Fail-closed proof and Required:** missing, malformed, oversized, unknown or
  stale plan evidence is never treated as an empty scope. Required accepts an
  E2E job-level skip only from verified incremental no-task proof or the
  explicit main-event policy, with successful preflight and exact
  candidate/run metadata. It accepts a skipped CI Sonar job only for the
  verified main push/main-dispatch policy (`main-external-sonar`), never for
  PR/merge-group/fork or unknown events; PR candidates still require exact
  SonarCloud analysis. Arbitrary skips remain blocking.

`validate` normally runs two Nx phases: incremental validation (`lint`,
`build`, `format:check` using incremental base/head) and cumulative coverage
validation (`test:coverage` using cumulative base/head). When the resolved
incremental and cumulative modes/bases match (root PRs, main-push validated
ancestor and full runs), `ci` routes one unified Nx validation invocation for
`lint,build,format:check,test:coverage` and aggregates it as the single
validation invocation; stacked PRs with distinct parent/cumulative bases keep
the two phases so Sonar/coverage still prove cumulative parent+child changes.
A separate Nx-selected `test-only-validate` step discovers projects with `test`
but no `test:coverage` in cumulative scope and runs only those `test` targets
(no-op when none), reported as the structured `test-only-targets` check.
Formatting/hygiene checks use incremental scope where applicable; mandatory
coverage-output verification and Sonar attribution use the cumulative range.
Reports and the consolidated dashboard show both ranges, modes, statuses,
reasons, target plans, affected-project counts, overlap/parent-only projects
and skip proof; unified reports retain the explicit scope fields with one
invocation and no dual-phase fields.

Each job also writes a bounded, versioned (schema v1) structured report
(`ci-report-*` artifact); `required` validates them against the current
run/attempt/candidate and publishes the aggregated `ci-report-workflow`
artifact with job timings/links (read-only `actions: read`). Producer or
reporting failures are explicit and cannot mark a failed or missing check
green; the `Required` job remains authoritative. Contract fields, redaction,
cache-denominator rules, the non-distributed resource/credit baseline and
fixtures live in [`CI_REPORTING.md`](CI_REPORTING.md); the opt-in Nx Cloud
Workers pilot, `.nx/pipelines/ci.yaml`, explicit no-Cloud switch and safe local
fallback live in [`CI_WORKERS.md`](CI_WORKERS.md).

### Nx cache policy

- Deterministic `build`, `test`, `test:coverage`, `lint` and non-mutating
  `format:check` targets may use the local and remote Nx cache. Target inputs
  are platform-scoped named inputs (`nodeShared`, `pythonShared`,
  `pythonBackend`, `goShared`, tooling and native toolchain pins) plus project
  files/transitive production inputs; there is no broad `sharedGlobals`, Docker
  or `WORKSPACE_IMAGE` input. Outputs are declared (including Python backend
  `dist` build outputs and coverage report paths). Explicit `format` targets
  write files and are never cached.
- E2E and Playwright atomized targets are non-cacheable because they depend on
  browsers, local services, network and live side effects. Sonar scanning and
  quality-gate verification are never Nx-cached or skipped; only pinned scanner
  distributions and the SonarQube package cache are downloaded. Version
  release/publish/deploy targets are never cached.
- **Default no-cloud, explicit opt-in:** Nx-running workflows set
  `NX_NO_CLOUD=true` by default. Nx Cloud is used only when repository variable
  `NX_CLOUD_ENABLED=true` or workflow_dispatch input `enable-nx-cloud` is
  selected (and never for forks, `no-cloud: true` or `vars.NX_NO_CLOUD=true`).
  Opt-in jobs keep the existing token split: trusted protected `main` may use
  the write-capable `NX_CLOUD_ACCESS_TOKEN`; PRs/merge groups only receive the
  read-only `NX_CLOUD_READ_TOKEN`; forks receive neither and token env values
  are blanked when Cloud is not enabled.
- **First-failure circuit breaker:** opt-in cloud runs attempt Nx normally
  once. If Nx Cloud auth/quota/outage failures are classified, the run records
  the sanitized classification/reason, sets `NX_NO_CLOUD=true` for remaining
  commands in the job, and retries locally once only when the command failed
  without recorded task failures or ambiguous task metadata. Task failures and
  non-cloud failures are preserved and never retried into success.
- Nx-running workflows call `.github/actions/nx-cloud-setup` before the first
  Nx command. It runs `nx-cloud start-ci-run --no-distribution` only for
  opted-in non-distributed jobs with an available token, skips default
  no-cloud/fork jobs (`NX_NO_CLOUD=true` or `NX_CLOUD_ENABLED` not `true`), and
  defers distributed workers to `nx-validate`.
- **GitHub Actions-backed Nx task cache (cost-free):** `.nx/cache` is
  content-addressed by Nx task hashes and restored through
  `.github/actions/nx-cache-restore` from main-scoped cache prefixes
  (`nx-cache-<runner.os>-`). Only trusted `main` `ci.yml` validation runs
  write cache via `.github/actions/nx-cache-save`; PR, fork, merge-group,
  nightly, release and publication runs are restore-only. CI pins
  `NX_CACHE_DIRECTORY=.nx/cache` and `NX_WORKSPACE_DATA_DIRECTORY=.nx/workspace-data`.
  Nx 24 stores task outputs under `.nx/cache` but indexes them in a SQLite
  `cache_outputs` DB under workspace-data, and by default derives the DB file
  name from the host `/etc/machine-id` (different on every hosted runner), so
  the archive contains deterministic-DB-name `.nx/cache` plus
  `.nx/workspace-data/ci-nx-cache-v6.db*` cache index/journal files. CI pins
  `NX_DB_NAME=ci-nx-cache` so fresh runners open the same index filename. It
  never caches daemon logs/locks, project-graph caches, `node_modules`,
  coverage/report artifacts or credentials, and Nx still validates task
  inputs/outputs hashes before restoring outputs. GitHub
  enforces branch/PR cache scope and evicts entries on its 10 GB repository
  LRU budget; retention is not guaranteed, and a cache miss executes the task
  normally. The fresh-runner regression test verifies outputs-only restore
  misses while outputs-plus-DB restore yields `local-cache-hit`.
- Nx Cloud outages, missing tokens or quota failures fall back to actual local
  task execution; task failures are never swallowed and a missing cache never
  skips validation.
- `workflow_dispatch` input `fresh-validation` or repository variable
  `FRESH_NX_VALIDATION=true` skips GitHub Actions cache restore/save, adds
  `--skip-nx-cache` and never disables validation or hides failures.
- The previous blanket `--skip-nx-cache` policy is superseded by the audited
  target inputs/outputs plus mandatory coverage verification and test coverage
  in this document. Unexpected cache behavior must be diagnosed with the fresh
  opt-out and fixed by correcting inputs/outputs, not by reducing checks.

### Cost measurements and distribution recommendation

Validate cache and consolidation changes with comparable runs for an
Angular/Python backend/Go/infra PR, a toolchain-change PR, a docs-only/no-affected PR, a
cold and warm repeated run, a stacked child PR, and a main push/manual
full-coverage run. Record runner minutes, critical-path/setup time, Nx tasks
executed versus restored from cache (including Nx Cloud hits), required coverage
outputs, and Nx Cloud credit usage in the issue/PR evidence. Do not claim
unmeasured speedups. If a run shows a regression, explain the cause or revert
the affected part before relying on it.

Nx Cloud distributed execution and self-healing/fix-ci are intentionally not
enabled: the BYO CI setup stays on the zero-cost plan budget, no paid plan
upgrade or new runner/service is required, and host workers would need custom
Python/Go/Bicep/browser toolchains plus cancellation/artifact validation.
The recommendation is to defer distribution until remote-cache measurements
demonstrate a latency improvement that outweighs its cost and complexity; #286
agent-led bounded remediation and human merge remain unchanged.

Cache outage, missing token, auth rejection or quota exhaustion must leave real
tasks running locally with visible Nx warnings/errors; it must never skip a
task or convert a task failure into success. Fork PRs run with `NX_NO_CLOUD=true`
and no credentials.

### Nx Cloud owner setup

Owner-managed repository settings (never committed to the repository):

- Confirm the approved `nxCloudId` workspace connection. Create two GitHub
  Actions environments: `nx-cloud-read` (no protection needed) with an
  environment secret `NX_CLOUD_READ_TOKEN`, and `nx-cloud-main` restricted to
  protected `main` deploys only with an environment secret
  `NX_CLOUD_ACCESS_TOKEN` (write-capable).
- Delete any repository-level copies of `NX_CLOUD_ACCESS_TOKEN` and
  `NX_CLOUD_READ_TOKEN` after moving them into those environments. Repository
  secrets are available to same-repository PR workflows, so a repository-level
  write token could be read by PR code even if the workflow expression normally
  selects the read token. With `nx-cloud-main` branch-restricted to `main`, a
  PR run cannot obtain the write secret even if it edits its own workflow.
- Verify token permissions in Nx Cloud and that the read token cannot write
  cache; fork PRs receive no environment secrets and run with `NX_NO_CLOUD=true`.
- Verify public-repository cache/log visibility and that PR/fork outputs cannot
  write to the trusted cache namespace; inspect cache keys, diagnostics and
  token leakage before enabling reuse.
- Keep the normal human-review/merge boundary and owner approval for any
  environment, secret, ruleset or plan change.

## SonarCloud on stacked PRs

- Same-repository PRs run SonarCloud analysis with explicit current-PR
  parameters (`sonar.pullrequest.key/branch/base`, GitHub provider/repository,
  and `sonar.scm.revision`) and read metrics from the cumulative test
  coverage artifacts.
- `sonar`: exact analysis metadata, quality-gate outcome and pinned generic
  SonarScanner CLI evidence (`mode=full-sonarscanner-cli`,
  `classification=full-scope`, checksum-pinned distribution; see
  [`SONAR.md`](SONAR.md)). Historical #395/#436 retained full-scanner policy
  evidence remains documented as superseded by #493 after Python parity and
  cutover readiness. On ordinary main CI the
  `sonar` job is skipped and `Required` records verified `not-applicable` under
  the explicit `main-external-sonar` policy; main full coverage and analysis
  run in standalone `.github/workflows/sonar.yml` with exact-candidate
  provenance.
- Main-targeted PRs use `sonar.pullrequest.base=main`. For PRs targeting other
  supported base branches (`feat/**`, `fix/**`, `chore/*`), SonarCloud pull
  request analysis targeting a short-lived branch is unreliable, so CI uses
  the **explicit cumulative fallback**: `sonar.pullrequest.base=main`, which
  evaluates parent and child changes together. The job log records when the
  fallback is used.
- CI waits for the quality gate (`sonar.qualitygate.wait=true`) and then runs
  `./tools/shims/ci_verify-sonar-gate`. The command resolves the current
  Compute Engine task, requires `SUCCESS`, takes its `analysisId`, and fails
  unless `api/qualitygates/project_status` returns `OK` for that exact
  analysis. Missing metadata, a failed/cancelled task, timeout, or a
  non-`OK`/unverified gate fails the job; it is never reported as passed.
- Fork PRs cannot obtain GitHub OIDC `id-token: write`; the Sonar job is
  skipped so no untrusted code or token exchange runs, while every safe
  validation still runs. The `Required` aggregate explicitly reports Sonar as
  unavailable for forks and fails, preventing merge readiness until the owner
  approves verification of the exact candidate. Never use
  `pull_request_target` to run untrusted source.
- Zero new actionable findings and reviewed security hotspots are required.
  Fix root causes; do not add suppressions, exclusions, rule changes, or
  relaxed thresholds to hide findings. Existing debt remains tracked by
  #212/#123.

### Owner-only SonarCloud configuration

Repository code cannot change these; the owner manages them:

- The SonarCloud project is bound to GitHub with pull request decoration
  enabled and the quality gate applies to New Code. The quality gate is
  configured to fail when new issues are greater than zero (alongside the New
  Security Hotspots and coverage conditions). Do not weaken these conditions.
- On the first stacked child PR, confirm the SonarCloud app result/decoration
  appears with the cumulative `main` base. If the plan or binding prevents
  attribution/decoration, the job still fails closed; the owner must resolve
  the SonarCloud configuration or document a supported cumulative validation
  path.
- Secretless analysis is enabled for the organization and the SonarCloud app
  posts the `SonarCloud Code Analysis` check.

## Required checks and ruleset configuration

Checked on 2026-12-22 via the GitHub API before the #344 migration:

- Active ruleset `main` (`id: 24874931`) targets the default branch only. It
  enforces deletion/non-fast-forward/linear-history restrictions, a pull
  request (0 required approvals, code-owner review off, extra approval for
  unattributed changes, squash/rebase merge methods), required status check
  `SonarCloud Code Analysis` from integration id `12526` (the SonarCloud app),
  and `code_quality` at `all` severity. Classic branch protection on `main`
  returns 404 (not separately configured).
- Active ruleset `stacked` (`id: 30193796`) targets all non-main branches
  (`refs/heads/main` excluded) with no rules. The owner deliberately emptied
  it after required-status-check/code-quality rules blocked direct pushes and
  `--force-with-lease` rebases on mutable stack branches. Consequently merges
  into non-main stack parents are not gated by rulesets; CI still runs on
  `pull_request` targets for `feat/**`, `fix/**`, and `chore/*`, and agents and
  humans must verify `Required` and `SonarCloud Code Analysis` on the latest
  candidate before merging stacked PRs (agents never merge).
- The `ci` workflow's `Required` job is the complete merge-gate aggregate. It
  uses explicit `needs`, `if: ${{ !cancelled() }}` and a fail-closed result
  check over `preflight`, `validate`, `web-e2e`, `bff-e2e` and `sonar`; no
  missing, failed, cancelled, unexpected skipped or indeterminate dependency
  produces green. Only preflight-verified not-applicable E2E skips (explicit
  no-task graph result or main CI event policy with exact candidate/event
  evidence) and the main-only verified `main-external-sonar` skip are accepted;
  Required synthesizes their minimal evidence without relying on artifacts from
  jobs that never started. On
  workflow cancellation or a superseding push the native GitHub Actions
  conclusion is `cancelled` (zero steps, never `skipped`); on an active run the
  gate exits nonzero for every non-success dependency, including mixed
  failure/cancellation and fork Sonar skips. Shell exit codes cannot set a
  `cancelled` conclusion, so `if: ${{ !cancelled() }}` is the native mechanism
  and `ci required-gate` remains fail-closed. It is always present on every
  supported PR (including docs-only/no-affected, stacked child,
  edited/retargeted/reopened/synchronize) and on `merge_group` if a merge queue
  is enabled. The emitted check context is `Required` from the GitHub Actions
  integration. The job summary records each dependency result and the workflow
  run link.
- Rechecked live on 2026-12-24: the active `main` ruleset requires both
  `SonarCloud Code Analysis` (integration `12526`) and `Required` (integration
  `15368`). A hidden or `skipped` `Required` job would count as passing, so never
  replace `if: ${{ !cancelled() }}` with `!cancelled()` as a step-only guard or
  add a condition that can evaluate false without cancellation; only the native
  `cancelled`/`failure` conclusions are non-passing and block merge.

Owner-only configuration guidance (owner approval required; agents must not
weaken gates or silently change repository settings):

- Keep the existing `main` ruleset intact with the SonarCloud app check
  `SonarCloud Code Analysis` (integration id `12526`) and `Required`
  (integration id `15368`). Any future ruleset change requires owner approval
  and re-verification that `Required` registers for the current head/run,
  fails when mandatory validation fails or cancellation occurs, and passes
  only when all mandatory checks (including exact Sonar quality-gate
  verification and native toolchain validation) succeed. Do not weaken or
  remove either required check.
- If no-affected/docs-only PRs are tested, confirm they emit the explicit
  successful `Required` result and that a failed mandatory validation cannot
  merge even when Sonar is decorated green.
- Do not add required status checks or `code_quality` rules to the all-non-main
  ruleset: targeted refs cannot receive rebased/force-with-lease updates until
  the new commit already has the required checks. Any non-main branch
  enforcement needs a design that keeps stack branch updates pushable. On
  mutable stack branches, explicit `Required` + `SonarCloud Code Analysis`
  success on the latest head/base/run remains mandatory in the agent/human
  validation workflow.
- Reconfirm the first stacked child PR's SonarCloud app decoration/attribution
  and the New Code quality-gate outcome before relying on the stack workflow,
  since repository code cannot provision or verify SonarCloud settings.
- Any change to rulesets, environments, secrets, app permissions, or workflow
  privileges is owner-approved and documented in the PR. Deployment, release,
  teardown, and privileged token workflows are not triggered directly by stack
  branches. The PR screenshot-report Pages publishing workflow remains limited
  to same-repo PRs targeting `main`; stacked `feat/**`/`fix/**`/`chore/*`
  PRs keep screenshot-diff artifacts only.
- Fork pull requests cannot obtain SonarCloud OIDC: the `Required` aggregate
  reports Sonar unavailable and stays red. Merge readiness for a fork requires
  owner-approved verification of the exact candidate and retained SonarCloud
  protection; do not add `pull_request_target` or expose secrets to make it pass.
