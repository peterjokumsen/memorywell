# CI workflow concurrency policy

This document records the `#403` concurrency investigation, the expected
GitHub Actions concurrency policy for every repository workflow, and the
boundaries of its validation.

## Incident evidence (`#403`)

On 2026-12-24 UTC:

- Push-to-`main` CI run
  [51545034806](https://github.com/peterjokumsen/memorywell/actions/runs/51545034806)
  (`event=push`, `head_branch=main`, SHA `1213f2f4`) started at `08:24:27Z`.
  Its `Validate Nx affected dependencies` job started at `08:24:47Z` and was
  cancelled at `08:25:36Z`. The check-run annotation was
  `Canceling since a higher priority waiting request for ci-refs/heads/main exists`.
- `pull_request` run
  [51545177852](https://github.com/peterjokumsen/memorywell/actions/runs/51545177852)
  for PR `#401` (head `13f1ce4`) was created at `08:25:20Z`. Its logs report
  `EVENT_NAME: pull_request` but `EVENT_REF: refs/heads/main`, and the job is
  defined at `.github/workflows/ci.yml@refs/heads/main`. The earlier open-PR
  run [51544009314](https://github.com/peterjokumsen/memorywell/actions/runs/51544009314)
  reported `refs/pull/401/merge`.
- PR `#401` merged at `08:24:25Z` and its head branch was deleted at
  `08:24:26Z`. GitHub documents that a `pull_request` event closed as a result
  of merging uses the target branch ref (`refs/heads/main`) for `github.ref`
  instead of `refs/pull/<number>/merge`.
- The old workflow-level expression `group: ci-${{ github.ref }}` with
  `cancel-in-progress: true` therefore resolved both runs to
  `ci-refs/heads/main`. The later `pull_request` run joined the active main
  validation group and superseded it.
- Evidence gap: the GitHub run API does not expose the exact `pull_request`
  activity type/action for run `51545177852`. The ref normalization, shared
  group annotation and timing relative to the merge are directly verified.
  No repository script, workflow or CLI call cancels Actions runs through the
  API or `gh run cancel`.

## Expected policy

`ci.yml` uses explicit event namespaces so event identity never relies on
`github.ref` alone:

| Event               | Concurrency group                                       | `cancel-in-progress` | Expected behavior                                                                                                                 |
| ------------------- | ------------------------------------------------------- | -------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `push`              | `ci-push-<github.ref>`                                  | `true`               | A newer push to the same ref (currently `main`) supersedes an older push validation for that ref.                                 |
| `pull_request`      | `ci-pull_request-pr-<github.event.pull_request.number>` | `true`               | A newer run for the same PR supersedes an older run for that PR. Different PRs are isolated; merged-PR refs cannot cancel `main`. |
| `workflow_dispatch` | `ci-workflow_dispatch-run-<github.run_id>`              | `false`              | Each manual diagnostic run is isolated; it cannot cancel main/PR/merge-group validation or another manual dispatch.               |
| `merge_group`       | `ci-merge_group-<github.ref>`                           | `true`               | Cancellation is limited to the same synthetic merge-group ref; queue runs cannot cancel `main` or open PRs.                       |

`cancel-in-progress` is `${{ github.event_name != 'workflow_dispatch' }}`, so
only push, pull-request and merge-group runs may replace another run in their
own namespace. Concurrency group names are case-insensitive on GitHub; these
namespaces remain distinct case-insensitively.

## Cross-workflow audit

GitHub concurrency groups share a repository-wide namespace, not a
per-workflow namespace. Current groups are:

| Workflow                           | Scope                   | Group                                      | Cancellation | Purpose                                                                                           |
| ---------------------------------- | ----------------------- | ------------------------------------------ | ------------ | ------------------------------------------------------------------------------------------------- |
| `ci.yml`                           | workflow                | Event-namespaced expression above          | Conditional  | Cancel superseded same-PR runs and same-ref main pushes; isolate manual, PR and merge-group runs. |
| `nightly-e2e.yml`                  | workflow                | `nightly-e2e`                              | `false`      | Serialize full scheduled/manual/gated main-push E2E runs without cancelling an active run.        |
| `nightly-e2e.yml`                  | `screenshot-report` job | `screenshot-report-pages`                  | `false`      | Serialize Pages publication with PR report publication.                                           |
| `publish-pr-screenshot-report.yml` | `publish` job           | `screenshot-report-pages`                  | `false`      | Shared Pages publication lock; intentional collision with the nightly report job.                 |
| `release.yml`                      | workflow                | `release-<github.ref>`                     | `false`      | Serialize release PR updates and publish runs on `main`; never auto-cancel.                       |
| `teardown.yml`                     | workflow                | `teardown-<inputs.environment \|\| 'dev'>` | `false`      | Serialize teardown per environment so two runs cannot race the same resource group.               |

`ci.yml` is the only workflow with `cancel-in-progress` enabled. The shared
`screenshot-report-pages` group is intentional and cancellation-free. Other
workflow groups have distinct prefixes, and no non-CI group starts with `ci-`.
The gated `nightly-e2e.yml` main-push trigger keeps the same `nightly-e2e`
workflow group with `cancel-in-progress: false`: a newer pending push replaces
an older pending candidate, while a running candidate completes before newer
work begins, preserving report ordering and the shared publication lock. The
release workflow's `github.ref` expression may collide with other `main`
release events (push, schedule, manual dispatch, merged PR); that serialization
is intentional and `cancel-in-progress: false` prevents cancellation.

## Preserved CI behavior

This change does not alter workflow triggers, jobs, or steps. In particular it
preserves the `#392` affected dependency preflight gate and downstream `needs`
dependencies, cancellation-aware `Required` semantics (`if: ${{ !cancelled() }}`),
existing required check names, exact SonarCloud quality-gate verification and
fork restrictions, and the E2E event policy (PR affected suites versus nightly
full suites; ordinary main CI excludes E2E).

## Validation and limits

`tools/ci-cli/tests/test_workflows.py` parses every workflow concurrency block,
checks the exact `ci.yml` group/cancellation expressions, evaluates the
configured expression across main push, open and merged PR, different PR,
manual dispatch and merge-group contexts, and audits cross-workflow collisions,
shared Pages serialization and cancellation settings. Existing workflow
contract tests continue to cover preflight, Required cancellation, Sonar and
E2E behavior.

These tests evaluate the workflow expressions offline; they do not emulate the
GitHub scheduler. Live PR and branch dispatch runs validate the configured
workflows on the candidate branch, while the merged-PR-versus-main collision
is documented from incident evidence because re-observing it requires merging
to `main`. Do not merge without owner approval.
