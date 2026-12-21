# ADR 0004: Cosmos-only persistence and vector retrieval evaluation

- Status: evaluate; retain Cosmos canonical + PostgreSQL mirror default for now
- Issue: #238 (epic #237; prerequisites #88 and #240)
- Date: 2026-12-21

## Inventory: PostgreSQL dependencies as of this evaluation

| Area                  | File(s)                                                                                                                                                                   | Dependency / behavior                                                                                                                                                                                                                     |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Canonical store       | `backends/shared/MemoryWell.Core/Persistence/CosmosMemoryStore.cs`, `MemoryDocument.cs`, `MemoryProcessingService.cs`                                                     | All memory reads/writes go through `IMemoryRepository`; Cosmos `memories` is canonical, partition `/chronicleId`, 1536-dim `quantizedFlat` cosine index                                                                                   |
| Mirror                | `PostgresMemoryMirror.cs`, `IMemoryStore.cs` (`MemoryRepository`), `MemoryWellServiceRegistration.cs`                                                                     | Every `MemoryRepository.SaveAsync` upserts Cosmos then mirrors to Postgres `documents` with deterministic UUID v5; `POSTGRES_CONNECTION_STRING` absent falls back to in-memory mirror locally                                             |
| RAG                   | `Agents/Rag.cs`                                                                                                                                                           | pgvector `embedding <=> @embedding::vector` overload for a `DbConnection`; Cosmos/shared retriever path ranks in memory/lists from repository; new `CosmosVectorQuery`/`CosmosMemoryStore.SearchAsync` adds scoped `VectorDistance` query |
| API / BFF / Functions | `backends/api`, `bffs/web-bff`, `backends/functions`                                                                                                                      | No direct SQL beyond shared `MemoryRepository`/RAG; all receive `POSTGRES_CONNECTION_STRING` Key Vault reference and mirror through shared Core                                                                                           |
| Infrastructure/config | `infra/modules/postgres.bicep`, `infra/databases.bicep`, `infra/modules/{containerapp,functions,bff-function}.bicep`, `infra/containerapp.bicep`, `infra/functions.bicep` | B1ms flexible server, 32 GB storage, 7-day backup (parameterized), `vector` extension, firewall Rule, DSN Key Vault secret, server/database outputs                                                                                       |
| Go CLI                | `tools/memwell-cli/internal/seed/{seed,postgres,readers,stores}.go`, `verifyseed/verifyseed.go`, `config/config.go`, `provision/env.go`                                   | Seed creates `vector` extension/table and mirrors one fixture row; `verify-seed` reads Postgres schema/row; provision passes Postgres password/key/client IP; `.env`/generated env includes Postgres admin password                       |
| Tests                 | `backends/shared/tests/MemoryProcessingTests.cs`, `backends/api/tests/AgentParityTests.cs`, `backends/bffs`                                                               | Mirror retry/idempotency, DSN normalization, pgvector formatting/filter parity                                                                                                                                                            |

**Canonical storage:** Cosmos is canonical for memories, households, chronicles,
contributors, invites, prompts, transcripts, flags, alias history and digests.
Postgres is a vector mirror for RAG/seed verification. Reconciliation relies on
stable IDs (`Uuid5` of Cosmos id for the Postgres row, deterministic memory and
flag IDs) and metadata fields (`memory_id`, `chronicle_id`, `contributor_id`,
`household_id`, aliases, text/body, topic, milestone, date). Divergent rows are
detected by `verify-seed`/export comparison; no automatic destructive
reconciliation exists yet.

## Benchmark result and decision

**Local synthetic checks added:** `RagRetrievalTests` generate below and above
1,000 vectors (400 and 1,400 synthetic memories) in realistic chronicle
partitions, assert planted-needle recall at top-5 and bounded local ranking
latency (<2s generous CI guard), and prove household/chronicle/contributor/
visibility (`IsDeleted`, embedding present) filters are applied before ranking.
`CosmosVectorQuery` unit tests assert the Cosmos query includes chronicle
partition scope plus household/contributor/deleted/embedding filters before
`ORDER BY VectorDistance`; `MemoryRepository` retry/idempotent upsert tests
cover duplicate writes/retries.

**Live benchmark not run in this change:** no Cosmos/PostgreSQL credentials or
disposable live environment are available in this repository/task, so p95
latency, RU/request (`x-ms-request-charge`), recall on real Cosmos
quantizedFlat, and PostgreSQL pgvector latency/cost could not be measured
without violating the "no deployment/live mutation" guardrail. We do **not**
fabricate those numbers.

**Decision: no-go for production cutover now; retain dual-write default and
PostgreSQL secrets/config.** The synthetic scoped-retrieval checks support
proceeding with a benchmark, but they are not sufficient evidence to retire
PostgreSQL or pass #88 restore parity. Bounded follow-up (in a disposable
synthetic environment, owner-approved): run 400/1,400-vector benchmarks on both
Cosmos VectorDistance and PostgreSQL pgvector across representative
households/chronicles, recording recall@5, p95 latency, RU/request, throttling
and measured cost before deciding; verify restore/reconciliation drill first.
Retain rollback and export/reconcile path; do not delete live PostgreSQL without
explicit approval and validated bill reduction.

### Go/no-go thresholds for the follow-up benchmark

- Recall@5 >= 0.95 on synthetic relevant-recall fixtures (and no cross-tenant
  results in any constraint test).
- Cosmos VectorDistance p95 within an acceptable interactive latency (e.g.
  <= 500 ms at target dataset/partition scope) with no sustained 429 throttling
  at serverless/shared throughput selected in #242.
- Cosmos RU/request + storage cost lower than PostgreSQL fixed+usage cost in
  #239 baseline (including backup/safeguard cost), with #88 restore parity
  passing and measured RTO/RPO acceptable.
- If any threshold fails, retain PostgreSQL and create a bounded follow-up with
  the failing evidence; if all pass, execute migration sequencing below.

## Migration / rollback sequencing (only if go)

1. Verify #88 backups/restore and #240 persistent-environment protection; export
   and reconcile Cosmos/PostgreSQL counts/IDs/aliases/chronicle relationships/
   access restrictions/media metadata; rebuild missing embeddings idempotently.
2. Add Cosmos vector retrieval path (this change provides query/store/scope
   hooks), run parity tests across API/BFF/Functions/CLI and synthetic
   below/above 1,000-vector recall/latency/RU checks.
3. Make Postgres mirror optional behind an explicit config switch only after
   parity + restore tests pass; keep DualWrite default until owner approval.
   Reconcile/export rows and retain rollback to the old mirror/account; update
   app/CLI templates/secrets/outputs only after controlled validation.
4. Observe a representative billing window (#239) and validate savings; retire
   Postgres infrastructure only with explicit owner approval and after backups
   are no longer required. Never remove backups purely to hit a budget.

## Verification in this change

- `dotnet test MemoryWell.slnx --no-restore` (scoped RAG tests, Cosmos query
  builder, retry/idempotency)
- `BICEP_MODE=bicep ./tools/shims/validate bicep`
- Docs: [`DB_SCHEMA_CURRENT.md`](../DB_SCHEMA_CURRENT.md),
  [`BACKUP_RESTORE.md`](../BACKUP_RESTORE.md), [`HOSTING.md`](../HOSTING.md)
