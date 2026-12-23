# Agents

Consolidated from Phases 4a–4c.

This is a behavior summary for the Prompter, Curator, and Guardian. Their API
logic lives in `backends/core` and is exposed through the BFF and Workers; the status of Storage Queue/Event Grid delivery
and end-to-end wiring is tracked in [`EVENTS.md`](EVENTS.md). Do not infer that a
provisioned trigger or subscription implements the behavior described below.

## Execution mode

Work is tracked in GitHub Issues (`peterjokumsen/memorywell`). The agent posts
its ordered step plan as a comment on the issue before coding, implements on a
`feat/<n>-<slug>` or `fix/<n>-<slug>` branch, runs local gates, and uses
`gh stack` (`init`/`add`, `sync`/`rebase`, `submit`/`link`) to manage stack
layers before opening or updating one PR for human validation and merge. The
agent never merges or runs `gh stack merge`. Intermediate stack PRs use
`Refs #<n>`; closing references apply only when work reaches the default
branch. See [`STACKED_PRS.md`](STACKED_PRS.md) for stack, CI, and Sonar rules.

## Phase 4a — Prompter

- Persona system prompts, retrieval-augmented question generation with alias injection.
- Cadence filtering, single-shot follow-ups.
- Multi-turn fields written but gated behind feature flag.

## Phase 4b — Curator

- Metadata extraction with structured alias-intent output.
- Canonical memory write with alias snapshot + embedding wiring.
- Conversation API for recording/retrieving submissions.
- Guardian validation of alias requests lands in Phase 4c.

## Phase 4c — Guardian

- Safety/sensitivity + quality/duplicate scoring on every new memory.
- Writes `flag {reason, score, status}` and emits `memory.flagged` for owner review queue.
- Alias-request validation (uniqueness, appropriateness, own-alias-only) with auto-apply on pass and flag on fail.
  "
