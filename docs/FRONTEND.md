# Frontend

## Angular 22 Micro-Frontend Architecture

The web frontend is an Angular 22 micro-frontend architecture using
**Native Federation** (`@angular-architects/native-federation`) with Angular's
esbuild application builder and runtime `federation.manifest.json`.

### Host & Remotes

- **`apps/web-shell`** _(Host, port 4200)_ — App frame, responsive role-aware
  navigation (desktop sidebar, tablet rail, equal-width mobile bottom bar with
  overflow menu and safe-area padding), explicit chronicle context with an
  authorized chronicle switcher/no-selection state, compact grouped
  theme/account/sign-out controls, owner-only pending-review badge backed by an
  authorized household flag request, a responsive family-keepsake `LandingPage`
  with original synthetic illustration, how-it-works and privacy guidance, Easy
  Auth session bootstrap, runtime manifest loader, lazy remote routing, a locked
  Recipient view, and human-readable remote error fallbacks with reload/home
  navigation. Navigation and route guards enforce Owner, Full Contributor,
  Observer, and locked Recipient permissions; direct-route authorization is
  applied in `@memorywell/web-lib-auth` and household/role context switches
  remount scoped content.
- **`apps/web-dashboard`** _(Remote, port 4201)_ — Family chronicle hub with a
  responsive chronicle-first grid, recent household moments (content-first with
  readable dates), primary Capture Memory action for contributors, role-gated
  create/review entries, and shared loading/empty/error states.
- **`apps/web-timeline`** _(Remote, port 4202)_ — Chronicle timeline & filters.
- **`apps/web-capture`** _(Remote, port 4203)_ — Memory capture & alias picker (no cadence/AI controls).
- **`apps/web-integrations`** _(Remote, port 4204)_ — "Connect AI" delegated integration/consent management.
- **`apps/web-review`** _(Remote, port 4205)_ — Owner & human review queue.
- **`apps/web-admin`** _(Remote, port 4206)_ — Circle management & administration.
- **`apps/web-admin-invite-claim`** _(Remote, port 4207)_ — Invite claim flow.

### Shared Libraries

- **Framework-agnostic (Angular web + future React Native mobile):**
  - `libs/ts-lib-api-types` (`@memorywell/ts-lib-api-types`) — OpenAPI-generated types.
  - `libs/ts-lib-domain` (`@memorywell/ts-lib-domain`) — Domain models, permissions and alias helpers.
  - `libs/ts-lib-api-client` (`@memorywell/ts-lib-api-client`) — Typed `fetch`-based BFF client with configurable runtime API base URL for direct bearer-auth calls.
- **Angular-only:**
  - `libs/web-lib-auth` (`@memorywell/web-lib-auth`) — Signals-based singleton auth & session context. It requires browser OIDC runtime configuration (`/memorywell-config.js`, generated per environment at publish) for Authorization Code + PKCE login, safe return-path redirect, provider end-session logout and direct bearer calls to the configured API origin; there is no SWA `/.auth` fallback or linked `/api` assumption. `AuthService.loadSession` consumes the BFF `GET /api/session` contract (status, user display identity, per-household memberships, setup capability) and never derives roles from `/.auth/me` claims or client overrides. Refreshes fail closed: the old principal, memberships and household context clear as loading starts, roles resolve only in the `ready` state, sequenced responses ignore stale/out-of-order results, and sign-out invalidates in-flight loads. The active household membership determines `currentRole`; household switches reset chronicle state and stale selections clear on refresh. Signed-out, unassigned, setup-required, locked-recipient and session-error states are distinct. The web-shell `mw-session-gate` renders minimal onboarding for unassigned/setup-required/error sessions and fail-closed loading/checking states for protected routes; initial-owner setup collects only the household name and refreshes the session. The shell re-evaluates already-mounted protected routes whenever validated session/role or household context changes: loading, sign-out or downgrade removes protected outlet content immediately, redirects unauthorized admin/review routes to dashboard, and remounts route content on context changes so stale in-flight data cannot reappear, while preserving public landing/invite and locked-recipient flows. Invite claim refreshes the session and requires the exact claimed household membership before selecting the household and continuing to the dashboard; if the refresh fails or the membership is not yet present, the public invite route stays mounted with minimal claimant-scoped pending confirmation state (no raw invite token) and offers a session-only retry without replaying the invite, clearing on success or account change. E2E/unit fixtures use mocked `/api/session` membership responses.
  - `libs/web-lib-ui` (`@memorywell/web-lib-ui`) — Angular Material + SCSS theme tokens and UI primitives. Memory cards resolve private `/api/media/...` photos/audio through the shared authenticated API client into cached `blob:` object URLs (no tokens in URLs); sign-out and identity switches revoke object URLs, and media fetches fail closed. Integration management exposes verified client bindings, scope/expiry/revocation state and never edits security identifiers or displays tokens.

## Family-keepsake design system

`libs/web-lib-ui` is the single source of truth for the app shell and all
remotes. Its Sass entry point is `src/styles/_theme.scss`; every host and remote
`styles.scss` consumes it with `@use '../../../libs/web-lib-ui/src/styles/theme';`
and must not define a competing theme or global palette.

### Approved palette

| Token                                | Light     | Dark      | Role                                 |
| ------------------------------------ | --------- | --------- | ------------------------------------ |
| `--mw-parchment` / `--mw-bg`         | `#F7F4ED` | `#121413` | Page background                      |
| `--mw-surface`                       | `#FFFDF8` | `#1C1F1D` | Cards and raised panels              |
| `--mw-forest` / `--mw-primary`       | `#315B46` | `#9CC7A9` | Primary actions, links, brand        |
| `--mw-sage` / `--mw-surface-variant` | `#DDE7D9` | `#27322B` | Selected and secondary surfaces      |
| `--mw-terracotta` / `--mw-accent`    | `#BC795F` | `#D99A7F` | Warm accent and milestone highlights |
| `--mw-charcoal` / `--mw-text`        | `#292F2B` | `#EEF1EC` | Primary text                         |
| `--mw-text-muted`                    | `#59625B` | `#B8C1B8` | Supporting copy                      |

Text and interactive foreground/background pairs meet WCAG AA (4.5:1 for
normal text): charcoal on parchment is 12.45:1, white on forest is 7.73:1, and
the muted text tokens are 5.75:1 (light) and 10.01:1 (dark) on their page
backgrounds. Terracotta is a surface accent; its foreground token
`--mw-on-accent` is `#1C231F` in light mode and `#24150F` in dark mode so
initials and labels remain AA-compliant.

### Typography

- Display and headings: `--mw-font-display` — Georgia with old-style serif
  fallbacks.
- Body and controls: `--mw-font-body` — self-hosted variable Roboto
  (`@fontsource-variable/roboto/wght.css`, latin WOFF2 subset) imported by the
  shared global theme and applied to Angular Material and every shell/remote
  app, with Roboto, system UI and sans-serif fallbacks. No Google Fonts CDN
  links are used. The font licence is preserved at
  `apps/web-shell/public/roboto-OFL-1.1.txt` and published as
  `/roboto-OFL-1.1.txt`.
- Type scale: `--mw-font-size-xs` (0.75rem) through `--mw-font-size-3xl`
  (2.25rem); line heights `--mw-line-height-tight` (1.2),
  `--mw-line-height-normal` (1.5) and `--mw-line-height-relaxed` (1.65).
- Minimum body size is 0.875rem for supporting copy and 1rem for primary copy.
  Layouts use relative units and wrap instead of clipping so text remains
  legible at 200% zoom.

### Semantic tokens

- **Spacing:** `--mw-space-1` (0.25rem) through `--mw-space-12` (3rem).
- **Surfaces and borders:** `--mw-bg`, `--mw-surface`, `--mw-surface-variant`,
  `--mw-surface-selected`, `--mw-border`, `--mw-border-strong`.
- **Shape:** `--mw-radius-xs` (4px), `--mw-radius-sm` (8px),
  `--mw-radius-md` (12px), `--mw-radius-card` (16px), `--mw-radius-lg` (24px)
  and `--mw-radius-pill` (999px).
- **Elevation:** `--mw-elevation-0` through `--mw-elevation-3`.
- **Actions and state:** `--mw-action-height-sm` (2.25rem),
  `--mw-action-height-md` and `--mw-touch-target` (2.75rem / 44px),
  `--mw-action-radius`, plus `--mw-primary`, `--mw-primary-hover`,
  `--mw-primary-soft`, `--mw-on-primary`, `--mw-accent`,
  `--mw-accent-strong`, `--mw-focus-ring`, `--mw-link`, `--mw-milestone`,
  `--mw-success`/`--mw-success-bg`, `--mw-warning`/`--mw-warning-bg`,
  `--mw-error`/`--mw-error-bg` and `--mw-info`/`--mw-info-bg`.
- **Responsive breakpoints:** `--mw-breakpoint-sm` (640px),
  `--mw-breakpoint-md` (768px), `--mw-breakpoint-lg` (1024px) and
  `--mw-breakpoint-xl` (1280px). Component media queries use the matching
  pixel values because CSS custom properties cannot be read inside media
  queries.
- **Motion:** `--mw-motion-fast` (150ms), `--mw-motion-base` (200ms),
  `--mw-motion-easing` and `prefers-reduced-motion` handling in the global
  theme.

The global theme also applies visible `:focus-visible` outlines using
`--mw-focus-ring` and `box-sizing: border-box` for consistent focus and layout.
Angular Material's `--mat-sys-*` color roles are bridged to the semantic tokens
so `mat-button`, `mat-card` and form fields share the same palette. Borders use
`--mw-border` (at least 3:1 on light and dark surfaces) for non-text UI
boundaries.

### Memory visibility and privacy

- The API and BFF enforce visibility server-side: Full Contributors see only
  their own contributions, Observers see non-private memories, and Owners see
  all memories except entries marked private by another Owner/Admin.
- Owners can mark or unmark a memory as private from the dashboard recent
  activity feed and timeline; the shared `mw-memory-card` exposes the
  owner-only action and a `Private` status badge.
- Frontend feeds apply the same role/privacy filter as defense in depth and
  refresh local state after a privacy update.

### Primitives

All primitives are standalone components exported from
`@memorywell/web-lib-ui` and use Angular Material components where suitable
(`mat-card`, buttons, form fields):

- `mw-page-header` — page title, optional subtitle and projected actions.
- `mw-memory-card` — content-first memory card with contributor avatar/byline,
  text, milestone/audio/photo/tag badges, optional child context label and an
  optional contextual owner privacy menu preserving explicit visibility state.
- `mw-chronicle-card` — scrapbook-style chronicle card with authorized cover
  image or initials fallback, name, age, memory count, localized last activity
  and a timeline action.
- `mw-contributor-avatar` — deterministic initials avatar with sm/md/lg sizes.
- `mw-status-badge` — neutral/info/success/warning/error status pill.
- `mw-status-banner` — info/success/error feedback banner (`role="status"` for
  info/success, `role="alert"` for errors).
- `mw-journey-steps` — accessible ordered-step guidance for first-run,
  invitation and onboarding journeys.
- `mw-empty-state` — empty feedback state with projected action buttons and a
  compact variant for admin cards.
- `mw-loading-state` — accessible loading panel (`role="status"`) with a
  reduced-motion-safe indicator.
- `mw-error-state` — accessible error panel (`role="alert"`) with optional
  retry action, never used for legitimate empty data.

Dashboard, timeline, review, admin and remote-unavailable views use these
primitives for contextual load/empty/error behavior with retry and permitted
next actions.

Use these primitives before adding one-off card or badge styles in a remote.

### Commands

- Serve host + all remotes: `pnpm dev:web`
- Build all web apps: `pnpm build:web`
- Test all web libs & apps: `pnpm test:web`

## Mobile (Planned)

Mobile will use **React Native** in a later phase, consuming `@memorywell/ts-lib-api-types`,
`@memorywell/ts-lib-domain`, and `@memorywell/ts-lib-api-client`.

## Deployment

`./tools/shims/memwell publish web` deploys `web-shell` to Azure Static Web Apps
(Free SKU target; no linked backend or platform auth) with generated
environment runtime config and uploads each remote independently to Azure Blob
Storage (`$web/remotes/<app>`). Set `PUBLISH_APPS` to deploy a subset. The
static config serves `/memorywell-config.js` and federation manifests as
no-cache, returns 404 for accidental same-origin `/api/*`, rewrites SPA routes
to `/index.html`, and marks hashed JS/CSS/fonts immutable; there is no service
worker/PWA stale-cache layer in the current build.
