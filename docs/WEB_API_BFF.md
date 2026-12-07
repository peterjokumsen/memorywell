# Web API (BFF)

The web backend-for-frontend is the Python Azure Functions app in
`bffs/web-bff`. Its function registrations are in `function_app.py`; generic
CRUD behavior is in `crud.py`.

## Entities and endpoints

The BFF registers collection and item routes for:

`households`, `chronicles`, `contributors`, `invites`, `prompts`, `memories`,
`transcripts`, `flags`, and `aliasHistory`.

With the default Functions `/api` route prefix, each entity supports:

- `GET /api/{entity}` — list, with optional `householdId`, `chronicleId`,
  `contributorId`, and `includeDeleted` query filters
- `GET /api/{entity}/{id}` — read an item
- `POST /api/{entity}` — create
- `PUT /api/{entity}/{id}` — replace
- `PATCH /api/{entity}/{id}` — partial update
- `DELETE /api/{entity}/{id}` — soft delete

`OPTIONS` is supported for CORS. Deleted records are excluded unless
`includeDeleted=true`. The implementation uses Cosmos DB through
`bffs/web-bff/cosmos.py`.

## OpenAPI and generated types

- The BFF serves its spec at `GET /api/openapi.json`.
- `cd libs/api-types && npm run generate` generates
  `libs/api-types/src/generated.ts` from the running BFF on port `7071`.
- The React app also has a generated client type file:
  `cd apps/web && npm run generate:api-types` reads
  `apps/web/src/api/openapi.json` and writes
  `apps/web/src/api/types.generated.ts`.

Do not edit generated files by hand.

## Local development

- Start the BFF: `pnpm dev:bff` (Functions host on port `7071`).
- Start the web/SWA proxy after the BFF is responding:
  `pnpm dev:web`.
- Start Cosmos emulator, Azurite, BFF, and web together:
  `pnpm dev:all`.

## Current access behavior

The Functions app is configured for anonymous HTTP access, and generic CRUD
responses allow `Access-Control-Allow-Origin: *`. Do not mistake this for an
authorization boundary; authenticated, production access controls remain a
separate requirement.
