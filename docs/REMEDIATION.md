# Agent-driven PR validation and CI remediation

Implementation agents remain responsible for their pull request until the
required CI checks and the explicit SonarCloud quality gate pass on the latest
candidate commit. This workflow uses the existing authenticated `gh` CLI and
blocking CI watch commands; it requires no additional AI API keys, GitHub Apps,
secrets, or remediation workflows. Existing quality gates and human review and
merge approval remain unchanged.

## Validation loop

For a single PR, use the loop below immediately after local implementation.
For a planned stack, follow the stack-wide implementation sequence in
[STACKED_PRS.md](STACKED_PRS.md#stack-wide-implementation-and-validation)
and run this loop per candidate at convergence, not as a blocking barrier
between layers.

1. Push the candidate commit and confirm the PR is open.
2. Run the blocking watcher, which verifies the current PR head/base and waits
   for checks to register on that candidate before watching:

   ```sh
   ./tools/shims/ci_pr-watch \
     --pr <number> [--repo owner/name] \
     [--require-check "Tests (tools)"] [--timeout 1800] [--json]
   ```

   `pr-watch` captures `headRefOid`, `headRefName`, `baseRefName`,
   `baseRefOid` and PR state, rejects closed PRs, waits a bounded time
   (`--registration-grace`, default 1800s, bounded by the watch timeout) for
   the required checks to register on the current head unless a registered
   required check has already reached a terminal non-success state, then runs
   the blocking `gh pr checks <pr> --watch --fail-fast` command. The default
   required checks are the aggregate `Required` check and
   `SonarCloud Code Analysis` (registered by the GitHub Actions and
   SonarCloud integrations); both must be present on the current head and
   report real `SUCCESS`, including on stacked child PRs.
   `--require-check NAME` adds more named checks. An empty check list, missing
   required check, `SKIPPED`/`NEUTRAL`/cancelled state, or an external
   Sonar-only pass is never treated as success. Use `--required-only` only as
   an additional branch-protection filter; it does not diminish the default
   required checks. If `gh run watch` is preferred for one run, use
   `gh run watch <run-id> --exit-status` as the blocking equivalent.

3. A passing watch returns exit code 0. On failure it automatically runs
   `pr-diagnose` (disable with `--no-diagnose`) and prints a concise summary
   with failed check names, links, sanitized actionable error lines and log
   excerpts. The standalone diagnostic command is:

   ```sh
   ./tools/shims/ci_pr-diagnose \
     --pr <number> [--repo owner/name] [--max-log-chars 6000] \
     [--max-total-chars 24000] [--output diagnostics.json]
   ```

   The JSON result includes PR/head/base identity, pass/fail/pending summary,
   and per-failure sanitized logs retrieved with
   `gh run view <run-id> --job <job-id> --log-failed`. External checks such as
   `SonarCloud Code Analysis` have no Actions job log; their check link and
   description are included for direct inspection.

4. Fix root causes on the affected files, run relevant local checks, push, and
   revalidate the new candidate with `pr-watch`. Never weaken CI/Sonar gates,
   add suppressions or exclusions, reduce coverage, or skip tests to obtain
   green results.

### Exit codes and failure handling

| Code | Meaning                                                    | Action                                                                  |
| ---- | ---------------------------------------------------------- | ----------------------------------------------------------------------- |
| 0    | All watched checks passed on the current candidate         | Stop; human review/merge remains                                        |
| 1    | Checks failed or a required check did not report `SUCCESS` | Read diagnostics, fix root cause, push, revalidate                      |
| 2    | Invalid input, `gh` error or malformed response            | Fix environment/arguments; do not assume green                          |
| 3    | PR closed/merged                                           | Stop; do not remediate a closed PR                                      |
| 4    | Head SHA changed during validation (stale checks)          | Rerun against the latest head candidate                                 |
| 5    | Base branch/commit changed (retarget/restack/stale base)   | Restack/retarget and rerun validation                                   |
| 6    | Expected checks did not register within registration grace | Verify CI triggered for the head; inspect workflow/registration blocker |
| 7    | Three remediation attempts exhausted for this PR           | Stop automatic fixes and hand over with evidence                        |
| 124  | Watch timeout or cancellation via timeout                  | Inspect latest candidate/run status and continue with a bounded budget  |
| 130  | Watch cancelled (Ctrl-C/signal)                            | Resume with any remaining attempt budget                                |

Stacked child PRs target supported stack parent branches; `pr-watch` does not
assume `main`. Always validate against the candidate's current head and base,
because stacked cumulative checks change after parent updates, rebases,
retargeting, or stale-run cancellation. Do not reuse check results from an
earlier head or base. Even though mutable stack branches have no ruleset gate
to keep rebases pushable, both `Required` and `SonarCloud Code Analysis` must
be registered and genuinely successful on the latest candidate before a stack
merge is considered validated. For fork PRs, SonarCloud is intentionally
unavailable (no OIDC token); `Required` fails with that explicit reason and no
agent may bypass it—the owner must approve verification of the exact candidate.
No workflow, secret, App or AI provider configuration is added by this process.

## Stack-wide remediation pass

- Once the planned stack exists, capture all current open PR numbers, stack
  positions, head/base SHAs and attempt budgets. Use existing blocking
  watchers for each current candidate, concurrently if the execution
  environment supports it or in dependency order otherwise. Do not
  introduce sleep/poll loops, wait for human merges, or treat a green tip
  as verification of other layers.
- Gather actionable diagnostics for current failures; distinguish shared
  cumulative findings from child-specific findings. Fix a shared root cause
  in the earliest layer that owns it, not by masking it in a descendant.
  Batch related scoped fixes, run local checks and record each actual
  remediation attempt against the PR being corrected before changing it.
  Preserve the three-attempt per-PR cap. A mechanical descendant restack
  or rerun alone is not a separate remediation attempt; never reset or
  bypass an exhausted budget.
- Use the documented gh stack rebase/sync/push flow after parent changes;
  refresh all affected candidate identities, discard stale findings and
  revalidate any changed head/base. Avoid unnecessary re-pushes of unchanged
  layers. Retain only evidence tied to the exact current candidate.
- Repeat within each PR's remaining budget until every open layer has
  genuinely passed both required checks. Record the stack-wide check
  matrix and blockers in the issue. If attempts or environment access
  are exhausted, hand over with evidence rather than claiming readiness.
  Human review and merge remain separate; revalidate after owner merges
  or retargeting as required.

## Attempt limit and resumable handover

Remediation is limited to **three attempts per PR**, including across new
commits and session handovers. Record each attempted remediation before making
changes and stop when the limit is reached:

```sh
./tools/shims/ci_attempts status --pr <number>
./tools/shims/ci_attempts record --pr <number> \
  --head-sha <40-char-head-sha> --outcome failed --note "short evidence"
```

`attempts record` exits with code 7 once three attempts exist and refuses to
record a fourth. State is stored atomically per `repo#PR` under
`.git/memorywell-ci/attempts.json` in the git common directory (shared across
linked worktrees), keyed only by PR so attempts survive new commits. Override
the location with `--state-file` or `MEMWELL_CI_STATE_FILE` for a shared
handover path; state is never committed. Do not reset the count automatically;
clearing it requires owner authorization.

### Resumable handover procedure

1. Run `attempts status --pr <number>` and the PR snapshot via `pr-watch` or
   `gh pr view <number> --json headRefOid,baseRefName,baseRefOid,state`.
2. Record the attempt outcome (for example `failed` or `handover`) with the
   current head SHA and a short note.
3. In the issue/PR handover comment, record: PR URL/number, branch/stack
   position, current head and base SHAs, attempt count/remaining budget, last
   failed check names/run links, diagnostic artifact path or key error lines,
   and the next concrete action.
4. The next session or worktree reads this document, uses the same state file
   (or shared `MEMWELL_CI_STATE_FILE`), rechecks the latest candidate, and
   continues only if attempts remain. Never replay stale failure logs against a
   newer head/base.

## Execution environment limitations and fallback

- Requires an authenticated `gh` CLI with network/API access, a git checkout,
  and Python 3.11. If `gh` is unavailable/unauthenticated or the environment
  cannot reach GitHub, `pr-watch`/`pr-diagnose` cannot observe checks; no new
  secrets or workflow automation may be added to work around this.
- Check registration depends on CI being triggered for the candidate. If
  checks never register, verify the PR head event/workflow permissions rather
  than treating missing checks as passing.
- Actions job logs can be unavailable (permissions, expiry, or external
  checks); inspect the check link directly. Logs are sanitized and truncated to
  bound context and avoid credential leakage.
- Without the helper tooling, use the blocking manual fallback:

  ```sh
  gh pr checks <number> --watch --fail-fast
  gh run watch <run-id> --exit-status
  gh run view <run-id> --job <job-id> --log-failed
  ```

  Track attempts manually in the handover comment (maximum three per PR),
  preserve required CI/Sonar gates, and leave review/merge to humans.

## Verification

```sh
pnpm exec nx run ci-cli:lint
pnpm exec nx run ci-cli:test
pnpm exec nx run ci-cli:test:coverage
```

Tests cover blocking watch invocation, default `Required`/`SonarCloud Code
Analysis` registration and real-success enforcement (including skipped,
neutral, missing and empty check lists), stale head and changed-base
detection, closed/cancelled/timeout handling, sanitized log retrieval,
external-check passthrough, persisted attempt limits across commits and
handovers, image applicability, mandatory coverage verification, and the CI
scope/Sonar/release tooling. No workflow, secret, App or AI provider
configuration is added by this process.
