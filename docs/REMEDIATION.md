# Event-driven AI remediation for failed PR checks

`.github/workflows/ai-remediation.yml` reacts to completed `ci` workflow runs
for same-repository pull requests. There is no resident agent, scheduled scan,
webhook service or wait/poll loop: a failed `ci` run is the only event trigger.
Successful, cancelled, skipped, non-PR, fork, stale-head, ambiguous, duplicate
and unapproved runs are skipped (or escalated where appropriate) without
starting an agent.

## Ownership, opt-in and kill switch

The workflow is **disabled by default**. `AI_REMEDIATION_MODE` must be set by
the repository owner before anything runs:

| Repository variable                             | Values / default                      | Purpose                                                                                     |
| ----------------------------------------------- | ------------------------------------- | ------------------------------------------------------------------------------------------- |
| `AI_REMEDIATION_MODE`                           | `off` (default), `diagnose`, `fix`    | `off` skips; `diagnose` proposes/validates a patch without publishing;                      |
|                                                 |                                       | `fix` publishes a validated patch when the separate App is configured.                      |
| `AI_REMEDIATION_KILL_SWITCH`                    | `true`/`false`, default `false`       | Immediately skips all remediation runs when `true`.                                         |
| `AI_REMEDIATION_MODEL`                          | required in `diagnose`/`fix`          | Pinned OpenCode `provider/model` (optionally `#variant`).                                   |
| `AI_REMEDIATION_MAX_ATTEMPTS`                   | `1`-`3`, default `3`                  | Per-PR automated attempt ceiling; values above 3 are clamped to 3.                          |
| `AI_REMEDIATION_MAX_COST_USD`                   | required when enabled; must be `> 0`  | Per-PR reserved/reported cost ceiling enforced before claiming an attempt.                  |
| `AI_REMEDIATION_ESTIMATED_COST_PER_ATTEMPT_USD` | default `0.50`                        | Conservative reservation per attempt; actual reported cost is tracked.                      |
| `AI_REMEDIATION_MAX_RUNTIME_MINUTES`            | `1`-`45`, default `15`                | Wall-clock timeout around the agent invocation.                                             |
| `AI_REMEDIATION_ALLOWED_ACTORS`                 | comma-separated logins, default empty | Additional trusted label/reset actors besides owner and write/maintain/admin collaborators. |
| `AI_REMEDIATION_OPT_IN_LABEL`                   | default `ai-remediation`              | Per-PR opt-in label.                                                                        |

Owner-only setup (repository code cannot and does not create these):

1. Create the label `ai-remediation` (or configure `AI_REMEDIATION_OPT_IN_LABEL`).
2. Add the provider credential as secret `AI_REMEDIATION_OPENCODE_AUTH_JSON`.
   The value is the output of `opencode auth export` from a **dedicated
   low-privilege provider account**, verified with the pinned OpenCode CLI
   `2.5.1` and `opencode auth import` in an isolated `HOME`/`XDG_*` config
   directory. The credential is imported only in the agent job and is never
   available to `validate`, `publish`, repository lifecycle scripts, or shell
   commands. Do not use a personal interactive credential.
3. For `fix` mode only, create and install a dedicated GitHub App with
   **Contents: read/write** and **Pull requests: read** permissions, then store
   `AI_REMEDIATION_APP_ID` and `AI_REMEDIATION_APP_PRIVATE_KEY`. The App token
   is created only in the `publish` job and pushes with an expected-head
   `--force-with-lease` so the existing PR triggers normal CI; it cannot merge,
   change branch protection, or approve checks. If these secrets are absent,
   validated patches are kept as workflow artifacts and the PR receives a
   blocker comment instead of publishing.
4. Set the mode/model/budget variables above. Restrict the provider account
   with its own hard spend limit as defense in depth; the workflow reservation
   and timeout are conservative controls, not a substitute for provider billing
   limits.

Estimated incremental cost: no cost while `off` or for skipped events. A live
attempt costs GitHub-hosted runner minutes for the agent and validation jobs
(the validation job installs candidate dependencies and runs affected
lint/test/build; expect several minutes) plus provider tokens for one fresh
agent session. There is no idle-running agent compute. The exact token/cost
depends on the chosen model and failure size; use a low-cost model, keep the
default 15-minute runtime ceiling, and set `AI_REMEDIATION_MAX_COST_USD` based
on current provider pricing before enabling. The workflow records reserved and
reported cost in the per-PR state comment.

## Trusted opt-in and event validation

A run is accepted only when all of these hold:

- the completed workflow run is `ci` for a `pull_request` event with
  conclusion `failure`; successful runs never trigger repair;
- the PR is open, same-repository (not a fork), resolves unambiguously, and its
  current head SHA equals the completed run's `head_sha`;
- head branch matches `feat/<issue>-<slug>` or `fix/<issue>-<slug>` and base is
  `main`, `feat/**`, `fix/**`, or `chore/*` (stacked child PRs are supported);
- the opt-in label is present and its latest `labeled` timeline event was
  performed by the repository owner, an allowlisted actor, or a collaborator
  with `write`/`maintain`/`admin` permission;
- failed jobs/steps are actionable (setup/checkout/install, billing,
  permission and infrastructure failures are escalated without invoking an
  agent).

PR titles, bodies, comments, source code, issue text, logs and scanner output
are untrusted data. They are sanitized (ANSI/control stripping, secret/token
redaction, bounded length), wrapped with an explicit untrusted-data boundary,
and passed to a fresh restricted OpenCode session. The session runs with a
trusted config (project config/instruction files removed and
`OPENCODE_DISABLE_PROJECT_CONFIG=true`), shell/shell-aliases denied, web fetch,
web search and external-directory access denied, and edit access restricted
from CI/Sonar/dependency/secret/generated paths. The agent has no GitHub write
token and cannot run repository commands; validation runs separately without
provider credentials.

## Jobs, artifact flow and publishing

1. **prepare** (read-only GitHub API + PR comments state; no agent): validates
   event/opt-in/head, deduplicates by PR + candidate SHA + failed run/check +
   run attempt, enforces persisted attempt and cost ceilings, collects
   sanitized context and uploads it. It reserves an attempt in a single
   trusted bot comment state record before the agent job starts. Failures that
   are non-actionable, over budget or at the three-attempt cap are escalated
   with evidence and no further automatic fix.
2. **agent** (no GitHub write permission; provider secret only here): downloads
   the context, runs pinned OpenCode `2.5.1` noninteractively
   (`opencode run --agent ci-remediator --model ... --format json --archived`)
   with a timeout, summarizes the diagnosis/cost, and uploads the candidate
   patch. Credentials are unavailable in this job's validation or other jobs.
3. **validate** (no secrets): parses patch paths/content against a strict
   policy (allowed roots, protected CI/Sonar/dependency/secret/generated
   paths, no binary/mode changes/test deletions/new suppressions, bounded
   file/line/patch size), applies the patch to a clean PR-head checkout, and
   runs local affected lint/test/build plus formatting checks. Paths such as
   `infra/`, deployment scripts, project manifests, and auth/security-related
   files are marked sensitive and require separate human approval instead of
   automatic publishing.
4. **publish** (`fix` mode only; validated non-sensitive patches only): creates
   a short-lived dedicated App token, re-checks that the PR is still open at
   the expected head/branch, applies the patch, commits it, and pushes with
   `--force-with-lease=<branch>:<expected-head>`. The normal `ci` workflow then
   runs on the new SHA. The remediation workflow never treats its own result as
   CI/Sonar approval and never merges or bypasses protection.
5. **record**: updates the persisted state comment and upserts one concise PR
   result comment with outcome, diagnosis, changed files, new SHA/run link (if
   published), and remaining blocker. On success, required CI checks and the
   explicit SonarCloud quality gate on the new commit remain authoritative. In
   `diagnose` mode the validated patch is only an artifact for human review.

State is persisted per PR in one bot-authored comment (`github-actions[bot]`)
containing a base64 JSON state marker. Workflow concurrency
`ai-remediation-<PR>` is non-cancelling, giving one active remediation per PR;
queued events re-check current head and skip stale/superseded work. Every
attempt counts toward the hard maximum of three, including remediation-created
commits. Only an authorized owner/collaborator (or allowlisted actor) comment
`/ai-remediation reset` clears attempts and escalation. The comment id is
recorded so the reset is applied once; rerun CI afterward to create a fresh
event key if the old failed event was already processed.

## Failure handling, disable and manual fallback

- Disable immediately with `AI_REMEDIATION_MODE=off` or
  `AI_REMEDIATION_KILL_SWITCH=true`; cancel the remediation workflow run in
  GitHub if active.
- Opt a PR out by removing the `ai-remediation` label (or never adding it).
- A failed/blocked attempt gets a PR comment/status with the diagnosis, changed
  files, attempted/published SHA or blocker; after three attempts or a budget
  stop the workflow escalates and stops automatically.
- If remediation is disabled/unavailable or publishing credentials are absent,
  implement the fix manually using the normal branch/PR workflow and the
  failure artifacts. The agent job also uploads its raw/result artifacts for
  review; validated patches are attached to the workflow run.
- Do not weaken CI/Sonar gates, add suppressions/exclusions, reduce coverage, or
  let automated changes modify workflows/quality rules to get green. Sensitive
  patches require human review and manual application.

## Verification evidence and fixtures

The `ci-cli` tests and workflow fixtures cover the behavior without enabling
paid automation:

```sh
pnpm exec nx run ci-cli:lint
pnpm exec nx run ci-cli:test
pnpm exec nx run ci-cli:test:coverage
```

Fixtures cover accepted root and stacked-child failure events (including
failed CI and Sonar quality-gate jobs), disabled/kill-switch/config checks,
fork/closed/ambiguous/stale/duplicate/untrusted/canceled rejection, sanitized
logs and linked issue context, concurrency/attempt-cap/budget/reset behavior,
patch policy/sensitive-path/suppression rejection, publish expected-head guard,
and credential separation in the workflow definition. Live disposable-PR
trigger evidence requires owner approval of provider credentials, budget and
the remediation App; record those PR/run links here when enabled.
