# ADR 0007 — Migrate repository-owned .NET backends to Python 3.11

- **Status:** Accepted (implemented through stacked issues #488–#493)
- **Date:** 2026-12-25
- **Related:** #487 (epic), #488, #489, #490, #491, #492, #493, #362, #384, #394, #420

## Context

MemoryWell runs its shared Core library, BFF HTTP API and background Workers as
.NET 10 isolated Azure Functions / class library projects. The repository
already pins Python 3.11 for `tools/ci-cli` (Ruff/complexipy/coverage) and
maintains Angular/TypeScript, Go (`tools/memwell-cli`) and Bicep sources. The
.NET toolchain adds SDK/NuGet/MSBuild restore and C# analyzer cost to CI and
requires the specialized SonarScanner for .NET.

## Decision

1. **Runtime and hosting:** Use Python 3.11 on Azure Functions Flex
   Consumption (`linux`, Functions runtime 4.x). Keep the existing Flex
   Consumption profiles, 2048 MB instance size, managed identities, VNet,
   Storage Queue and Event Grid topology. Python 3.11 is the single pinned
   runtime across CI tooling and both hosts; no dual runtime remains after
   cutover. (Live region/runtime availability validation is an owner-approved
   non-production smoke step in #492.)
2. **Programming model:** Use the Azure Functions Python v2 programming model
   (`azure-functions` decorators with `function_app.py`) with the standard HTTP
   model, queue/timer/Cosmos DB triggers and `host.json` extension bundle. No
   FastAPI/ASGI hosting layer is added.
3. **Dependency management:** A locked `uv` workspace at `backends/` with
   members `memorywell-core`, `memorywell-bff` and `memorywell-workers`.
   `backends/uv.lock` is committed; local and CI installs use
   `uv sync --frozen --all-packages --all-groups --no-build`. Runtime SDKs are minimal:
   `azure-identity`, `azure-cosmos`, `azure-eventgrid`, `psycopg`,
   OpenTelemetry/Azure Monitor exporters, `azure-functions` and
   `azure-storage-queue`. Standard library JSON/UUID/hash/crypto replace
   Newtonsoft.Json and framework utilities.
4. **Quality tooling:** pytest + pytest-cov (branch coverage, Cobertura XML),
   Ruff (`select` includes bugbear/pyupgrade/pylint budgets), complexipy
   calibrated to the existing `tools/ci-cli/complexity.toml` policy (advisory
   cognitive <= 8/statements <= 30; blocking <= 15/10/10/40), and Pyright for
   strict type checking of backend sources.
5. **Packaging:** `memorywell-core` builds as a standard PEP 517 wheel. Each
   host publishes pinned requirements plus the Core wheel into a reproducible
   Linux artifact; remote build consumes pinned requirements. No symlinks,
   secrets, tests, virtualenvs or `.NET` binaries enter the artifact.
6. **Nx ownership:** `backends-core`, `backends-bff` and `backends-workers`
   own the Python sources/tests. Transitional targets are named `python:*` so
   the existing .NET `build`/`lint`/`format:check`/`test`/`test:coverage` gates
   continue to run unchanged. Final retirement (#493) renames the remaining
   Python targets to the canonical names and removes `.NET` projects/plugins.
7. **SonarCloud:** Keep the supported .NET scanner while any C# remains. Once
   all repository-owned C# is removed, switch to the pinned official generic
   SonarScanner CLI with Java 21 provisioning, OIDC, explicit multi-project
   coverage imports (backend Python + ci-cli Python Cobertura XML, TS LCOV, Go
   cover profile) and fail-closed metadata/analysis verification.

## Consequences

- Product behavior, security boundaries, event envelopes, Cosmos/PostgreSQL
  schemas, queue/lease semantics and near-zero cost posture are preserved.
- CI loses .NET SDK/NuGet restore/MSBuild and the .NET-specific Sonar scanner
  path after retirement; vendored host runtimes (Functions Core Tools/Bicep)
  are independent of repository-owned code.
- Python hosts and tests must be validated through Nx affected graphs using
  explicit workspace dependencies (`backends-bff`/`backends-workers` depend on
  `backends-core`).
- Rollback before retirement keeps the already-deployed .NET release artifact
  and runtime configuration immutable; after retirement the previous artifact
  remains deployable until the Python cutover is verified.

## Outcome (#493)

All seven decisions are implemented: `.NET` source/project/solution/MSBuild/
CSharpier files and SDK/NuGet hooks are removed, canonical Nx targets are Python
Ruff/Pyright/build/package/test/coverage/format targets on `platform:python`
projects, and SonarCloud uses the checksum-pinned generic SonarScanner CLI with
Java 21. Live staging smoke/what-if/cutover and hosted cold/warm measurements
remain owner-approved operational follow-ups, not claimed as executed here.
