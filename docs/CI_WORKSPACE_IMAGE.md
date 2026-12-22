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
- Chromium OS runtime/font dependencies for Playwright (browsers are not baked
  into the image; browser-test jobs install and cache the Chromium headless
  shell at runtime)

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
git, curl, and jq.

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

## Workflow consumption

All jobs in `ci.yml`, `release.yml`, `teardown.yml`,
`nightly-web-screenshots.yml`, and `publish-pr-screenshot-report.yml` run with
a job-level container:

```yaml
container:
  image: ${{ vars.WORKSPACE_IMAGE }}
```

The image supplies the toolchains and Chromium OS dependencies; browser-test
jobs (`ci.yml` web and `nightly-web-screenshots.yml`) install and cache the
Playwright Chromium headless shell at runtime. Jobs still run
`pnpm install --frozen-lockfile`, `dotnet restore`, and Go module downloads
against the checked-out commit, and retain pnpm/Go caches where useful.
`actions/setup-java` remains in `dotnet-format` and `sonar`, and
`.github/actions/setup-workspace/` has been removed.

## Initial bootstrap (completed for first image)

1. Merge the image-definition PR so `workspace-image.yml` runs on `main`.
2. Confirm `main` publishes `latest` and the immutable tag and populates
   `WORKSPACE_IMAGE` with the immutable ref.
3. Make the GHCR package
   `ghcr.io/peterjokumsen/memorywell-workspace` public so CI jobs can pull it
   without registry credentials.
4. Grant the release GitHub App **Variables: read and write** repository
   permission, approve the updated permission for its installation, and verify
   the variable-update step succeeds.
5. Migrate jobs to job-level `container: image: ${{ vars.WORKSPACE_IMAGE }}`,
   remove redundant toolchain install steps, and delete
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
