# Phase 10 — Review & Realignment

## Goal

Audit the repository for misalignment between documented intent and the
implementation, reconcile documentation with current repository facts, and
capture follow-ups. Remove AI-200 exam framing while retaining accurate
architecture and product decisions.

## Status

In progress. The initial repository inventory and realignment report are
available; the checklist below is the source of truth for remaining work.

## Prerequisites

Phases 1–7 and 9 complete; Phase 8 is intentionally skipped.

## Checklist

- [x] Inventory `apps/`, `libs/`, `backends/`, `bffs/`, `scripts/`, `infra/`,
      and `docs/`.
- [x] Split roadmap, as-built architecture, UX intent, and verification
      scenarios into focused documents; move cost guidance to `HOSTING.md` and
      update documentation pointers.
- [ ] Audit documentation against the implementation and record discrepancies
      and follow-ups.
- [ ] Audit process documentation against CI, provisioning, development
      scripts, and test commands.
- [ ] Remove remaining AI-200 exam framing while preserving accurate
      architecture facts.
- [ ] Apply agreed small realignment fixes and finalize the realignment report.

## Steps

Complete the checklist in order. Use one `phase-10-<brief-description>` branch
and one PR for the phase, following the phase execution contract in
`docs/PLAN.md` and `docs/AGENTS.md`.

## File outline

- `docs/phase-10/step-*.md`
- `docs/REALIGNMENT_REPORT.md`
- `docs/ARCHITECTURE.md`, `docs/UX.md`, and `docs/TESTING.md`
- `docs/PLAN.md`, `docs/HOSTING.md`, and repository `AGENTS.md`
- Relevant topic-document updates

## Demo before proceeding

Human reviews the completed realignment report and the phase PR, validates the
documented checks, and merges when satisfied. The agent does not merge.
