# MemoryWell — Plan

A "Circle of Care" time-capsule web app (see
`INITIAL_IDEA.md`). Each household holds per-child chronicles; owners (both
parents), contributors (relatives), and observers add text/photo/voice-note
moments the child unlocks later. Three lightweight event-driven agents run the
loop: Prompter (asks), Curator (stores), Guardian (flags for owner review).
This document is the product roadmap and phase execution contract; detailed
product experience and architecture live in their focused documents.

> **Execution status:** Tracked in each `docs/phase-<n>/_brief.md`; do not use
> this roadmap to track task completion.
> **Target repository:** `memorywell`.

---

## Documentation map

- [`ARCHITECTURE.md`](ARCHITECTURE.md) describes the as-built system and
  repository boundaries.
- [`UX.md`](UX.md) records product roles, journeys, and experience intent;
  consult phase briefs and the frontend docs for implementation status.
- [`TESTING.md`](TESTING.md) collects cross-cutting verification scenarios.
- [`INFRASTRUCTURE.md`](INFRASTRUCTURE.md), [`HOSTING.md`](HOSTING.md),
  [`DB_SCHEMA_CURRENT.md`](DB_SCHEMA_CURRENT.md), [`EVENTS.md`](EVENTS.md),
  [`WEB_API_BFF.md`](WEB_API_BFF.md), [`VOICE_PHOTO_PIPELINE.md`](VOICE_PHOTO_PIPELINE.md),
  and [`OBSERVABILITY.md`](OBSERVABILITY.md) cover focused technical topics.

---

## Build phases

**Phase execution contract (applies to every phase below):**

1. Agent writes a phase brief as `docs/phase-<n>/_brief.md` before coding: goal,
   relevant product/architecture concepts, prerequisites, the ordered-step
   index, the file outline, and what to demo before proceeding. Each ordered
   step gets its own `docs/phase-<n>/step-x.md` with its scope, implementation
   notes, and validation checks.
2. Agent creates branch `phase-<n>-<brief-description>` from the base branch
   and implements the documented phase one step at a time. Do not implement
   undocumented or later-phase scope.
3. Agent validates each step and records `## What changed`, `## Why`,
   `## ELI5`, and `## Validate` in its `step-x.md`. Run the applicable local
   repository gates: pre-commit, affected tests/builds, Ruff, Bicep
   build/formatting, shell syntax and ShellCheck, logging self-check, and
   documentation duplication check. Resolve failures before handoff.
4. Agent opens one PR for the whole phase and stops for human validation. The
   agent never merges and does not silently revert human edits; the human
   validates, may adjust the work, and merges the PR when satisfied.

| #           | Phase                        | Contents                                                                                                                                                                                                                                       |
| ----------- | ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1           | Foundation                   | Bicep: shared resource group (ACR shared across envs; AppConfig deferred for cost/value — returns with Phase 4 keys) + env resource group with Log Analytics, Key Vault; skeleton API deployed to Container Apps (revision management day one) |
| 2           | Data layer                   | Cosmos DB containers and vector index; PostgreSQL/pgvector; multi-owner + alias fields; seed script. Redis is not in the current Bicep deployment.                                                                                             |
| 3           | Messaging                    | Service Bus queue/topic/DLQ (`memory.recorded`, `memory.flagged`, `alias.*`), Event Grid custom events, Functions (timer + SB + change feed + HTTP claim)                                                                                      |
| 4a          | Prompter                     | Persona system prompts, RAG question generation with alias injection + cadence filter, single-shot follow-ups; multi-turn fields written but gated off                                                                                         |
| 4b          | Curator                      | Metadata extraction + structured alias-intent output, canonical write + embedding wiring, conversation API                                                                                                                                     |
| 4c          | Guardian                     | Classification/scoring, flag write + `memory.flagged`, alias validation + auto-apply path                                                                                                                                                      |
| 5           | Frontend                     | Drop Zone + invite claim + alias picker + cadence picker, chat UI, voice/photo capture, timeline with threads/chapters, owner review queue, Easy Auth, UI/UX polish (responsive layout, theming, accessibility)                                |
| 6           | Voice/photo pipeline         | Blob (tiering, compressed formats) -> Service Bus -> STT -> transcript back to Cosmos                                                                                                                                                          |
| 7           | Observability                | OpenTelemetry end-to-end, KQL workbook (incl. flag rate), DLQ alert                                                                                                                                                                            |
| 8 - skipped | Productization               | Multi-household invites, milestone grouping polish, digest generation, JSON export / physical-book stub; freemium noted as future, out of scope                                                                                                |
| 9           | Low-cost hosting             | SWA for web; scale-to-zero Container App; Flex Consumption Functions; Log Analytics cap and budget controls. Redis is not in the current Bicep deployment.                                                                                     |
| 10          | Review & realignment         | Audit functionality and processes, reconcile documentation with code, and capture follow-ups.                                                                                                                                                  |
| 11          | Python API migration to .NET | Migrate the FastAPI backend, Python BFF, and Python Functions APIs to .NET using REPR endpoints; preserve contracts and update CI/deployment.                                                                                                  |
| 12          | Overview UX                  | Household/chronicle overview dashboard UX (scope to be clarified).                                                                                                                                                                             |
| 13          | Data durability and backups  | Cosmos continuous backup; Postgres automated backups; Blob soft delete + versioning; TTL on transient docs; backup-verify script; RPO/RTO.                                                                                                     |
| 14          | Quality control              | Application works in dev environment and have a plan in place for deploying to production                                                                                                                                                      |

**Phases run in the order above**, sequentially. Work only on the documented
scope of the phase being executed; do not skip ahead or pre-implement later
phases. Each phase uses one `phase-<n>-<brief-description>` branch and one PR.
The human validates and merges the phase PR; the agent does not merge.

---

Hosting decisions and cost guardrails live in [`HOSTING.md`](HOSTING.md).
Cross-cutting verification scenarios live in [`TESTING.md`](TESTING.md).
