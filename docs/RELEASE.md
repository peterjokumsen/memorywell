# Release Process

MemoryWell uses [Nx Release](https://nx.dev/features/manage-releases) with
Conventional Commits to version projects independently.

## Configuration

- `nx.json` → `release` configures independent per-project versioning,
  conventional-commit-driven bumps, per-project changelogs, git tags
  (`{projectName}@{version}`), and GitHub Releases.
- Each releasable project has a `package.json` with a `version` field that Nx
  updates.

## Automation

`.github/workflows/release.yml` runs on push to `main` and via manual
dispatch. It requires `contents: write` and `pull-requests: write`. The
workflow:

1. Checks out the repository with full history.
2. Installs dependencies.
3. Skips already-released commits.
4. Runs `pnpm exec nx release` (version, changelog, tag, GitHub release).
5. Pushes a release branch and tags, then opens a pull request to `main`
   with auto-merge enabled.

Only projects with changes since their last release tag are released. Version
bumps reach `main` through the auto-merged release PR, so direct pushes to
`main` remain blocked by branch protection.

## Manual dispatch

The workflow detects the first release automatically when no git tags exist yet.
Use the `dry-run` input to preview version bumps, changelogs, and GitHub
Releases without changing anything.

## Branch protection

Direct pushes to `main` remain blocked. The release workflow opens a release PR
with auto-merge enabled, so version bumps reach `main` through a normal pull
request. Tags and GitHub Releases are created during the workflow run.

## Permissions

The release job needs `contents: write` to commit, tag, and create GitHub
Releases. `GITHUB_TOKEN` is provided automatically.
