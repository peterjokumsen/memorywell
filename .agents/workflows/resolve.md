# Resolve

Resolve authorized review or CI findings on a PR/issue, using the existing
agent CI validation skill/tooling, fixing the earliest owning layer and
revalidating every affected candidate within the persisted attempt cap.

## Arguments

- Required: one PR target or issue target (`#123`, `123`, or URL), optionally
  with specific review/CI findings to resolve.
- If an issue maps to multiple PRs, resolve the owning layer/PR or the whole
  authorized stack as appropriate; if the target is missing or ambiguous, ask
  before changing anything.

## Steps

1. Read `.agents/workflows/README.md`, `AGENTS.md`, `docs/REMEDIATION.md`,
   `docs/STACKED_PRS.md`, and `.opencode/skills/agent-ci-validation/SKILL.md`.
2. Refresh the PR/stack candidate metadata (state, head/base refs and SHAs) and
   check the persisted budget before making changes:

   ```sh
   ./tools/shims/ci_attempts status --pr <n>
   ```

   If the PR is closed/merged, stop. If attempts are exhausted (3/3), stop
   automatic fixes and hand over the evidence instead of retrying or resetting.

3. Run the blocking current-candidate validation watcher:

   ```sh
   ./tools/shims/ci_pr-watch --pr <n>
   ```

   Read its sanitized diagnostics; use `./tools/shims/ci_pr-diagnose --pr <n>`
   for deeper logs when needed. For review findings, verify they still apply to
   the current head and map them to the earliest owning stack layer. Never fix
   stale findings from an older head/base.

4. Before changing files for a remediation, record the attempt as documented
   (for example `ci_attempts record --pr <n> --head-sha <full-sha> --outcome
failed --note "<short reason>"`); a fourth record exits 7 and must not be
   bypassed. A mechanical descendant restack/rerun alone is not a separate
   remediation attempt, but never reset or evade an exhausted budget.
5. Fix the root cause on the earliest owning layer with the smallest safe
   change; do not mask shared failures in a descendant or weaken gates,
   suppressions, exclusions, coverage, or tests. Run the applicable local
   checks from the `/validate` playbook with `NX_NO_CLOUD=true` by default and
   commit/push with the stack workflow (`gh stack sync`/`rebase`/`push` with
   per-branch `--force-with-lease`), never plain force-push or merge.
6. Restack/retarget any invalidated descendants and revalidate every changed
   current candidate with `ci_pr-watch`. Require registered real `SUCCESS` for
   `Required` and `SonarCloud Code Analysis` on the exact head/base; stale,
   skipped, neutral, missing, cancelled, or external-only Sonar results are not
   passes. Repeat within the remaining budget.
7. Update the issue/epic with the attempted fix, current heads/bases, check
   links and attempt count, and post a resumable handover with blockers and
   next action. For stack-wide remediation, record the matrix for every open
   layer; human review and merge remain owner-only.

If the helper tooling is unavailable (no authenticated `gh`, no network, or no
shims), use the documented manual fallback (`gh pr checks --watch --fail-fast`,
`gh run watch <run-id> --exit-status`, `gh run view --log-failed`) while
tracking attempts manually in the handover; do not claim remote verification
that did not happen. `/monitor-ci` is Nx Cloud-specific observation and never a
substitute for these checks or the attempt cap.

## Edge cases

- **Exhausted budget (exit 7):** stop, preserve evidence, and hand over.
- **Closed/merged PR (exit 3):** do not remediate.
- **Stale head (exit 4) or changed base (exit 5):** refresh/restack and rerun
  against the new candidate instead of reusing old results.
- **Checks not registered (exit 6):** verify workflow trigger/registration;
  missing checks are blockers, not passes.
- **Timeout/cancel (124/130):** inspect current status and continue only within
  the remaining budget.
- **Fork or missing Sonar, no-cloud, or missing GitHub access:** report the
  explicit limitation and owner action needed; do not bypass the gate.

## Output

Report: PR/issue and stack position, current head/base SHAs, findings addressed
or rejected with rationale, earliest owning layer changed, local checks run,
remediation attempt count/remaining budget, exact CI/Sonar links and status,
restacked descendants, and any blockers/next action.
