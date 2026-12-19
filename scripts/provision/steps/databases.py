"""Database resources (Key Vault, Cosmos DB, PostgreSQL)."""

from __future__ import annotations

import os

from _common import (
    BASE_NAME,
    COSMOS_ACCOUNT_NAME,
    COSMOS_DATABASE,
    ENVIRONMENT,
    LOCATION,
    RG_NAME,
    ROOT,
    VAULT_NAME,
    deployment_name,
)
from _log import step

from .. import azure_helpers, runner, state
from ..context import RunContext
from ..state import ProvisionOutputs


def _parameters(data: ProvisionOutputs) -> list[str]:
    foundation = data.get("foundation") or {}
    fid = foundation.get("identityPrincipalId", "")
    client_ip = os.environ.get("CLIENT_IP") or azure_helpers._curl_client_ip()
    return [
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"keyVaultName={VAULT_NAME}",
        f"cosmosAccountName={COSMOS_ACCOUNT_NAME}",
        f"cosmosDatabase={COSMOS_DATABASE}",
        f"postgresKeyName={os.environ.get('POSTGRES_KEY_NAME', 'postgres')}",
        f"postgresClientIp={client_ip}",
        f"postgresAdministratorPassword={os.environ.get('POSTGRES_ADMIN_PASSWORD', '')}",
        f"developerPrincipalObjectId={os.environ.get('DEVELOPER_OBJECT_ID', '')}",
        f"identityPrincipalIds=['{fid}']",
    ]


def _output_mapping(parts: list[str]) -> dict:
    kv, ce, cd, ps = parts[:4]
    return {
        "databases": {
            "keyVaultUri": kv,
            "cosmosAccountEndpoint": ce,
            "cosmosDatabaseName": cd,
            "postgresServerName": ps,
        }
    }


def provision_databases(
    action: str, ignore_cache: bool = False, *, ctx: RunContext | None = None
) -> int:
    ctx = state._context(ctx, ignore_cache=ignore_cache)
    spec = runner.DeploymentStep(
        unit="env:databases",
        command="provision-databases",
        bicep_file=ROOT / "infra" / "databases.bicep",
        fingerprint_files=(ROOT / "infra" / "databases.bicep",),
        dep_name=lambda: f"{deployment_name()}-databases",
        parameters=_parameters,
        success_message="Databases provisioned.",
        what_if_message="Databases what-if completed.",
        query=(
            "[properties.outputs.keyVaultUri.value, "
            "properties.outputs.cosmosAccountEndpoint.value, "
            "properties.outputs.cosmosDatabaseName.value, "
            "properties.outputs.postgresServerName.value]"
        ),
        expected_fields=4,
        required_outputs=("foundation.identityPrincipalId",),
        output_mapping=_output_mapping,
        announce=lambda: step("Provisioning databases..."),
    )
    return runner.run_step(spec, action, ctx=ctx)
