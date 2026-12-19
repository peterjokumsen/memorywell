"""Container app resources (web host and managed environment)."""

from __future__ import annotations

import os

from _common import (
    BASE_NAME,
    ENVIRONMENT,
    LOCATION,
    RG_NAME,
    ROOT,
    deployment_name,
    login_server,
)
from _log import step

from .. import runner, state
from ..context import RunContext
from ..state import ProvisionOutputs


def _parameters(data: ProvisionOutputs) -> list[str]:
    foundation = data.get("foundation") or {}
    databases = data.get("databases") or {}
    image = os.environ.get("IMAGE", "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest")
    return [
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"acrLoginServer={login_server()}",
        f"identityId={foundation.get('identityId', '')}",
        f"monitorCustomerId={foundation.get('monitorCustomerId', '')}",
        f"monitorWorkspaceId={foundation.get('monitorWorkspaceId', '')}",
        f"monitorApiVersion={foundation.get('monitorApiVersion', '')}",
        f"appInsightsConnectionString={foundation.get('appInsightsConnectionString', '')}",
        f"cosmosDatabase={databases.get('cosmosDatabaseName', '')}",
        f"cosmosEndpoint={databases.get('cosmosAccountEndpoint', '')}",
        f"keyVaultUri={databases.get('keyVaultUri', '')}",
        f"postgresConnKey={os.environ.get('POSTGRES_KEY_NAME', 'postgres')}",
        f"containerImage={image}",
    ]


def _output_mapping(parts: list[str]) -> dict:
    app, fqdn, web, me = parts[:4]
    return {
        "containerapp": {
            "appName": app,
            "fqdn": fqdn,
            "webAppUrl": web,
            "managedEnvironmentId": me,
        }
    }


def provision_containerapp(
    action: str, ignore_cache: bool = False, *, ctx: RunContext | None = None
) -> int:
    ctx = state._context(ctx, ignore_cache=ignore_cache)
    spec = runner.DeploymentStep(
        unit="env:containerapp",
        command="provision-containerapp",
        bicep_file=ROOT / "infra" / "containerapp.bicep",
        fingerprint_files=(ROOT / "infra" / "containerapp.bicep",),
        dep_name=lambda: f"{deployment_name()}-containerapp",
        parameters=_parameters,
        success_message="Container app provisioned.",
        what_if_message="Container app what-if completed.",
        query=(
            "[properties.outputs.appName.value, "
            "properties.outputs.fqdn.value, "
            "properties.outputs.webAppUrl.value, "
            "properties.outputs.managedEnvironmentId.value]"
        ),
        expected_fields=4,
        required_outputs=(
            "foundation.identityId",
            "foundation.monitorCustomerId",
            "foundation.monitorWorkspaceId",
            "foundation.monitorApiVersion",
            "foundation.appInsightsConnectionString",
            "databases.keyVaultUri",
            "databases.cosmosAccountEndpoint",
            "databases.cosmosDatabaseName",
        ),
        output_mapping=_output_mapping,
        announce=lambda: step("Provisioning containerapp..."),
    )
    return runner.run_step(spec, action, ctx=ctx)
