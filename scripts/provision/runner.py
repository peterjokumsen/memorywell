"""The shared Bicep deployment flow reused by every provisioning step."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _azure
from _azure import fetch_deployment_outputs, run_deployment
from _common import LOCATION, RG_NAME
from _log import error, info, init_command_log, success

from . import azure_helpers, state
from .context import RunContext
from .state import ProvisionOutputs


@dataclass
class DeploymentStep:
    """Declarative description of one Bicep deployment step."""

    unit: str
    command: str
    bicep_file: Path
    fingerprint_files: tuple[Path, ...]
    dep_name: Callable[[], str]
    parameters: Callable[[ProvisionOutputs], list[str]]
    success_message: str
    what_if_message: str
    what_if_success: bool = False
    query: str | None = None
    expected_fields: int = 0
    required_outputs: tuple[str, ...] = ()
    output_mapping: Callable[[list[str]], dict[str, Any]] | None = None
    validate_outputs: Callable[[list[str]], int | None] | None = None
    rg_name: str = RG_NAME
    announce: Callable[[], None] | None = None
    before_deploy: Callable[[str, str], int | None] | None = None
    after_deploy: Callable[[str, str, bool, RunContext], int | None] | None = None
    after_record: Callable[[str, bool, bool, RunContext], int | None] | None = None
    stop_after_deploy: bool = False
    bicep_only_message: str = ""


def run_step(
    spec: DeploymentStep,
    action: str,
    *,
    ctx: RunContext,
    bicep_only: bool = False,
    skip_verify: bool = False,
) -> int:
    """Run one deployment step: cache check, deploy, outputs and cache record."""
    init_command_log(spec.command)
    data = state._load_outputs()
    upstream = {path: state._jq(data, *path.split(".")) for path in spec.required_outputs}
    fingerprint = state._file_fingerprint(list(spec.fingerprint_files), upstream)
    if action == "create" and state._should_skip_provision(spec.unit, fingerprint, ctx):
        return 0

    if spec.announce is not None:
        spec.announce()

    dep_name = spec.dep_name()
    missing = [path for path, value in upstream.items() if not value]
    if missing:
        error(f"Missing required upstream outputs for {spec.unit}: " + ", ".join(missing))
        error("Run the upstream step first or supply .provision-outputs.json.")
        return 1

    azure_helpers._run_az_account_set()
    if spec.before_deploy is not None:
        rc = spec.before_deploy(dep_name, action)
        if rc is not None:
            return rc

    rc = run_deployment(
        spec.rg_name,
        dep_name,
        action,
        "--location",
        LOCATION,
        "--name",
        dep_name,
        "--template-file",
        str(spec.bicep_file),
        "--parameters",
        *spec.parameters(data),
    )
    if rc != 0:
        return rc

    if action == "what-if":
        if not azure_helpers.prompt_destructive_confirmation(
            getattr(_azure, "LAST_DEPLOYMENT_OUTPUT", ""), ctx=ctx
        ):
            return 1
        if spec.what_if_success:
            success(spec.what_if_message)
        else:
            info(spec.what_if_message)
        return 0

    if spec.stop_after_deploy and bicep_only:
        success(spec.bicep_only_message)
        return 0

    if spec.after_deploy is not None:
        rc = spec.after_deploy(dep_name, action, bicep_only, ctx)
        if rc is not None:
            return rc

    if spec.query is not None and spec.output_mapping is not None:
        out = fetch_deployment_outputs(dep_name, spec.query, spec.expected_fields)
        parts = out.split("\t")
        if spec.validate_outputs is not None:
            rc = spec.validate_outputs(parts)
            if rc:
                return rc
        update = spec.output_mapping(parts)
        # Reload right before writing: deployments can take minutes, and a
        # successful step must persist its section immediately and atomically.
        data = state._load_outputs()
        data.update(update)  # type: ignore[typeddict-item]
        state._save_outputs(data, ctx)

    success(spec.success_message)
    if action == "create":
        state._record_provision_success(spec.unit, fingerprint, ctx)

    if spec.after_record is not None:
        rc = spec.after_record(action, bicep_only, skip_verify, ctx)
        if rc is not None:
            return rc
    return 0
