# Housekeeping

Reconcile issue/epic/PR records with verified evidence, checklists, blockers,
dependencies, and stale handovers. Dry-run/read-only by default; issue updates
require an explicit apply request.

## Arguments

- Optional: one or more epic/issue/PR targets (`#278`, `#477`, URLs, or a
  short list). With no target, ask for the epic/issues to reconcile rather
  than scanning or mutating every open issue.
- `apply` explicitly authorizes the verified issue/tracker updates described
  in the dry-run. Without `apply`, make no mutations.
- If a target is missing or ambiguous, ask before proceeding.

## Steps

1. Read `.agents/workflows/README.md`, `AGENTS.md`, `docs/PLAN.md`,
   `docs/STACKED_PRS.md`, and `docs/REMEDIATION.md`.
2. Gather read-only state for the target(s) and linked items: issue/epic body
   and comments, labels/status, checklists, dependencies, linked PRs and
   stacks, current head/base SHAs, check outcomes, merge state, and any
   persisted remediation attempt counts that matter to the handover. Mark
   unavailable or unauthenticated GitHub data as unverified.
3. Compare recorded state with evidence:
   - merged PRs/commits vs unchecked or stale checklist items;
   - open PRs with green checks vs merge/closure claims (a green or open PR
     must not close an issue or be treated as merged);
   - stale handover comments/head SHAs/CI links vs current candidates;
   - duplicate or overlapping issues/PRs and linked dependencies/blockers;
   - owner-approved deferrals, unresolved acceptance choices, and items that
     remain open after merge.
4. Build a concise dry-run reconciliation plan per item: current state,
   verified evidence links, proposed comment/checklist/status/label update,
   deduplication recommendation, and anything that should stay untouched.
   Keep owner deferrals and explicit choices intact; do not invent completion
   or reset remediation budgets.
5. If and only if `apply` was explicitly requested, re-fetch each target just
   before editing, apply only the minimal reviewed updates (comments,
   checklists, or status where policy permits), preserve concurrent edits and
   existing decisions, and report anything skipped due to conflicts. Do not
   close on green/unmerged PRs, do not close with unresolved acceptance
   choices, do not merge, and do not alter rulesets/secrets/owner settings.
6. Record what changed or remains pending. If GitHub is unavailable/read-only,
   provide the pending updates explicitly as unpublished and reconcile later.

## Edge cases

- **No GitHub access/read-only:** produce a local dry-run report with remote
  facts marked unverified; do not claim edits were applied.
- **Concurrent edit detected:** preserve the other change, report the conflict,
  and skip the conflicting update unless re-planned.
- **Merged but criteria unresolved or owner deferral:** keep the item open and
  state the outstanding owner decision; never infer closure from a merge alone.
- **Green/open PR:** never close an issue or treat it as delivered.
- **Exhausted attempts or stale CI:** report the persisted attempt state and
  current candidate mismatch; do not reset counts or reuse old evidence.
- **Duplicate work:** link and recommend consolidation; do not delete or close
  without evidence and explicit authorization where required.

## Output

Report the dry-run or applied update list with evidence links, preserved
owner decisions/deferrals, duplicates/dependencies found, skipped/conflicting
updates, unverified items, and next actions.
