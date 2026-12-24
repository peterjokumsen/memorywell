# Release Process

MemoryWell uses [Nx Release](https://nx.dev/features/manage-releases) with
Conventional Commits to version projects independently.

## Configuration

- `nx.json` → `release` configures independent per-project versioning,
  conventional-commit-driven bumps, and per-project changelogs.
- `./tools/shims/workspace-release publish` creates tags
  (`{projectName}@{version}`) and
  GitHub Releases after release PRs merge.
- `./tools/shims/workspace-release pr-body --base-sha <base> --head-sha <head>`
  renders the release PR description from the version changes between commits.
- `./tools/shims/ci_release` runs first releases at `0.1.0` for untagged
  projects and conventional releases for tagged projects. It passes
  `--git-push=false` to Nx Release so the workflow decides when to push.
- Each releasable project has a `package.json` with a `version` field that Nx
  updates.

## Automation

`.github/workflows/release.yml` previews releases on pull requests to `main`,
updates one batched release PR on a weekly schedule (Monday 06:00 UTC) or a
non-dry-run manual dispatch, and supports manual preview dispatch. Version-bump
PR regeneration runs on that cadence instead of every push to `main`, so
package version and changelog changes do not invalidate Nx caches on every
feature merge. The workflow keeps a single stable `release/next` branch and
pull request for pending releases:

1. **Preview:** Pull requests to `main` run `nx release --dry-run` without
   creating branches, commits, tags, or GitHub Releases. The preview job uses
   read-only `contents` permission and the read-only Nx Cloud environment.
2. **Batch updates:** On the weekly schedule (Monday 06:00 UTC) or a
   non-dry-run manual dispatch, the release job checks out a local
   `release/next` branch at the latest `origin/main`, then regenerates version
   and changelog changes with `./tools/shims/ci_release`.
3. **Non-releasable runs:** If Nx produced no commit, the job exits without
   pushing or modifying the remote `release/next` branch or its PR.
4. **Releasable runs:** Changelogs are formatted, the job force-pushes
   `release/next`, regenerates the full PR body with
   `workspace-release pr-body`, and either creates the release PR or updates the
   existing `release/next` PR in place. The PR body lists every updated project
   with its previous and new version, plus a note that tags and GitHub Releases
   publish after merge.
5. **Auto-merge:** Squash auto-merge is enabled with no additional hold gate.
   Once any required workflow-run approval is granted and checks pass, the PR
   merges.
6. **Publish:** The app-token merge emits a normal `push` event on `main`. The
   push trigger runs only the publish job for the release commit subject,
   creating project tags and GitHub Releases pointing at that commit. Ordinary
   pushes do not trigger version bumps.

Workflow concurrency (`release-${{ github.ref }}`, no cancellation) serializes
runs for `main` (scheduled/manual release updates and release-commit publishes)
so release PR updates and publishing do not race.

Only projects with changes since their last release tag are released. Version
bumps reach `main` only through the auto-merged release PR from a scheduled or
manual release run, so ordinary pushes to `main` do not churn version inputs
and direct pushes remain blocked by branch protection.

### Nx Cloud setup

Every Nx-running job calls `.github/actions/nx-cloud-setup` before its first Nx
command. CI defaults to no-cloud (`NX_NO_CLOUD=true`); opting in requires
repository variable `NX_CLOUD_ENABLED=true` or workflow_dispatch input
`enable-nx-cloud`. The action runs `pnpm exec nx-cloud start-ci-run
--no-distribution` only when opted in and a token is present. It safely skips
by default, when `NX_NO_CLOUD=true`, when distributed worker orchestration owns
the run, or when no token is available (for example fork pull requests and
`github-pages`-only jobs). Opt-in cloud failures use the first-failure
circuit-breaker fallback described in [`CI_REPORTING.md`](CI_REPORTING.md);
task failures are preserved. Release previews keep the `nx-cloud-read`
environment; scheduled/manual release and release-commit publish jobs on
`main` keep `nx-cloud-main` for opt-in runs. Restores of `.nx/cache` come from
trusted main runs; release jobs never write the shared cache.

### Approval behavior

Release PRs are created and auto-merged by a GitHub App. Repository workflow
settings may still require a human to approve GitHub Actions runs for the PR.
Auto-merge stays pending until those runs are approved and required checks
succeed. Later scheduled/manual release runs that update the existing PR may
require approving the new workflow runs.

### Branch cleanup

The cleanup job runs when a `release/next` pull request is closed. It deletes
the `release/next` branch whether the PR was merged or closed without merging;
the next scheduled/manual release run recreates it cleanly from the latest
`main`.

## Manual dispatch

Pull requests always run a dry-run preview. Manual dispatch supports the
`dry-run` input to preview version bumps and changelogs without pushing
`release/next`, opening or editing the release PR, or enabling auto-merge. A
non-dry-run manual dispatch runs the release PR batch update immediately,
equivalent to the weekly schedule. Tags and GitHub Releases are created only
after the release PR merges.
First-release detection is per project using the `{projectName}@{version}` tag
pattern, so prior project releases do not prevent an untagged project from
starting at `0.1.0`.

## Branch protection

Direct pushes to `main` remain blocked. Scheduled or manual release runs update
the `release/next` source branch, open or update the release PR with auto-merge
enabled, and let the PR merge normally into `main`. Tags and GitHub Releases
are created only after the release commit is on `main`.

## GitHub App setup

The release automation authenticates as a GitHub App for branch pushes, PR
create/edit, auto-merge, and branch deletion:

1. Create a GitHub App owned by the repository owner and install it on the
   `memorywell` repository.
2. Grant repository permissions:
   - **Contents:** Read and write (push/delete `release/next`)
   - **Pull requests:** Read and write (create/edit PRs, enable auto-merge)
   - **Variables:** not required by current workflows; the former
     `WORKSPACE_IMAGE` publish workflow was retired by #379. Owner cleanup
     guidance lives in [`CI_WORKSPACE_IMAGE.md`](CI_WORKSPACE_IMAGE.md).
   - **Metadata:** Read-only (automatic)
3. Generate a private key for the app and add repository secrets:
   - `RELEASE_APP_ID`: the GitHub App ID.
   - `RELEASE_APP_PRIVATE_KEY`: the full PEM private key contents.
4. After changing the App's permissions, approve the updated permission
   request for the installation (GitHub **Settings → Applications → Installed
   GitHub Apps → Configure**). The installation keeps the old permissions
   until the update is approved.

The workflow uses the pinned `actions/create-github-app-token` action to mint an
installation token from those secrets. That token is passed to
`actions/checkout` and used as `GH_TOKEN`/`GITHUB_TOKEN` for the release and
cleanup jobs' git pushes, `gh pr` create/edit/merge calls, and branch deletion.

## Permissions

The workflow's default `GITHUB_TOKEN` is read-only (`contents: read`). The
preview job only needs read access. The release and cleanup jobs use the GitHub
App token for writes instead of widening `GITHUB_TOKEN` permissions. The
publish job uses `GITHUB_TOKEN` with `contents: write` to push tags and create
GitHub Releases.
