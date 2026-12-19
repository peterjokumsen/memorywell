"""Function app resources (Functions host and web BFF)."""

from __future__ import annotations

from _common import (
    BASE_NAME,
    ENVIRONMENT,
    LOCATION,
    RG_NAME,
    ROOT,
    deployment_name,
)
from _log import step

from .. import runner, state
from ..context import RunContext
from ..state import ProvisionOutputs


def _parameters(data: ProvisionOutputs) -> list[str]:
    foundation = data.get("foundation") or {}
    databases = data.get("databases") or {}
    return [
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"storageAccountName={foundation.get('storageAccountName', '')}",
        f"deploymentContainerName={foundation.get('deploymentContainerName', '')}",
        f"bffDeploymentContainerName={foundation.get('bffDeploymentContainerName', '')}",
        f"cosmosAccountEndpoint={databases.get('cosmosAccountEndpoint', '')}",
        f"cosmosDatabase={databases.get('cosmosDatabaseName', '')}",
        f"identityId={foundation.get('identityId', '')}",
        f"identityClientId={foundation.get('identityClientId', '')}",
        f"appInsightsConnectionString={foundation.get('appInsightsConnectionString', '')}",
    ]


def _output_mapping(parts: list[str]) -> dict:
    fan, faf, flu, sbn, bfan, bfaf = parts[:6]
    return {
        "functions": {
            "functionAppName": fan,
            "functionAppFqdn": faf,
            "functionLogUrl": flu,
            "serviceBusNamespaceName": sbn,
        },
        "bff": {
            "functionAppName": bfan,
            "functionAppFqdn": bfaf,
        },
    }


def provision_functions(
    action: str, ignore_cache: bool = False, *, ctx: RunContext | None = None
) -> int:
    ctx = state._context(ctx, ignore_cache=ignore_cache)
    spec = runner.DeploymentStep(
        unit="env:functions",
        command="provision-functions",
        bicep_file=ROOT / "infra" / "functions.bicep",
        fingerprint_files=(ROOT / "infra" / "functions.bicep",),
        dep_name=lambda: f"{deployment_name()}-functions",
        parameters=_parameters,
        success_message="Functions provisioned.",
        what_if_message="Functions what-if completed.",
        query=(
            "[properties.outputs.functionAppName.value, "
            "properties.outputs.functionAppFqdn.value, "
            "properties.outputs.functionLogUrl.value, "
            "properties.outputs.serviceBusNamespaceName.value, "
            "properties.outputs.bffFunctionAppName.value, "
            "properties.outputs.bffFunctionAppFqdn.value]"
        ),
        expected_fields=6,
        required_outputs=(
            "foundation.identityId",
            "foundation.identityClientId",
            "foundation.storageAccountName",
            "foundation.deploymentContainerName",
            "foundation.bffDeploymentContainerName",
            "foundation.appInsightsConnectionString",
            "databases.cosmosAccountEndpoint",
            "databases.cosmosDatabaseName",
        ),
        output_mapping=_output_mapping,
        announce=lambda: step("Provisioning functions..."),
    )
    return runner.run_step(spec, action, ctx=ctx)
