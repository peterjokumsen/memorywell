# Nx workspace

The repository is a pnpm workspace. Nx discovers the JavaScript/TypeScript
projects; Python services and infrastructure scripts are maintained alongside
them but are not Nx projects.

## Nx projects

The current project list is:

- `web` — React 19 + Vite application in `apps/web`
- `web-angular` — Angular 22 application in `apps/web-angular`
- `@memorywell/api-types` — generated TypeScript API types in `libs/api-types`

Use `pnpm nx show projects` to inspect the project list and
`pnpm nx show project <name>` to inspect a project's configured targets.
Available targets differ by project; do not assume every project has build,
test, and lint targets.

## Other workspace areas

- `bffs/` — Python Azure Functions backend-for-frontend
- `backends/` — Python FastAPI and Azure Functions services
- `scripts/` — Python utilities and Azure provisioning scripts
- `infra/` — Bicep templates

Package manager and Nx target defaults are configured in the root
`package.json`, `pnpm-workspace.yaml`, and `nx.json`.
