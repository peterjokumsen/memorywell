"""Event Grid resources (event subscriptions for the Functions host)."""

from __future__ import annotations

from _common import BASE_NAME, ENVIRONMENT, LOCATION, RG_NAME, ROOT, deployment_name
from _log import step

from .. import runner, state
from ..context import RunContext
from ..state import ProvisionOutputs


def _parameters(data: ProvisionOutputs) -> list[str]:
    foundation = data.get("foundation") or {}
    functions = data.get("functions") or {}
    return [
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"storageAccountId={foundation.get('storageAccountId', '')}",
        f"dlqContainerName={foundation.get('dlqContainerName', '')}",
        f"functionLogUrl={functions.get('functionLogUrl', '')}",
        "deployEventSubscriptions=true",
    ]


def provision_eventgrid(
    action: str, ignore_cache: bool = False, *, ctx: RunContext | None = None
) -> int:
    ctx = state._context(ctx, ignore_cache=ignore_cache)
    spec = runner.DeploymentStep(
        unit="env:eventgrid",
        command="provision-eventgrid",
        bicep_file=ROOT / "infra" / "eventgrid.bicep",
        fingerprint_files=(ROOT / "infra" / "eventgrid.bicep",),
        dep_name=lambda: f"{deployment_name()}-eventgrid",
        parameters=_parameters,
        success_message="Event Grid provisioned.",
        what_if_message="Event Grid what-if completed.",
        required_outputs=(
            "foundation.storageAccountId",
            "foundation.dlqContainerName",
            "functions.functionLogUrl",
        ),
        announce=lambda: step("Provisioning eventgrid..."),
    )
    return runner.run_step(spec, action, ctx=ctx)
