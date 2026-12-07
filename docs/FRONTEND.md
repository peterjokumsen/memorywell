# Frontend

## Primary React app

`apps/web` is the primary React 19 + Vite web application. It contains the
contribution, timeline, and owner-review surfaces described in
[`UX.md`](UX.md). It uses the web BFF API; see [`WEB_API_BFF.md`](WEB_API_BFF.md)
for routes and local proxy setup.

Run commands from `apps/web`:

- `npm run dev` — Vite development server
- `npm test` — Vitest suite
- `npm run lint` — oxlint
- `npm run build` — TypeScript build and Vite production build

## Angular transition app

`apps/web-angular` is a secondary Angular 22 application maintained during the
frontend transition. Its package scripts provide `npm test` and
`npm run build`. It currently has no dedicated CI job; see the coverage note in
[`TESTING.md`](TESTING.md).

## Deployment

`infra/containerapp.bicep` defines the Static Web App alongside the Container
Apps environment. `scripts/publish-web.sh` builds `apps/web`, deploys the
frontend to Static Web Apps, and links the deployed BFF as its API backend.
These templates describe deployment configuration; check Azure state to
confirm what is deployed in a particular environment.
