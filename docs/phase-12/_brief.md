# Phase 12 — Python script entry points

## Goal

Collapse the many per-concern bash scripts under `scripts/` into a single
Python entry point per family (provision, publish, validate, check, teardown,
generate_env), defaulting to the "all" flow when no arguments are given.
Convert the bash implementations to Python, keep thin bash shims at the new
names, and add pytest unit tests for the Python modules.

## Status

Implementation complete on `phase-12-python-script-entrypoints`. Awaiting
human review.

## Target

- Python 3.11 scripts under `scripts/` with argparse CLIs and an interactive
  (questionary) menu when run with no arguments on a TTY.
- Thin bash shims (`provision`, `publish`, `validate`, `check`, `teardown`,
  `generate_env`) that `exec python3`.
- Shared modules `_common.py`, `_log.py`, `_azure.py`.
- pytest unit tests under `scripts/tests/`.

## Scope and compatibility

- Replaces provision-_, publish-_, validate-_, check-_, teardown.sh,
  generate-env.sh, seed.sh, verify-seed.sh, common.sh, _azure.sh, _log*.sh,
  _bruno.sh with Python equivalents. Only run-cosmos-emulator.sh remains bash.
- Preserves CLI flags, exit codes (check state: 0/1/2/64), env-var contract,
  .provision-outputs.json handling, and CI logging annotations/summary.
- Azure control-plane calls use subprocess to `az` (preserving exact commands);
  the originally considered Azure SDK migration is deferred because the scripts
  also drive docker/dotnet/func/npm/bicep, which have no SDK equivalent.

## Prerequisites

- Phase 11 merged.

## Checklist

- [x] Shared modules and entry points implemented.
- [x] Bash shims created; obsolete bash scripts removed.
- [x] CI workflows updated.
- [x] Docs and AGENTS.md updated.
- [x] Unit tests passing (54 tests).

## Ordered steps

1. Foundation modules (_common, _log, _azure).
2. provision.py.
3. publish.py.
4. validate.py.
5. check.py.
6. teardown.py.
7. generate_env.py.
8. Shims + removal of obsolete bash scripts.
9. CI/docs updates + tests.

## What changed

- Added Python entry points and shared modules; removed obsolete bash scripts;
  added bash shims; updated CI, docs, AGENTS; added/updated tests.

## Why

Consolidate per-concern scripts into one entry point per family, defaulting to
"all", and move implementation to Python with unit tests.

## ELI5

Instead of a dozen provision-*.sh files, there is now one `provision` command
that asks what to do (or just does everything when run in CI).

## Validate

- `cd scripts && pytest -q` (54 passed).
- `ruff check scripts` and `ruff format --check scripts` (clean).
- `pnpm docs:dup`.
