# Python complexity quality gate (`ci-cli`)

`tools/ci-cli` enforces local Python complexity checks as part of the normal
`ci-cli:lint` Nx target so affected/full CI fails before a SonarCloud S3776
remediation loop starts. SonarCloud S3776 remains the authoritative cognitive
complexity gate; local checks are calibrated guards, not a Sonar replacement.

## Commands

```sh
# Once per checkout (Python 3.11-compatible environment; creates tools/ci-cli/.venv)
pnpm exec nx run ci-cli:setup-tools

# AST syntax check, Ruff complexity rules, complexipy estimate, TS evaluator tsc check
pnpm exec nx run ci-cli:lint
```

`ci-cli:lint` is cacheable and the unified CI validation job runs it through
normal affected/full Nx `lint` selection. `ci-cli:setup-tools` is an
intentionally non-cacheable local bootstrap target. Lint itself never installs
or downloads tools: missing binaries or version mismatches fail closed with the
required version, the binary searched, and the `setup-tools`/documentation
remediation command.

## Pinned tooling and installation

- Tools: Ruff `0.12.3` (`ruff-version`) and complexipy `9.0.0`
  (`complexipy-version`) in `.github/toolchains/`.
- Direct pins: `tools/ci-cli/requirements-dev.in`.
- Locked dependencies: `tools/ci-cli/requirements-dev.txt`, generated with all
  transitive pins and SHA-256 hashes:

  ```sh
  uv pip compile tools/ci-cli/requirements-dev.in \
    --python-version 3.11 --generate-hashes --no-header --no-annotate \
    -o tools/ci-cli/requirements-dev.txt
  ```

- Local setup installs the lock into `tools/ci-cli/.venv` with
  `pip install --require-hashes --no-deps --only-binary=:all:`. The checker
  prefers `.venv/bin/{ruff,complexipy}` and otherwise falls back to `PATH`.
- CI installs the same lock into a cached isolated virtualenv
  (`~/.cache/memorywell/python-lint-venv`), exposes only `ruff` and
  `complexipy` on `PATH`, and validates the exact pinned versions. The
  `setup-native-toolchain` `install-python-lint` input is wired in `ci.yml`
  from the preflight `needs_python_lint` plan output (conservative fallback
  true) and also when `needs_python_coverage` is planned, because cumulative
  `ci-cli:test:coverage` runs exercise pinned-tool behavior even on stacked PRs
  whose incremental scope has no Python lint target; `sonar.yml` full coverage
  enables it for the same nested-tool reason. The opt-in Nx Cloud worker template installs the
  same hash-locked requirements and verifies the pinned versions; distributed
  worker execution was not dispatched/verified in this session (pilot remains
  opt-in/off by default).

## Policy and thresholds

Policy lives in `tools/ci-cli/complexity.toml`. Checked source scope is
production `tools/ci-cli/memwell_ci` and `tools/ci-cli/tests` (AST syntax
validation covers all `tools/ci-cli/**/*.py`, skipping `.venv` and
`__pycache__`).

| Checker / rule       | Advisory target | Blocking limit | Metric                              |
| -------------------- | --------------- | -------------- | ----------------------------------- |
| complexipy cognitive | `> 8` warning   | `> 15` failure | local cognitive-complexity estimate |
| Ruff `C901`          | —               | `> 10` failure | cyclomatic complexity               |
| Ruff `PLR0912`       | —               | `> 10` failure | branch count                        |
| Ruff `PLR0915`       | `> 30` warning  | `> 40` failure | statement count                     |

Blocking limits align with the repository guidance (preferred cognitive 8,
historical Sonar S3776 threshold 15, preferred nesting at most two levels and
review beyond roughly 30 executable lines) while keeping the lint gate
actionable and baseline-clean. Diagnostics report
`LEVEL path:line function metric actual=X limit=Y`; advisory lines print but
exit zero, blocking lines exit nonzero. Advisory/blocking thresholds are not
suppression rules and must not be relaxed, excluded or bypassed to obtain a
green gate.

## Local vs SonarCloud limits and comparison

Live SonarCloud quality-profile settings and current Sonar findings were not
available during this implementation (no Sonar API access/credentials
introduced; `sonar-project.properties` only declares Python `3.11`, sources,
exclusions and the CI CLI coverage report path). Therefore the live S3776
profile threshold and finding-by-finding parity are **unverified/unavailable**.
Historical evidence from #91 records Python `S3776` violations with the
historical threshold 15; `AGENTS.md` previously recorded the same historical
limit. Do not treat local thresholds as proof of the live Sonar profile.

Representative constructs measured with the pinned tools against
`tools/ci-cli/tests/fixtures/complexity/`:

| Construct (fixture function)                    | Ruff C901 | Ruff PLR0912 | Ruff PLR0915 | complexipy cognitive | Notes / discrepancy                                                                                             |
| ----------------------------------------------- | --------: | -----------: | -----------: | -------------------: | --------------------------------------------------------------------------------------------------------------- |
| nested branches (`nested_branches`)             |         3 |            2 |            2 |                    6 | Sonar live value unavailable                                                                                    |
| boolean chain (`boolean_chain`)                 |         2 |            1 |            1 |                    5 | complexipy weights boolean chains; Ruff C901 does not count them as branches the same way                       |
| loops + nested conditions (`loops`)             |         5 |            4 |            4 |                   10 | crosses advisory cognitive 8, below blocking 15                                                                 |
| try/except (`try_except`)                       |         2 |            1 |            2 |                    1 | Sonar live value unavailable                                                                                    |
| comprehension (`comprehensions`)                |         1 |            — |            — |                    1 | no Ruff branch/statement finding at threshold                                                                   |
| nested function (`nested_function`)             |         3 |            — |            2 |                    2 | complexipy 9.0.0 omitted the nested inner function `adjust` from JSON; Ruff analyzed it (C901 2 at threshold 0) |
| historical overloaded fixture (`route_capture`) |        19 |           22 |           54 |                   39 | fails all blocking metrics with actionable diagnostics                                                          |
| simple equivalent (`route_capture`)             |         2 |            1 |            3 |                    2 | passes with zero advisory/blocking findings                                                                     |

Limits of the local checkers:

- Ruff `C901`/`PLR0912`/`PLR0915` are syntactic cyclomatic/branch/statement
  counts, not Sonar cognitive complexity; Ruff has no equivalent S3776 metric.
- complexipy estimates cognitive complexity with its own algorithm and may
  differ from Sonar S3776 (for example nesting/boolean weighting and nested
  function discovery). Nested function handling in complexipy 9.0.0 omitted
  inner functions in our fixtures; keep remediation/refactoring focused on
  understandable functions rather than chasing a single estimate.
- SonarCloud S3776 and the configured quality gate remain authoritative; local
  checks only reduce repeat CI/Sonar failures and report advisory targets early.

## Baseline review and remediation

Before enforcement, the baseline on latest `main` (2026-12-25) had 25 blocking
diagnostics across 21 existing functions: 2 production functions
(`reports._validate_sonar_scanner`, `sonar.verify_sonar_gate`) and 19 test
helpers/tests (including `test_nx_inputs` platform-input contract, report
fixture builders, large workflow contract tests and fake GitHub/Nx helpers).
They were remediated in-place with helper extraction/splitting without changing
assertions or production behavior; synthetic fixtures demonstrate blocking
failure and simple passing behavior. All 137 remaining advisory-only findings
are pre-existing heuristics above the advisory target and below blocking
limits; no blocking findings, suppressions, exclusions or relaxed thresholds
were introduced. No unrelated application code was rewritten.

## Caching, invalidation and verification

`nx.json`'s `pythonShared` input includes `complexity.toml`,
`requirements-dev.in`, `requirements-dev.txt`, the Ruff/complexipy version
files and the native toolchain action; lint's cache and affected hashes also
include project sources by default. The CI toolchain cache key hashes the
version files and both requirements files. `setup-tools` is non-cacheable.

Local verification on 2026-12-25 (Python 3.11.13, isolated cache/data
directories, `NX_NO_CLOUD=true`):

- `ci-cli:setup-tools`: first install completed in about 8s; warm repeat about
  4s.
- `ci-cli:lint`: fresh run completed in about 3.4s (Nx wall time ~5s) with
  `0 blocking, 137 advisory`; deterministic fresh rerun kept the same task
  hash.
- Isolated Nx runs: initial `cache-miss` hash `200997874789`, second run
  `local-cache-hit` with the same hash, and `--skip-nx-cache` fresh run
  `cache-miss` with the same hash. Mutating `complexity.toml`,
  `requirements-dev.txt` or `.github/toolchains/ruff-version` each produced a
  `cache-miss` with a changed hash; restoring inputs restored the original
  hash and `local-cache-hit`.
- `CI=true pnpm exec nx run ci-cli:test --skip-nx-cache`: passed (325 unittest
  tests plus 5 Vitest tests, ~2m27s wall).
  `CI=true pnpm exec nx run ci-cli:test:coverage --skip-nx-cache`: passed
  (325 tests, Cobertura XML generated, ~2m37s wall).
- Controlled Nx blocking probe: temporarily copying the overloaded fixture to
  `tools/ci-cli/memwell_ci/_complexity_probe.py` made `ci-cli:lint` exit 1
  with blocking diagnostics; `nx show projects --affected
--files=apps/web-shell/src/main.ts` selected only `web-shell` (not
  `ci-cli`). The probe file was removed.
- Use `--skip-nx-cache` only for fresh/invalidation diagnostics; normal local
  runs should use the Nx cache as CI does.

Remote CI evidence and final Required/SonarCloud results are recorded in the
#362 handover; no claim is made that local timing predicts GitHub runner
duration.
