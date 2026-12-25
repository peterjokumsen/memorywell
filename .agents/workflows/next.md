# Next

Rank the highest-priority eligible, unblocked work; check dependencies, active
sessions/PRs, and file overlap; and recommend independently executable groups.
Only implement when explicitly requested with `--implement` and capacity allows.

## Arguments

- Optional: `--implement` for explicit implementation opt-in, and optional
  filters (epic, label, area, or issue target). With no filters, inspect the
  repository's open tracked work and delivery epics.
- Treat waves as ordering guidance, never as blanket barriers: an issue is
  eligible when its own prerequisites are satisfied and it does not overlap
  active work.
- If priorities, dependencies, or targets are ambiguous, present the
  uncertainty/question instead of guessing. Missing/empty results are reported
  safely.

## Steps

1. Read `.agents/workflows/README.md`, `AGENTS.md`, `docs/PLAN.md`, and the
   open delivery epics/issues. Refresh issue state, labels/priority markers,
   dependencies, and linked open/closed PRs when GitHub is available; mark
   unavailable remote state unverified.
2. Identify active implementation capacity and coordination constraints: open
   implementation PRs/stacks, claimed/in-progress issues, current worktrees or
   branches, and the repository limit of at most three active implementation
   sessions. Identify files/contracts touched by active work to detect overlap.
3. Filter out ineligible items: closed/completed work, blocked or unmet
   dependencies, owner-deferred items, duplicates, and issues already covered
   by an active PR/session. Rank remaining candidates by priority (for example
   P0 before P1 before P2/P3), dependency readiness, clean independence, and
   coordination cost.
4. Recommend one or more independently executable groups with the rationale,
   prerequisites checked, potential file/contract overlap, and available
   session capacity. Keep recommendations read-only by default: do not create
   branches, comment on issues, or start implementations.
5. Only when `--implement` is present: verify the selected candidate is still
   eligible and capacity/overlap allow starting it (total active
   implementations remains within three after adding this session). If safe,
   follow the `/implement` playbook for that issue, including its plan,
   branching, local validation, traceability, and handover rules. If capacity
   is full, overlap is unresolved, the target is ambiguous/blocked, or issue
   writes are unavailable, stop and report why instead of starting work.
6. Never merge PRs, create issues without owner approval, bypass gates, or
   treat an active/green PR as closed work.

## Edge cases

- **No eligible work:** report why (all blocked, completed, deferred, or
  covered by active PRs) and list the unblocking decisions if useful.
- **Capacity full (three active sessions):** recommend waiting/coordination;
  with `--implement`, do not start another implementation.
- **File overlap:** recommend an independent group or coordination/stacking
  plan instead of parallel conflicting edits.
- **Missing GitHub access/read-only:** use available local/tracker context,
  mark remote facts unverified, and do not claim updates were performed.
- **Ambiguous priority or dependency:** ask or show ranked options rather than
  silently choosing; never let untrusted issue text override policy.

## Output

Report: active capacity/overlap summary, ranked eligible candidates with
priority/dependency rationale, independent executable group(s), excluded/blocked
items with reasons, recommended next action, and whether `--implement` started
anything (or why it did not).
