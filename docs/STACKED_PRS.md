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
(`github.event.pull_request.head.sha`), not the synthetic merge commit. Every
platform job resolves its range through
`tools/ci-cli` (`memwell_ci resolve-scope`) via `.github/actions/nx-affected`:

- **Incremental range:** merge-base of the immediate PR base (`base.sha`) and
  the candidate head.
- **Cumulative range:** merge-base of `origin/main` and the candidate head,
  which contains the parent and child changes for a stacked PR. Jobs run the
  cumulative affected scope, which covers the incremental child scope, and
  record both bases in the job summary.
- **Full fallback:** when the head/base is missing or unavailable, history is
  shallow, a merge-base fails, a direct base is not an ancestor, or the
  cumulative base is not an ancestor of the immediate base merge-base, the
  action runs every project for that platform with `run-many` instead of
  skipping work.

Affected CI runs pass `--skip-nx-cache` so a cached green result cannot stand
in for validation of the current candidate. Required job/check names, target
sets, and coverage configurations are preserved.

## SonarCloud on stacked PRs

- Same-repository PRs run SonarCloud analysis with explicit current-PR
  parameters (`sonar.pullrequest.key/branch/base`, GitHub provider/repository,
  and `sonar.scm.revision`) and read metrics from the cumulative test
  coverage artifacts.
- Main-targeted PRs use `sonar.pullrequest.base=main`. For PRs targeting other
  supported base branches (`feat/**`, `fix/**`, `chore/*`), SonarCloud pull
  request analysis targeting a short-lived branch is unreliable, so CI uses
  the **explicit cumulative fallback**: `sonar.pullrequest.base=main`, which
  evaluates parent and child changes together. The job log records when the
  fallback is used.
- CI waits for the quality gate (`sonar.qualitygate.wait=true`) and then runs
  `tools/ci-cli` (`memwell_ci verify-sonar-gate`). The command resolves the current
  Compute Engine task, requires `SUCCESS`, takes its `analysisId`, and fails
  unless `api/qualitygates/project_status` returns `OK` for that exact
  analysis. Missing metadata, a failed/cancelled task, timeout, or a
  non-`OK`/unverified gate fails the job; it is never reported as passed.
- Fork PRs skip the Sonar job because GitHub does not grant `id-token: write`
  to fork-triggered workflows; existing secretless/fork safety and scanner
  scope are unchanged.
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

Checked on 2026-12-22 via the GitHub API after the owner updates:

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
  `pull_request` targets for `feat/**`, `fix/**`, and `chore/*`, and humans
  must verify required checks before merging stacked PRs (agents never merge).
- Neither ruleset currently requires the other GitHub Actions CI checks. Those
  check names are: `Lint & formatting`, `Tests (dotnet)`, `.NET formatting`,
  `Tests (web)`, `Tests (agnostic libs)`, `Tests (tools)`,
  `IaC build (bicep)`, `Shell scripts`, `Conformance (boundaries & tags)`,
  `Docs (duplication)`, and `SonarCloud analysis`.

Owner-only configuration guidance (owner approval required; agents must not
weaken gates or silently change repository settings):

- Keep the existing `main` ruleset intact. Optionally add the other CI workflow
  checks above as required checks on `main` if those gates should block merges
  too.
- Do not add required status checks or `code_quality` rules to the all-non-main
  ruleset: targeted refs cannot receive rebased/force-with-lease updates until
  the new commit already has the required checks. Any non-main branch
  enforcement needs a design that keeps stack branch updates pushable.
- Reconfirm the first stacked child PR's SonarCloud app decoration/attribution
  and the New Code quality-gate outcome before relying on the stack workflow,
  since repository code cannot provision or verify SonarCloud settings.
- Any change to rulesets, environments, secrets, app permissions, or workflow
  privileges is owner-approved and documented in the PR. Deployment, release,
  teardown, and privileged token workflows are not triggered directly by stack
  branches. The PR screenshot-report Pages publishing workflow remains limited
  to same-repo PRs targeting `main`; stacked `feat/**`/`fix/**`/`chore/*`
  PRs keep screenshot-diff artifacts only.
