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
- Each releasable project has a `package.json` with a `version` field that Nx
  updates.

## Automation

`.github/workflows/release.yml` previews releases on pull requests to `main`,
publishes releases on push to `main`, and supports manual dispatch. The PR
preview uses read-only `contents` permission; the publishing job requires
`contents: write` and `pull-requests: write`. The workflow:

1. Checks out the repository with full history.
2. Installs dependencies.
3. Runs `nx release --dry-run` for PR previews without creating branches,
   commits, tags, or GitHub Releases.
4. Gives projects without a matching release tag their initial `0.1.0` release;
   tagged projects continue to use Conventional Commit version bumps.
5. Pushes version and changelog commits on a release branch and opens a squash
   auto-merge PR to `main`. The PR body lists every updated project with its
   previous and new version, plus a note that tags and GitHub Releases publish
   after merge.
6. After the squash commit lands, creates project tags and GitHub Releases
   pointing at that commit. If the originating workflow cannot complete, a
   matching push event runs the publisher as a recovery path.

Only projects with changes since their last release tag are released. Version
bumps reach `main` through the auto-merged release PR, so direct pushes to
`main` remain blocked by branch protection. The release job skips the push event
created when its own squash-merged release PR lands. The condition checks the
squash commit's subject (the generated PR title), not every commit on the
release branch.

## Manual dispatch

Pull requests always run a dry-run preview. Manual dispatch also supports the
`dry-run` input to preview version bumps and changelogs. Tags and GitHub
Releases are created only after the release PR merges.
First-release detection is per project using the `{projectName}@{version}` tag
pattern, so prior project releases do not prevent an untagged project from
starting at `0.1.0`.

## Branch protection

Direct pushes to `main` remain blocked. The release workflow opens a release PR
with auto-merge enabled, so version bumps reach `main` through a normal pull
request. Tags and GitHub Releases are created only after the release commit is
on `main`.

## Permissions

The release job needs `contents: write` to commit version changes and create
release PRs. The publish job needs `contents: write` to push tags and create
GitHub Releases. `GITHUB_TOKEN` is provided automatically.
