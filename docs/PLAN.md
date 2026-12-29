# MemoryWell — Plan

A "Circle of Care" time-capsule web app (see
`INITIAL_IDEA.md`). Each household holds per-child chronicles; owners (both
parents), contributors (relatives), and observers add text/photo/voice-note
moments the child unlocks later. The current architecture is deterministic
MemoryWell domain logic plus bring-your-own-AI access through the delegated
contributor API/MCP ([ADR 0008](adr/0008-byoai-cutover.md)); internal Prompter/
Curator/Guardian AI agents were retired by #545/#547–#552. This document is
the product roadmap and phase execution contract; detailed product experience
and architecture live in their focused documents.

> **Execution status:** All active and future planning is tracked in
> **GitHub Issues** (`peterjokumsen/memorywell`). Historical phase briefs remain
> in `docs/phase-10/_brief.md` and `docs/phase-11/_brief.md`.
> **Target repository:** `memorywell`.

---

## Documentation map

- [`ARCHITECTURE.md`](ARCHITECTURE.md) describes the as-built system and
  repository boundaries.
- [`UX.md`](UX.md) records product roles, journeys, and experience intent.
- [`TESTING.md`](TESTING.md) collects cross-cutting verification scenarios.
- [`CLI.md`](CLI.md) covers `memwell` commands, TTY progress/action
  behavior, dry-run traversal, cache-hit skips, deployment diagnostics, and
  non-TTY/CI output.
- [`INFRASTRUCTURE.md`](INFRASTRUCTURE.md), [`HOSTING.md`](HOSTING.md),
  [`DB_SCHEMA_CURRENT.md`](DB_SCHEMA_CURRENT.md), [`EVENTS.md`](EVENTS.md),
  [`WEB_API_BFF.md`](WEB_API_BFF.md), [`VOICE_PHOTO_PIPELINE.md`](VOICE_PHOTO_PIPELINE.md),
  and [`OBSERVABILITY.md`](OBSERVABILITY.md) cover focused technical topics.

---

## Issue Execution Contract

1. Each work item is a minimal GitHub issue containing its goal and scope.
2. Agent inspects the codebase, posts the ordered step plan as a comment on the
   issue, and proceeds immediately unless blocked.
3. Agent fetches `origin` and creates branch `feat/<n>-<slug>` or
   `fix/<n>-<slug>` from the latest `origin/main` (or from the parent head for
   a genuine stack dependency), using `gh stack` (`init --base main`, `add`)
   for stack layers, then implements only the issue's documented scope.
4. Agent runs applicable local gates (affected tests/builds, Ruff, Bicep,
   shell checks, `pnpm docs:dup`, `pre-commit`) and resolves failures before
   opening a PR.
5. Before opening or updating a PR or stack, agent fetches `origin`, uses
   `gh stack sync`/`rebase` (or rebases onto the chosen base head for a
   non-stack branch), resolves conflicts, reruns affected checks, and pushes
   with per-branch `--force-with-lease`.
6. Agent opens one PR per issue or documented stack phase for human validation
   and merge. Use `Refs #<n>` on intermediate stack PRs and `Closes #<n>` only
   when the work reaches the default branch. The agent never merges, runs
   `gh stack merge`, or bypasses protection. Stack creation, ordering,
   restacking/retargeting, CI scope, Sonar gates, and fallback rules live in
   [`STACKED_PRS.md`](STACKED_PRS.md).

## Active Roadmap (GitHub Issues)

- [#87 — Overview UX](https://github.com/peterjokumsen/memorywell/issues/87) (former Phase 12)
- [#88 — Data durability and backups](https://github.com/peterjokumsen/memorywell/issues/88) (former Phase 13)
- [#89 — Quality control](https://github.com/peterjokumsen/memorywell/issues/89) (former Phase 14)

## Historical Phases (1–11)

Phases 1–11 were executed under the prior phase-brief model and are preserved
for historical context. References below to Workers, event/queue processing,
PostgreSQL/pgvector, vector indexes, AI agents, prompts/cadence and SWA-linked
backends describe that historical baseline; the BYOAI cutover superseded them
with the single BFF API, deterministic domain services, Cosmos canonical data
without vector indexing, and BYOAI delegated access.

| #           | Phase                        | Contents                                                                                                                                                                                                                                                     |
| ----------- | ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 1           | Foundation                   | Bicep: shared resource group (budget and legacy shared resource compatibility; runtime registry retired by #366) + env resource group with Log Analytics, Key Vault; BFF and Workers on Flex Consumption with SWA (legacy API Container App retired by #366) |
| 2           | Data layer                   | Cosmos DB containers and vector index; PostgreSQL/pgvector; multi-owner + alias fields; seed script. Redis is not in the current Bicep deployment.                                                                                                           |
| 3           | Messaging                    | Service Bus queue/topic/DLQ (`memory.recorded`, `memory.flagged`, `alias.*`), Event Grid custom events, Functions (timer + SB + change feed + HTTP claim)                                                                                                    |
| 4a          | Prompter                     | Persona system prompts, RAG question generation with alias injection + cadence filter, single-shot follow-ups; multi-turn fields written but gated off                                                                                                       |
| 4b          | Curator                      | Metadata extraction + structured alias-intent output, canonical write + embedding wiring, conversation API                                                                                                                                                   |
| 4c          | Guardian                     | Classification/scoring, flag write + `memory.flagged`, alias validation + auto-apply path                                                                                                                                                                    |
| 5           | Frontend                     | Drop Zone + invite claim + alias picker + cadence picker, chat UI, voice/photo capture, timeline with threads/chapters, owner review queue, Easy Auth, UI/UX polish (responsive layout, theming, accessibility)                                              |
| 6           | Voice/photo pipeline         | Blob (tiering, compressed formats) -> Service Bus -> STT -> transcript back to Cosmos                                                                                                                                                                        |
| 7           | Observability                | OpenTelemetry end-to-end, KQL workbook (incl. flag rate), DLQ alert                                                                                                                                                                                          |
| 8 - skipped | Productization               | Multi-household invites, milestone grouping polish, digest generation, JSON export / physical-book stub; freemium noted as future, out of scope                                                                                                              |
| 9           | Low-cost hosting             | SWA for web; scale-to-zero Container App; Flex Consumption Functions; Log Analytics cap and budget controls. Redis is not in the current Bicep deployment.                                                                                                   |
| 10          | Review & realignment         | Audit functionality and processes, reconcile documentation with code, and capture follow-ups.                                                                                                                                                                |
| 11          | Python API migration to .NET | Migrate the FastAPI backend, Python BFF, and Python Functions APIs to .NET using REPR endpoints; preserve contracts and update CI/deployment. Historical; backend ownership returned to Python 3.11 under ADR 0007 (#487–#493).                              |

---

Hosting decisions and cost guardrails live in [`HOSTING.md`](HOSTING.md).
Cross-cutting verification scenarios live in [`TESTING.md`](TESTING.md).
