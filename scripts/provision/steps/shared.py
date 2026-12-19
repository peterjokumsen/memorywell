"""Shared resource group and container registry provisioning."""

from __future__ import annotations

import os
import sys
import time
from typing import Any

from _azure import subscription_name
from _common import (
    BASE_NAME,
    LOCATION,
    ROOT,
    SHARED_ACR_NAME,
    SHARED_RG_NAME,
    SUBSCRIPTION_ID,
    login_server,
)
from _log import CI, error, info, log_vars, progress_wait, step, success, warn

from .. import azure_helpers, integrations, runner, state
from ..context import RunContext


def _shared_deployment_name() -> str:
    if os.environ.get("REUSE_DEPLOYMENT") and state.SHARED_DEPLOYMENT_FILE.is_file():
        return state.SHARED_DEPLOYMENT_FILE.read_text().strip()
    name = f"{BASE_NAME}-shared-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    state.SHARED_DEPLOYMENT_FILE.write_text(name)
    return name


def _shared_rg_state() -> str:
    return azure_helpers.resource_group_state(SHARED_RG_NAME)


def _wait_for_shared_deployment(
    shared_dep: str, max_attempts: int = 60, *, ctx: RunContext | None = None
) -> int:
    if state._is_dry_run(ctx):
        return 0
    interactive = bool(getattr(sys.stderr, "isatty", lambda: False)()) and not CI
    attempt = 1
    with progress_wait(f"Waiting for shared deployment {shared_dep} to succeed..."):
        while True:
            deployment_state = azure_helpers.deployment_state(shared_dep)
            if deployment_state == "Succeeded":
                return 0
            if deployment_state in ("Failed", "Canceled"):
                error(f"Shared deployment {shared_dep} ended with state: {deployment_state}.")
                azure_helpers.deployment_error(shared_dep)
                return 1
            if attempt >= max_attempts:
                error("Shared deployment not Succeeded after checks: " + str(max_attempts))
                return 1
            if not interactive:
                warn(
                    f"Attempt {attempt}/{max_attempts}: state is "
                    f"{deployment_state or 'unknown'}, retrying in 15s..."
                )
            time.sleep(15)
            attempt += 1


def _before_deploy(dep_name: str, action: str) -> int | None:
    info(f"Checking shared resource group {SHARED_RG_NAME} state...")
    shared_state = _shared_rg_state()
    if shared_state != "absent":
        success(f"Resource group {SHARED_RG_NAME} exists (provisioningState: {shared_state}).")
        if shared_state == "Deleting":
            error(f"Shared RG {SHARED_RG_NAME} still deleting (ACR purge can take minutes).")
            error("Wait until it is gone, then retry.")
            return 1
    else:
        info(f"Resource group {SHARED_RG_NAME} does not exist (expected on first run).")
        shared_state = "absent"

    step(f"Starting {action} for {SHARED_RG_NAME}")
    log_vars(
        f"Action={action}",
        f"Subscription={subscription_name()} ({SUBSCRIPTION_ID})",
        f"Shared resource group={SHARED_RG_NAME}",
        f"RG state={shared_state}",
        f"Registry={SHARED_ACR_NAME}",
        f"Location={LOCATION}",
        f"Deployment={dep_name}",
    )
    return None


def _output_mapping(parts: list[str]) -> dict[str, Any]:
    return {
        "shared": {
            "registryName": parts[0],
            "loginServer": parts[1],
        }
    }


def _validate_outputs(parts: list[str]) -> int | None:
    login = parts[1]
    if login_server() != login:
        error(f"Login server mismatch (expected {login_server()})")
        return 1
    return None


def _after_deploy(dep_name: str, action: str, bicep_only: bool, ctx: RunContext) -> int | None:
    rc = _wait_for_shared_deployment(dep_name, ctx=ctx)
    return rc if rc else None


def _after_record(action: str, bicep_only: bool, skip_verify: bool, ctx: RunContext) -> int | None:
    if action != "create" or bicep_only or skip_verify or state._is_dry_run(ctx):
        return None
    validate = integrations._validate_fn()
    if validate is not None:
        rc = validate()
        if rc != 0:
            return rc
    return None


def provision_shared(
    action: str,
    bicep_only: bool,
    ignore_cache: bool = False,
    skip_verify: bool = False,
    *,
    ctx: RunContext | None = None,
) -> int:
    ctx = state._context(ctx, ignore_cache=ignore_cache)
    spec = runner.DeploymentStep(
        unit="shared",
        command="provision-shared",
        bicep_file=ROOT / "infra" / "shared.bicep",
        fingerprint_files=(ROOT / "infra" / "shared.bicep", ROOT / "infra" / "shared.bicepparam"),
        dep_name=_shared_deployment_name,
        parameters=lambda _data: [str(ROOT / "infra" / "shared.bicepparam")],
        success_message="Shared resources deployed.",
        what_if_message="What-if analysis completed. No changes were made.",
        what_if_success=True,
        query="[properties.outputs.registryName.value, properties.outputs.loginServer.value]",
        expected_fields=2,
        output_mapping=_output_mapping,
        validate_outputs=_validate_outputs,
        rg_name=SHARED_RG_NAME,
        before_deploy=_before_deploy,
        after_deploy=_after_deploy,
        after_record=_after_record,
        stop_after_deploy=True,
        bicep_only_message="Bicep deployment submitted. Stopping due to --bicep-only flag.",
    )
    return runner.run_step(
        spec,
        action,
        ctx=ctx,
        bicep_only=bicep_only,
        skip_verify=skip_verify,
    )
