# Event and message catalog

This catalog describes the current Bicep templates, shared `memorywell_core`
publishing/adaptation, and Functions queue consumers. The active messaging
decision is [`adr/0005-direct-storage-queue-delivery.md`](adr/0005-direct-storage-queue-delivery.md)
(superseding historical [`adr/0002-messaging-topology.md`](adr/0002-messaging-topology.md)).

## Event Grid domain and direct Storage Queue routes

`infra/modules/eventgrid.bicep` provisions an Event Grid Basic custom domain
with explicit domain topics for the active event types:

- `checkin-due`
- `voice-received`
- `memory-recorded`
- `memory-flagged`
- `alias-requested`
- `alias-updated`
- `invite-claimed`

Event Grid domain topic names use hyphens because dots are not valid in topic
names; the dotted event type is preserved on each event and in subscription
filters (`memory.recorded` → `memory-recorded`). `memory.archived` is absent
because no flow owns it.

The domain has a **system-assigned managed identity**. Each consumed route has
one direct `StorageQueue` subscription using
`deliveryWithResourceIdentity`/`deadLetterWithResourceIdentity` to queues in the
existing environment StorageV2 account (`infra/modules/storage.bicep`). There
are no webhook destinations, `/api/events/*` dispatcher routes, Function keys,
subscription validation handshakes or endpoint warm-up requests. Retry policy
is 30 attempts / 24h TTL; undeliverable events go to the `eventgrid-dlq` blob
container. `invite.claimed` is published but intentionally has **no consumer**
until a product flow requires one.

| Event type        | Domain topic      | Queue             | Poison queue             | Function                | Behavior                                                                                      |
| ----------------- | ----------------- | ----------------- | ------------------------ | ----------------------- | --------------------------------------------------------------------------------------------- |
| `checkin.due`     | `checkin-due`     | `cadence`         | `cadence-poison`         | `queue_cadence`         | Evaluates cadence, deduplicates by prompt id and persists a prompt record (status `pending`). |
| `voice.received`  | `voice-received`  | `transcription`   | `transcription-poison`   | `queue_transcription`   | Preserves the transcription job contract (metadata-only stub until #109).                     |
| `memory.recorded` | `memory-recorded` | `memory-writer`   | `memory-writer-poison`   | `queue_memory_writer`   | Fills missing embeddings.                                                                     |
| `memory.recorded` | `memory-recorded` | `memory-digest`   | `memory-digest-poison`   | `queue_memory_digest`   | Generates an idempotent chronicle digest upsert.                                              |
| `memory.recorded` | `memory-recorded` | `guardian-review` | `guardian-review-poison` | `queue_guardian_review` | Guardian scoring/flags/alias processing; skips already-processed memories.                    |
| `memory.flagged`  | `memory-flagged`  | `owner-review`    | `owner-review-poison`    | `queue_owner_review`    | Creates owner-review flag if absent without overwriting review state.                         |
| `alias.requested` | `alias-requested` | `alias-requested` | `alias-requested-poison` | `queue_alias_requested` | Applies alias requests; skips already-processed requests.                                     |
| `alias.updated`   | `alias-updated`   | `alias-updated`   | `alias-updated-poison`   | `queue_alias_updated`   | Applies display alias and deterministic history upsert.                                       |

The three `memory.recorded` routes are **independent** subscriptions/queues, so
fan-out is native Event Grid delivery and never competing consumers on a shared
queue. Event Grid managed identity receives **Storage Queue Data Message
Sender** and **Storage Blob Data Contributor** on the environment storage
account (required by Event Grid destination validation for queue delivery and
the `eventgrid-dlq` dead-letter container). The Function App identity receives **Storage Queue Data Message
Processor** on the consumed and poison queues (existing account-level host
storage roles remain for `AzureWebJobsStorage`). No keys, connection strings or
SAS tokens are used in this delivery path.

## Delivery envelope, encoding and limits

`memorywell_core.events.envelope.EventGridEnvelopeAdapter` normalizes actual Storage
Queue deliveries before handlers run:

- Accepts plain JSON or base64-encoded UTF-8 JSON, and either one Event Grid
  event object or a JSON array of events.
- Validates required `id`, `eventType`, `subject` (string) and object `data`;
  rejects empty/malformed/unknown/mismatched event types explicitly.
- Flattens domain `data` fields to the same payload contract as the former
  webhook bridge, adding `event_id`, `event_type` and `subject` at the root.
- Enforces the **64 KiB Storage Queue message limit including UTF-8/base64
  overhead**. Oversized and malformed messages fail to the retry/poison path,
  never truncate; large media belongs in blob references, not queue bodies.

## Idempotency, replay, retry and poison handling

- Delivery is **at-least-once**, never exactly-once. `ConsumerEventLedger`
  stores per-consumer event claims in the existing Cosmos database container
  `consumerEvents` (partition `/consumer`, 30-day TTL). Claims use conditional
  create/replace, a 10-minute lease, 5 bounded processing attempts and stable
  business keys (`memory:<id>`, `digest:<chronicle>`, etc.).
- Completed duplicates are skipped; concurrent deliveries for an active lease
  fail transiently rather than acknowledging/losing work; stale leases are
  reclaimed; handler failures release the claim for retry; exhausted/poisoned
  events fail to the transport poison path. Queue messages are never silently
  acked after failed processing.
- Existing deterministic business IDs and idempotent upserts remain the final
  guard: cadence prompt IDs, Guardian scoring/status skip, embedding presence,
  review flag upserts (no overwrite of resolved state), digest upserts, alias
  request skip/history IDs and order-tolerant `alias.updated` processing.
- Prompt records use deterministic daily check-in IDs and deterministic
  per-memory follow-up IDs. Their lifecycle is `pending -> delivered ->
responded` (with `deliveredAt`, `respondedAt`, `responseMemoryId`,
  `parentPromptId` and `triggerMemoryId` metadata). Cadence due calculations use
  the latest created/delivered/responded activity so a response resets the
  interval; `none` and `special-occasions` suppress scheduled check-ins while
  own-submission follow-ups are allowed regardless of cadence. The BFF pending
  endpoint marks delivered prompts; `POST /api/prompts/chat` marks the active
  prompt responded and saves the submission through the shared memory pipeline.
  Quota/degraded model paths persist the prompt with `question=null` so
  scheduling is not lost.
  Duplicate/replayed/concurrent/crash/out-of-order cases are covered in shared
  and Functions tests, including Cosmos change-feed overlap.
- `host.json` bounds queue triggers: `batchSize: 1`, `maxDequeueCount: 5`,
  `visibilityTimeout: 00:05:00`, `maxPollingInterval: 00:02:00`,
  `messageEncoding: none`, `functionTimeout: 00:05:00`.
- Poison queues (`<queue>-poison`) and Event Grid blob DLQ are distinct.
  `infra/modules/dlqalert.bicep` alerts on poison queue depth and Event Grid
  delivery failures/dead letters separately. Controlled, authenticated replay
  tooling/runbook must show counts and preserve event IDs; never run an endless
  blind replay loop.

## Publishing and authentication

The shared `memorywell_core.events.domain.EventGridEventPublisher` uses the
`azure-eventgrid` SDK with managed identity (`azure-identity`) against `EVENT_GRID_DOMAIN_ENDPOINT`; no
Event Grid keys are stored in settings. It rejects event types without a
provisioned domain topic. The Workers Function App and BFF both receive the
domain endpoint and shared user-assigned identity client ID
(`AZURE_CLIENT_ID`); the identity has least-privilege **Event Grid Data
Sender** scoped to the domain. When the endpoint is not configured locally,
development uses the logging fallback; non-development environments fail
closed rather than silently dropping production events.

### Event envelope and schemas

Domain events map to Azure Event Grid events with `dataVersion` `1.0`, the
event type as `eventType`, the hyphenated event type as domain topic, and a
stable or generated `id` (deterministic IDs are used for retry-safe cadence,
memory, alias, and flag events).

| Event type        | Subject                                                 | Data payload                                                                                                                                              |
| ----------------- | ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `memory.recorded` | `memories/{memoryId}`                                   | `memory_id`, `household_id`, `chronicle_id`, `contributor_id`, `alias`, `topic`, `created_at`                                                             |
| `memory.flagged`  | `memories/{memoryId}`                                   | `memory_id`, `flag_id`, `household_id`, `chronicle_id`, `contributor_id`, `reason`, `score`, `status`                                                     |
| `alias.requested` | `contributors/{contributorId}/aliases/{chronicleId}`    | `memory_id`, `contributor_id`, `chronicle_id`, `household_id`, `requested_alias`, `alias_at_write_time`                                                   |
| `alias.updated`   | `contributors/{contributorId}/aliases/{chronicleId}`    | `memory_id`, `contributor_id`, `chronicle_id`, `household_id`, `previous_alias`, `display_alias`                                                          |
| `invite.claimed`  | `invites/{inviteId}`                                    | `invite_id`, `household_id`, `contributor_id`, `role`, `claimed_by`, `claimed_at`                                                                         |
| `checkin.due`     | `chronicles/{chronicleId}/contributors/{contributorId}` | `chronicle_id`, `contributor_id`, `household_id`, `alias`, `cadence`                                                                                      |
| `voice.received`  | `uploads/{memoryId}`                                    | `memory_id`, `household_id`, `chronicle_id`, `contributor_id`, `filename`, `size`, `content_type`, `media_kind`, `container`, `blob_name`, `content_hash` |

`invite.claimed` is emitted after invite claim persistence and has no consumer
yet. Lifecycle emission points otherwise remain: memory processing publishes
`memory.recorded`; Guardian publishes `memory.flagged`/alias events; daily timer
publishes `checkin.due`; BFF `POST /api/uploads` persists the validated voice
blob and publishes deterministic `voice.received` keyed by memory id + content
hash. Duplicate transcription delivery reuses a persisted completed transcript
(or the in-memory content-hash cache) rather than calling speech-to-text again.

## Registered Function triggers

HTTP invite claim is handled by the authenticated BFF route
`POST /api/invites/claim`; background Workers expose only the triggers below.

| Trigger                 | Source                          | Current behavior                                                                                                                                                                                   |
| ----------------------- | ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `timer_cadence`         | Daily timer at 08:00 UTC        | Sweeps contributor cadences and publishes `checkin.due` events for due contributors.                                                                                                               |
| `cosmos_changefeed`     | Cosmos `memories` change feed   | Generates missing embeddings and runs Guardian processing; already processed documents are skipped and unavailable-AI deferrals use bounded retries without self-triggering write loops.           |
| `queue_cadence`         | `cadence` Storage Queue         | Adapts `checkin.due` and persists idempotent prompt records with deduplication.                                                                                                                    |
| `queue_transcription`   | `transcription` Storage Queue   | Adapts `voice.received`, downloads the private audio blob, transcribes with persisted content-hash idempotency and writes a `transcripts` record; retries/poison follow the shared durable ledger. |
| `queue_memory_writer`   | `memory-writer` Storage Queue   | Adapts `memory.recorded`, fills missing embeddings and schedules an idempotent own-submission follow-up prompt.                                                                                    |
| `queue_memory_digest`   | `memory-digest` Storage Queue   | Adapts `memory.recorded` and writes idempotent digest.                                                                                                                                             |
| `queue_guardian_review` | `guardian-review` Storage Queue | Adapts `memory.recorded` and runs Guardian scoring/flags/alias validation.                                                                                                                         |
| `queue_owner_review`    | `owner-review` Storage Queue    | Adapts `memory.flagged` and persists review flag idempotently.                                                                                                                                     |
| `queue_alias_requested` | `alias-requested` Storage Queue | Adapts `alias.requested` and applies alias requests.                                                                                                                                               |
| `queue_alias_updated`   | `alias-updated` Storage Queue   | Adapts `alias.updated` and applies deterministic alias/history upsert.                                                                                                                             |

## Local development and emulator

- Copy `backends/workers/local.settings.json.template` to the ignored
  `local.settings.json`; it uses `AzureWebJobsStorage=UseDevelopmentStorage=true`
  (Azurite) and has no Service Bus or Event Grid key settings.
- `backends/workers/run-local.sh` starts Azurite and the Functions host.
  Create the logical queues (`cadence`, `transcription`, `memory-writer`,
  `memory-digest`, `guardian-review`, `owner-review`, `alias-requested`,
  `alias-updated`) and any `<queue>-poison` queues in Azurite, then put a
  synthetic Event Grid event JSON (or base64-encoded JSON) into the relevant
  queue via Storage Explorer/CLI to exercise the queue trigger. Leave
  `EVENT_GRID_DOMAIN_ENDPOINT` empty for local dev fallback publishing.
- Local tests use in-memory Cosmos/document stores and conditional-claim tests;
  no Azure resources, keys or real family data are required.

## Registered infrastructure safeguards

- `infra/modules/eventgrid.bicep`: explicit topics/subscriptions, managed
  identity delivery, retry 30/24h, blob DLQ, least-privilege sender/DLQ roles.
- `infra/modules/dlqalert.bicep`: Storage Queue depth (`QueueMessageCount`,
  includes poison queues) and Event Grid `DeadLetteredCount`/`DeliveryAttemptFailCount`
  metrics, optional action group.
- `infra/modules/functions.bicep`: keyless `AzureWebJobsStorage`, queue
  processor roles and subnet integration; no Service Bus settings.
- Historical `docs/adr/0002-messaging-topology.md` and Service Bus modules are
  retired from the default topology; existing live namespaces require
  owner-approved drain/reconciliation and decommission per ADR 0005.

Update this document alongside the Bicep, publisher, adapter, ledger and
handler code when event names, schemas, subscriptions, triggers, queue settings
or routing behavior change.
