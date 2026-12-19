"""Environment orchestration, step gating and provisioning flows."""

from __future__ import annotations

import functools

from _log import action as log_action
from _log import error, init_command_log, progress_steps, success, warn

from . import azure_helpers, integrations, state
from .context import RunContext
from .steps.containerapp import provision_containerapp
from .steps.databases import provision_databases
from .steps.eventgrid import provision_eventgrid
from .steps.foundation import provision_foundation
from .steps.functions import provision_functions
from .steps.shared import provision_shared

ENV_SUBSTEPS = ("foundation", "databases", "functions", "eventgrid", "containerapp")


def normalize_only(only: str | list[str] | None) -> tuple[str, ...]:
    """Normalize comma-separated (or list-valued) ``--only`` input.

    Raises ``ValueError`` for an unknown sub-step, matching the old argparse
    ``choices`` validation.
    """
    if only is None:
        return ()
    values = [only] if isinstance(only, str) else list(only)
    selected: list[str] = []
    for value in values:
        for token in str(value).split(","):
            token = token.strip()
            if not token:
                continue
            if token not in ENV_SUBSTEPS:
                choices = ", ".join(ENV_SUBSTEPS)
                raise ValueError(f"invalid --only value: {token!r} (choose from {choices})")
            if token not in selected:
                selected.append(token)
    return tuple(selected)


def _validate_env_args(action: str, deployment_mode: str, bicep_only: bool) -> int | None:
    if action not in ("create", "what-if"):
        error(f"Invalid --action: {action} (expected create or what-if)")
        return 1
    if deployment_mode not in ("all", "container-apps", "databases"):
        error(f"Invalid --deployment-mode: {deployment_mode}")
        return 1
    if bicep_only and action == "what-if":
        error("--bicep-only is not compatible with --action what-if")
        return 1
    return None


def _step_databases(
    action, deployment_mode, only, completed, bicep_only, ignore_cache, ctx: RunContext
):
    if deployment_mode not in ("all", "databases") or (only and "databases" not in only):
        return None
    with log_action("provision-databases"):
        rc = provision_databases(action, ignore_cache=ignore_cache, ctx=ctx)
    if rc != 0:
        _report_failure(rc, completed, "provision-databases")
        return rc
    completed.append("provision-databases")
    return 0


def _invoke_publish(label: str, producer) -> int:
    """Run a publish step, reporting failures and returning its exit code."""
    try:
        return producer()
    except Exception as exc:  # noqa: BLE001
        error(f"{label} failed: {exc}")
        return getattr(exc, "returncode", None) or 1


def _step_functions(
    action, deployment_mode, only, completed, bicep_only, ignore_cache, ctx: RunContext
):
    if deployment_mode not in ("all", "container-apps") or (only and "functions" not in only):
        return None
    with log_action("provision-functions"):
        rc = provision_functions(action, ignore_cache=ignore_cache, ctx=ctx)
    if rc != 0:
        _report_failure(rc, completed, "provision-functions")
        return rc
    if action == "create" and not bicep_only:
        rc = _invoke_publish(
            "publish-functions",
            lambda: integrations._publish_fn("publish_functions")(ignore_cache=ignore_cache),
        )
        if rc != 0:
            _report_failure(rc, completed, "publish-functions")
            return rc
        rc = _invoke_publish(
            "publish-bff",
            lambda: integrations._publish_fn("publish_bff")(ignore_cache=ignore_cache),
        )
        if rc != 0:
            _report_failure(rc, completed, "publish-bff")
            return rc
    completed.append("provision-functions + publish-functions")
    return 0


def _step_eventgrid(
    action, deployment_mode, only, completed, bicep_only, ignore_cache, ctx: RunContext
):
    if deployment_mode not in ("all", "container-apps") or (only and "eventgrid" not in only):
        return None
    with log_action("provision-eventgrid"):
        rc = provision_eventgrid(action, ignore_cache=ignore_cache, ctx=ctx)
    if rc != 0:
        _report_failure(rc, completed, "provision-eventgrid")
        return rc
    completed.append("provision-eventgrid")
    return 0


def _step_containerapp(
    action, deployment_mode, only, completed, bicep_only, ignore_cache, ctx: RunContext
):
    if deployment_mode not in ("all", "container-apps") or (only and "containerapp" not in only):
        return None
    with log_action("provision-containerapp"):
        rc = provision_containerapp(action, ignore_cache=ignore_cache, ctx=ctx)
    if rc != 0:
        _report_failure(rc, completed, "provision-containerapp")
        return rc
    if action == "create" and not bicep_only:
        rc = _invoke_publish(
            "publish-containers",
            functools.partial(
                integrations._publish_fn("publish_containers"), tag="latest", update_apps=True
            ),
        )
        if rc != 0:
            _report_failure(rc, completed, "publish-containers")
            return rc
        rc = _invoke_publish("publish-web", integrations._publish_fn("publish_web"))
        if rc != 0:
            _report_failure(rc, completed, "publish-web")
            return rc
    completed.append("provision-containerapp + publish-web")
    return 0


def _report_failure(rc: int, completed: list[str], current: str) -> None:
    error(f"Provisioning failed (exit {rc}).")
    error(f"Failed step: {current}")
    if completed:
        success("Steps completed successfully before failure:")
        for s in completed:
            success(f"  - {s}")
    else:
        warn("No steps completed successfully before failure.")


def provision_env(
    action: str,
    bicep_only: bool,
    deployment_mode: str,
    only: str | list[str] | None,
    ignore_cache: bool = False,
    skip_verify: bool = False,
    *,
    ctx: RunContext | None = None,
) -> int:
    init_command_log("provision-env")
    ctx = state._context(ctx, ignore_cache=ignore_cache)

    rc = _validate_env_args(action, deployment_mode, bicep_only)
    if rc is not None:
        return rc

    try:
        selected = normalize_only(only)
    except ValueError as exc:
        error(str(exc))
        return 1

    azure_helpers._run_az_account_set()

    with progress_steps(5, "Provisioning environment") as _p:
        completed: list[str] = []
        # --only narrows the steps; it never widens them.
        if not selected or "foundation" in selected:
            rc = provision_foundation(action, ctx=ctx)
            if rc != 0:
                return rc
            completed.append("provision-foundation")
        # Advance even when a step is skipped so the count matches the total.
        _p.advance()

        for step_fn in (_step_databases, _step_functions, _step_eventgrid, _step_containerapp):
            r = step_fn(
                action, deployment_mode, selected, completed, bicep_only, ctx.ignore_cache, ctx
            )
            if r is not None and r != 0:
                return r
            _p.advance()

    if action == "create" and not bicep_only and not skip_verify and not state._is_dry_run(ctx):
        validate = integrations._validate_fn()
        if validate is not None:
            rc = validate()
            if rc != 0:
                return rc
    success(f"Provisioning complete. Outputs: {state.OUTPUTS_FILE}")
    return 0


def provision_all(
    action: str,
    bicep_only: bool,
    deployment_mode: str,
    ignore_cache: bool = False,
    skip_verify: bool = False,
    *,
    ctx: RunContext | None = None,
) -> int:
    init_command_log("provision-all")
    ctx = state._context(ctx, ignore_cache=ignore_cache)

    with progress_steps(2, "Provisioning all") as _p:
        # shared
        with log_action("Provisioning shared resources...", group=True):
            rc = provision_shared(action, bicep_only, ctx=ctx, skip_verify=skip_verify)
        if rc != 0:
            error("Shared deployment failed; aborting before environment deployment.")
            return rc
        _p.advance()

        with log_action("Provisioning environment resources...", group=True):
            rc = provision_env(
                action,
                bicep_only,
                deployment_mode,
                None,
                skip_verify=skip_verify,
                ctx=ctx,
            )
        if rc != 0:
            return rc
        _p.advance()

    success("All deployments completed successfully.")
    return 0
