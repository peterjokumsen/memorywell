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


def _parameters(data: dict) -> list[str]:
    fid = state._jq(data, "foundation", "identityId")
    fcl = state._jq(data, "foundation", "identityClientId")
    stor = state._jq(data, "foundation", "storageAccountName")
    depc = state._jq(data, "foundation", "deploymentContainerName")
    bffdep = state._jq(data, "foundation", "bffDeploymentContainerName")
    aics = state._jq(data, "foundation", "appInsightsConnectionString")
    ce = state._jq(data, "databases", "cosmosAccountEndpoint")
    cdb = state._jq(data, "databases", "cosmosDatabaseName")
    return [
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"storageAccountName={stor}",
        f"deploymentContainerName={depc}",
        f"bffDeploymentContainerName={bffdep}",
        f"cosmosAccountEndpoint={ce}",
        f"cosmosDatabase={cdb}",
        f"identityId={fid}",
        f"identityClientId={fcl}",
        f"appInsightsConnectionString={aics}",
    ]


def _store_outputs(parts: list[str]) -> int | None:
    fan, faf, flu, sbn, bfan, bfaf = parts[:6]
    data = state._load_outputs()
    data["functions"] = {
        "functionAppName": fan,
        "functionAppFqdn": faf,
        "functionLogUrl": flu,
        "serviceBusNamespaceName": sbn,
    }
    data["bff"] = {
        "functionAppName": bfan,
        "functionAppFqdn": bfaf,
    }
    state._save_outputs(data)
    return None


def provision_functions(action: str, ignore_cache: bool = False) -> int:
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
        store_outputs=_store_outputs,
        announce=lambda: step("Provisioning functions..."),
    )
    return runner.run_step(spec, action, ignore_cache=ignore_cache)
