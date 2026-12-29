# Agents and deterministic behavior

The previous internal AI agents (Prompter, Curator, Guardian/RAG) were removed
by the BYOAI cutover ([ADR 0008](adr/0008-byoai-cutover.md), #547/#552). There
are no model-backed agents, prompt cadence loops, embeddings, event/queue
consumers or background workers in MemoryWell. Contributors may use their own
external AI assistant through the delegated API/MCP contract described in
[API_V1.md](API_V1.md), [MCP_INTEGRATIONS.md](MCP_INTEGRATIONS.md) and
[`skills/memorywell-contributor/SKILL.md`](../skills/memorywell-contributor/SKILL.md).

## Deterministic domain behavior

- **Memory capture/update:** contributors submit memory text/media directly
  through the web or authorized contributor API. Shared deterministic Core
  services validate fields/bounds, preserve contributor/alias snapshots,
  privacy/visibility, tags, date/topic/milestone fields and media links, and
  perform conditional updates without model inference, network calls or event
  publishing.
- **Aliases:** alias requests/history use shared validation and deterministic
  application. A request either applies atomically when permitted or becomes a
  human owner-review flag; there is no model validation step.
- **Human moderation:** contributors/owners can report or review memories/flags
  through authenticated routes (`POST /api/review/report`, owner review routes).
  No Guardian scoring/duplicate model or background flag consumer is involved.
- **Contributor integrations:** `/api/v1` and `/api/mcp` operate over the same
  Core domain services and membership/privacy authorization as the web UI, with
  explicit chronicle-scoped grants, delegated token verification, idempotency,
  ETag conflicts, rate limits and redacted append-only audit records. MCP
  mutations require `confirm: true`.
- **No AI availability dependency:** manual capture, timeline, dashboard, media,
  invites, owner bootstrap, review and aliases work with no provider configured
  or reachable; Azure OpenAI/Event Grid/queue/PostgreSQL dependencies are
  retired from source.

## Execution/issue workflow

Repository implementation/issue workflow lives in the root
[`AGENTS.md`](../AGENTS.md), [`AGENTS.md`](../AGENTS.md) and
[`.agents/workflows/`](../.agents/workflows/README.md); this file previously
summarized removed agent behavior and is kept as the architecture behavior
reference.
