# Event and message catalog

This catalog describes the current Bicep templates, shared `MemoryWell.Core`
processing, and Functions handlers. Messaging topology decision and cost
comparison: [`adr/0002-messaging-topology.md`](adr/0002-messaging-topology.md).

## Event Grid

`infra/modules/eventgrid.bicep` provisions a custom domain with explicit domain
topics for the active event types:

- `checkin-due`
- `voice-received`
- `memory-recorded`
- `memory-flagged`
- `alias-requested`
- `alias-updated`
- `invite-claimed`

Event Grid domain topic names use hyphens because dots are not valid in topic
names; the dotted event type is preserved on each event and in subscription
filters and is mapped to the topic name (`memory.recorded` → `memory-recorded`).
`memory.archived` was removed from the catalog and topic list because no flow
owns it.

Each topic has an event subscription targeting an authenticated Function
handler route under `/api/events/{handler}`. Provisioning reads the deployed
Function App default key and appends it as `?code=...`; the Function trigger
uses `AuthorizationLevel.Function` and there is no anonymous `/api/log`
catch-all. Event Grid validation handshakes return
`{"validationResponse":"<code>"}`. Event Grid subscriptions use bounded retry
(30 attempts / 24h TTL) and blob DLQ (when storage is configured).

| Handler route                 | Event type        | Action                                                                    |
| ----------------------------- | ----------------- | ------------------------------------------------------------------------- |
| `/api/events/checkin-due`     | `checkin.due`     | Evaluates cadence and persists an idempotent prompt record.               |
| `/api/events/voice-received`  | `voice.received`  | Enqueues a transcription job on the `transcription` Service Bus queue.    |
| `/api/events/memory-recorded` | `memory.recorded` | Bridges the event to the `memory.recorded` Service Bus topic.             |
| `/api/events/memory-flagged`  | `memory.flagged`  | Creates the owner-review flag if absent without overwriting review state. |
| `/api/events/alias-requested` | `alias.requested` | Bridges the event to the `alias.requested` Service Bus topic.             |
| `/api/events/alias-updated`   | `alias.updated`   | Bridges the event to the `alias.updated` Service Bus topic.               |

### Publishing and authentication

The shared `EventGridEventPublisher` uses `Azure.Messaging.EventGrid` with a
managed identity (`Azure.Identity`) against `EVENT_GRID_DOMAIN_ENDPOINT`; no
Event Grid keys are stored in settings. The Function App, BFF, and API
Container App all receive the domain endpoint and shared user-assigned identity
client ID (`AZURE_CLIENT_ID`). The identity has the least-privilege **Event Grid
Data Sender** role assignment scoped to the domain. When the endpoint is not
configured locally, the shared registration falls back to a logging publisher
so local tests do not require Azure resources.

### Event envelope and schemas

Domain events map to Azure Event Grid events with `dataVersion` `1.0`, the
event type as `eventType`, the hyphenated event type as domain `topic`, and a
stable or generated `id` (deterministic IDs are used for retry-safe cadence,
memory, alias, and flag events).

| Event type        | Subject                                                 | Data payload                                                                                            |
| ----------------- | ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `memory.recorded` | `memories/{memoryId}`                                   | `memory_id`, `household_id`, `chronicle_id`, `contributor_id`, `alias`, `topic`, `created_at`           |
| `memory.flagged`  | `memories/{memoryId}`                                   | `memory_id`, `flag_id`, `household_id`, `chronicle_id`, `contributor_id`, `reason`, `score`, `status`   |
| `alias.requested` | `contributors/{contributorId}/aliases/{chronicleId}`    | `memory_id`, `contributor_id`, `chronicle_id`, `household_id`, `requested_alias`, `alias_at_write_time` |
| `alias.updated`   | `contributors/{contributorId}/aliases/{chronicleId}`    | `memory_id`, `contributor_id`, `chronicle_id`, `household_id`, `previous_alias`, `display_alias`        |
| `invite.claimed`  | `invites/{inviteId}`                                    | `invite_id`, `household_id`, `contributor_id`, `role`, `claimed_by`, `claimed_at`                       |
| `checkin.due`     | `chronicles/{chronicleId}/contributors/{contributorId}` | `chronicle_id`, `contributor_id`, `household_id`, `alias`, `cadence`                                    |
| `voice.received`  | `uploads/{memoryId}`                                    | `memory_id`, `chronicle_id`, `contributor_id`, `filename`, `size`, `content_type`                       |

Lifecycle emission points:

- `memory.recorded` — shared memory processing after Cosmos/Postgres persistence.
- `memory.flagged` — Guardian when a score crosses a review threshold.
- `alias.requested` / `alias.updated` — Guardian alias validation, applied on success, and invite claim alias assignment.
- `invite.claimed` — invite claim after invite status, contributor membership, and alias history are persisted.
- `checkin.due` — daily timer cadence sweep for contributors whose cadence is due.
- `voice.received` — API `POST /uploads` after accepting a voice upload.

## Service Bus

`infra/modules/servicebus.bicep` defines a Standard namespace, one queue, and
four topics. Queue and topic subscriptions enable duplicate detection (10 min),
dead-lettering on expiration, a maximum delivery count of 10 and a 30s lock;
the Function App identity receives least-privilege receiver roles for every
consumed resource.

| Entity                  | Subscriptions                                       | Handler / status                                                                                                                                          |
| ----------------------- | --------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `transcription` queue   | —                                                   | `sb_transcription` parses/logs the payload; it does not transcribe audio yet.                                                                             |
| `memory.recorded` topic | `memory-writer`, `memory-digest`, `guardian-review` | `sb_memory_writer` fills missing embeddings; `sb_memory_digest` generates idempotent digests; `sb_guardian` runs Guardian scoring/flags/alias processing. |
| `memory.flagged` topic  | `owner-review`                                      | `sb_owner_review` upserts the review flag idempotently.                                                                                                   |
| `alias.requested` topic | `guardian-review`                                   | `sb_alias_requested` applies alias requests; skips memories already processed with the same request.                                                      |
| `alias.updated` topic   | `guardian-review`                                   | `sb_alias_updated` applies display alias/history idempotently.                                                                                            |

## Registered Function triggers

| Trigger               | Source                                | Current behavior                                                                                                                                                                                                                                                                                                                                     |
| --------------------- | ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `timer_cadence`       | Daily timer at 08:00 UTC              | Sweeps contributor cadences and publishes `checkin.due` events for due contributors.                                                                                                                                                                                                                                                                 |
| `cosmos_changefeed`   | Cosmos `memories` change feed         | Generates missing embeddings and runs Guardian processing; already processed documents are skipped (`ChangeFeedProcessed`/`GuardianStatus`).                                                                                                                                                                                                         |
| `sb_guardian`         | `memory.recorded` / `guardian-review` | Loads the memory and runs Guardian scoring, idempotent flags, alias validation/history, and event emission; skips already processed memories.                                                                                                                                                                                                        |
| `sb_memory_writer`    | `memory.recorded` / `memory-writer`   | Generates the embedding when missing; skips when present.                                                                                                                                                                                                                                                                                            |
| `sb_memory_digest`    | `memory.recorded` / `memory-digest`   | Generates an idempotent chronicle digest upsert.                                                                                                                                                                                                                                                                                                     |
| `sb_owner_review`     | `memory.flagged` / `owner-review`     | Persists the review flag idempotently.                                                                                                                                                                                                                                                                                                               |
| `sb_alias_requested`  | `alias.requested` / `guardian-review` | Applies requested alias via Guardian; skips duplicate already-processed requests.                                                                                                                                                                                                                                                                    |
| `sb_alias_updated`    | `alias.updated` / `guardian-review`   | Applies display alias and deterministic history upsert.                                                                                                                                                                                                                                                                                              |
| `sb_transcription`    | `transcription` queue                 | Parses and logs the payload; no speech-to-text or transcript write occurs here yet.                                                                                                                                                                                                                                                                  |
| `http_invite_claim`   | `POST /api/invites/claim`             | Requires an authenticated principal and an invite token (JSON `{ token, displayAlias }` or query); validates hashed single-use token expiry/revocation, rate-limits attempts, and atomically claims the invite, creates/updates the contributor membership, records alias history, and emits invite/alias events. Tokens are never logged or echoed. |
| `event_grid_dispatch` | `POST /api/events/{handler}`          | Authenticated Event Grid dispatcher; validates subscriptions and runs the matching handler action.                                                                                                                                                                                                                                                   |

## Idempotency, replay and gaps

- Duplicate delivery, worker restart, replay and out-of-order alias events are
  handled with deterministic IDs, idempotent upserts and skip checks covered by
  `MessagingIdempotencyTests` and existing processing tests. Cosmos change feed
  and Service Bus Guardian consumers overlap by design; processed memories are
  skipped so AI/flag actions are not repeated.
- `memory.archived` is intentionally absent until a lifecycle flow is defined.
- Transcription and cadence prompt delivery beyond persisted prompt records remain future work (#109/#108).
- Topology decision (retain Service Bus Standard; compare Event Grid + Storage
  Queues) is recorded in [`adr/0002-messaging-topology.md`](adr/0002-messaging-topology.md).

Update this document alongside the Bicep, publisher, and handler code when
event names, schemas, subscriptions, triggers, or routing behavior change.
