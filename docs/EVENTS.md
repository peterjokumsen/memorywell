# Events and messaging (retired)

The Event Grid, Storage Queue, change-feed and consumer-ledger topology was
retired by the BYOAI cutover ([ADR 0008](adr/0008-byoai-cutover.md), #545/#552).
There is no active internal event catalog, message publisher, queue trigger,
change-feed processor or DLQ path in the current source.

## Current behavior

- Memory, alias, invite, owner-bootstrap, media and review writes are
  **synchronous deterministic service calls** inside the single BFF Functions
  host. They do not publish domain events or depend on a worker, queue, Event
  Grid domain or Cosmos change feed.
- Invite claim and owner bootstrap retain their existing transactional
  invariants (hashed single-use invite tokens, per-target serialization,
  conditional owner fencing, rollback compensation) without emitting
  `invite.claimed` or `alias.updated` events.
- Alias application and validation run in the shared request path and write
  deterministic alias history/review records directly.
- Media uploads validate and store private originals/derivatives synchronously.
  Voice uploads do not enqueue automatic transcription; an optional transcript
  can be submitted through the authorized API/web transcript record or
  `/api/v1` contributor endpoint.
- Human moderation creates/reviews flags through authenticated routes; there is
  no Guardian model, owner-review queue or background flag consumer.
- Contributor integrations use synchronous `/api/v1` and `/api/mcp` request/
  response contracts; see [API_V1.md](API_V1.md) and
  [MCP_INTEGRATIONS.md](MCP_INTEGRATIONS.md).

## Removed source and live-resource retention

Removed from source: `infra/eventgrid.bicep`, Event Grid/queue/DLQ Bicep
modules, queue containers/configuration, `backends/workers`, Cosmos `leases` and
`consumerEvents` target definitions, and the corresponding Nx/CLI/test paths.

Live Azure Event Grid domains, Storage queues/poison queues, DLQ blobs,
Workers Function Apps and old Cosmos containers may still exist in previously
deployed environments. Bicep omission **does not delete** them. Retain them
until an owner-approved inventory, drain/export verification and cleanup plan;
see [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md). No automatic
replay or deletion tooling remains.

Historical decisions remain recorded in
[ADR 0002](adr/0002-messaging-topology.md) and
[ADR 0005](adr/0005-direct-storage-queue-delivery.md) and are superseded by
ADR 0008.
