# Verification scenarios

This document collects cross-cutting behavior to verify across MemoryWell. The
scenarios are acceptance goals, not a claim that every scenario already has an
automated test. Current delivery status and exact validation commands belong in
the active phase brief; phases do not use separate step documents. Service test
commands are listed in the repository's `AGENTS.md`.

## Continuous integration coverage

`.github/workflows/ci.yml` currently runs:

- pre-commit hooks across all files
- Nx-discovered .NET 10 lint, build, and affected tests with Coverlet coverage
- affected Angular/web lint, build, and tests with Vitest coverage
- Playwright E2E tests for affected web apps and the BFF, with reports, traces,
  and structured results published from CI
- affected agnostic TS library tests with Vitest coverage
- Go tests for the automation CLI with coverage
- Bicep build and formatting checks
- Bash syntax, ShellCheck, shell logging self-checks, and docs duplication

Coverage runs publish GitHub Actions artifacts (`coverage-*`) and write a
Markdown summary to the job summary (`$GITHUB_STEP_SUMMARY`). Coverage is
collected for affected projects only and does not enforce minimum thresholds.

In CI the Playwright configs add `github` and `junit` reporters to the Nx
preset's HTML (and CI blob) reporters. Reports and traces stay under
`dist/.playwright/apps/<project>/` and `dist/.playwright/bffs/<project>/`; the
`web` and `dotnet` jobs upload them as artifacts with `if: always()`, publish
the JUnit XML as a GitHub check run, and append a concise pass/fail summary to
`$GITHUB_STEP_SUMMARY`. This applies to both affected-PR runs and full
`main`/`workflow_dispatch` runs.

### Web screenshot matrix

The shared web Playwright config in `libs/web-lib-e2e/src/playwright.ts`
defines three Chromium-emulated device projects:

- `Desktop Chrome` — runs the existing behavior specs and the screenshot specs.
- `iPad (gen 7)` — runs the screenshot specs only.
- `Pixel 7` — runs the screenshot specs only.

Existing behavior specs stay desktop-only and keep `trace: retain-on-failure`;
they also capture an attached screenshot automatically when they fail
(`screenshot: only-on-failure`). Dedicated `*.screenshots.spec.mts` specs run
for all web apps (`web-shell`, `web-dashboard`, `web-timeline`, `web-capture`,
`web-chat`, `web-review`, `web-admin`, `web-admin-invite-claim`) on all three
devices. They use existing mocked BFF/session data, disable animations, and
write deterministic full-page screenshots to:

```
dist/.playwright/screenshots/<app>/<device>/<state>.png
```

Device directory slugs are `desktop-chrome`, `ipad-gen-7`, and `pixel-7`; states
cover each app's primary screen plus meaningful empty, error, or unavailable
states. One desktop-only dark-mode capture
(`web-dashboard/desktop-chrome/populated-dark.png`) is included for theme
review. Screenshots are attached to the Playwright HTML report and uploaded as
the `web-screenshots` artifact.

Screenshot capture runs on affected PR web E2E runs (`WEB_E2E_SCREENSHOTS=1`)
and on `.github/workflows/nightly-web-screenshots.yml` (nightly schedule and
`workflow_dispatch`, all web apps). Full `main` push and `workflow_dispatch` CI
runs keep their desktop behavior suite and do not upload screenshot artifacts.

### Local screenshot and visual diff workflow

Generate screenshots for one app or all web apps:

```sh
WEB_E2E_SCREENSHOTS=1 pnpm exec nx run web-dashboard:e2e
WEB_E2E_SCREENSHOTS=1 pnpm exec nx run-many -t e2e --projects=tag:platform:angular
```

Open `dist/.playwright/apps/<app>/playwright-report/index.html` to review
attachments, or browse `dist/.playwright/screenshots/` directly. To compare a
local run with another screenshot directory:

```sh
./tools/shims/memwell visual-diff compare \
  --current dist/.playwright/screenshots \
  --baseline /path/to/baseline/screenshots \
  --output dist/.playwright/visual-diff
```

`visual-diff` is implemented in `tools/memwell-cli/internal/visualdiff`; the
shim builds the CLI on first use when Go is installed.

Comparison runs after PR and nightly screenshot capture against the latest
successful screenshot artifact from `main`/nightly (the `nightly-web-screenshots`
workflow or a successful `main` run carrying the `web-screenshots` artifact).
Changed entries include `previous.png`, `current.png`, and a highlighted
`diff.png` under `dist/.playwright/visual-diff/changes/<app>/<device>/<state>/`,
displayed side by side in `index.html`. Screenshots with no baseline are
reported as new; states missing from an app that ran in the current capture are
reported as removed. Unchanged screenshots are omitted from the changed list.
Results are published in the `web-screenshot-diff` artifact, linked from the
job summary (which lists changed, new, and removed app/device/state entries),
and visual differences are informational only—they never fail the build.

Live Azure integration checks, including `./tools/shims/memwell verify-seed`, require
credentials/resources and are not run in CI.

## Agent behavior

- **Prompter:** Questions use relevant chronicle context, avoid repeating recent
  prompts, and respect the selected cadence. A cadence of `none` suppresses
  proactive prompts while allowing an appropriate follow-up to a contributor's
  own submission.
- **Curator:** Text and media submissions are associated with the correct
  chronicle and contributor; extracted metadata and memory writes are
  consistent and safe to retry.
- **Guardian:** New memories are classified and scored for safety, quality, and
  duplication. Flagged items are available for owner review. Alias requests
  belonging to the contributor are validated and either applied or routed for
  review.

## End-to-end behavior

- A scheduled check-in can be delivered, answered with a voice note, and
  transcribed so the memory and transcript appear in the intended chronicle.
- An accepted alias change is reflected in a later prompt; an invalid or
  conflicting request is surfaced for owner review.
- A flagged memory appears in the owner review queue and can be resolved.
- Event-driven processing can be traced through the relevant message flow; a
  failed message is visible through the dead-letter and monitoring path.

## Verification ownership

- Keep phase-specific acceptance criteria and exact commands in
  `docs/phase-<n>/_brief.md`.
- Use `EVENTS.md`, `VOICE_PHOTO_PIPELINE.md`, and `OBSERVABILITY.md` for the
  relevant flow details.
- Confirm actual automated coverage in the service tests; these scenarios do
  not replace tests or the human validation described by the phase workflow.
