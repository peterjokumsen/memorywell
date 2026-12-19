"""Shared resource group and container registry provisioning."""

from __future__ import annotations

import os
import sys
import time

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
from _log import CI, error, info, log_vars, progress_wait, run_capture, step, success, warn

from .. import runner, state


def _shared_deployment_name() -> str:
    if os.environ.get("REUSE_DEPLOYMENT") and state.SHARED_DEPLOYMENT_FILE.is_file():
        return state.SHARED_DEPLOYMENT_FILE.read_text().strip()
    name = f"{BASE_NAME}-shared-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    state.SHARED_DEPLOYMENT_FILE.write_text(name)
    return name


def _shared_rg_state() -> str:
    r = run_capture(
        "az",
        "group",
        "show",
        "--name",
        SHARED_RG_NAME,
        "--query",
        state.PROV_STATE_QUERY,
        "-o",
        "tsv",
        report_failure=False,
    )
    return (r.stdout or "").strip() if r.returncode == 0 else "absent"


def _wait_for_shared_deployment(shared_dep: str, max_attempts: int = 60) -> int:
    if state._is_dry_run():
        return 0
    interactive = bool(getattr(sys.stderr, "isatty", lambda: False)()) and not CI
    attempt = 1
    with progress_wait(f"Waiting for shared deployment {shared_dep} to succeed..."):
        while True:
            r = run_capture(
                "az",
                "deployment",
                "sub",
                "show",
                "--name",
                shared_dep,
                "--query",
                state.PROV_STATE_QUERY,
                "-o",
                "tsv",
                report_failure=False,
            )
            deployment_state = (r.stdout or "").strip()
            if deployment_state == "Succeeded":
                return 0
            if deployment_state in ("Failed", "Canceled"):
                error(f"Shared deployment {shared_dep} ended with state: {deployment_state}.")
                run_capture(
                    "az",
                    "deployment",
                    "sub",
                    "show",
                    "--name",
                    shared_dep,
                    "--query",
                    "properties.error",
                    "-o",
                    "json",
                )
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


def _store_outputs(parts: list[str]) -> int | None:
    login = parts[1]
    if login_server() != login:
        error(f"Login server mismatch (expected {login_server()})")
        return 1
    # Persist so later runs (which may skip this deployment via cache) can
    # still resolve the registry without a deployment lookup.
    data = state._load_outputs()
    data["shared"] = {"registryName": parts[0], "loginServer": login}
    state._save_outputs(data)
    return None


def _after_deploy(dep_name: str, action: str, bicep_only: bool) -> int | None:
    rc = _wait_for_shared_deployment(dep_name)
    return rc if rc else None


def _after_record(action: str, bicep_only: bool, skip_verify: bool) -> int | None:
    if action != "create" or bicep_only or skip_verify or state._is_dry_run():
        return None
    # Deferred import: orchestrate owns the publish/validate resolution and
    # imports this module, so it cannot be imported at module load time.
    from ..orchestrate import _validate_fn

    validate = _validate_fn()
    if validate is not None:
        rc = validate()
        if rc != 0:
            return rc
    return None


def provision_shared(
    action: str, bicep_only: bool, ignore_cache: bool = False, skip_verify: bool = False
) -> int:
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
        store_outputs=_store_outputs,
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
        ignore_cache=ignore_cache,
        bicep_only=bicep_only,
        skip_verify=skip_verify,
    )
