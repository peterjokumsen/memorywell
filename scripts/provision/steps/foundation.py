"""Foundation resources (resource group, identity, storage, monitoring)."""

from __future__ import annotations

import os

from _common import (
    BASE_NAME,
    ENVIRONMENT,
    LOCATION,
    RG_NAME,
    ROOT,
    SHARED_RG_NAME,
    SUBSCRIPTION_ID,
    deployment_name,
    registry_name,
)
from _log import error, info, success

from .. import azure_helpers, runner, state
from ..context import RunContext
from ..state import ProvisionOutputs


def _prepare_resource_group() -> int | None:
    info(f"Checking resource group {RG_NAME} state...")
    rg_state = azure_helpers.resource_group_state(RG_NAME)
    if rg_state != "absent":
        success(f"Resource group {RG_NAME} exists (provisioningState: {rg_state}).")
        if rg_state == "Deleting":
            error(f"RG {RG_NAME} still deleting (managed env teardown slow).")
            error("Wait until it is gone, then retry.")
            return 1
    else:
        info(f"Resource group {RG_NAME} does not exist (expected on first deploy).")

    info(f"Ensuring resource group {RG_NAME} exists...")
    if rg_state == "absent":
        azure_helpers.ensure_resource_group(RG_NAME, LOCATION)

    if ENVIRONMENT == "dev":
        info(f"Granting Key Vault write access in {RG_NAME}...")
        rg_scope = f"/subscriptions/{SUBSCRIPTION_ID}/resourceGroups/{RG_NAME}"
        azure_helpers._grant_kv_write_access(rg_scope)
    else:
        info("Skipping interactive developer Key Vault grant (non-dev environment).")
    return None


def _parameters(_data: ProvisionOutputs) -> list[str]:
    return [
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"sharedResourceGroupName={SHARED_RG_NAME}",
        f"acrName={registry_name()}",
        f"developerPrincipalObjectId={os.environ.get('DEVELOPER_OBJECT_ID', '')}",
    ]


_OUTPUT_QUERY = (
    "[properties.outputs.identityId.value, "
    "properties.outputs.identityClientId.value, "
    "properties.outputs.identityPrincipalId.value, "
    "properties.outputs.storageAccountName.value, "
    "properties.outputs.storageAccountId.value, "
    "properties.outputs.deploymentContainerName.value, "
    "properties.outputs.bffDeploymentContainerName.value, "
    "properties.outputs.dlqContainerName.value, "
    "properties.outputs.monitorCustomerId.value, "
    "properties.outputs.monitorWorkspaceId.value, "
    "properties.outputs.monitorApiVersion.value, "
    "properties.outputs.appInsightsConnectionString.value]"
)

_OUTPUT_KEYS = (
    "identityId",
    "identityClientId",
    "identityPrincipalId",
    "storageAccountName",
    "storageAccountId",
    "deploymentContainerName",
    "bffDeploymentContainerName",
    "dlqContainerName",
    "monitorCustomerId",
    "monitorWorkspaceId",
    "monitorApiVersion",
    "appInsightsConnectionString",
)


def _output_mapping(parts: list[str]) -> dict:
    return {"foundation": dict(zip(_OUTPUT_KEYS, parts[:12], strict=False))}


def provision_foundation(
    action: str, ignore_cache: bool = False, *, ctx: RunContext | None = None
) -> int:
    ctx = state._context(ctx, ignore_cache=ignore_cache)
    spec = runner.DeploymentStep(
        unit="env:foundation",
        command="provision-foundation",
        bicep_file=ROOT / "infra" / "foundation.bicep",
        fingerprint_files=(ROOT / "infra" / "foundation.bicep",),
        dep_name=lambda: f"{deployment_name()}-foundation",
        parameters=_parameters,
        success_message="Foundation provisioned.",
        what_if_message="Foundation what-if completed.",
        query=_OUTPUT_QUERY,
        expected_fields=12,
        output_mapping=_output_mapping,
        before_deploy=lambda _dep, _action: _prepare_resource_group(),
    )
    return runner.run_step(spec, action, ctx=ctx)
