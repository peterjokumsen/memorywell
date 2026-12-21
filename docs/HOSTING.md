# Hosting & Cost (Phase 9)

## Goal

Reduce idle hosting cost while keeping the application available; some compute
may scale to zero.

## Hosting configuration

- `infra/containerapp.bicep` defines the Static Web App and Container App. The
  Container App scales from zero to one replica.
- `infra/functions.bicep` deploys Functions on Flex Consumption.
- The Log Analytics workspace has a 1 GB daily ingestion quota.
- Cosmos DB defaults to **serverless**; `COSMOS_MODE=provisioned` with optional
  `COSMOS_FREE_TIER=true` / `COSMOS_SHARED_THROUGHPUT` (>= 400 RU/s) is
  parameterized for eligible deployments. See
  [ADR 0001](adr/0001-cosmos-hosting-mode.md) for eligibility checks, expected
  vs observed cost assumptions, benchmark thresholds and migration/rollback
  requirements.
- PostgreSQL remains the default vector mirror for now: #238 evaluation found
  local scoped-vector tests but requires live Cosmos/PostgreSQL benchmark and
  #88 restore evidence before any cutover; see
  [ADR 0004](adr/0004-cosmos-only-persistence.md).
- The current Bicep deployment does not define Redis. The Phase 2 roadmap's
  Redis entry was not implemented in the current templates.
- Budget-related modules exist, but verify whether the active deployment entry
  point invokes them before assuming an alert is deployed.

The templates describe configuration, not the live state of every Azure
environment. `./tools/shims/memwell publish web` deploys the frontend to Static Web Apps;
`./tools/shims/memwell provision env` applies the environment Bicep templates.

## Cost and safety guardrails

- Cost strategy favors Cosmos DB serverless, scale-to-zero compute, Functions
  Flex Consumption without always-ready instances, and a Log Analytics daily
  cap. Redis is not part of the current Bicep deployment.
- Cosmos mode expected costs (planning assumptions only; verify current
  regional pricing) are recorded in
  [ADR 0001](adr/0001-cosmos-hosting-mode.md): serverless per-RU/storage vs
  provisioned 400 RU/s fixed charge vs eligible provisioned free tier.
  Observed costs remain pending #239 capture; never present expected numbers
  as observed.
- The earlier **~$50–90/month while running** figure is a planning estimate,
  not measured or guaranteed current spend. Use Azure cost data and the budget
  alert for current estimates.
- `./tools/shims/memwell teardown` is the teardown path between study sessions; follow
  `INFRASTRUCTURE.md` for its behavior and Key Vault purge options.
- Keep secrets out of the repository. Use ignored local environment files and
  the configured Azure secret-management path for deployed resources.
- Configure explicit CORS origins with `CORS_ALLOWED_ORIGINS` (for example the
  Static Web App URL). The API and BFF reject or omit wildcard/any-origin CORS
  policies.
- ACR is optional (`deployAcr` param, default `true`) and teardownable via
  `teardown --shared`; idle cost target is $0 when removed.
- Budget notifications are wired via `infra/modules/budget.bicep` with
  configurable `budgetAmount` and `budgetContactEmails`.
- Key Vault and Storage now deny public network access by default (Azure
  services bypass), restricting public ingress.
- Interactive developer Key Vault grants apply only in dev environments.
- Use `./tools/shims/memwell cost` for month-to-date cost visibility.
