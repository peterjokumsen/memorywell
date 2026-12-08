# Infrastructure and provisioning

Azure resource definitions live in the subscription-scoped Bicep files under
`infra/`. Provisioning behavior is implemented by the scripts in `scripts/`;
check those files for current parameters and ordering.

## Bicep entry points

- `infra/shared.bicep` — shared resource group and Azure Container Registry
- `infra/foundation.bicep` — environment identity, storage, and monitoring
  foundation
- `infra/databases.bicep` — Key Vault, Cosmos DB, and PostgreSQL
- `infra/functions.bicep` — Service Bus, background Functions, and the web BFF
- `infra/eventgrid.bicep` — Event Grid domain and event subscriptions
- `infra/containerapp.bicep` — Container Apps environment/API and Static Web App

Reusable resource definitions are in `infra/modules/`. The deployment scripts
create the environment resource group before deploying templates that declare
it as an existing group.

## Provisioning flow

1. Copy `.env.example` to the ignored `.env` and fill in the required
   subscription, environment, and location values. `scripts/common.sh` owns
   resource naming and loads this file.
2. Run `./scripts/provision-all.sh` for the shared and environment resources.
   The environment-only entry point is `./scripts/provision-env.sh` when the
   shared ACR already exists.
3. Use `--action what-if` to preview Bicep deployments without publishing code
   or container images. Dependent environment templates use
   `.provision-outputs.json`, so a full what-if cascade requires outputs from a
   previous successful foundation deployment. `--bicep-only` applies Bicep but
   skips code/image publication.
4. `scripts/provision-env.sh` writes deployment outputs to the ignored
   `.provision-outputs.json`; subsequent publish scripts consume those outputs.

`scripts/provision-env.sh` provisions the foundation, databases, Functions/BFF,
Event Grid, and Container Apps/SWA layers, and publishes the Functions, BFF, and
web projects on a normal create run. `scripts/provision-all.sh` first provisions
the shared ACR, builds the manifest-declared API image with a unique tag, and
passes that image to the environment deployment. When running `provision-env.sh`
directly, set `IMAGE` to a previously published image to avoid the template's
sample-image default. Deployment modes are `all`, `container-apps`, and
`databases`; the container-apps mode expects existing database outputs.

The background Functions app and BFF run on the .NET 10 isolated worker.
Their Flex Consumption runtime is declared as `dotnet-isolated` in the
corresponding Bicep modules; `scripts/publish-functions.sh` and
`scripts/publish-bff.sh` publish the matching .NET projects.

## Validation and teardown

- Validate all Bicep and parameter files with `./scripts/validate-bicep.sh`.
- `./scripts/teardown.sh` deletes the environment resource group; the shared
  group is retained unless explicitly requested. Key Vault purge behavior is
  documented in the script and [`CI_TEARDOWN.md`](CI_TEARDOWN.md).
- The scheduled GitHub teardown workflow and its OIDC setup are documented in
  [`CI_TEARDOWN.md`](CI_TEARDOWN.md).

Do not treat a Bicep resource definition as proof that it is deployed in every
environment. See [`HOSTING.md`](HOSTING.md) and live Azure state for deployment
status.
