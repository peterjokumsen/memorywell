# ADR 0005: Direct Event Grid to Storage Queue delivery

- Superseded for target architecture by ADR 0008 (Event Grid/Storage Queue delivery and consumer workers retired). Original decision retained as historical evidence.
- Original status: accepted — supersedes [ADR 0002](0002-messaging-topology.md)
- Issues: #341 (delivery), #241 (evaluation), #279 / #237 (cost and wave)
- Date: 2026-12-23

## Context and decision driver

ADR 0002 retained Event Grid + Service Bus Standard because the migration cost
was not then justified. Production evidence and owner cost priority changed
that trade-off:

- Event Grid webhook subscriptions require a live HTTP route plus Function key
  plumbing and handshake validation; Flex Consumption cold starts can race
  concurrent subscription validations, and runtime 401/403 responses are not
  retried like transient delivery failures.
- The Service Bus Standard namespace carries a recurring base fee per
  subscription (planning estimate ~$10/month / ~$120/year; historical estimate
  only, not measured savings) plus operations. It is the last Standard broker
  in the target default topology.
- Existing Event Grid Basic, the environment StorageV2/LRS account and Flex
  Consumption Functions can carry the same events with managed-identity
  delivery, near-zero idle cost and fewer moving parts.

**Decision:** migrate Event Grid subscriptions from webhook/Service Bus bridges
to direct **Storage Queue** destinations in the existing environment StorageV2
account. Keep Event Grid Basic as the publisher boundary and the existing Flex
Consumption Functions as queue-trigger consumers. Do not add an intermediate
bridge, always-ready instances, warm-up requests or scheduled keep-alive.

## Target topology

One independent Event Grid subscription per consumed consumer queue (native
Event Grid fan-out; no competing consumers on one queue):

| Event type        | Event Grid domain topic | Queue             | Consumer / Function     | Preserved behavior                                                        |
| ----------------- | ----------------------- | ----------------- | ----------------------- | ------------------------------------------------------------------------- |
| `checkin.due`     | `checkin-due`           | `cadence`         | `queue_cadence`         | Cadence due check + persisted idempotent prompt                           |
| `voice.received`  | `voice-received`        | `transcription`   | `queue_transcription`   | Transcription job contract (metadata-only stub until #109)                |
| `memory.recorded` | `memory-recorded`       | `memory-writer`   | `queue_memory_writer`   | Fills missing embeddings                                                  |
| `memory.recorded` | `memory-recorded`       | `memory-digest`   | `queue_memory_digest`   | Idempotent chronicle digest upsert                                        |
| `memory.recorded` | `memory-recorded`       | `guardian-review` | `queue_guardian_review` | Guardian scoring/flags/alias validation; skips already-processed memories |
| `memory.flagged`  | `memory-flagged`        | `owner-review`    | `queue_owner_review`    | Creates review flag if absent without overwriting review state            |
| `alias.requested` | `alias-requested`       | `alias-requested` | `queue_alias_requested` | Guardian alias request processing with duplicate skip                     |
| `alias.updated`   | `alias-updated`         | `alias-updated`   | `queue_alias_updated`   | Deterministic alias/history upsert, order-tolerant replay                 |

`invite.claimed` remains a provisioned and published domain topic with **no
consumer**; no new product behavior is invented for it. The Cosmos change-feed
Guardian/embedding overlap remains as-is and is covered by existing skip
checks; tests continue to demonstrate no duplicate AI/flag/write effects.

Each queue has a matching `<queue>-poison` queue (pre-provisioned). Event Grid
dead-letters undeliverable events to the existing `eventgrid-dlq` blob
container. Poison-queue depth and Event Grid dead-letter/delivery failures are
separate alerts.

## Delivery contract and limits

- **Envelope:** `EventGridEnvelopeAdapter` accepts actual Azure Storage Queue
  deliveries as plain JSON or base64-encoded JSON, a single event or an event
  array. It validates `eventType` against the queue subscription filter, rejects
  empty/malformed/unknown/mismatched payloads, and flattens domain `data` with
  `event_id`, `event_type` and `subject` exactly like the retired bridge.
- **Effective size limit:** Storage Queue messages are limited to **64 KiB**
  including UTF-8/base64 encoding overhead. Oversized deliveries fail explicitly
  (poison path), never truncate; large media/voice content must stay behind
  blob references and IDs.
- **Retry:** Event Grid keeps a bounded 30-attempt / 24-hour retry policy with
  blob dead-lettering. Function queue triggers use `batchSize: 1`,
  `maxDequeueCount: 5`, 5-minute visibility timeout, 2-minute max polling and a
  5-minute function timeout in `host.json`; tune only with measured load.
- **At-least-once:** no exactly-once claim. A durable per-consumer ledger in the
  existing Cosmos database (`consumerEvents`, partition `/consumer`, 30-day TTL)
  stores event ID claims with conditional create/replace, a 10-minute lease,
  bounded attempts (5) and stable business keys. Completed duplicates are
  skipped; stale leases can be reclaimed; failed handlers release the claim and
  retry; exhausted claims fail closed to poison. Existing deterministic
  business IDs/upserts remain the final idempotency guard (including replay
  across transports and out-of-order alias updates).
- **Replay/redrive:** only controlled, authenticated tooling/runbook with
  dry-run/count visibility should re-drive poison or Event Grid DLQ messages;
  keep stable event IDs and never run a blind infinite replay loop.

## Security and access

- Event Grid domain has a system-assigned managed identity. Event subscriptions
  use `deliveryWithResourceIdentity` (Storage Queue Data Message Sender) and
  `deadLetterWithResourceIdentity` (Storage Blob Data Contributor), both scoped
  to the environment storage account as required by Event Grid validation.
- Function App user-assigned identity receives Storage Queue Data Message
  Processor on the consumed and poison queues; existing account-level host
  storage roles remain for Flex `AzureWebJobsStorage` managed-identity state.
- Publisher identities keep Event Grid Data Sender on the domain. No account
  keys, connection strings, SAS tokens or Function keys are used in the new
  delivery path, CLI logs, telemetry or fixtures. Production publisher startup
  fails closed if Event Grid is unconfigured instead of silently dropping
  events; development keeps the documented logging fallback.
- TLS 1.2 and existing private networking controls are retained. No Service Bus
  Standard-to-Premium upgrade or networking weakening is performed. Coordinate
  any private endpoint/network tightening with #141; live validation must
  confirm Event Grid managed-identity delivery to the restricted storage
  account in the chosen topology.

## Cost and measurement

New defaults provision no Service Bus namespace. Recurring cost drivers are
Storage Queue operations/storage (cents at family volume), Event Grid Basic
custom-domain per-operation charges, Flex execution time and existing storage/
Cosmos/monitoring resources. Removing the last Standard Service Bus namespace
can avoid its base fee in the subscription if no other workload retains it.
The ~$10/month figure is a planning assumption, not measured savings.

Before/after 30-day evidence must be captured by the owner with the read-only
`./tools/shims/cost --days 30 --format json` workflow (#239), noting region,
currency, tax/credits, unavailable rows, other retained Standard namespaces,
operations (fan-out, retries, queue polling, poison/DLQ/replay, ledger writes,
monitoring alerts) and low-volume/idle behavior. Budget alerts (#239) remain
notifications, not spending caps.

## Rollout, rollback and owner gates

1. Deploy target queues, Event Grid domain identity/roles, subscriptions and
   alerts first; verify queue listeners independently of production traffic.
2. For each existing environment, obtain explicit owner approval before
   cutover: quiesce or durably capture publication, activate/verify new queue
   subscriptions, drain or reconcile scheduled/in-flight/failed/dead-letter
   Service Bus and Event Grid blob DLQ work with IDs/metadata preserved, and
   record counts/watermarks/unresolved failures.
3. Disable/remove legacy webhook subscriptions explicitly (ARM omission alone
   does not delete them). Do not delete an existing Service Bus namespace or
   DLQ automatically from routine provision/teardown; decommission only after
   safe drain, rollback window and owner approval, checking other workloads and
   retaining backup/recovery safeguards.
4. Rollback criteria: any missing/duplicate irreversible effect, unresolved
   poison/DLQ backlog, failed listener/role/network validation or owner go/no-go
   budget breach pauses expansion and restores the previous verified routes
   while new events are reconciled. Replay preserves stable IDs.

Implementation completion is separate from these owner-authorized live
operations, live Azure validation, drain and observed cost verification.

## Verification evidence

- Infrastructure/wiring: `infra/modules/storage.bicep`, `eventgrid.bicep`,
  `functions.bicep`, `dlqalert.bicep` and Go provisioning tests cover all eight
  queues/routes, managed-identity delivery, poison/DLQ alerts, removal of
  webhook/Function-key plumbing, transitive fingerprints and missing-route
  guards.
- Application: `EventGridEnvelopeAdapterTests`, `ConsumerEventLedgerTests`,
  `StorageQueueTriggerTests`, `StorageQueueProcessingFunctionTests`,
  `MessagingIdempotencyTests` and handler tests cover encoding/shape, fan-out,
  duplicates, concurrent claims, stale leases, bounded attempts, malformed/
  oversized poison handling and business idempotency.
- Local/static gates: Go tests, .NET tests, Bicep validation, docs duplication,
  pre-commit and CI/Sonar quality gates. Live Azure delivery, cutover/drain and
  measured cost evidence remain owner-approved follow-ups tracked in #341/#279.
