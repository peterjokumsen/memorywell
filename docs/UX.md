# User experience

This document captures the intended product experience for MemoryWell. It
describes user-facing behavior, not a guarantee that every flow is currently
implemented. Use phase briefs and the frontend implementation for delivery
status.

## Product intent

MemoryWell is a shared family chronicle: parents and invited relatives preserve
text, photos, and voice notes for a child to revisit later. The experience
should make contributing feel simple and personal, including for relatives who
are not frequent app users.

## Roles

- **Owner:** Creates and curates a household's chronicles, manages invitations,
  and reviews flagged memories.
- **Full Contributor:** Adds memories to the chronicles they can access.
- **Observer:** Views permitted chronicle content without contributing.
- **Recipient:** The child for whom a chronicle is kept; access is locked until
  a future unlock milestone.

Owners can contribute as well as manage their chronicles. Access is scoped to
the household and chronicles granted to each person.

## Core journeys

### Set up a chronicle and invite someone

An owner creates a chronicle for a child and invites a relative with a
low-friction link. The owner chooses the invitee's role and supplies the
relationship context used by the product.

### Contribute a memory

A contributor can add text, a photo, or a voice note. The flow should make it
easy to respond to a prompt or share a moment without requiring a long-form
story. A contributor may use a per-chronicle display alias, such as “Granny” or
“Gaga.”

The owner supplies a canonical name and relationship context when inviting a
contributor. The contributor chooses the display alias used for their
chronicle-specific contributions. The Prompter's responses are text; memories
may be submitted as text, photos, or voice notes.

### Capture a memory

Capture opens on a single-column writing surface: the active child's
chronicle and the contributor's current alias are shown as context chips,
the memory text is the primary field, and an optional starting idea can fill
an empty editor. Tags and the privacy toggle (private hides from Observers and
other contributors, while Owners can still see it for care) live in optional
details. Display alias and prompt cadence live in accessible contributor
preferences; cadence stays per-contributor/per-chronicle and is not altered by
saving a memory.

Validation is field-specific, double submits are blocked while saving, failures
keep the text and alias for retry, and a confirmed save clears only the memory
field's dirty/touched state while preserving the alias, preferences and
context. Unfinished drafts are stored only in tab-scoped `sessionStorage`
keyed by authenticated identity, household and chronicle, restored when you
return, and cleared after a confirmed save, sign-out, revocation or session
loss.

Prompts help contributors who are unsure what to write. Cadence is selected per
chronicle and contributor: none, special occasions, monthly, or weekly. A
contributor can still respond to a relevant follow-up about their own
submission. The intended conversation pattern is a single prompt and response,
with follow-up questions for useful missing detail.

### Review and curate

Owners have a review queue for memories that need attention. They can review
the reason, then approve, edit, hide, or dismiss the item as appropriate.
Alias changes requested by a contributor should be validated and either
applied or presented for owner review.

### Talk with Prompter

Prompter is presented as a gentle storytelling companion for the active
child's chronicle. The conversation uses distinct, sender-labelled bubbles
with timestamps and helpful starters that fill the composer without sending
automatically. When the contributor's loaded cadence preference is paused
(`none`), proactive starters and the scheduled prompt greeting are suppressed,
while follow-ups remain available.

The multiline composer supports Enter to send and Shift+Enter for a new line,
stays reachable above the fixed mobile navigation, and preserves the user's
message and a retry action when a send fails without duplicating the user's
history. A reply with a confirmed `savedMemoryId` shows saved feedback; an
unsaved reply offers "Save as memory" using the shared capture save flow,
confirms only after persistence succeeds, and blocks duplicate saves while
pending or saved. Saving a reply never pretends a reply was persisted.

### Revisit the chronicle

The archive is a chronological timeline for each child. It should support
finding memories by contributor and milestone, and playing voice notes. The
child's future experience is a read-only archive unlocked at a milestone.

### Family dashboard

The household dashboard is a chronicle-first hub: children's chronicles occupy
the primary content area with name, age, memory count and last activity, and
wrap responsively for multiple chronicles. Recent moments from across the
household sit below with memory content first, then contributor and a readable
date. Capture Memory is the primary action where the role and available data
allow it; household/chronicle creation and review stay discoverable for Owners,
and contributors get a contextual Prompter entry. Observers remain read-only
and privacy filtering is unchanged.

## Experience principles

- Keep invitations and contribution flows approachable for non-technical
  relatives.
- Preserve the contributor's voice and context; use prompts as gentle help,
  not pressure.
- Make ownership, access scope, aliases, and review decisions understandable.
- Treat the chronicle as a durable family keepsake, not a general social feed.

## Shared states and feedback

Empty, loading and error states use the shared `@memorywell/web-lib-ui`
primitives so families see clear next steps instead of blank panels:

- Loading states announce progress with `role="status"` and a reduced-motion
  friendly indicator.
- Errors are distinct from legitimate empty data, appear as `role="alert"`
  with a safe retry action where the action can be repeated, and never expose
  raw technical details. Load errors replace the content area rather than
  showing an empty state.
- Empty states explain what is missing and offer permitted next actions
  (create a household/chronicle, capture a memory, clear a search, refresh a
  queue, return to the dashboard). When a contributor cannot capture, the
  capture action is hidden.
- Dashboard onboarding, timeline empty/no-match, review all-clear, admin card
  empties and unavailable remotes all use these primitives with accessible
  focus and responsive/dark-mode styling. A failed household recent-activity
  request renders a retryable error in the activity area instead of the
  legitimate "No memories yet" empty state, and dashboard create/review actions
  stay limited to permitted roles (Capture Memory/Prompter require contribution
  access; household/chronicle creation and review require an Owner).

For the original concept and early ideas, see
[`INITIAL_IDEA.md`](INITIAL_IDEA.md).
For current frontend implementation notes, see [`FRONTEND.md`](FRONTEND.md).
