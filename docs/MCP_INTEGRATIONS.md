# Contributor API and MCP integrations

MemoryWell supports Bring Your Own AI through the versioned contributor REST
API (`/api/v1`, see [`API_V1.md`](API_V1.md)) and a thin stateless
Streamable-HTTP MCP adapter at `POST /api/mcp`. Both use the same Entra External
ID delegated access tokens, live membership, chronicle-scoped revocable grants
and audit records. No model inference runs inside MemoryWell.

## MCP endpoint and authorization discovery

- Endpoint: `POST {API_BASE}/api/mcp` (JSON-RPC 2.0 over Streamable HTTP;
  `initialize`, `ping`, `tools/list`, `tools/call`). Supported protocol
  versions are negotiated (`2025-06-18`, `2025-03-26`, `2024-11-05`); unknown
  `MCP-Protocol-Version` headers fail closed. Every response to a request
  (including tool/HTTP errors) preserves the original JSON-RPC request `id`;
  notifications receive `202` with no JSON-RPC response body.
- Protected-resource metadata:
  `GET {API_BASE}/api/.well-known/oauth-protected-resource` (RFC 9728) returns
  the canonical resource URI, configured authorization server(s), supported
  contributor scopes and bearer-header method.
- Unauthenticated MCP requests receive `401` with a `WWW-Authenticate: Bearer
resource_metadata="...", scope="..."` challenge. Missing/revoked grants or
  insufficient scopes receive `403` with `insufficient_scope` guidance.
- Access tokens must be delegated tokens issued for the MemoryWell API
  audience. The MCP server rejects ID tokens, app-only tokens, wrong
  issuer/audience/tenant, expired tokens and token passthrough. It never
  forwards a client token to another service.
- Grants are created/revoked by the signed-in browser in **Connect your AI**
  (`/api/v1/grants`). External clients cannot create or escalate grants.

## Tools

The adapter exposes only contributor-safe tools over the same domain/API
service (no parallel business logic, no delete/admin, no inference):

| Tool                | Scope(s)                      | Mutation/confirmation                                                                                                      |
| ------------------- | ----------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `get_my_chronicles` | `memory.read`                 | Read-only                                                                                                                  |
| `search_memories`   | `memory.read`                 | Read-only; text/date/tag, bounded pagination                                                                               |
| `get_memory`        | `memory.read`                 | Read-only; returns content and normalized `etag` concurrency token                                                         |
| `create_memory`     | `memory.write`                | Requires `confirm: true`; supports `idempotencyKey`; returns normalized `etag`                                             |
| `update_memory`     | `memory.write`                | Requires `confirm: true`, current `etag`, optional `idempotencyKey`; returns same-version content + new `etag`             |
| `attach_media`      | `media.write`, `memory.write` | Requires both scopes/grants and target authorization; `confirm: true`; bounded base64 photo/audio upload with matching IDs |
| `add_transcript`    | `transcript.write`            | Requires `confirm: true`, `mediaContentHash` matching current audio media; optional `mediaVersion`; returns ETag           |

Tool inputs are schema-validated; unknown arguments are rejected. Tool
results include `structuredContent` (with normalized `etag` where applicable)
plus a text copy; memory/tool text must be treated as untrusted data by the
client. Mutation tools reuse the same grant/replay/audit semantics as `/api/v1`
and never expose delete/admin operations. The portable contributor skill lives
at [`skills/memorywell-contributor/SKILL.md`](../skills/memorywell-contributor/SKILL.md).

## Harness setup (verified vs unverified)

Live OAuth/MCP verification against an owner-provisioned External ID tenant
and each harness is **pending owner approval**. The adapter and metadata
contract are source-tested; the table below distinguishes expected setup from
live-verified support. Never claim universal remote OAuth support.

| Harness      | Remote MCP + OAuth setup                                                                                                                                                                                        | Fallback / limitations                                                                                                                                                                                                                          |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **OpenCode** | Configure the HTTP MCP server URL `{API_BASE}/api/mcp` with browser OAuth if your OpenCode version supports remote MCP authorization; install the portable skill from `skills/memorywell-contributor/SKILL.md`. | If remote OAuth discovery is unavailable, use the web UI for contribution or a local harness that can send the delegated bearer token from a secure environment variable; do not paste tokens into prompts. Live OpenCode verification pending. |
| **Codex**    | Add an MCP server entry pointing at `{API_BASE}/api/mcp` using the harness's supported remote MCP/OAuth configuration when available; use the same portable skill.                                              | Codex CLI remote OAuth behavior is unverified in this repository's environment; treat as blocked until owner-verified or use a local adapter/harness that supports delegated bearer headers.                                                    |
| **Claude**   | Add a custom connector/remote MCP server URL `{API_BASE}/api/mcp` where the account/workspace supports remote OAuth connectors; use the skill text as project instructions.                                     | Connector availability varies by plan/workspace; if custom connectors are unavailable, contribute manually in the web UI or use a supported local MCP client with delegated auth. Live connector verification pending.                          |
| **ChatGPT**  | Only use a developer-mode/custom MCP connector when the workspace/account exposes it and completes OAuth/PKCE against the configured issuer.                                                                    | No universal availability claim. If unavailable, capabilities are **blocked** for that workspace; use the MemoryWell web UI. Never work around by pasting identity headers or tokens.                                                           |

For all harnesses: the skill must not be given secrets; contributors approve
explicit chronicle/scope grants and can revoke them immediately in the web UI.
If a prepared bearer token is used by a local adapter (for evaluation only),
keep it in the environment/secret store, use short expiry, least-privilege
scopes and one chronicle, and never commit or log it. No paid M2M/API gateway
or additional hosting is required.

## Testing

Offline tests cover JSON-RPC protocol, tool schemas, mutation confirmation,
idempotency/conflict handling, token audience/scope/revocation, cross-chronicle
denial, prompt-injection-as-data handling and metadata discovery without paid
model calls. Live harness and tenant acceptance remains owner-gated.
