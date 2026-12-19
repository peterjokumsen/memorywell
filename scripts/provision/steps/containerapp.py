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


def _parameters(data: dict) -> list[str]:
    fid = state._jq(data, "foundation", "identityId")
    mc = state._jq(data, "foundation", "monitorCustomerId")
    mw = state._jq(data, "foundation", "monitorWorkspaceId")
    ma = state._jq(data, "foundation", "monitorApiVersion")
    aics = state._jq(data, "foundation", "appInsightsConnectionString")
    kv = state._jq(data, "databases", "keyVaultUri")
    ce = state._jq(data, "databases", "cosmosAccountEndpoint")
    cdb = state._jq(data, "databases", "cosmosDatabaseName")
    image = os.environ.get("IMAGE", "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest")
    return [
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"acrLoginServer={login_server()}",
        f"identityId={fid}",
        f"monitorCustomerId={mc}",
        f"monitorWorkspaceId={mw}",
        f"monitorApiVersion={ma}",
        f"appInsightsConnectionString={aics}",
        f"cosmosDatabase={cdb}",
        f"cosmosEndpoint={ce}",
        f"keyVaultUri={kv}",
        f"postgresConnKey={os.environ.get('POSTGRES_KEY_NAME', 'postgres')}",
        f"containerImage={image}",
    ]


def _store_outputs(parts: list[str]) -> int | None:
    app, fqdn, web, me = parts[:4]
    data = state._load_outputs()
    data["containerapp"] = {
        "appName": app,
        "fqdn": fqdn,
        "webAppUrl": web,
        "managedEnvironmentId": me,
    }
    state._save_outputs(data)
    return None


def provision_containerapp(action: str, ignore_cache: bool = False) -> int:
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
        store_outputs=_store_outputs,
        announce=lambda: step("Provisioning containerapp..."),
    )
    return runner.run_step(spec, action, ignore_cache=ignore_cache)
