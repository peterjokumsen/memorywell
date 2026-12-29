# Verification scenarios

This document collects cross-cutting behavior to verify across MemoryWell. The
scenarios are acceptance goals, not a claim that every scenario already has an
automated test. Current delivery status and exact validation commands belong in
the active phase brief; phases do not use separate step documents. Service test
commands are listed in the repository's `AGENTS.md`.

## Continuous integration coverage

`.github/workflows/ci.yml` runs on PRs targeting the supported stack bases
(`main`, `feat/**`, `fix/**`, `chore/*`), pushes to `main`, `merge_group` when
enabled, and manual dispatch:

- the first read-only `preflight` job resolves the exact candidate and both
  incremental/cumulative scopes once, then plans both Nx project/task graphs;
  the consolidated `validate` job runs one unified Nx validation invocation
  (`lint build format:check test:coverage`) when incremental and cumulative
  scopes match, keeps separate incremental/cumulative Nx phases for stacked
  PRs with distinct parent bases, runs Nx-selected test-only targets, and
  verifies mandatory cumulative coverage-output with a single `coverage`
  artifact plus summaries (also avoiding duplicate web/BFF setup actions)
- pre-commit hooks across all files, Nx formatting (Prettier), Python backend
  Ruff `format:check`/lint/Pyright targets, Go formatting, shell syntax,
  ShellCheck, logging self-check, conformance, documentation duplication, and
  mandatory formatting checks run in the same consolidated setup without
  per-platform dependency installs; Bicep build/lint/format:check are inferred
  Nx targets and Python backend targets run in the unified Nx graph with the
  locked `uv` workspace (no separate legacy formatter steps)
- separate web and BFF Playwright E2E jobs preserve reports, traces,
  structured results, screenshot baselines/comparison/provenance and artifact
  consumers
- `sonar` verifies the exact current PR/merge-group analysis quality gate with
  OIDC; fork PRs skip Sonar and fail the aggregate with an explicit unavailable
  message. Ordinary main pushes and main-only manual dispatch skip Sonar/E2E
  in `ci.yml`; standalone `.github/workflows/sonar.yml` runs full workspace
  `test:coverage` (with candidate-scoped report provenance) followed by the
  pinned generic SonarScanner CLI scan against the validated coverage
  provenance and exact quality-gate verification. Main `Required` records the skipped CI Sonar job as verified
  `not-applicable` (`main-external-sonar`); PR/merge-group skipped/missing/failed
  Sonar remains blocking.
- the cancellation-aware `Required` job aggregates every mandatory job with
  `if: ${{ !cancelled() }}`, failing closed on any missing/failed/skipped or
  indeterminate dependency on active runs and producing a native `cancelled`
  conclusion (never `skipped`) for workflow cancellation or a superseding push.
  Reporting, coverage and test-publication steps use `if: ${{ !cancelled() }}`
  so best-effort evidence still runs after failures but is skipped during
  cancellation; the Nx Cloud worker cleanup step keeps `if: always()`. Shell
  exit codes cannot request GitHub's `cancelled` conclusion, so
  `ci required-gate` exits nonzero fail-closed for any non-success result.
  Workflow concurrency namespaces, the `#403` incident evidence and the
  cross-workflow group audit live in [`CI_CONCURRENCY.md`](CI_CONCURRENCY.md).

PR jobs check out the actual head commit and route ordinary lint/build/format
and Web/BFF E2E through the incremental immediate-parent range, while
`test:coverage`, coverage verification and Sonar use the cumulative range
against current `main` (covering stacked parent + child changes). Both ranges
fall back to full validation when git ancestry/base resolution is unavailable
or ambiguous, and unchanged parent non-cacheable E2E work is not repeated for a
web-only/leaf child when Nx proves it incrementally inapplicable. Main pushes
resolve the last successfully validated main ancestor through read-only
Actions run evidence and run affected validation in `ci.yml` (explicit full
fallback on missing/stale/non-ancestor evidence); main-only manual dispatch is
a conservative full diagnostic run. Ordinary main CI skips E2E and Sonar (the
standalone `sonar.yml` runs full workspace coverage and Sonar). Deterministic
Nx targets use the cache with audited inputs/outputs. CI
defaults to no-cloud (`NX_NO_CLOUD=true`) unless explicitly opted in with
`NX_CLOUD_ENABLED` or `enable-nx-cloud`; trusted main may hold write credentials
and PRs may only hold read credentials when opted in, while forks run locally
without credentials. GitHub Actions restores a read-only content-addressed
`.nx/cache` from trusted main validation runs (main-only writes). E2E/Sonar/
publish are never cached. `fresh-validation` is the narrow diagnostic cache
bypass. Stack creation, linking, and restacking use the
`gh stack` extension; stack branch rules, scope fallback, cache policy, owner
ruleset migration and required-check details live in
[`STACKED_PRS.md`](STACKED_PRS.md). Sonar analysis and gate verification are
documented in [`SONAR.md`](SONAR.md), native runner/toolchain setup in
[`CI_NATIVE_RUNNERS.md`](CI_NATIVE_RUNNERS.md), and retired image cleanup in
[`CI_WORKSPACE_IMAGE.md`](CI_WORKSPACE_IMAGE.md).

Coverage runs publish the `coverage` artifact and collect versioned JSON
summaries in the structured validation report instead of appending separate
job-summary panels. Coverage is collected for affected
projects on PRs and full workspace coverage on main Sonar runs; missing mandatory
coverage outputs fail the validation job. `tools/ci-cli` (`memwell_ci` CLI,
exposed via `./tools/shims/ci_*`) contains the workflow scope resolver, Nx
task-graph preflight planner, single-graph TypeScript/Node affected-contract
and candidate-plan evaluator with explicit reference CLI parity harness,
generic SonarScanner CLI evidence normalizer, coverage verifier, Sonar
gate verifier, standalone main coverage provenance helper
(`sonar-coverage write|verify`), release orchestrator, agent-driven PR validation tooling
(`pr-watch`, `pr-diagnose`, persisted `attempts` budget) and versioned
structured CI reporting (`ci report collect|validate|aggregate`, contract and
reference-run fixtures in `tools/ci-cli/tests/fixtures/reports/`) with
unit/fixture tests (`pnpm exec nx run ci-cli:test` / `test:coverage`,
including evaluator/CLI parity for contract sets, edges, deleted/renamed/root
cases and incremental/cumulative plans plus order-isolation and fail-closed
upgrade/timeout coverage). CI producers write
`ci-report-*` JSON artifacts and `required` aggregates them into
`ci-report-workflow` without changing existing summaries, artifacts or gate
semantics; `validate` also runs the bounded Nx Cloud Workers wrapper with safe
local fallback and explicit no-Cloud mode. See [`CI_REPORTING.md`](CI_REPORTING.md)
for the contract, cache denominator, resource baseline, visual provenance and
credit-estimate rules, and [`CI_WORKERS.md`](CI_WORKERS.md) for worker
configuration, pilot/benchmark rollback and fallback classification.
`memwell summarize-coverage --json <path>` writes the versioned coverage JSON
consumed by the validation report. `pr-watch` requires
registered real-`SUCCESS` `Required` and `SonarCloud Code Analysis` checks for
the current head/base/run, including on stack branches. The agent validation
lifecycle, stale/base/cancellation handling and resumable handover procedures
are documented in [`REMEDIATION.md`](REMEDIATION.md).

In CI the Playwright configs add `github` and `junit` reporters to the Nx
preset's HTML (and CI blob) reporters. Reports and traces stay under
`dist/.playwright/apps/<project>/` and `dist/.playwright/backends/bff/`; the
`web-e2e` and `bff-e2e` jobs upload them as artifacts with
`if: ${{ !cancelled() }}` (best effort after failures, skipped on cancellation)
and publish the JUnit XML as a native GitHub check run (summary minimized to
failed files plus bounded failed-test annotations; no duplicate step-summary
write). Test, coverage and visual evidence feeds the single consolidated
`Required` dashboard. This applies to both affected-PR runs and full
`main`/`workflow_dispatch` runs. Web E2E sharding (project-level and native
Playwright shards, plus Nx Atomizer) was benchmarked under #436 and is
intentionally not enabled: the documented assessment in
[`CI_BENCHMARKS.md`](CI_BENCHMARKS.md) kept the single-runner unsharded path to
preserve artifact/report/screenshot provenance and avoid extra runner/complexity
without a proven end-to-end Required win; BFF E2E remains single-runner too.

Reusable project-level execution tooling remains in
`.github/workflows/e2e.yml`, but production callers are now serial-only after
#504. The reusable workflow and its matrix/evidence tools are retained as
dormant infrastructure for future benchmarked rollout; they are not selected by
`ci.yml` or `nightly-e2e.yml`. Serial execution remains the path used by all
callers, with rollback unchanged. `ci e2e-benchmark` still documents hosted
serial-vs-parallel evidence; rollout remains gated on the hosted threshold in
[`CI_BENCHMARKS.md`](CI_BENCHMARKS.md).

### Web screenshot matrix

Expected screenshot coverage is declared as optional manifest `expected`
metadata separate from actual image entries; it never alters summary counts or
manufactures entries. The inventory covers all eight web apps on the three
emulated devices (`desktop-chrome`, `ipad-gen-7`, `pixel-7`) with:

| App                      | Representative states                                                                                                                               | Dark states                                                                                                   |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `web-shell`              | guest landing, signed-in landing/dashboard, remote unavailable, chronicle switcher, onboarding setup/awaiting invite/session error, mobile overflow | guest landing, signed-in dashboard, remote unavailable, onboarding setup, mobile overflow (Pixel 7)           |
| `web-dashboard`          | populated, onboarding, empty chronicles, empty memories, multi-chronicle, long content, privacy menu, error, activity error                         | populated, multi-chronicle, onboarding, empty chronicles, empty memories, long content, error, activity error |
| `web-timeline`           | populated, empty, varied memories (audio/photo/milestone/tags), filtered active, no-match search, error                                             | populated, varied memories, error                                                                             |
| `web-capture`            | ready, saved, validation, error                                                                                                                     | ready, saved, validation, error                                                                               |
| `web-integrations`       | ready, active, error                                                                                                                                | ready-dark, active-dark, error-dark                                                                           |
| `web-review`             | pending, duplicate context, all clear, error                                                                                                        | pending, duplicate context, all clear, error                                                                  |
| `web-admin`              | populated contributors, invitations, empty contributors, empty households, error                                                                    | populated, empty contributors, empty households                                                               |
| `web-admin-invite-claim` | ready, claimed, pending confirmation, validation, error                                                                                             | ready, validation, error                                                                                      |

Mobile overflow captures are intentionally Pixel 7 only; expected metadata
marks them `not-applicable` for the other devices. Every screenshot capture
asserts no horizontal document overflow, header/main separation, critical
controls staying in the viewport, visible navigation targets remaining at least
44x44 CSS px and on-screen, and fixed mobile navigation staying inside the
viewport. Narrow layouts are also exercised at 320px CSS width as the reflow
equivalent of 200% zoom; feature prompts add state-specific behavior checks for
navigation sizing, scrolling, composer reachability, saved-vs-validation state
and chronicle switching. Both full nightly runs and
affected-only PR runs use the same capture specs; the manifest's capture scope
and apps metadata distinguish full coverage from affected-only coverage, and
full-nightly expected coverage is not claimed when only affected apps ran. The
report adapter resolves expected cells separately from actual entries as
captured, expected-but-missing, failed, unsupported, not-applicable, not-run or
unknown without manufacturing screenshots. Synthetic fixtures use no real
family data, freeze the clock, and disable animations; every screenshot capture
also asserts no horizontal document overflow, no header/main overlap and that
critical controls remain in viewport. Limitations: delayed loading/saving
states are covered by component tests and only a subset is captured as static
screenshots.

The shared web Playwright config in `libs/web-lib-e2e/src/playwright.ts`
defines three Chromium-emulated device projects:

- `Desktop Chrome` — runs the existing behavior specs and the screenshot specs.
- `iPad (gen 7)` — runs the screenshot specs only.
- `Pixel 7` — runs the screenshot specs only.

Existing behavior specs stay desktop-only and keep `trace: retain-on-failure`;
they also capture an attached screenshot automatically when they fail
(`screenshot: only-on-failure`). Dedicated `*.screenshots.spec.mts` specs run
for all web apps (`web-shell`, `web-dashboard`, `web-timeline`, `web-capture`,
`web-integrations`, `web-review`, `web-admin`, `web-admin-invite-claim`) on all three
devices. They use existing mocked BFF/session data, disable animations, and
write deterministic full-page screenshots to:

```
dist/.playwright/screenshots/<app>/<device>/<state>.png
```

Device directory slugs are `desktop-chrome`, `ipad-gen-7`, and `pixel-7`; states
cover each app's primary screen plus meaningful empty, error, or unavailable
states. Representative dark-mode captures such as `populated-dark` and
`multi-chronicle-dark` are included across the device projects for theme
review. Screenshots are attached to the Playwright HTML report and uploaded as
the `web-screenshots` artifact.

Screenshot capture runs on affected PR web E2E runs (`WEB_E2E_SCREENSHOTS=1`)
and on `.github/workflows/nightly-e2e.yml`, whose display name is `nightly-e2e`.
Parallel opt-in nightly mode first resolves the full Nx project inventory with
`ci e2e-plan` (all actual `e2e` targets, no hardcoded project list) and
`skip-report-publication=true` disables Pages publication for no-publish
benchmark pilots; serial remains default.
Scheduled and authorized manual-dispatch runs always execute the full Web/BFF
E2E flow, while a `main` push executes it only when the lightweight read-only,
no-cloud gate (`ci nightly-gate`) verifies that Nx selects `ci-dashboard`
as affected over the exact pushed `before` → `after` commit range. Verified
unaffected main pushes skip all heavy jobs and Pages deployment before runner
setup; missing/invalid ranges, graph failures and malformed output fail the
gate closed with range/selection evidence in the workflow summary. Normal
`main` push and `workflow_dispatch` CI explicitly skips both complete E2E jobs
by policy and does not upload screenshot artifacts; PR/stacked PR runs capture
affected valid E2E screenshots only when their Nx graph requests them. Nx
inputs for `ci-dashboard` cover the Angular app, shared theme/generator
assets (`tools/memwell-cli/internal/screenshotreport`), transitive `visualdiff`,
CLI wiring and Go module files, plus the report-specific
publication/provenance/baseline actions. `tools/ci-cli/tests/test_nightly_gate.py`
covers the event/failure matrix and output contract, and
`tools/ci-cli/tests/test_workflows.py` covers trigger, gate prerequisites,
summary/fallback policy, publication, baseline and concurrency preservation.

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

Comparison runs after PR screenshot capture and during nightly publication
against the latest successful main-branch `web-screenshots` artifact, looking
in order at `nightly-e2e.yml`, legacy `nightly-web-screenshots.yml` (preserved
during the rename until the first successful new nightly capture) and historical
successful `main` `ci.yml` runs that still carry the artifact. Baseline selection is implemented
by `memwell screenshot-report baseline` and:

- inspects successful completed runs on `main`, excluding the current run, in
  newest-first order across the configured workflows;
- verifies the expected artifact exists and is not expired before downloading,
  then requires at least one valid `<app>/<device>/<state>.png` screenshot;
- falls back to older runs when an artifact is missing, expired, unreadable or
  empty, and reports `awaiting-baseline` when no prior successful baseline run
  exists versus `unavailable` when a prior run has no usable artifact.

Eligible gated main-push runs publish through the same `nightly/` and root
Pages paths, artifact names, capture-evidence behavior and baseline/provenance
contract as scheduled/manual runs. No captured screenshots means no Pages
deployment. The existing non-cancelling `nightly-e2e` workflow serialization
and shared `screenshot-report-pages` job lock serialize publication with PR
reports, so newer pending candidates replace older pending ones, a running
candidate completes before newer work begins, and retained PR reports are not
lost.

First-run behavior is explicit: with no prior successful baseline, the report
is marked `awaiting-baseline` and every current screenshot is `new` (not a
regression). Missing/expired baseline artifacts are reported as
`comparison.status=unavailable` and never fail the build; both cases are
informational only. Two successive successful nightly/main captures with
identical fixture/render state produce `unchanged` entries instead of `new`,
and changed fixtures produce previous/current/diff assets. The capture jobs
write current/baseline run provenance (run ID/URL, commit, branch or PR,
capture time, status and scope), capture completeness and comparison
completeness into the uploaded `web-screenshot-diff` artifact metadata, which
`memwell screenshot-report build --metadata` consumes. Capture scope is
`full` for nightly/main runs and `affected` for PR runs; expected-coverage
completeness is computed from captured files without manufacturing entries,
and unexecuted apps are never reported as removed. Legacy manifests without
provenance remain valid and render unknown metadata rather than failed.

Changed entries include `previous.png`, `current.png`, and a highlighted
`diff.png` under `dist/.playwright/visual-diff/changes/<app>/<device>/<state>/`,
displayed side by side in `index.html`. Screenshots with no baseline are
reported as new; states missing from an app that ran in the current capture are
reported as removed. Unchanged screenshots are omitted from the changed list.
Results are published in the `web-screenshot-diff` artifact, summarized in
the structured web E2E evidence and consolidated `Required` dashboard (with
changed/new/removed/unchanged counts and artifact links), and visual
differences are informational only—they never fail the build.

### Screenshot report gallery

`apps/ci-dashboard` is the standalone Angular CI Dashboard app. It renders the
versioned public `dashboard.json` report (overview, affected projects, Nx
execution/cache, tests/coverage/Sonar/visual evidence) in a reusable shell
navigation and embeds the existing filterable screenshot gallery from
`manifest.json` without regressing its matrix/gallery/comparison behavior. It
has no backend or Native Federation dependency, builds to
`dist/apps/ci-dashboard/browser`, and uses relative asset URLs so it works
under any GitHub Pages subpath. Synthetic report fixtures and contract/loader,
component, navigation, provenance and accessibility tests live under
`apps/ci-dashboard/src/app/dashboard/`; legacy manifest-only reports still
default to the Screenshots section and expose explicit dashboard-unavailable
states.

The platform-agnostic manifest contract (validated by the Go adapter and by the
app at load time) is:

```json
{
  "schemaVersion": 1,
  "generatedAt": "2026-12-21T12:00:00Z",
  "baseline": { "label": "nightly-e2e.yml run #123" },
  "summary": { "changed": 1, "new": 0, "removed": 0, "unchanged": 2, "total": 3 },
  "entries": [
    {
      "platform": "web",
      "app": "web-dashboard",
      "device": "desktop-chrome",
      "state": "populated",
      "status": "changed",
      "images": {
        "current": "images/current/web-dashboard/desktop-chrome/populated.png",
        "previous": "images/previous/web-dashboard/desktop-chrome/populated.png",
        "diff": "images/diff/web-dashboard/desktop-chrome/populated.png"
      },
      "diffPixels": 12,
      "comparisonPixels": 400
    }
  ]
}
```

- `platform` is `web` or `mobile`. Mobile capture is out of scope for now, but
  future pipelines emit the same contract with their own adapter.
- `status` is `changed`, `new`, `removed`, or `unchanged`. Changed entries
  require previous, current, and diff images plus positive pixel counts;
  new/unchanged entries require a current image; removed entries require a
  previous image. Image paths must be relative paths inside the report.
- Entries are unique by platform/app/device/state, and `summary` must match the
  entry counts.

`memwell screenshot-report build` is the web adapter. It scans
`dist/.playwright/screenshots`, reads `dist/.playwright/visual-diff/results.json`
when present, copies the CI dashboard app and image assets into the output
directory, and writes the validated manifest without changing `web-lib-e2e`
capture logic. `memwell screenshot-report assemble` accepts report directories
containing `manifest.json`, the public allowlisted `dashboard.json`, or both,
and validates bounded safe metadata before updating the Pages landing page.
`ci report public-projection` projects the canonical trusted workflow report to
`dashboard.json`; its allowlist, redaction, URL-host, size and traversal tests
live in `tools/ci-cli/tests/test_public_report.py` and Go dashboard/assembler
tests in `tools/memwell-cli/internal/screenshotreport/dashboard_test.go`.

Gallery behavior:

- The report uses shared report-local semantic tokens for typography, spacing,
  borders, neutral light/dark surfaces, focus rings and
  changed/new/removed/unchanged/missing statuses with WCAG AA contrast in both
  themes. Canonical theme tokens and the browser-compatible theme controller
  live in `tools/memwell-cli/internal/screenshotreport/assets/report-theme.css`
  and `report-theme.js`; the Angular app consumes synced copies under
  `apps/ci-dashboard/src/report-theme.*` and bundles them, while the Go CLI
  embeds and publishes them as relative root assets. A Go test verifies those
  copies stay byte-identical to the canonical assets. A System/Light/Dark
  **Report theme** control honors the OS `prefers-color-scheme` initially,
  follows OS changes while System is active, persists explicit selections
  locally under `mw-screenshot-report-theme`, synchronizes same-origin tabs via
  `storage` events and refreshes on `pageshow`/BFCache restore. Report theme
  styling is applied only to report chrome (`data-report-theme`); it never
  filters or tints screenshot pixels and never changes the separate
  screenshot-content theme filter. Status badges and matrix cells include both
  text and shape icons in addition to color. Cards are compact, responsive and
  preserve image aspect ratio, with thumbnails lazy-loaded.
- The ci-dashboard Angular app is decomposed into standalone OnPush
  components: report shell orchestration, header/theme selector, run overview
  and notices, filter toolbar and reusable multi-select menu, gallery/card and
  Changes summary (shared by Gallery and Changes), matrix, and comparison
  viewer. A single report state service owns filters, sort, view, selection,
  URL/history sync, copy fallback and loaded manifest state; a report theme
  service wraps the shared runtime. Component tests cover the theme selector,
  filter menu/toolbar, card/gallery, matrix and comparison viewer; shell
  integration tests retain URL, navigation, copy, deep-link, loading/error and
  empty-state behavior, while theme contrast and controller tests cover both
  explicit and system modes.
- The report provides Matrix, Gallery and Changes views with a keyboard-accessible
  view switcher that preserves filters, counts and any open selected entry.
  Matrix is the default when manifest `expected` coverage metadata exists;
  legacy manifests without expected coverage default to Gallery. Matrix groups
  by platform/application, rows by state and columns by declared devices from
  the manifest/expected metadata (no hardcoded device list), shows a theme chip
  for each row, and horizontally scrolls with focusable actual-entry cell buttons. Each
  cell displays its status and actual-entry cells open the exact screenshot
  viewer entry. Missing (`expected-missing`), failed capture, not-run,
  not-applicable, unsupported, unknown, removed and not-present cells remain
  distinct; not-present is used when no explicit expected capture contract
  exists, and affected-only PR coverage marks unexecuted apps as not-run.
- Gallery groups screenshots into collapsible platform/app application groups
  with device subsections, state cards and changed/new/removed/unchanged
  badges. Collapsing keeps group counts visible via accessible
  `aria-expanded`/`aria-controls` toggles. Changes shows changed/new/removed
  screenshots using active filters and deterministic sort order while
  preserving filter state, result counts, and unchanged screenshots in an
  explicit Show/Hide unchanged disclosure collapsed by default. Gallery and
  Matrix never silently hide unchanged screenshots.
- A sticky accessible filter toolbar provides search, multi-select platform,
  app, device, state, screenshot-content theme and status filters, removable
  active-filter chips, Clear all, filtered counts and per-app counts. Empty
  results show an explicit empty state and clear action. Search is
  whitespace-tokenized: terms are ANDed, each matching case-insensitively
  against any identity field or the full `platform/app/device/state` identity.
  Fields are ANDed together; selected values within one field are ORed; empty
  selections mean All. Screenshot content theme uses expected/capture theme
  metadata when present and otherwise the documented legacy mapping (states
  ending in `-dark` are dark captures); this remains separate from the report
  theme control. Mobile layouts keep the toolbar compact/scrollable without
  occluding scrollable content.
- Thumbnails are lazy-loaded, preserve aspect ratio and open a full-size
  lightbox, and changed cards show previous, current, and highlighted pixel
  diff side by side.
- The viewer opens per entry (changed, new, removed, unchanged) with
  side-by-side, draggable overlay slider, pixel-diff, blink, current-only and
  baseline-only modes. Modes that need missing assets are disabled with a
  visible explanation; dimension changes show the previous/current sizes and
  are never stretched. Fit-to-screen, actual-size (scrolling tall and wide
  captures), synchronized zoom/pan (mouse/pointer/touch), full-screen and
  download links for available images work on long full-page captures. The
  single labelled 0–100 overlay reveal slider lives in a non-scrolling control
  strip above the independently scrolling image stage, so it stays visible on
  desktop, short/narrow mobile viewports and full-screen; dragging or touching
  it never starts image pan, navigation or dialog dismissal.
- `apps/ci-dashboard/e2e/comparison-viewer.spec.mts` (the inferred
  `ci-dashboard:e2e` Playwright target, run by affected PR web E2E and the
  nightly full Angular E2E suite) uses synthetic tall/wide screenshots to verify
  the pinned slider across stage scroll positions, zoom, actual size, narrow and
  short viewports, keyboard focus/range input, pointer and touch dragging,
  light/dark contrast and full-screen, plus a non-overlay mode without a reveal
  slider.
- Previous/Next navigate within the current filtered order; ArrowLeft/ArrowRight
  and Escape are handled without hijacking slider/input keys, Tab stays in the
  dialog, and focus returns to the trigger on close. Broken/missing images show
  fallbacks. Blink is explicitly user-controlled and disabled when reduced
  motion is preferred.
- Change magnitude shows both pixel counts and a percentage derived only from
  valid positive `diffPixels`/`comparisonPixels` (never dividing by zero or
  showing unavailable metrics as `0%`), with adaptive precision for very small
  nonzero changes (even a single changed pixel in a large full-HD comparison)
  so valid positive metrics never render as zero. Percentages are magnitude
  only, not severity or approval.
- The report can be sorted deterministically by largest/smallest change, app,
  device, or status while preserving filters and result counts. New, removed
  and unavailable-metric entries are labeled separately and sort predictably;
  changed entries retain direct viewer access.
- Summary cards for changed/new/removed/unchanged/total are keyboard-accessible
  status filter buttons with pressed/cleared states and accurate filtered
  counts. The overview displays generated time, capture/comparison status and
  completeness separately, and current/baseline run IDs, commits, branches, PR
  numbers and source run links only when supplied by manifest metadata; absent
  fields render as Unknown rather than Failed. Optional provenance fields are
  backward-compatible with legacy manifests.
- Shareable report URLs use query parameters for `q` search plus repeated
  multi-select platform/app/device/state/theme/status filters in deterministic
  order, sort, view, viewer mode and a stable `platform/app/device/state`
  screenshot identity (never array indexes). Legacy single-value filter links
  and `status=attention` (changed/new/removed) remain readable. Opening a copied
  URL restores the filtered view, report theme and selected screenshot on
  refresh under local, `/nightly/` and `/pr/<number>/` paths without SPA
  fallback; browser back/forward uses `popstate` to restore state. Invalid,
  missing or ambiguous screenshot links and unknown filter values fall back
  with visible notices and leave relative image paths intact. Copy view link
  and Copy link viewer actions label every copied URL as a mutable latest-report
  link, include current run/commit context when available, never claim it is an
  immutable historical snapshot, and show a manual-copy fallback when the
  Clipboard API is unavailable.
- First-run/missing/expired baseline states show prominent Awaiting baseline or
  Comparison unavailable notices (new entries are not presented as
  regressions). Affected-only PR scope is labeled as not full app coverage,
  partial/failed capture is explicit, and zero-entry manifests explain whether
  capture failed, did not run, or the outcome is unknown.

CI publishes the report with GitHub Actions Pages (`actions/deploy-pages`):

- `/nightly/` holds the latest nightly report, `/pr/<number>/` holds the latest
  report for each PR, and the root index links the latest nightly and the last
  five PR reports. Older PR directories are pruned on publish. The generated
  root landing page offers the same System/Light/Dark **Report theme** control
  and shared `mw-screenshot-report-theme` preference, publishes relative
  `./report-theme.css`/`./report-theme.js` assets alongside the index, and keeps
  a CSS `prefers-color-scheme` fallback when JavaScript or storage is
  unavailable. Restored cache snapshots receive the current root assets on
  assemble without modifying retained older report directories, and the landing
  page never depends on a newly published nightly report directory.
- CI dashboard Pages publishing is limited to same-repo PRs currently
  targeting `main` (plus nightly `nightly-e2e.yml`); fork PRs, cancelled runs
  and stacked `feat/**`/`fix/**`/`chore/*` PRs skip Pages and keep their
  artifact-only behavior. PR reports deploy from
  `publish-pr-screenshot-report.yml` via `workflow_run` on `ci` with
  trigger-level `branches-ignore: [main]`; a lightweight read-only `precheck`
  job without Pages environment/concurrency verifies the current open PR/head,
  run/attempt ordering (rejecting superseded/newer runs), the canonical
  non-expired `ci-report-workflow` artifact and optional screenshot PNGs before
  the protected publisher job starts. Successful and failed eligible PRs
  publish a dashboard-only report when no screenshots exist (or when optional
  screenshots are invalid), while legacy screenshot-only runs remain
  publishable; invalid/mismatched canonical reports fail closed. The publisher
  re-downloads/revalidates artifacts and rechecks PR/run/attempt currentness
  before setup and again before deploy/comment, so the `github-pages`
  environment stays restricted to `main` and stale runs cannot overwrite newer
  reports/provenance. Genuine API/download/metadata errors produce explicit
  diagnostics and skip publication; report publishing and visual differences
  never fail the build.
- The assembler landing page lists safe PR title/number, candidate/run
  attempt, conclusion/freshness and screenshot counts only when a manifest
  exists; `dashboard.json` is publicly allowlisted/sanitized by
  `ci report public-projection` and never includes raw logs, commands, paths,
  secrets or arbitrary URLs. The published CI dashboard summary, consolidated
  dashboard and structured links point to the Pages report, and same-repo PRs
  get one sticky PR comment (marker `<!-- memorywell-screenshot-report -->`)
  updated with the dashboard/run links, current gate/candidate/affected
  context and optional screenshot counts.

Generate and view a local report after capturing screenshots and running
`visual-diff compare`:

```sh
pnpm exec nx build ci-dashboard
./tools/shims/memwell screenshot-report build \
  --current dist/.playwright/screenshots \
  --diff-dir dist/.playwright/visual-diff \
  --results dist/.playwright/visual-diff/results.json \
  --app-dir dist/apps/ci-dashboard/browser \
  --output dist/screenshot-report/local
python3 -m http.server 8080 --directory dist/screenshot-report/local
```

Open `http://localhost:8080`. To simulate the assembled Pages site locally, run
`memwell screenshot-report assemble --report dist/screenshot-report/local
--output dist/screenshot-report/site --kind pr --pr 123` (or `--kind nightly`)
and serve `dist/screenshot-report/site`. To add the interactive CI dashboard
data, project a trusted workflow report into the report directory first:

```sh
./tools/shims/ci report public-projection \
  --report tools/ci-cli/tests/fixtures/reports/reference-51279026798.workflow.json \
  --output dist/screenshot-report/local/dashboard.json
```

Live Azure integration checks, including `./tools/shims/memwell verify-seed`, require
credentials/resources and are not run in CI.

Deployed dev performance benchmarking is a separate manual, opt-in Playwright
workflow in `apps/web-perf`; see [`PERFORMANCE.md`](PERFORMANCE.md). Its offline
report/parser fixtures run through `web-perf:test`/`test:coverage`, while live
benchmark runs never execute in required CI, nightly automation or Pages
publication.

## Deterministic domain behavior

- **Memory capture/update:** text and media submissions are associated with the
  correct chronicle/contributor and persisted deterministically with privacy,
  tags, dates, aliases and media links; no model/network/queue call occurs and
  retries use stable IDs/ETags.
- **Human review:** owner-visible flags come from explicit human reports or
  alias conflicts and can be resolved in review; there is no Guardian model
  score or background flag consumer.
- **Contributor integrations:** `/api/v1` and `/api/mcp` require delegated
  scopes plus explicit chronicle-scoped grants, enforce membership/privacy,
  idempotency/conflicts, rate limits and redacted audit, and require `confirm`
  for MCP mutations. See [API_V1.md](API_V1.md) and
  [MCP_INTEGRATIONS.md](MCP_INTEGRATIONS.md).

## Shell navigation and responsive layout

Playwright coverage in `apps/web-shell/e2e` uses synthetic fixture sessions
for `Owner`, `Full Contributor`, `Observer` and `Recipient` roles:

- Navigation shows only the destinations allowed by the active role and locks
  `Recipient` accounts on `/locked`; direct visits to unauthorized routes are
  redirected while host routes remain guarded.
- The desktop project uses a persistent sidebar, the `iPad (gen 7)` viewport
  uses a compact rail, and `Pixel 7` uses bottom navigation with an accessible
  overflow disclosure.
- Shell and remote specs check 320px, Pixel 7, iPad and desktop widths for
  horizontal overflow, 44px mobile touch targets, active-route state, current
  chronicle context, long page-title wrapping, and overflow-menu open/closed
  keyboard and outside-click behavior.

## End-to-end behavior

- Manual memory capture with optional photo/voice (and optional explicit
  transcript record) appears in the intended chronicle timeline without AI,
  queue or Event Grid dependencies.
- An accepted alias change updates contributor/alias history; an invalid or
  conflicting request is surfaced for owner review.
- A human-reported/flagged memory appears in the owner review queue and can be
  resolved.
- Contributor API/MCP create/update/attach/transcript flows behave identically
  to web authorization/privacy, honor idempotency/ETag conflicts, require
  explicit grants/confirmation, and record redacted audit entries. No
  asynchronous processing or queue replay exists.

## Verification ownership

- Keep phase-specific acceptance criteria and exact commands in
  `docs/phase-<n>/_brief.md`.
- Use `EVENTS.md`, `VOICE_PHOTO_PIPELINE.md`, and `OBSERVABILITY.md` for the
  relevant flow details.
- Confirm actual automated coverage in the service tests; these scenarios do
  not replace tests or the human validation described by the phase workflow.
