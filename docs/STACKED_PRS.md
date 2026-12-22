# Stacked pull requests and CI quality gates

This document is the authoritative workflow for stacked pull requests and the
CI/Sonar checks that gate them. `AGENTS.md`, `docs/PLAN.md`,
`docs/TESTING.md`, and `docs/SONAR.md` link here rather than copying these
rules.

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

## Restacking, retargeting, and conflicts

1. Fetch `origin` before updating any stack PR.
2. When a parent branch changes, rebase each child onto the new parent head,
   resolve conflicts, rerun the affected checks, and push with
   `--force-with-lease`.
3. When a parent merges, retarget its child PR to `main` (or to the next
   surviving ancestor), rebase onto the latest `origin/main`, update the stack
   metadata in the description, and push with `--force-with-lease`.
4. Never use plain `--force`; never merge the parent on the owner's behalf.

CI runs on `opened`, `synchronize`, `reopened`, and `edited` pull request
events, so pushing a rebased head, retargeting the base branch, or reopening a
PR starts a fresh run on the current base/head pair. Previous green statuses
are not treated as evidence for the new candidate.

## CI scope resolution and fallback

`.github/workflows/ci.yml` checks out the actual pull request head commit
(`github.event.pull_request.head.sha`), not the synthetic merge commit. Every
platform job resolves its range through
`.github/scripts/resolve-ci-scope.sh` via `.github/actions/nx-affected`:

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
  `.github/scripts/verify-sonar-gate.sh`. That script resolves the current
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
