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

### Public landing

Signed-out visitors see a warm, responsive family-keepsake hero with an original
inline scrapbook illustration, a concise how-it-works explanation and an
accurate privacy/role summary. Sign in with Microsoft is the single primary
action and an obvious invitation path opens the invite-claim journey. No real
family data appears publicly, and the landing adapts to narrow screens, tablet,
desktop and light/dark themes.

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

### Join by invitation

The invitation claim screen explains that joining a Circle of Care gives a
relative a place to add memories and see family moments, with accessible
guidance for obtaining the one-time code and choosing a display alias. Claim
responses produce actionable messages for invalid, expired/revoked, already
claimed/conflicting, rate-limited, unauthorized and session-expired cases; the
invite code is never written to logs, URLs, browser storage or screenshots
after claiming. After claim, access is confirmed only when the refreshed
server session contains the exact claimed household membership, and retry only
refreshes the session without replaying the consumed code.

### Contribute a memory

A contributor can add text, a photo, or a voice note. The flow makes it easy to
share a moment without requiring a long-form story. A contributor may use a
per-chronicle display alias, such as “Granny” or “Gaga.”

The owner supplies a canonical name and relationship context when inviting a
contributor. The contributor chooses the display alias used for their
chronicle-specific contributions. Memories may be submitted as text, photos, or
voice notes; optional transcripts are explicit records rather than automatic AI
transcription. Contributors who want writing help can connect their own AI
tool through "Connect AI" (delegated API/MCP access); MemoryWell does not run an
internal chat or prompt scheduler.

### Capture a memory

Capture opens on a single-column writing surface: the active child's
chronicle and the contributor's current alias are shown as context chips,
the memory text is the primary field, and an optional starting idea can fill
an empty editor. Tags and the privacy toggle (private hides from Observers and
other contributors, while Owners can still see it for care) live in optional
details. Display alias lives in accessible contributor preferences and is not
altered by saving a memory.

Validation is field-specific, double submits are blocked while saving, failures
keep the text and alias for retry, and a confirmed save clears only the memory
field's dirty/touched state while preserving the alias, preferences and
context. Unfinished drafts are stored only in tab-scoped `sessionStorage`
keyed by authenticated identity, household and chronicle, restored when you
return, and cleared after a confirmed save, sign-out, revocation or session
loss.

There is no internal prompt cadence or AI chat. Contributors write directly on
the capture surface or use their own external AI tool through the explicitly
consented "Connect AI" integration, then review and save the resulting memory
themselves.

### Review and curate

Owners have a review queue for memories that need attention. They can review
the reason, then approve, edit, hide, or dismiss the item as appropriate.
Queue actions are pessimistic: the card and its pending status remain visible
with a busy state until the server confirms the change, then the card is
removed. If a request fails, the exact prior queue state is restored and a
friendly error is announced, allowing a safe retry without optimistic state.
Review cards lead with the contributor, a human-language reason and the pending
state. Flags come from explicit human reports or alias conflicts; legacy flags
may still show candidate context when present, otherwise an explicit "match
details unavailable" panel explains that no match is assumed. Approve (keep),
Edit reason, Dismiss flag and Hide memory have distinct labels and a short
consequence guide. Hide and dismiss are confirmed with different
consequences and styling: Hide memory is destructive and removes the memory
from family views, while Dismiss flag only closes the flag and leaves the
memory visible. Alias changes
requested by a contributor are validated and either applied atomically or
presented for owner review; rejecting an alias request confirms the
contributor keeps their current alias.

### Connect AI integrations

"Connect AI" (`apps/web-integrations`) explains that MemoryWell does not run AI
and lets a contributor review integration status, create an explicit
chronicle-scoped grant for contributor scopes (`memory.read`, `memory.write`,
`media.read`, `media.write`, `transcript.write`) and revoke it immediately.
The UI shows no provider API keys and never requests admin/delete scopes.
External harnesses connect through `/api/v1` or `/api/mcp` with Entra External
ID delegated tokens; mutations require explicit confirmation. UI states cover
ready, active integration, loading/error and light/dark themes.

### Revisit the chronicle

The archive is a chronological, memory-first timeline titled with the child's
name ("Mila's Story"). Memories are grouped by readable month/year, milestones
carry labelled text and a non-color marker, and only authorized media indicators
are rendered until real playback/retrieval is supported. Search filters by
text, alias, tags or milestone; accessible selects filter by contributor, month,
milestone and supported memory type with a result count and a clear reset.
Contributors see only their own permitted memories, observers see non-private
memories, and switching chronicles or households clears stale results. The
child's future experience remains a read-only archive unlocked at a milestone.

### Family dashboard

The household dashboard is a warm, scrapbook-style "Your Family" hub:
personal chronicle cards show an authorized cover image or initials fallback,
name, age, memory count, localized last activity and a single Timeline action,
and balance gracefully for one or multiple chronicles. Recent household moments
sit below with memory content first, a readable date and an authorized child
context label ("For Mila") resolved from the household's chronicles; missing
context is never inferred. Chronicle counts describe each child's archive while
recent moments describe household-scoped activity, and empty/error states
explain that distinction.

Capture Memory remains the primary action where the role and available data
allow it; household/chronicle creation and review stay discoverable for Owners,
and contributors can reach "Connect AI" from navigation/contributor integration
management instead of repeated card actions. Owners change memory visibility through an accessible
contextual "Memory actions" menu with explicit Shared/Private wording and a
reversible action; Observers remain read-only and privacy filtering is unchanged.

### Administration

Administration is organized into responsive, keyboard-accessible tabs for
Households, Chronicles, Contributors and Invitations, with the active household
selector kept in the page header. Rows show contributor/household initials,
readable relationship, role and invitation status labels with
localized expiry dates. Create and edit actions remain available per section
for Owners only. Revoking a pending invitation uses a distinct destructive
action and confirmation dialog; canceling leaves the invitation untouched.

## Experience principles

- Keep invitations and contribution flows approachable for non-technical
  relatives.
- Preserve the contributor's voice and context; optional external AI help is
  contributor-controlled, never pressure or an internal dependency.
- Make ownership, access scope, aliases, and review decisions understandable.
- Treat the chronicle as a durable family keepsake, not a general social feed.

### First-run and ongoing onboarding

Onboarding is server-authoritative and role-aware:

- Designated initial Owners (validated `setup_required` session with the
  one-time setup capability) see a guided household setup with ordered steps,
  a single household-name form and a clear explanation of what comes next.
  They cannot open navigation until setup succeeds.
- Authentication uses Entra External ID browser OIDC/PKCE sign-in; signed-in
  accounts without a household see the awaiting-invitation guidance, where to
  get an invite code, a link to claim an invitation and a sign-out option. They
  never receive household-creation actions.
- Session lookup failures show a distinct retryable state with retry-session
  and sign-in-again options rather than an empty or unauthorized state.
- A signed-in dashboard with no returned household is a separate empty state
  with permitted invite-claim and refresh-session actions, never a technical
  "retry your session" instruction or inline household creation.

`mw-journey-steps` provides the shared accessible ordered-step guidance used by
onboarding, invitations and other first-run journeys.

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
  stay limited to permitted roles (Capture Memory requires contribution
  access; household/chronicle creation and review require an Owner).

For the original concept and early ideas, see
[`INITIAL_IDEA.md`](INITIAL_IDEA.md).
For current frontend implementation notes, see [`FRONTEND.md`](FRONTEND.md).
