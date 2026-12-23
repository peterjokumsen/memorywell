# Prebuilt CI workspace image

CI jobs use a public prebuilt container image
`ghcr.io/peterjokumsen/memorywell-workspace` so toolchains do not need to be
installed on every job. The image is `linux/amd64` only and is based on
`ubuntu:24.04`.

> **Transition note:** the core `validate`, `web-e2e`, `bff-e2e`, `sonar` and
> `Required` jobs in `.github/workflows/ci.yml` now run natively on pinned
> `ubuntu-24.04` runners with per-job toolchains and no longer consume this
> image; see [`CI_NATIVE_RUNNERS.md`](CI_NATIVE_RUNNERS.md). Release, teardown,
> nightly screenshots, PR screenshot publication and candidate-image
> validation keep the image until their own migration and parity validation
> complete.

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

## Triggers, candidate validation and publishing

`.github/workflows/ci-image-validate.yml` is a read-only reusable
workflow called by `.github/workflows/ci.yml` as the independent `ci-image`
job (it resolves its own scope and does not wait for Nx workspace
validation); `.github/workflows/workspace-image.yml` is the separate trusted
workflow that runs on pushes to `main` touching image inputs or manual
`workflow_dispatch`:

- **Pull requests:** the required `ci` workflow calls the reusable validate job
  on every supported PR. The shared Python image-scope check
  (`./tools/shims/ci_image-scope`) turns the already-resolved cumulative
  affected range into an explicit decision:
  - rebuild when `.github/docker/workspace/**`,
    `.github/actions/build-workspace-image/**`,
    `.github/workflows/workspace-image.yml`,
    `.github/workflows/ci-image-validate.yml` or
    `.github/workflows/ci.yml` changed;
  - explicit successful no-op when the cumulative range is known and none of
    those inputs changed;
  - build on full fallback, missing range, unknown scope or git-diff failure
    (never silently skip unknown scope).
    The candidate is built with the `linux/amd64` platform and exact checked-out
    PR head content, then smoke-tested in `.github/actions/build-workspace-image`;
    PR runs never log in to GHCR, push, or update repository variables.
- **Push to `main`:** build and smoke-test the exact pushed SHA, publish
  immutable tag `<YYYY-MM-DD>-<short sha>` and mutable `latest` to GHCR with
  bounded push retries, then update `vars.WORKSPACE_IMAGE` to the immutable
  ref.
- **Manual dispatch:** same build/smoke path; publish steps run only when
  dispatched on `main`.

The validate and publish jobs both call the same composite build/smoke action,
so PR validation and trusted publishing cannot diverge. The smoke test runs
inside the candidate image and checks the toolchain versions and representative
workspace commands: Node/pnpm/Corepack, `.NET 10`, Go build, Python 3.11
virtual environment, Bicep, Functions Core Tools, Azure CLI, GitHub CLI,
ShellCheck (including this script), git, curl, jq, bash syntax, non-root user
and writable `/workspace`.

## Environment and cache trust boundaries

- Candidate validation runs in the unprotected `ghcr-read` GitHub environment
  and never logs in, pushes, or updates repository variables.
- Trusted main publishing runs in the branch-restricted `ghcr-main` GitHub
  environment; only that job receives `packages: write` and release app
  credentials.

Docker BuildKit cache uses GitHub Actions cache scopes with separate trust
boundaries:

- Trusted `main` push/dispatch writes `workspace-image-main` only.
- Pull request validation reads the trusted main scope but writes only its
  isolated `workspace-image-pr-<pr-number>` scope; fork PRs remain read-only
  and cannot enter the trusted scope.
- `fresh-validation` (`workflow_dispatch` input or `FRESH_NX_VALIDATION`
  repository variable) disables cache writes for one diagnostic run.

Any change to the Dockerfile build arguments, base images, installed
toolchains, smoke-test context or validation workflow is a candidate rebuild.
Unrelated app/docs/toolchain-version changes do not rebuild the image.

## Main consumer race and unavailable images

PR validation proves the candidate image before merge; main publish smoke-tests
the exact pushed SHA before updating `vars.WORKSPACE_IMAGE`. A `main` run that
starts before the variable update continues to consume the previously published
immutable image, while the new immutable tag is only referenced after its smoke
test passes. A later main run consumes the new tag. If `vars.WORKSPACE_IMAGE`
is unset, unavailable, or fails to start, every container job (including
`Required`) fails closed; there is no silent fallback to a stale local
toolchain.

## Owner verification and rollback

After merging a workflow change, the owner must:

1. Confirm the `ci / Required` workflow check (emitted context is `Required`
   from the GitHub Actions integration) registers on a pull request and has
   been observed failing for a deliberately broken validation and passing for a
   valid candidate.
2. Add `Required` as a required status check on the protected `main` ruleset
   from the GitHub Actions integration while keeping `SonarCloud Code Analysis`
   from the SonarCloud app (integration id `12526`); do not weaken existing
   rules.
3. Verify a changed-image PR fails when the candidate build or smoke test
   fails, even if SonarCloud passes, and that an unchanged-image PR records an
   explicit successful no-op.
4. Confirm `main` publish updates `vars.WORKSPACE_IMAGE` only after the smoke
   test succeeds, and that the immutable digest/tag is recorded in the workflow
   summary.

Rollback: revert the workflow/composite/scope changes and republish the last
known-good immutable image tag through `workflow_dispatch` on `main`, then
reset `WORKSPACE_IMAGE` to that immutable ref. Never point `WORKSPACE_IMAGE` at
an untested PR build.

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

The image supplies the toolchains and Chromium OS dependencies; the `ci`
web E2E job and `nightly-web-screenshots.yml` install and cache the Playwright
Chromium headless shell at runtime. Jobs still run
`pnpm install --frozen-lockfile`, `dotnet restore`, and Go module downloads
against the checked-out commit, and retain pnpm/Go caches where useful.
`actions/setup-java` remains in `sonar`; `.github/actions/setup-workspace/` is
removed.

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
