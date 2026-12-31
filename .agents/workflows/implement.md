# Implement

Execute an issue end to end through locally validated, genuinely dependent
stack layers, and keep the issue, epic, and PR record resumable. Never merge.

## Arguments

- Required: one issue target (`#123`, `123`, or issue URL) and optional focus
  or constraint from the user.
- If the issue is missing, ambiguous, closed as already delivered, or blocked
  by an unresolved owner decision, stop with a short explanation instead of
  guessing scope.

## Steps

1. Read `.agents/workflows/README.md`, root `AGENTS.md`, `docs/PLAN.md`,
   `docs/STACKED_PRS.md`, `docs/REMEDIATION.md`, and the relevant testing,
   Nx, Sonar, or worker documents. Load applicable existing skills/sub-agents
   rather than creating new policy.
2. Refresh the issue, its comments, delivery epic, dependencies, acceptance
   criteria, linked PRs, and active stacks when GitHub is available. Check for
   existing branches/PRs and overlapping work. Record the current status and
   coordinate with any existing stack instead of duplicating it.
3. Ensure the ordered plan comment exists (use the `/plan` contract if needed),
   then proceed immediately unless a documented blocker requires an owner
   decision. Keep every edit within the issue's documented scope.
4. Select a dedicated branch/worktree and stack position: use
   `feat/<issue>-<slug>` or `fix/<issue>-<slug>` from the latest `origin/main`
   for independent work, or from the parent branch head for a genuine stack
   dependency. Use `gh stack init`/`add` for stack tracking. Never commit to
   `main`; do not stack independent work.
5. Implement the smallest idiomatic change that satisfies the acceptance
   criteria. Reuse existing skills and tools; preserve generated-file,
   dependency, workflow, infrastructure, security, cost, and owner-approval
   boundaries. Do not add stubs, dead code, secrets, paid services, or
   untracked automation.
6. Validate each layer locally before advancing using the `/validate` playbook:
   resolve real affected Nx projects/targets, run applicable lint/build/
   `format:check`/tests/coverage/docs checks, and use `NX_NO_CLOUD=true` by
   default. Fix failures at the root cause; record exact commands and
   outcomes. Do not wait for remote CI between stack layers.
7. Commit small conventional commits (imperative, max 72 chars). For planned
   stacks, implement all dependent layers locally, keeping each layer
   independently deliverable with its own scope, tests, and PR metadata. Use
   `gh stack sync`/`rebase`/`push` and per-branch `--force-with-lease`; never
   plain `git push --force`.
8. Publish or update one issue-scoped PR per documented phase/layer, including
   dependency, stack position, base/head SHA, and validation evidence.
   Before publishing, verify `./tools/shims/sonar-local --version` and run
   `./tools/shims/sonar-local` for read-only shared preflight when available
   and authorized; report `blocked`, `unavailable`, `gate-failed`, `findings`
   or advisory status explicitly and never treat offline `not-evaluated`
   capability or a local preflight as authoritative. Use `--submit` only with
   explicit cloud-upload consent and a clean isolated candidate. Intermediate
   stack PRs use `Refs #<n>`; closing references apply only when the work
   reaches the default branch. Never merge, run `gh stack merge`, or bypass
   protection. Still verify exact-head `Required` and `SonarCloud Code
Analysis` after pushing.
9. After all planned layers exist, run the stack-wide convergence pass from
   `docs/STACKED_PRS.md` and `docs/REMEDIATION.md`: snapshot every current
   head/base, check persisted attempts with `ci_attempts`, validate candidates
   with blocking `ci_pr-watch`, diagnose failures with `ci_pr-diagnose`, fix
   shared causes in the earliest owning layer, restack affected descendants,
   and revalidate changed candidates. Respect the three-attempt cap per PR and
   never reuse stale candidate evidence.
10. Post milestone comments on the issue and delivery epic when facts change,
    and finish with a resumable handover: status, completed work/decisions,
    validation commands/results and exact CI/Sonar links, PR/stack/head/base
    and attempt budget, plus outstanding blockers and next actions. Mark
    checklists complete only with verified evidence.

## Edge cases

- **GitHub unavailable or read-only:** continue local implementation if it is
  safe, mark remote state and PR/issue updates unverified/unpublished, and
  record the pending actions in the handover.
- **No-cloud or Cloud failure:** keep validating locally with
  `NX_NO_CLOUD=true`; never treat a skipped task or unavailable cache as green.
- **Stale/closed/retargeted PR or changed base:** refresh candidate identity,
  restack or retarget, and discard outdated check claims.
- **Exhausted attempt budget:** stop remediation at 3/3 and hand over evidence;
  do not reset or bypass the persisted count.
- **Approval or dependency blocker:** stop the affected layer, preserve any
  already-valid local work, and record the decision/owner needed.

## Output

Report: issue/epic refreshed, branch/stack and PRs with head/base SHAs,
implemented scope, local validation commands/results, remote CI/Sonar status
and attempt counts, issue/epic updates, and remaining blockers/next steps.
