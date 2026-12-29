# Python backend migration inventory and parity baseline

> **BYOAI supersession (#545/#552):** the later source cutover retired
> `backends/workers`, messaging/event/queue APIs, PostgreSQL/pgvector and other
> obsolete runtime packages. Lists below record the historical migration
> baseline; see [ADR 0008](adr/0008-byoai-cutover.md) and
> [ARCHITECTURE.md](ARCHITECTURE.md) for current architecture.

Parent: #487. This living inventory mapped every repository-owned .NET file,
test and contract to its Python implementation. `#488` established tooling and
this baseline; `#489`–`#493` completed the port, packaging, deployment and
retirement. All repository-owned .NET source/project/config/SDK gates were
removed by #493 (ADR 0007).

## Runtime selection and feasibility

- Python runtime: `3.11` (pinned `.github/toolchains/python-version`), aligned with `tools/ci-cli`.
- Azure Functions Flex Consumption: Python 3.11 is supported on Linux with runtime 4.x and the Functions v2 Python programming model; extension bundle `Microsoft.Azure.Functions.ExtensionBundle` supplies Cosmos DB/timer/queue bindings while `requirements.txt` installs `azure-functions`, `azure-storage-queue`, `azure-cosmos`, `azure-identity` and `azure-eventgrid` as needed.
- Managed identity connections keep host/storage/Cosmos/Event Grid identity-based settings; no connection-string or key fallback is introduced.
- No live Azure validation is performed in this repository change; #492 records the owner-approved non-production smoke and rollback gate.

## .NET project inventory (baseline main)

| Project            |                 C# files | Python package                        |
| ------------------ | -----------------------: | ------------------------------------- |
| `backends-core`    | 39 production + 15 tests | `backends/core/memorywell_core`       |
| `backends-bff`     | 20 production + 17 tests | `backends/bff/memorywell_bff`         |
| `backends-workers` |   5 production + 3 tests | `backends/workers/memorywell_workers` |

Total: 99 C# files (64 production, 35 test/support). Root MSBuild/formatting:
`MemoryWell.slnx`, `Directory.Build.props`, `global.json`, `.config/dotnet-tools.json`,
`.csharpierrc.json`, `.csharpierignore`, `backends/workspace/project.json`.

## Runtime dependency mapping

| .NET package                                  | Python replacement                                                                                                |
| --------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Azure.Identity                                | `azure-identity`                                                                                                  |
| Microsoft.Azure.Cosmos                        | `azure-cosmos`                                                                                                    |
| Azure.Messaging.EventGrid                     | `azure-eventgrid`                                                                                                 |
| Npgsql                                        | `psycopg` (vector values passed as text `[x,y,...]::vector`)                                                      |
| Newtonsoft.Json / System.Text.Json            | Python stdlib `json` with explicit camelCase serializers                                                          |
| Microsoft.Extensions.Configuration/DI/Logging | typed dataclasses, explicit factories and stdlib `logging`                                                        |
| OpenTelemetry / Azure Monitor                 | `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http`, `azure-monitor-opentelemetry` |
| Microsoft.Azure.Functions.Worker.*            | `azure-functions` Python v2 decorators                                                                            |
| xUnit / Coverlet                              | `pytest`, `pytest-asyncio`, `pytest-cov` (branch Cobertura XML)                                                   |

### Additional Core adapter/service parity tests

- `backends/core/tests/test_backend_adapters.py` — Cosmos document/memory adapter partition, ETag CAS, vector query, configuration, Postgres mirror and Event Grid client contracts.
- `backends/core/tests/test_service_registration.py` — typed Core service wiring and telemetry provider construction.

## Test parity manifest

| Original C# test file                                           | Python parity target                                               | Status        |
| --------------------------------------------------------------- | ------------------------------------------------------------------ | ------------- |
| `backends/core/tests/AgentParityTests.cs`                       | `backends/core/tests/test_agent_parity.py`                         | ported (#489) |
| `backends/core/tests/AiUsageTests.cs`                           | `backends/core/tests/test_ai_usage.py`                             | ported (#489) |
| `backends/core/tests/CadenceEventServiceTests.cs`               | `backends/core/tests/test_cadence_event_service.py`                | ported (#489) |
| `backends/core/tests/CadencePromptTests.cs`                     | `backends/core/tests/test_cadence_prompt.py`                       | ported (#489) |
| `backends/core/tests/ChatCompletionClientTests.cs`              | `backends/core/tests/test_ai_usage.py`                             | ported (#489) |
| `backends/core/tests/ConsumerEventLedgerTests.cs`               | `backends/core/tests/test_consumer_event_ledger.py`                | ported (#489) |
| `backends/core/tests/EventGridEnvelopeAdapterTests.cs`          | `backends/core/tests/test_event_grid_envelope_adapter.py`          | ported (#489) |
| `backends/core/tests/EventGridPublisherTests.cs`                | `backends/core/tests/test_event_grid_publisher.py`                 | ported (#489) |
| `backends/core/tests/InviteClaimServiceTests.cs`                | `backends/core/tests/test_invite_claim_service.py`                 | ported (#489) |
| `backends/core/tests/MemoryProcessingTests.cs`                  | `backends/core/tests/test_memory_processing.py`                    | ported (#489) |
| `backends/core/tests/MessageHandlerTests.cs`                    | `backends/core/tests/test_message_handler.py`                      | ported (#489) |
| `backends/core/tests/MessagingIdempotencyTests.cs`              | `backends/core/tests/test_messaging_idempotency.py`                | ported (#489) |
| `backends/core/tests/PrincipalParserTests.cs`                   | `backends/core/tests/test_principal_parser.py`                     | ported (#489) |
| `backends/core/tests/RagRetrievalTests.cs`                      | `backends/core/tests/test_rag_retrieval.py`                        | ported (#489) |
| `backends/core/tests/TelemetrySafeguardsTests.cs`               | `backends/core/tests/test_telemetry_safeguards.py`                 | ported (#489) |
| `backends/bff/tests/BffAgentFunctionsTests.cs`                  | `backends/bff/tests/test_bff_agent_functions.py`                   | ported (#490) |
| `backends/bff/tests/BffAuthorizationScopeRegressionTests.cs`    | `backends/bff/tests/test_bff_authorization_scope_regression.py`    | ported (#490) |
| `backends/bff/tests/BffAuthorizationTests.cs`                   | `backends/bff/tests/test_bff_authorization.py`                     | ported (#490) |
| `backends/bff/tests/BffCoreAdaptersTests.cs`                    | `backends/bff/tests/test_bff_core_adapters.py`                     | ported (#490) |
| `backends/bff/tests/BffCorsPolicyTests.cs`                      | `backends/bff/tests/test_bff_cors_policy.py`                       | ported (#490) |
| `backends/bff/tests/BffCrudParityTests.cs`                      | `backends/bff/tests/test_bff_crud_parity.py`                       | ported (#490) |
| `backends/bff/tests/BffInviteClaimTests.cs`                     | `backends/bff/tests/test_bff_invite_claim.py`                      | ported (#490) |
| `backends/bff/tests/BffMemoryProcessingTests.cs`                | `backends/bff/tests/test_bff_memory_processing.py`                 | ported (#490) |
| `backends/bff/tests/BffMemoryVisibilityTests.cs`                | `backends/bff/tests/test_bff_memory_visibility.py`                 | ported (#490) |
| `backends/bff/tests/BffOwnerBootstrapCasTests.cs`               | `backends/bff/tests/test_bff_owner_bootstrap_cas.py`               | ported (#490) |
| `backends/bff/tests/BffReviewFunctionTests.cs`                  | `backends/bff/tests/test_bff_review_function.py`                   | ported (#490) |
| `backends/bff/tests/BffReviewServiceTests.cs`                   | `backends/bff/tests/test_bff_review_service.py`                    | ported (#490) |
| `backends/bff/tests/BffSessionTests.cs`                         | `backends/bff/tests/test_bff_session.py`                           | ported (#490) |
| `backends/bff/tests/BffSetupFencingTests.cs`                    | `backends/bff/tests/test_bff_setup_fencing.py`                     | ported (#490) |
| `backends/bff/tests/BffTestHelpers.cs`                          | inline helpers in BFF tests                                        | ported (#490) |
| `backends/bff/tests/CosmosEntityStoreConfigTests.cs`            | `backends/bff/tests/test_cosmos_entity_store_config.py`            | ported (#490) |
| `backends/bff/tests/TestMemoryWriter.cs`                        | FakeMemoryWriter in test_bff_agent_functions.py                    | ported (#490) |
| `backends/workers/tests/FunctionHandlerTests.cs`                | `backends/workers/tests/test_function_handler.py`                  | ported (#491) |
| `backends/workers/tests/StorageQueueProcessingFunctionTests.cs` | `backends/workers/tests/test_storage_queue_processing_function.py` | ported (#491) |
| `backends/workers/tests/StorageQueueTriggerTests.cs`            | `backends/workers/tests/test_storage_queue_trigger.py`             | ported (#491) |

## Deployment/runtime cutover readiness (#492)

- Bicep BFF/Workers modules updated to Python `3.11` runtime while retaining FC1 Flex Consumption, 2048 MB, max 5 instances, Linux, identity-based host/Cosmos connections, managed deployment blob auth, Key Vault reference identity, Easy Auth required authentication, VNet integration, and all existing RBAC/resource names.
- `backends/{bff,workers}/requirements.txt` are sorted pinned PyPI exports derived from `backends/uv.lock` (`tools/ci-cli/memwell_ci/backend_packaging.py validate` + tests check lock closure and exact pin format; no editable/workspace/private-index entries).
- Go `publish` builds deterministic PEP 427 `memorywell_core` wheels from `backends/core/memorywell_core`, copies only deployable host files, writes a deterministic `package_manifest.json` and zip, excludes `local.settings.json`, tests, `__pycache__`, venv and legacy C#/binary artifacts, rejects symlinks/secrets/unpinned deps, and invalidates both host caches on Core/lock/runtime/package changes.
- Staging directories include a local-only `local.settings.json` with `FUNCTIONS_WORKER_RUNTIME=python` (excluded by `.funcignore`) so Core Tools detects Python and performs remote build. Local Playwright Python-host verification is opt-in via `BFF_PYTHON_HOST=1`.
- Live non-production/staging smoke, Azure `what-if` against the target subscription/resource group, resource-replacement inspection, and cutover/rollback execution require owner approval and were **not** performed in this repository change. No live infrastructure, data or paid resources were touched; no concurrent queue/change-feed consumers were started.

## Workers parity evidence (#491)

- All 5 production C# Worker files are ported under `backends/workers/memorywell_workers` with `backends/workers/function_app.py` registering 10 isolated Functions v2 bindings: `cosmos_changefeed` (extension bundle 4.x properties `connection`, `containerName`, `leaseContainerName`, `createLeaseContainerIfNotExists=false`, `startFromBeginning=false`, lease container `leases`), `timer_cadence` (`0 0 8 * * *`, `runOnStartup=false`), and 8 Storage Queue functions preserving queue names, `AzureWebJobsStorage` identity connection and `messageEncoding=none` settings from `host.json`.
- Shared Core wheel provides ConsumerEventLedger, envelope adaptation, handlers, Guardian/Curator/RAG and cadence logic; queue deliveries use durable per-consumer claims with duplicate suppression, retry/poison bounds and restart/out-of-order replay safety.
- Python Worker test suite: 16 tests covering all handlers, replay/duplicate suppression, transient retry, poison cap, restart continuity, change-feed quota/restart and timer/changefeed binding metadata; coverage and lint/typecheck/build targets cover the package without excluding adapters.

## BFF parity evidence (#490)

- All 20 production C# BFF files are ported under `backends/bff/memorywell_bff` with `backends/bff/function_app.py` registering all 28 Azure Functions v2 routes.
- Security/authorization parity preserved: server-derived memberships, provider matching, body/query scope fencing, Owner bootstrap CAS/fencing/reconciliation, invite hashing/atomic claim, review rollback, CORS allowlists and upload bounds.
- `memorywell_bff/routes.py` fails closed on missing Python Functions/OpenAPI/TS client sources, validates all 28 handlers against metadata and OpenAPI, and is wired into `backends-bff:lint`; the TS guard fails closed unless the Python validator is present and valid.
- OpenAPI contract output is semantically equal to `backends/bff/openapi.json` (27 paths, 10 schemas); `libs/ts-lib-api-types` generation contract unchanged.
- Python BFF test suite: 84 tests, ~80% line/branch coverage (Cobertura XML at `coverage/backends/bff/coverage.xml`); Ruff/complexity/routes/Pyright clean.
- During #490 the .NET BFF host/tests remained temporarily for transition;
  #493 removed them and made Python the default Playwright host. No live
  deployment/cutover was performed.

## Core parity evidence (#489)

- All 39 production C# Core files are ported under `backends/core/memorywell_core` (`agents`, `events`, `invites`, `persistence`, `security`, `services`) with UUIDv5, Cosmos/Postgres schema, consumer ledger, invite/alias, AI usage/quota, RAG and telemetry contracts preserved.
- Python test suite: 132 tests, ~83% line / branch coverage (Cobertura XML at `coverage/backends/core/coverage.xml`), Ruff + complexity clean (complexipy advisory/blocking), Pyright strict clean.

## CI and deployment hooks (completed in #493)

- `tools/ci-cli`: preflight marks `platform:python` tasks, `needsPythonBackend`,
  `needsPythonCoverage`/`needsPythonLint` for backend `platform:python` and
  `ci-cli` projects, and emits `hasPythonTasks`/`needsPythonBackend` outputs;
  candidate planning/coverage verification/structured reports cover all three
  backend projects plus CI CLI. No `.NET` scanner-mode planner remains.
- `.github/actions/setup-native-toolchain`, CI `validate`/`sonar` jobs,
  `sonar.yml`, `nightly-e2e.yml`, `release.yml`, `staging-lifecycle.yml` and
  `publish-pr-screenshot-report.yml`: .NET SDK/NuGet/MSBuild/CSharpier hooks
  are removed; Python 3.11 + `uv` backend sync, Java 21 and pinned generic
  SonarScanner CLI (with checksum) are the active toolchains.
- `infra/modules/bff-function.bicep`, `infra/modules/functions.bicep`: FC1
  Linux, 2048 MB, identity-based connections, VNet/Easy Auth preserved; runtime
  is Python `3.11` with `FUNCTIONS_WORKER_RUNTIME=python` (#492).
- `tools/memwell-cli/internal/publish/{bff,functions}.go`: publishes
  deterministic clean Python staging artifacts via
  `func azure functionapp publish --build remote`; requirements exports live in
  `backends/{bff,workers}/requirements.txt` and are verified against
  `backends/uv.lock`; shared Core wheel and package manifests are generated by
  the Go publisher and cached by fingerprints including Core/lock/runtime/
  package inputs (#492).
- `backends/bff/playwright.config.mts` and root dev scripts: Python host is the
  default (`func start --port 7071`, `FUNCTIONS_WORKER_RUNTIME=python`).
- Historical #420 timing baseline (components, not guarantees, while .NET
  existed): ~159s Sonar job, ~33s instrumented build, ~7s begin, ~22s warm
  toolchain restore, ~79s end. New generic-scanner hosted cold/warm comparisons
  are unmeasured until authorized CI runs on the pushed stack; no savings are
  assumed.

## Final retirement evidence (#493)

- Removed all repository-owned C# source/tests (`backends/{core,bff,workers}`
  `.cs`, `.csproj`, test projects), `MemoryWell.slnx`, `Directory.Build.props`,
  `global.json`, `.config/dotnet-tools.json`, CSharpier config/ignore,
  `.github/toolchains/dotnet-version`, `backends/workspace`, and .NET
  API-plugin executors/helpers. `@nx/dotnet` and its lockfile dependency were
  removed through pnpm.
- Canonical Python targets (`lint`, `build`, `package`, `typecheck`,
  `format:check`, `format`, `test`, `test:coverage`) own `platform:python`
  projects `backends-core`, `backends-bff` and `backends-workers`; `format` is
  the only mutating/uncached target. `test:coverage` runs from the workspace
  root and emits disjoint Cobertura XML with relative source paths.
- `sonar-project.properties` imports backend Python + CI CLI Cobertura XML,
  TS LCOV and Go coverage; scanner is the pinned official generic
  SonarScanner CLI 8.5.0.16571 (Java 21, OIDC, checksum
  `4d0e8b2631974c90427a4085dd6ca8be7e3587de2055a69a96d020941e3a629e`),
  writing explicit metadata at `.sonarqube/report-task.txt` and verifying the
  exact CE task/analysis/gate through `ci_verify-sonar-gate`.
- Verification commands run locally: backend Nx lint/build/format:check/
  test:coverage across `backends-core`, `backends-bff`, `backends-workers`;
  `pnpm exec nx test ci-cli` (including `ci-cli:lint` complexity gate), Go
  module tests (`tools/memwell-cli`), Bicep build/lint/format:check, docs
  duplication and pre-commit hooks. Derived Linux package requirements
  remain exact-pinned against `backends/uv.lock`.
- Owner approval gates unchanged: live staging/non-production smoke,
  `az deployment what-if`, replacement/resource inspection, cutover,
  rollback execution and any owner-run hosted benchmark comparisons were not
  performed by the agent; no live infrastructure was touched.

## Python tooling commands

- `uv sync --frozen --all-packages --all-groups --no-build` (from `backends/`)
- `pnpm exec nx run backends-core:lint` / `:typecheck` / `:format:check` /
  `:format` / `:test` / `:test:coverage` / `:build` / `:package` (same for
  `backends-bff`, `backends-workers`)
- `pnpm exec nx run ci-cli:lint` reuses the calibrated Ruff/complexipy policy
  over ci-cli and backend Python sources.
- `uv` pin: `.github/toolchains/uv-version`; lock: `backends/uv.lock`.
