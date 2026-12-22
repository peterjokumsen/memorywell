# Prebuilt CI workspace image

CI jobs use a public prebuilt container image
`ghcr.io/peterjokumsen/memorywell-workspace` so toolchains do not need to be
installed on every job. The image is `linux/amd64` only and is based on
`ubuntu:24.04`.

## Contents

The image includes toolchains only (no project dependencies):

- Node 24, pnpm 12.21.0 and Corepack
- .NET 10 SDK (project NuGet restore still runs in CI)
- Go 1.27.x matching `tools/memwell-cli/go.mod` (module download still runs in CI)
- Python 3.11
- Bicep CLI v0.48.1
- Azure Functions Core Tools 4.16.1 (trimmed to .NET isolated assets; unused
  in-process hosts and non-.NET language workers are removed)
- Azure CLI, GitHub CLI, ShellCheck, git, curl, jq
- Playwright Chromium headless shell and its OS dependencies (installed under
  `/ms-playwright` with `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`)

The image runs as non-root user `runner` (UID 1001, matching GitHub-hosted
runner workspaces) with `/workspace` writable.

JDK 21 is intentionally not baked in; jobs that format .NET or run SonarCloud
keep using `actions/setup-java`.

## Triggers and publishing

`.github/workflows/workspace-image.yml` runs when changes touch
`.github/docker/workspace/**` or `.github/workflows/workspace-image.yml`, and
on manual `workflow_dispatch`:

- **Pull requests:** build `linux/amd64` and run the smoke test; no push.
- **Push to `main`:** build, smoke test, publish immutable tag
  `<YYYY-MM-DD>-<short sha>` and mutable `latest` to GHCR, then update the
  repository variable `WORKSPACE_IMAGE` to the immutable ref.
- **Manual dispatch:** same publish path when dispatched on `main`.

The smoke test runs inside the built image and checks Node, pnpm, .NET, Go,
Python 3.11, Bicep, Functions Core Tools, Azure CLI, GitHub CLI, ShellCheck,
git, curl, jq, and a headless Playwright Chromium launch.

## Repository variable update

Publishing updates `vars.WORKSPACE_IMAGE` with the full immutable image ref
(for example `ghcr.io/peterjokumsen/memorywell-workspace:2026-12-22-abc1234`)
using a token minted for the release GitHub App (`RELEASE_APP_ID` /
`RELEASE_APP_PRIVATE_KEY`). The App installation must have **Variables:
read and write** repository permission approved (see
[`RELEASE.md`](RELEASE.md)); the workflow does not narrow the token
permissions, so it inherits that permission. It then sets the variable with
`gh variable set WORKSPACE_IMAGE` and prints the stored value back as
verification.

## Bootstrap before workflow migration (PR 2)

1. Merge PR 1 so `workspace-image.yml` is on `main`.
2. Confirm the first `main` run publishes `latest` and the immutable tag and
   that `WORKSPACE_IMAGE` is populated with the immutable ref.
3. If needed, make the GHCR package `ghcr.io/peterjokumsen/memorywell-workspace`
   public so CI jobs can pull it without registry credentials.
4. Grant the release GitHub App **Variables: read and write** repository
   permission, approve the updated permission for its installation, and verify
   the variable-update step succeeds.
5. Only after those owner/verification steps, migrate `ci.yml`, `release.yml`,
   and `teardown.yml` to job-level `container: image: ${{ vars.WORKSPACE_IMAGE }}`,
   remove redundant toolchain install steps and delete
   `.github/actions/setup-workspace/`.

## Local build

```sh
docker build --platform linux/amd64 \
  -f .github/docker/workspace/Dockerfile \
  -t memorywell-workspace:local .github/docker/workspace
docker run --rm --platform linux/amd64 \
  -v "$PWD/.github/docker/workspace:/workspace-src:ro" \
  memorywell-workspace:local bash /workspace-src/smoke-test.sh
```
