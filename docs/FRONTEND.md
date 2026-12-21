# Frontend

## Angular 22 Micro-Frontend Architecture

The web frontend is an Angular 22 micro-frontend architecture using
**Native Federation** (`@angular-architects/native-federation`) with Angular's
esbuild application builder and runtime `federation.manifest.json`.

### Host & Remotes

- **`apps/web-shell`** _(Host, port 4200)_ — App frame, responsive role-aware
  navigation (desktop sidebar, tablet rail, mobile bottom bar with overflow
  menu), current chronicle context, grouped account/theme controls, `LandingPage`,
  Easy Auth session bootstrap, runtime manifest loader, lazy remote routing, a
  locked Recipient view, and remote error boundaries. Navigation and route guards
  enforce Owner, Full Contributor, Observer, and locked Recipient permissions;
  direct-route authorization is applied in `@memorywell/web-lib-auth`.
- **`apps/web-dashboard`** _(Remote, port 4201)_ — Household & chronicle overview.
- **`apps/web-timeline`** _(Remote, port 4202)_ — Chronicle timeline & filters.
- **`apps/web-capture`** _(Remote, port 4203)_ — Memory capture & alias/cadence picker.
- **`apps/web-chat`** _(Remote, port 4204)_ — Prompter chat UI.
- **`apps/web-review`** _(Remote, port 4205)_ — Owner & Guardian review queue.
- **`apps/web-admin`** _(Remote, port 4206)_ — Circle management & administration.
- **`apps/web-admin-invite-claim`** _(Remote, port 4207)_ — Invite claim flow.

### Shared Libraries

- **Framework-agnostic (Angular web + future React Native mobile):**
  - `libs/ts-lib-api-types` (`@memorywell/ts-lib-api-types`) — OpenAPI-generated types.
  - `libs/ts-lib-domain` (`@memorywell/ts-lib-domain`) — Domain models, permissions, cadence/alias helpers.
  - `libs/ts-lib-api-client` (`@memorywell/ts-lib-api-client`) — Typed `fetch`-based BFF client.
- **Angular-only:**
  - `libs/web-lib-auth` (`@memorywell/web-lib-auth`) — Signals-based singleton auth & session context. Roles are mapped from the Easy Auth / Static Web App principal (`userRoles` or role claims); an unauthenticated session never defaults to Owner and the dev identity button is only available in development builds.
  - `libs/web-lib-ui` (`@memorywell/web-lib-ui`) — Angular Material + SCSS theme tokens and UI primitives.

### Commands

- Serve host + all remotes: `pnpm dev:web`
- Build all web apps: `pnpm build:web`
- Test all web libs & apps: `pnpm test:web`

## Mobile (Planned)

Mobile will use **React Native** in a later phase, consuming `@memorywell/ts-lib-api-types`,
`@memorywell/ts-lib-domain`, and `@memorywell/ts-lib-api-client`.

## Deployment

`./tools/shims/memwell publish web` deploys `web-shell` to Azure Static Web Apps (preserving
Easy Auth and `/api/*` BFF linking) and uploads each remote independently to
Azure Blob Storage (`$web/remotes/<app>`). Set `PUBLISH_APPS` to deploy a subset.
