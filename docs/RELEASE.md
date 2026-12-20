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
dispatch. It requires `contents: write` permission. The workflow:

1. Checks out the repository with full history.
2. Installs dependencies.
3. Runs `pnpm exec nx release` (version, changelog, tag, GitHub release).
4. Commits version bumps and changelogs to `main` and pushes tags.

Only projects with changes since their last release tag are released.

## Manual dispatch

The workflow detects the first release automatically when no git tags exist yet.
Use the `dry-run` input to preview version bumps, changelogs, and GitHub
Releases without changing anything.

## Direct push to main

The workflow commits version bumps and changelogs directly to `main` using the
workflow token. This requires `contents: write` and may need branch protection
to allow the GitHub Actions bot to push.

## Permissions

The release job needs `contents: write` to commit, tag, and create GitHub
Releases. `GITHUB_TOKEN` is provided automatically.
