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
