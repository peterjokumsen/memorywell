# Nx workspace

The repository is a pnpm/Nx workspace. Nx discovers the JavaScript/TypeScript
projects and .NET services; Python utility scripts and infrastructure templates
remain alongside them but are not Nx projects.

## Nx projects

The current project list is:

- `web-shell` — Angular 22 Native Federation host in `apps/web-shell`
- `web-dashboard`, `web-timeline`, `web-capture`, `web-chat`, `web-review`, `web-admin`, `web-admin-invite-claim` — Angular 22 remote micro-frontends in `apps/web-*`
- `@memorywell/ts-lib-api-types`, `ts-lib-domain`, `ts-lib-api-client`, `web-lib-auth`, `web-lib-ui` — shared libraries in `libs/`
- `MemoryWell.Api` / `MemoryWell.Api.Tests` — ASP.NET Core API and tests
- `MemoryWell.WebBff` / `MemoryWell.WebBff.Tests` — isolated Functions BFF and tests
- `MemoryWell.Functions` / `MemoryWell.Functions.Tests` — background Functions and tests

The official `@nx/dotnet` plugin discovers `.csproj` files, infers .NET targets,
and maps MSBuild project references into the Nx graph. Use `pnpm nx show
projects` to inspect the project list and `pnpm nx show project <name>` to
inspect a project's configured targets.

Run `pnpm nx run-many -t build test -p "MemoryWell.*"` to build and test the
.NET projects. Available targets differ by project; do not assume every project
has build, test, and lint targets.

## Other workspace areas

- `bffs/` — .NET isolated Azure Functions backend-for-frontend
- `backends/` — ASP.NET Core API and .NET isolated Azure Functions
- `scripts/` — Python utilities and Azure provisioning scripts
- `infra/` — Bicep templates

Package manager and Nx target defaults are configured in the root
`package.json`, `pnpm-workspace.yaml`, and `nx.json`.
