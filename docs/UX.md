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

### Receive prompts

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

### Revisit the chronicle

The archive is a chronological timeline for each child. It should support
finding memories by contributor and milestone, and playing voice notes. The
child's future experience is a read-only archive unlocked at a milestone.

## Experience principles

- Keep invitations and contribution flows approachable for non-technical
  relatives.
- Preserve the contributor's voice and context; use prompts as gentle help,
  not pressure.
- Make ownership, access scope, aliases, and review decisions understandable.
- Treat the chronicle as a durable family keepsake, not a general social feed.

For the original concept and early ideas, see
[`INITIAL_IDEA.md`](INITIAL_IDEA.md).
For current frontend implementation notes, see [`FRONTEND.md`](FRONTEND.md).
