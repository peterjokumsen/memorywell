# Hosting & Cost (Phase 9)

## Goal

Reduce idle hosting cost while keeping the application available; some compute
may scale to zero.

## Changes

- Web on Azure Static Web Apps (free tier) — replaces App Service.
- Drop Redis in prod (remove redis module usage / conditional).
- Scale-to-zero Container App API (min replicas 0).
- Functions on Flex Consumption (no always-ready).
- Log Analytics daily cap.
- Cheapest OpenAI model in params.
- Budget alert module.

## Cost and safety guardrails

- Cost strategy favors Cosmos DB serverless, scale-to-zero compute, Functions
  Flex Consumption without always-ready instances, and a Log Analytics daily
  cap. Phase 9 also targets removing Redis from production; check the deployed
  configuration before assuming any of these settings are active.
- The earlier **~$50–90/month while running** figure is a planning estimate,
  not measured or guaranteed current spend. Use Azure cost data and the budget
  alert for current estimates.
- `scripts/teardown.sh` is the teardown path between study sessions; follow
  `INFRASTRUCTURE.md` for its behavior and Key Vault purge options.
- Keep secrets out of the repository. Use ignored local environment files and
  the configured Azure secret-management path for deployed resources.
