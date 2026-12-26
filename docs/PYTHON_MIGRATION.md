# Python backend migration inventory and parity baseline

Parent: #487. This living inventory maps every repository-owned .NET file, test and
contract to its Python implementation. `#488` establishes tooling and this baseline;
`#489`–`#493` complete the mapping and record verification evidence.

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

| Original C# test file                                           | Python parity target                                                 | Status         |
| --------------------------------------------------------------- | -------------------------------------------------------------------- | -------------- |
| `backends/core/tests/AgentParityTests.cs`                       | `backends/core/tests/test_agent_parity.py`                           | ported (#489)  |
| `backends/core/tests/AiUsageTests.cs`                           | `backends/core/tests/test_ai_usage.py`                               | ported (#489)  |
| `backends/core/tests/CadenceEventServiceTests.cs`               | `backends/core/tests/test_cadence_event_service.py`                  | ported (#489)  |
| `backends/core/tests/CadencePromptTests.cs`                     | `backends/core/tests/test_cadence_prompt.py`                         | ported (#489)  |
| `backends/core/tests/ChatCompletionClientTests.cs`              | `backends/core/tests/test_ai_usage.py`                               | ported (#489)  |
| `backends/core/tests/ConsumerEventLedgerTests.cs`               | `backends/core/tests/test_consumer_event_ledger.py`                  | ported (#489)  |
| `backends/core/tests/EventGridEnvelopeAdapterTests.cs`          | `backends/core/tests/test_event_grid_envelope_adapter.py`            | ported (#489)  |
| `backends/core/tests/EventGridPublisherTests.cs`                | `backends/core/tests/test_event_grid_publisher.py`                   | ported (#489)  |
| `backends/core/tests/InviteClaimServiceTests.cs`                | `backends/core/tests/test_invite_claim_service.py`                   | ported (#489)  |
| `backends/core/tests/MemoryProcessingTests.cs`                  | `backends/core/tests/test_memory_processing.py`                      | ported (#489)  |
| `backends/core/tests/MessageHandlerTests.cs`                    | `backends/core/tests/test_message_handler.py`                        | ported (#489)  |
| `backends/core/tests/MessagingIdempotencyTests.cs`              | `backends/core/tests/test_messaging_idempotency.py`                  | ported (#489)  |
| `backends/core/tests/PrincipalParserTests.cs`                   | `backends/core/tests/test_principal_parser.py`                       | ported (#489)  |
| `backends/core/tests/RagRetrievalTests.cs`                      | `backends/core/tests/test_rag_retrieval.py`                          | ported (#489)  |
| `backends/core/tests/TelemetrySafeguardsTests.cs`               | `backends/core/tests/test_telemetry_safeguards.py`                   | ported (#489)  |
| `backends/bff/tests/BffAgentFunctionsTests.cs`                  | `backends/bff/tests/test_bffagentfunctionstests.py`                  | pending (#490) |
| `backends/bff/tests/BffAuthorizationScopeRegressionTests.cs`    | `backends/bff/tests/test_bffauthorizationscoperegressiontests.py`    | pending (#490) |
| `backends/bff/tests/BffAuthorizationTests.cs`                   | `backends/bff/tests/test_bffauthorizationtests.py`                   | pending (#490) |
| `backends/bff/tests/BffCoreAdaptersTests.cs`                    | `backends/bff/tests/test_bffcoreadapterstests.py`                    | pending (#490) |
| `backends/bff/tests/BffCorsPolicyTests.cs`                      | `backends/bff/tests/test_bffcorspolicytests.py`                      | pending (#490) |
| `backends/bff/tests/BffCrudParityTests.cs`                      | `backends/bff/tests/test_bffcrudparitytests.py`                      | pending (#490) |
| `backends/bff/tests/BffInviteClaimTests.cs`                     | `backends/bff/tests/test_bffinviteclaimtests.py`                     | pending (#490) |
| `backends/bff/tests/BffMemoryProcessingTests.cs`                | `backends/bff/tests/test_bffmemoryprocessingtests.py`                | pending (#490) |
| `backends/bff/tests/BffMemoryVisibilityTests.cs`                | `backends/bff/tests/test_bffmemoryvisibilitytests.py`                | pending (#490) |
| `backends/bff/tests/BffOwnerBootstrapCasTests.cs`               | `backends/bff/tests/test_bffownerbootstrapcastests.py`               | pending (#490) |
| `backends/bff/tests/BffReviewFunctionTests.cs`                  | `backends/bff/tests/test_bffreviewfunctiontests.py`                  | pending (#490) |
| `backends/bff/tests/BffReviewServiceTests.cs`                   | `backends/bff/tests/test_bffreviewservicetests.py`                   | pending (#490) |
| `backends/bff/tests/BffSessionTests.cs`                         | `backends/bff/tests/test_bffsessiontests.py`                         | pending (#490) |
| `backends/bff/tests/BffSetupFencingTests.cs`                    | `backends/bff/tests/test_bffsetupfencingtests.py`                    | pending (#490) |
| `backends/bff/tests/BffTestHelpers.cs`                          | `backends/bff/tests/test_bfftesthelpers.py`                          | pending (#490) |
| `backends/bff/tests/CosmosEntityStoreConfigTests.cs`            | `backends/bff/tests/test_cosmosentitystoreconfigtests.py`            | pending (#490) |
| `backends/bff/tests/TestMemoryWriter.cs`                        | `backends/bff/tests/test_testmemorywriter.py`                        | pending (#490) |
| `backends/workers/tests/FunctionHandlerTests.cs`                | `backends/workers/tests/test_functionhandlertests.py`                | pending (#491) |
| `backends/workers/tests/StorageQueueProcessingFunctionTests.cs` | `backends/workers/tests/test_storagequeueprocessingfunctiontests.py` | pending (#491) |
| `backends/workers/tests/StorageQueueTriggerTests.cs`            | `backends/workers/tests/test_storagequeuetriggertests.py`            | pending (#491) |

## Core parity evidence (#489)

- All 39 production C# Core files are ported under `backends/core/memorywell_core` (`agents`, `events`, `invites`, `persistence`, `security`, `services`) with UUIDv5, Cosmos/Postgres schema, consumer ledger, invite/alias, AI usage/quota, RAG and telemetry contracts preserved.
- Python test suite: 132 tests, ~83% line / branch coverage (Cobertura XML at `coverage/backends/core/coverage.xml`), Ruff + complexity clean (complexipy advisory/blocking), Pyright strict clean.

## CI and deployment hooks to preserve

- `tools/ci-cli`: preflight/candidate-plan scope, graph evaluator, validation/coverage reporting, diagnostics, Sonar verifier; must move from `ci-cli`-only Python assumptions to all Python backend projects in #493.
- `.github/actions/setup-native-toolchain`, CI `validate`/`sonar` jobs, `sonar.yml`, `nightly-e2e.yml`, `release.yml`: .NET SDK/NuGet/MSBuild hooks stay until #493; Python backend tooling is pinned and isolated.
- `infra/modules/bff-function.bicep`, `infra/modules/functions.bicep`: FC1 Linux, `dotnet-isolated 10.0`, 2048 MB, identity-based connections; #492 switches runtime to Python without resource replacement.
- `tools/memwell-cli/internal/publish/{bff,functions}.go`: currently runs `func publish --dotnet-version 10.0`; #492 switches to Python artifact/requirements/wheel packaging and cache fingerprints.
- `backends/bff/playwright.config.mts` and root dev scripts: opt-in Python host verification in #490/#492, then default.
- Historical #420 timing baseline (components, not guarantees): ~159s Sonar job, ~33s instrumented build, ~7s begin, ~22s warm toolchain restore, ~79s end.

## Python tooling commands (#488)

- `uv sync --frozen --all-packages --all-groups` (from `backends/`)
- `pnpm exec nx run backends-core:python:lint` / `python:format:check` / `python:typecheck` /
  `python:test` / `python:test:coverage` / `python:build` / `python:package` (same for `backends-bff`, `backends-workers`)
- `pnpm exec nx run ci-cli:lint` reuses the calibrated Ruff/complexipy policy over ci-cli and backend Python sources.
- `uv` pin: `.github/toolchains/uv-version`; lock: `backends/uv.lock`.
