# BYOAI usage, privacy and cost boundaries

MemoryWell does not run AI inference, model orchestration, quotas, embedding caches or
automated transcription. The architecture cutover is recorded in
[ADR 0008](adr/0008-byoai-cutover.md) and tracked by #545/#552.

## No in-product AI service

The previous internal agents (`curator`, `guardian`, `prompter`, `rag`,
`embedding`, `transcription`), Azure OpenAI settings, AI usage tracking, daily
quotas, prompt/digest records and model-backed processing were removed. Manual
capture, timeline, dashboard, private media, invites, owner bootstrap, human
review and aliases are deterministic and work with no model provider configured
or reachable.

There is no `POST /api/prompts/generate`, `POST /api/prompts/chat`,
`GET /api/prompts/pending`, prompt CRUD, AI chat remote or cadence scheduler.
Existing live prompt/digest/lease/consumer containers and AI provider resources
are not deleted by template omission; owner-approved retention and cleanup are
described in [INFRASTRUCTURE_RETIREMENT.md](INFRASTRUCTURE_RETIREMENT.md).

## Bring-your-own AI access

Contributors who want an external AI assistant to help draft or organize family
memories connect their own provider/harness to MemoryWell through the delegated
contributor API and MCP adapter:

- `/api/v1` exposes bounded chronicle/memory read and create/update operations,
  media attach/retrieval and optional transcript submission. See
  [API_V1.md](API_V1.md).
- `/api/mcp` is a thin Streamable HTTP JSON-RPC adapter over the same service
  layer. Mutations require an explicit `confirm: true` argument. See
  [MCP_INTEGRATIONS.md](MCP_INTEGRATIONS.md) and the portable skill
  [`skills/memorywell-contributor/SKILL.md`](../skills/memorywell-contributor/SKILL.md).
- Access requires an Entra External ID delegated token plus an explicit,
  chronicle-scoped grant created in "Connect AI". Grants are revocable and have
  no admin, delete or permanent-key capability. See
  [AUTH_IDENTITY.md](AUTH_IDENTITY.md).

MemoryWell does not call the contributor's AI provider and never stores provider
API keys. Inference usage and billing belong to the contributor's chosen
provider. MemoryWell incurs only its normal Functions, Cosmos, Storage and
monitoring usage (no paid Azure OpenAI capacity or AI quota service).

## Data handling and audit

- API/MCP requests carry only the memory/media/transcript content the
  contributor explicitly submits; the server derives actor, contributor,
  chronicle, role and scope from the verified token, grant and membership.
- Read results, memory text, prompts, tokens, aliases and transcript content
  are excluded from structured logs and telemetry safe lists.
- The append-only `auditEvents` container records actor/principal identifiers,
  integration, operation, resource ID, timestamp, outcome and request ID. It
  never stores bearer tokens or memory content.
- `auditEvents`, `idempotencyKeys` and `rateLimits` have explicit lifecycle
  handling; see [DB_SCHEMA_CURRENT.md](DB_SCHEMA_CURRENT.md). No AI provider
  cache or embedding store exists in the target schema.

## Verification

Offline tests cover manual paths with no network/AI calls, grant revocation,
delegated API idempotency/conflicts, MCP confirmation and redaction. Live
Entra tenant setup, delegated consent and harness smoke tests remain
owner-approved acceptance work.
