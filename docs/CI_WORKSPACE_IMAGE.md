# Retired prebuilt CI workspace image

The universal `ghcr.io/peterjokumsen/memorywell-workspace` container image and
its candidate-validation/publish workflows were retired by
[#379](https://github.com/peterjokumsen/memorywell/issues/379) after all CI
workflows migrated to native `ubuntu-24.04` runners with pinned per-job tooling.
See [`CI_NATIVE_RUNNERS.md`](CI_NATIVE_RUNNERS.md) for the active CI toolchain,
cache, scope and preflight design.

Removed repository infrastructure:

- `.github/docker/workspace/Dockerfile` and smoke test
- `.github/actions/build-workspace-image`
- `.github/workflows/workspace-image.yml` (trusted GHCR publish)
- `.github/workflows/ci-image-validate.yml` (candidate image validation)
- the `ci-image` job and `Required` dependency
- `tools/shims/ci_image-scope` and image-scope resolver/tests
- `WORKSPACE_IMAGE`/`nx.json` image inputs and `--forward-vars WORKSPACE_IMAGE`
  in Nx Cloud worker setup

Historical CI reports that contain a `ci-image` producer remain readable by
`tools/ci-cli` so archived reports and fixtures still validate; new CI runs do
not produce or require that producer.

## Owner-only cleanup and rollback

No live GitHub package, variable, secret, environment or ruleset was deleted
or changed by the repository PR. Those actions require owner approval:

1. Optionally delete the obsolete GHCR package
   `ghcr.io/peterjokumsen/memorywell-workspace` and repository variable
   `WORKSPACE_IMAGE` only after confirming no external consumer references
   them.
2. Optionally retire the `ghcr-read` / `ghcr-main` environments and the
   `RELEASE_APP` Variables read/write permission if no other workflow needs
   them.
3. Keep the `main` ruleset check `SonarCloud Code Analysis` (integration
   `12526`) and the `Required` aggregate gate intact.

Rollback if a native-runner regression is discovered: revert the #379 stack
commits/PRs in reverse order (documentation/cleanup, scope/cache, native
toolchain) or restore the last known-good `workspace-image.yml` and
`ci-image-validate.yml` revisions from git history, republish a known-good
immutable image through trusted `main`, then restore `WORKSPACE_IMAGE` before
restoring container-consuming workflow jobs. Never point `WORKSPACE_IMAGE` at
an untested PR build.
