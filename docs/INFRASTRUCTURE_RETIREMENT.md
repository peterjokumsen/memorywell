# BYOAI infrastructure retirement, retention and rollback (#552)

This document is the resource map, cleanup plan, rollback/restore checklist and
cost-comparison record for the #545/#552 infrastructure cutover defined by
[ADR 0008](adr/0008-byoai-cutover.md). It records **source** changes and
owner-gated **live** operations separately. No live Azure resource, data store
or paid service is deleted, migrated or resized by this source work.

## Source resource map

| Area               | Removed from target source                                                                                                                                                          | Retained in target source                                                                                                                                                                                                             |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Bicep entry points | `infra/eventgrid.bicep`; `infra/modules/{eventgrid,dlqalert,postgres,postgres-stack,functions,secret}.bicep`                                                                        | `shared.bicep`, `foundation.bicep`, `databases.bicep`, `functions.bicep`, `modules/bff-function.bicep`, `modules/swa.bicep`, identity/network/storage/cosmos/key-vault/monitoring/private-endpoint/rgtags/budget/workbook/appinsights |
| Functions hosts    | Workers Function App/module and worker publish path/tests/telemetry/validation probes                                                                                               | Single BFF Function App module (Python 3.11 Flex Consumption, user-assigned identity, host storage `bff-deployment`, keyless Cosmos/Storage RBAC, Entra/MCP settings)                                                                 |
| Messaging/events   | Event Grid domain/subscriptions/DLQ alerts, Application queues/poison queues/DLQ, Cosmos `leases`/`consumerEvents`, change-feed processors and event publishers/consumers           | Synchronous request-path domain services only                                                                                                                                                                                         |
| PostgreSQL/vector  | PostgreSQL Flexible Server modules/outputs/params, optional private DNS/endpoint, pgvector/HNSW/vector index, `psycopg` dependency, seed mirror, backup verify/tests                | Cosmos DB canonical data; no vector policy/index                                                                                                                                                                                      |
| Cosmos containers  | Target declarations for `prompts`, `digests`, `leases`, `consumerEvents`                                                                                                            | `households`, `instance`, `chronicles`, `contributors`, `invites`, `memories`, `transcripts`, `flags`, `aliasHistory`, `integrationGrants`, `auditEvents`, `idempotencyKeys`, `rateLimits`                                            |
| Blob Storage       | Queue/DLQ (`eventgrid-dlq`) and worker package declarations                                                                                                                         | `photos`, `voice-notes`, `media-derived`, `temporary-uploads`, `bff-deployment`; versioning/soft delete/lifecycle retained                                                                                                            |
| AI/runtime code    | `backends/workers`, model providers/quota/cache/transcription/RAG/prompt/digest/agent modules, `web-chat`, cadence and Prompter UI/domain paths, Azure OpenAI settings/dependencies | Deterministic `core`/`bff` services, delegated contributor API (`/api/v1`), MCP adapter (`/api/mcp`), manual web flows, human review, web-integrations consent UI                                                                     |
| Tooling/tests      | `backends-workers` Nx project, worker requirements/tests, CLI `publish functions`/worker/eventgrid/Postgres paths, stale fixtures/expectations, retired Sonar/coverage inputs       | `memwell-cli`, `ci-cli`, BFF/Core Nx targets, Bicep/Go/web validation, budget/cost/backup/validate tooling, existing CI/Sonar reporting and thresholds                                                                                |

`tools/memwell-cli/internal/provision/infra_wiring_test.go` guards that retired
templates, queues/DLQ, vector definitions and obsolete BFF settings stay absent
while target containers/settings remain present.

## Retained live resources (no automatic deletion)

Previously deployed environments may still contain retired resources. Bicep
omission is **not** evidence that they were deleted. Expected legacy inventory
(verify with read-only Azure inventory before any change):

- Workers Function App and related app settings/storage wiring.
- Event Grid domain/topics/subscriptions; Storage queues, poison queues and
  `eventgrid-dlq` blob container.
- Cosmos containers `prompts`, `digests`, `leases`, `consumerEvents` and legacy
  memory/contributor fields (`embedding`, prompt/Guardian/change-feed/cadence
  fields).
- Optional PostgreSQL Flexible Server, database/table/vector extension, backup
  settings and private endpoint/DNS/secret entries if previously enabled.
- Legacy Container App/Container Apps environment/ACR resources from #366 if
  still present.
- Legacy SWA Standard SKU until #553 owner-approved SKU change.

Do not drop/delete these during application deployment.

## Owner-approved cleanup sequence

Each stage requires explicit owner approval, a current backup/restore checkpoint
and recorded evidence. Execute in dev first, then staging; never production
without separate approval and family-data classification.

1. **Inventory and classify (read-only):** run
   `./tools/shims/memwell cost --days 30 --format json`, `./tools/shims/memwell
validate resources`, `./tools/shims/memwell backup verify` and provider
   resource queries. Record resource IDs, tags (`Lifecycle`/`DataClass`),
   environment, owning workload and whether data is canonical or legacy.
2. **Verify replacement behavior:** confirm single BFF deployment, browser OIDC
   login, `/api/v1` + MCP authorization/grants, manual capture/timeline/media/
   review/invite/owner flows and restore drill evidence on the new revision.
   Keep the previous validated source/template revision available for rollback.
3. **Export/retain legacy data before destructive changes:** copy/export any
   needed legacy Cosmos container/field data and PostgreSQL mirror rows; record
   counts, IDs and checksums; verify the export is readable and covered by
   retention/backup. Canonical family data remains in Cosmos and media blobs;
   never rewrite or delete canonical documents for cleanup.
4. **Disable/delete retired compute and messaging in dev (owner-approved):**
   stop/delete Workers app, Event Grid domain/subscriptions and application
   queues/DLQ only after confirming no consumer or observability dependency
   remains. Remove any stale role assignments scoped only to retired resources.
5. **Retire PostgreSQL (owner-approved):** after verified export/reconciliation
   and backup-retention replacement evidence, remove the server/private
   endpoint/DNS/secret entries per Azure restore/retention rules. Preserve
   required backups until the owner-approved retention window ends.
6. **Clean obsolete Cosmos containers/fields (owner-approved):** only after
   export verification and a tested restore point; remove obsolete containers
   or legacy fields from dev, then staging. The target app ignores legacy fields,
   so cleanup is optional and must not block cutover.
7. **SKU/hosting changes:** apply SWA Free only after #553 owner-approved
   validation; otherwise retain Standard with the recorded blocker. Retire
   legacy Container App/ACR resources with the same inventory/rollback gate.
8. **Cost confirmation:** capture matching before/after `memwell cost --days 30
--format json` windows and record actual savings in #237/#239; do not report
   projected savings as measured.

## Rollback and restore validation

- **Source rollback:** each PR stack layer is independently revertible and the
  previous validated template/artifact remains deployable until owner acceptance.
  A live compatibility regression rolls back to the last validated template/CLI
  revision without deleting canonical Cosmos data, media blobs or backups.
- **No destructive dependency:** target manual paths have no dependency on
  Workers, Event Grid, queues, PostgreSQL, vector indexes or AI providers;
  restoring the previous source/revision does not require recreating live
  retired resources because the cutover does not delete them.
- **Data restore:** [BACKUP_RESTORE.md](BACKUP_RESTORE.md) defines the isolated
  restore drill. Offline checks validate `backup verify` for Cosmos/Key
  Vault/Storage (no PostgreSQL requirement), `verify-seed` for target
  containers/fields, and seed/restore fixture behavior. Live restore drill,
  measured RPO/RTO and export verification remain owner-approved acceptance
  evidence.
- **Failure safety:** provisioning/what-if failures return non-zero and never
  record success; no source command deletes family data or backups. Teardown
  remains environment allowlist/classification gated.

## Cost comparison (planning only; no measured billing baseline)

No live Azure billing baseline exists in the repository. The table records
expected directional changes only; capture actual spend before/after with the
read-only cost workflow in [HOSTING.md](HOSTING.md). Do not present these as
measured savings.

| Cost driver                          | Baseline (pre-cutover)                                       | Target                                                                 | Expected direction / evidence needed                                       |
| ------------------------------------ | ------------------------------------------------------------ | ---------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Functions compute                    | BFF + Workers Flex Consumption apps                          | One BFF Flex Consumption app, no always-ready instances                | Lower/removed worker baseline; confirm with usage/cost report              |
| AI model inference                   | Azure OpenAI model calls/deployments (provider capacity)     | None in MemoryWell; BYOAI external provider billed to contributor      | MemoryWell AI inference cost removed; owner captures current bill baseline |
| Event Grid + Storage queues          | Event Grid domain/topics/subscriptions + 8 queues/poison/DLQ | None provisioned by target                                             | Removed operation/fixed charges; verify live retirement and cost report    |
| PostgreSQL/pgvector                  | Optional Flexible Server B1ms + storage/backups              | None in target                                                         | Removed fixed server/backup cost if deployed; verify baseline presence     |
| Static Web Apps                      | SWA Standard (linked BFF)                                    | SWA Free target (Standard fallback only with recorded blocker)         | Lower fixed SKU cost; verify quotas and owner-approved SKU change          |
| Cosmos DB                            | Serverless/provisioned modes + vector index/containers       | Serverless default; canonical + new small containers, no vector index  | Similar data-storage driver; monitor RU/storage after new API traffic      |
| Blob Storage                         | Media/originals/derivatives/backups + queue DLQ/deploy stash | Media/originals/derivatives/deployment/host storage; no app queues/DLQ | Slight reduction from retiring queue/DLQ/worker artifacts                  |
| Monitoring/Log Analytics             | Worker+BFF telemetry and DLQ alerts                          | Single BFF telemetry, workbook, cap/retention safeguards               | Lower non-dev ingestion as workers/events disappear; keep cap/backups      |
| Entra External ID                    | SWA/Easy Auth workforce headers                              | External ID core tier (published free up to 50k MAU; no add-ons)       | Free core within published bounds; validate tenant pricing/terms           |
| Identity/containers/legacy resources | Existing ACR/Container App if still present                  | Retained until owner-approved retirement                               | Zero change until cleanup; do not assume savings from omission             |

Owner follow-up: run the read-only cost workflow against a real subscription,
record the 30-day baseline and post-cutover window, and reconcile #239/#237 only
with that measured evidence.

## Validation checklist

- [x] Bicep targets contain no Workers/Event Grid/queue/PostgreSQL/vector
      declarations; single BFF + SWA remain; target containers/settings present
      (`infra_wiring_test.go`, `infra:*` validation).
- [x] Go CLI config/provision/publish/seed/verify/backup/validate tests cover
      retired path rejection and target-only behavior.
- [x] Offline backup verify tests cover Cosmos/Key Vault/Storage without
      PostgreSQL.
- [x] Requirements/lock/Nx/CI/Sonar inputs contain no retired runtime
      dependency or orphan project.
- [ ] Owner-approved live export/retention verification, dev cleanup, staging
      validation, SWA SKU change and measured cost capture.
