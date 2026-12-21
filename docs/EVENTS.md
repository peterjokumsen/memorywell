# Event and message catalog

This catalog describes what the current Bicep templates and Functions code
define. Provisioned topics and subscriptions are infrastructure; most consumers
remain logging stubs and do not yet implement the end-to-end agent workflows.

## Service Bus

`infra/modules/servicebus.bicep` defines a Standard namespace, one queue, and
four topics:

| Entity                  | Subscriptions                                       | Current handler/status                                                                                                                               |
| ----------------------- | --------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `transcription` queue   | —                                                   | `sb_transcription` parses and logs the payload; it does not transcribe audio.                                                                        |
| `memory.recorded` topic | `memory-writer`, `memory-digest`, `guardian-review` | `sb_guardian` listens to `guardian-review` and runs Guardian scoring/flag/alias processing; the other subscriptions have no registered consumer yet. |
| `memory.flagged` topic  | none                                                | No owner-review consumer is attached.                                                                                                                |
| `alias.requested` topic | `guardian-review`                                   | No matching trigger is registered for this topic.                                                                                                    |
| `alias.updated` topic   | `guardian-review`                                   | No matching trigger is registered for this topic.                                                                                                    |

The queue and topic subscriptions are configured for dead-lettering and a
maximum delivery count of 10. The Function trigger registrations are in
the .NET isolated worker files under `backends/functions/Functions/`.

## Event Grid

`infra/modules/eventgrid.bicep` defines the domain and subscriptions for
`checkin.due`, `voice.received`, `memory.recorded`, `memory.flagged`,
`alias.requested`, and `alias.updated`. Each subscription targets its own
Function handler route under `/api/events/{handler}` with the Function App
default key appended by provisioning (`?code=...`); the `AuthorizationLevel.Function`
trigger rejects unauthenticated requests and there is no anonymous `/api/log`
catch-all. Event Grid validation handshakes return
`{"validationResponse":"<code>"}`.

| Handler route                 | Event type        | Action                                                                    |
| ----------------------------- | ----------------- | ------------------------------------------------------------------------- |
| `/api/events/checkin-due`     | `checkin.due`     | Evaluates cadence and persists an idempotent prompt record.               |
| `/api/events/voice-received`  | `voice.received`  | Enqueues a transcription job on the `transcription` Service Bus queue.    |
| `/api/events/memory-recorded` | `memory.recorded` | Bridges the event to the `memory.recorded` Service Bus topic.             |
| `/api/events/memory-flagged`  | `memory.flagged`  | Creates the owner-review flag if absent without overwriting review state. |
| `/api/events/alias-requested` | `alias.requested` | Bridges the event to the `alias.requested` Service Bus topic.             |
| `/api/events/alias-updated`   | `alias.updated`   | Bridges the event to the `alias.updated` Service Bus topic.               |

`memory.archived` appears in the domain's event type list but has no active
subscription or implemented emitter/consumer.

## Registered Function triggers

| Trigger               | Source                                | Current behavior                                                                                                       |
| --------------------- | ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `timer_cadence`       | Daily timer at 08:00 UTC              | Logs the timer tick; cadence selection and prompt dispatch are not implemented here.                                   |
| `cosmos_changefeed`   | Cosmos `memories` change feed         | Generates missing embeddings and runs Guardian processing; already processed documents are skipped idempotently.       |
| `sb_guardian`         | `memory.recorded` / `guardian-review` | Loads the memory and runs Guardian scoring, idempotent flag persistence, alias validation/history, and event emission. |
| `sb_transcription`    | `transcription` queue                 | Parses and logs the payload; no speech-to-text or transcript write occurs here.                                        |
| `http_invite_claim`   | `POST /api/invites/claim`             | Requires a token and returns a stub response; it does not claim an invite.                                             |
| `event_grid_dispatch` | `POST /api/events/{handler}`          | Handles Event Grid validation and runs the corresponding handler action.                                               |

The ASP.NET Core API contains Prompter, Curator, and Guardian-related code,
but the presence of that code and the provisioned message resources does not
mean these event-driven flows are connected. See [`ARCHITECTURE.md`](ARCHITECTURE.md)
for component boundaries and [`TESTING.md`](TESTING.md) for acceptance goals.

## Current processing

- The shared `MemoryWell.Core` pipeline extracts metadata, generates
  1536-dimensional embeddings via the configured Azure OpenAI embedding model,
  persists to Cosmos, mirrors to PostgreSQL, and runs Guardian processing.
- Prompter context uses RAG retrieval (`Rag.RetrieveByTextAsync`) over stored
  memory embeddings when callers do not supply context memories.
- Guardian emits domain events `memory.recorded`, `memory.flagged`,
  `alias.requested`, and `alias.updated` through the `IEventPublisher`
  abstraction. Event Grid transport/provisioning is completed by the event
  publishing work.
- Digest generation persists idempotent digest documents per chronicle/day.

## Current gaps

- Service Bus triggers for the digest and alias subscriptions are not
  registered yet.
- Transcription, cadence-driven prompt dispatch, and invite claiming product
  flows are not implemented in the Functions handlers.
- `memory.flagged` has no Service Bus owner-review subscription yet; the Event Grid handler creates flags idempotently.

Update this document alongside the Bicep and handler code when event names,
subscriptions, triggers, or routing behavior change.
