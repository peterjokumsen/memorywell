"""Azure CLI helpers and destructive-change guards for provisioning.

Pure parsing helpers (:func:`analyze_what_if_output`,
:func:`summarize_what_if_drift`) do no I/O. Everything that shells out to
``az`` or prompts the user lives in an explicit boundary function so the rest of
the package stays testable without subprocesses.
"""

from __future__ import annotations

import os
import shutil
import sys

from _common import BASE_NAME, LOCATION, SUBSCRIPTION_ID
from _log import debug, error, info, run, run_capture, warn

from .context import RunContext
from .state import PROV_STATE_QUERY


def _yes_flag(yes: bool | None, ctx: RunContext | None) -> bool:
    """Resolve the non-interactive flag: an explicit context wins over ``yes``."""
    if ctx is not None:
        return ctx.yes
    return bool(yes)


# ---------------------------------------------------------------------------
# Boundary: Azure CLI
# ---------------------------------------------------------------------------


def preflight(target: str = "all", skip: bool = False) -> int:
    """Run prerequisite checks before mutating resources. Returns 0 on success."""
    if skip:
        return 0
    if not BASE_NAME:
        error("BASE_NAME is not set. Copy .env.example to .env and fill it in.")
        return 1
    if not SUBSCRIPTION_ID:
        error("SUBSCRIPTION_ID is not set.")
        return 1
    if not LOCATION:
        warn("LOCATION is not set; some deployments may fail.")
    for tool in ("az",):
        if shutil.which(tool) is None:
            error(f"Required tool not found on PATH: {tool}")
            return 1
    r = run_capture("az", "account", "show", "--query", "id", "-o", "tsv", report_failure=False)
    if r.returncode != 0:
        error("Azure CLI is not logged in. Run `az login` and retry.")
        return 1
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)
    return 0


# Aliases for compatibility with callers/tests.
run_preflight = preflight
preflight_checks = preflight
check_prerequisites = preflight


def _run_az_account_set() -> None:
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)


def _curl_client_ip() -> str:
    try:
        r = run_capture("curl", "-s", "https://ifconfig.me", timeout=30, report_failure=False)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _grant_kv_write_access(rg_scope: str) -> None:
    kv_writer = "Key Vault Secrets Officer"
    sp_oid = os.environ.get("DEPLOYMENT_SP_OBJECT_ID")
    if sp_oid:
        run(
            "az",
            "role",
            "assignment",
            "create",
            "--role",
            kv_writer,
            "--assignee-object-id",
            sp_oid,
            "--assignee-principal-type",
            "ServicePrincipal",
            "--scope",
            rg_scope,
        )
    else:
        debug("DEPLOYMENT_SP_OBJECT_ID not set; skipping the pipeline principal grant.")
    r2c = run_capture("az", "ad", "signed-in-user", "show", "--query", "id", "-o", "tsv")
    human_oid = (r2c.stdout or "").strip() if r2c.returncode == 0 else ""
    if human_oid:
        run(
            "az",
            "role",
            "assignment",
            "create",
            "--role",
            kv_writer,
            "--assignee-object-id",
            human_oid,
            "--assignee-principal-type",
            "User",
            "--scope",
            rg_scope,
        )
    else:
        warn("  No signed-in user found; skipping the interactive principal grant.")


def resource_group_state(rg_name: str) -> str:
    """Return the resource group's provisioning state, or ``"absent"``."""
    r = run_capture(
        "az",
        "group",
        "show",
        "--name",
        rg_name,
        "--query",
        PROV_STATE_QUERY,
        "-o",
        "tsv",
        report_failure=False,
    )
    return (r.stdout or "").strip() if r.returncode == 0 else "absent"


def ensure_resource_group(rg_name: str, location: str) -> None:
    run("az", "group", "create", "--name", rg_name, "--location", location)


def deployment_state(dep_name: str) -> str:
    """Return a subscription deployment's provisioning state."""
    r = run_capture(
        "az",
        "deployment",
        "sub",
        "show",
        "--name",
        dep_name,
        "--query",
        PROV_STATE_QUERY,
        "-o",
        "tsv",
        report_failure=False,
    )
    return (r.stdout or "").strip()


def deployment_error(dep_name: str) -> None:
    """Print a failed deployment's error payload."""
    run_capture(
        "az",
        "deployment",
        "sub",
        "show",
        "--name",
        dep_name,
        "--query",
        "properties.error",
        "-o",
        "json",
    )


# ---------------------------------------------------------------------------
# Pure what-if analysis (no subprocess, file I/O or prompting)
# ---------------------------------------------------------------------------


def analyze_what_if_output(text: str) -> bool:
    """Return True if the what-if output contains destructive changes."""
    if not text:
        return False
    lowered = text.lower()
    if "delete" in lowered:
        return True
    # Azure what-if uses '-' for delete and '~' for modify; '+' for create.
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("-") and "delete" not in stripped.lower():
            # A leading '-' resource line indicates a removal in what-if output.
            return True
    return False


def summarize_what_if_drift(text: str) -> list[str]:
    """Return the subset of what-if lines describing destructive changes."""
    out = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if "delete" in s.lower() or s.startswith("-"):
            out.append(s)
    return out


# ---------------------------------------------------------------------------
# Boundary: interactive prompts
# ---------------------------------------------------------------------------


def confirm_destructive(
    changes=None,
    yes: bool | None = None,
    non_interactive: bool = False,
    *,
    ctx: RunContext | None = None,
    **kwargs,
) -> bool:
    """Return True if destructive changes may proceed."""
    if (
        _yes_flag(yes, ctx)
        or non_interactive
        or os.environ.get("CI") == "true"
        or not sys.stdin.isatty()
    ):
        return True
    try:
        answer = input("Proceed with destructive changes? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def prompt_destructive_confirmation(
    text: str, yes: bool | None = None, *, ctx: RunContext | None = None
) -> bool:
    """Prompt on TTY unless --yes/CI/non-interactive."""
    yes_flag = _yes_flag(yes, ctx)
    if yes_flag or os.environ.get("CI") == "true" or not sys.stdin.isatty():
        return True
    summary = summarize_what_if_drift(text)
    if not summary:
        return True
    info("Destructive changes detected:")
    for line in summary:
        warn(f"  {line}")
    return confirm_destructive(yes=yes_flag)


# Aliases kept for existing callers/tests.
confirm_destructive_changes = confirm_destructive
require_confirmation = confirm_destructive
has_destructive_changes = analyze_what_if_output
