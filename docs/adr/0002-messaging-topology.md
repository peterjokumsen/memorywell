# ADR 0002: Lower-cost queue and event routing topology

- Superseded for target architecture by ADR 0008 (BYOAI cutover removes Event Grid/Service Bus/queue processing). Retained as historical evidence.
- Original status: superseded by [ADR 0005](0005-direct-storage-queue-delivery.md) — historical decision retained; no longer the active topology
- Historical status: accepted — retained Service Bus Standard until #341 direct Storage Queue migration
- Issue: #241 (epic #237)
- Date: 2026-12-21

## Current topology map

| Producer                                      | Event/entity      | Route                                                                                                                                       | Consumers                                                                                                                                                   | Retry / DLQ / ordering                                                                                                                                                       |
| --------------------------------------------- | ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Memory processing (`MemoryProcessingService`) | `memory.recorded` | Event Grid domain topic `memory-recorded` → webhook bridge at `/api/events/memory-recorded` → Service Bus topic `memory.recorded`           | `sb_memory_writer` (`memory-writer`), `sb_memory_digest` (`memory-digest`), `sb_guardian` (`guardian-review`); Cosmos change feed also processes `memories` | Service Bus subscriptions: lock 30s, max delivery 10, DLQ on expiration, duplicate detection 10 min (added here); Event Grid retry up to 30 attempts / 24h TTL with blob DLQ |
| Guardian (`GuardianProcessingService`)        | `memory.flagged`  | Event Grid `memory-flagged` → `/api/events/memory-flagged` (idempotent flag upsert) and Service Bus topic `memory.flagged` → `owner-review` | `sb_owner_review`; Event Grid handler creates flag if absent                                                                                                | Same Service Bus/Event Grid retry/DLQ; flag IDs deterministic                                                                                                                |
| Guardian                                      | `alias.requested` | Event Grid `alias-requested` → `/api/events/alias-requested` → Service Bus topic `alias.requested` → `guardian-review`                      | `sb_alias_requested`                                                                                                                                        | Duplicate handling skips already-processed memory to prevent repeated AI/alias events                                                                                        |
| Guardian                                      | `alias.updated`   | Event Grid `alias-updated` → `/api/events/alias-updated` → Service Bus topic `alias.updated` → `guardian-review`                            | `sb_alias_updated`                                                                                                                                          | Contributor/alias history upserts deterministic history ID; safe replay/out-of-order                                                                                         |
| Cadence timer                                 | `checkin.due`     | Event Grid `checkin-due` → `/api/events/checkin-due`                                                                                        | `EventGridHandlerService` creates idempotent prompt                                                                                                         | Event Grid retry/DLQ to storage                                                                                                                                              |
| Upload API                                    | `voice.received`  | Event Grid `voice-received` → `/api/events/voice-received` → Service Bus queue `transcription`                                              | `sb_transcription` (stub logging)                                                                                                                           | Queue lock 30s, max delivery 10, DLQ, duplicate detection 10 min                                                                                                             |

Redundant/overlapping paths identified: (1) `memory.recorded` reaches Guardian both
through Service Bus and the Cosmos change feed; (2) `alias.requested` is emitted
by Guardian and bridged back to the Guardian subscription. Both are guarded by
idempotent processing (`ChangeFeedProcessed`/`GuardianStatus`, deterministic
flag/event IDs, handler skip of already processed memory) so replay/duplicate
delivery does not repeat AI calls, flags or memory writes. There are no unused
topics after #211: all six Event Grid topics, all Service Bus topics and the
transcription queue have registered consumers/subscriptions; `memory.archived`
is intentionally absent.

## Options compared

| Criterion                          | Current Event Grid + Service Bus Standard                                                                                             | Event Grid + Storage Queues (minimal alternative)                                                                                  |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| Fixed cost (planning, verify #239) | Service Bus Standard namespace base fee (~$10/month region-dependent) + operations                                                    | Storage account/queues ~cents/month; Event Grid custom domain small per-operation charge (~$0.60/million operations)               |
| Fan-out                            | Native topic subscriptions (`memory.recorded` → 3 consumers)                                                                          | Need one queue per consumer or direct Event Grid subscription per consumer; no native broker fan-out                               |
| Retry / poison / DLQ               | Subscription lock/retry/max delivery=10 + native DLQ; Event Grid retry/TTL/blob DLQ                                                   | Storage queue dequeue count poison policy + native poison queue; Event Grid retry/TTL/blob DLQ                                     |
| Duplicate detection                | Native duplicate detection window 10m (enabled here)                                                                                  | At-least-once only; need application-level idempotency keys (already present)                                                      |
| Ordering                           | Service Bus supports sessions/ordering; current handlers are order-tolerant                                                           | Queues have no ordering guarantees; handlers already tolerate out-of-order alias events                                            |
| Auth / privacy                     | Managed-identity receiver roles per subscription (#211), keyless; encrypted payload IDs/metadata only (no raw memory content/prompts) | Managed-identity Storage Queue Data Message Processor/Contributor roles; Event Grid webhook auth; payloads same metadata           |
| Failure recovery / operation       | Mature dead-letter drain/replay and alerting (`dlqalert.bicep` wired)                                                                 | Fewer moving parts but requires replacing subscriptions/triggers/RBAC, re-validating all routes and alerting; similar DLQ workflow |

## Decision

**Retain Event Grid + Service Bus Standard for now.** The alternative saves a
small fixed base fee at very low volume, but #105 has just completed all
Service Bus triggers/subscriptions/receiver roles and idempotent handlers; the
migration would touch every route, RBAC assignment, DLQ alert and local
emulator setup for modest projected savings. Keep the existing explicit
fan-out, bounded retry/DLQ, duplicate detection, least-privilege identities and
privacy-safe payloads. Revisit if #239 measures the Service Bus base fee as a
material share of the small-family budget, or if Azure's messaging pricing
changes; adopt Storage Queues only through a staged route switch with drained
and reconciled queues, verified rollback and owner approval, never dropping an
in-use namespace without a safe drain.

## Verification and safeguards

- `infra/modules/servicebus.bicep`: Standard namespace, duplicate detection
  10 min, queue/topic subscriptions max delivery 10, DLQ on expiration; receiver
  RBAC for all consumed subscriptions (`servicebus-roles.bicep`).
- `infra/modules/eventgrid.bicep`: explicit topics/subscriptions, retry policy
  (30 attempts/24h), storage blob DLQ; `dlqalert.bicep` alerts on DLQ depth.
- Handler idempotency/replay tests in
  `backends/core/tests/MessagingIdempotencyTests.cs` cover duplicate Guardian
  delivery, duplicate alias requests, owner review/alias updates across worker
  restart, and out-of-order `alias.updated` before `alias.requested`; existing
  tests cover repeated memory upserts, deterministic event IDs, digest upsert
  and publish-failure retry. Event Grid route tests cover every documented
  handler.
- Payload privacy: events carry IDs, aliases and metadata (not raw prompts or
  memory bodies beyond existing handler-required fields); logs never emit
  secrets/tokens.
