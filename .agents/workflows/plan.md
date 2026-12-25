# Plan

Inspect an issue and produce a concise, actionable execution plan without
changing code.

## Arguments

- Required: one issue target (`#123`, `123`, or issue URL).
- Optional: user-specified focus (for example a phase or constraint). An
  ambiguous, missing, or non-issue target stops with a short clarification.

## Steps

1. Read `.agents/workflows/README.md`, root `AGENTS.md`, `docs/PLAN.md`,
   `docs/STACKED_PRS.md`, and the other authoritative documents linked for the
   target scope.
2. Refresh the issue, its comments, related delivery epic, dependencies, and
   linked open/closed PRs or stacks when GitHub access is available. Check
   whether the work is already implemented, blocked, or owned elsewhere.
3. Identify the current acceptance criteria and constraints. Find the affected
   code, documentation, Nx projects/targets, tests, skills, and relevant
   sub-agents using the current repository state (including `nx-workspace`
   guidance when exploring Nx).
4. Decide whether the work is one independent change or genuinely dependent
   stack layers. Do not stack independent work. For each layer, name the
   scope, branch convention, affected checks, and rollback/coordination risks.
5. Check cost, security, workflow, infrastructure, and owner-approval
   boundaries. Call out anything requiring approval or separate scope rather
   than silently expanding the issue.
6. Produce the plan in the issue-plan format below. When GitHub write access is
   authorized and available, post it as a concise comment on the issue. If
   GitHub is unavailable or read-only, present the draft and explicitly state
   that it was not posted.

Do not edit files, create branches/commits, open PRs, or change code during
planning.

## Edge cases

- **Missing or ambiguous target:** report usage or ask for the specific issue;
  do not guess.
- **Closed/completed or duplicate work:** report the existing evidence and
  recommend reuse or a scoped follow-up instead of duplicating it.
- **Blocked dependency or owner decision:** state the blocker, the decision
  needed, and what can proceed safely without it.
- **No GitHub access:** use local checkout evidence, mark remote state
  unverified, and list the pending comment update.

## Output

Use concise headings: target issue/epic, observed state (verified vs
unverified), scope and acceptance criteria, dependencies/open PRs, affected
files/projects/skills, ordered steps with edge cases, stack plan (or why not),
risks/approvals, validation plan, blockers, and publication status.
