#!/usr/bin/env python3
"""Provision MemoryWell Azure resources.

Single entry point for the former provision-* scripts. Targets:
  all     (default) shared resources then the environment (provision-all)
  shared  shared resource group + ACR (provision-shared)
  env     environment resource group (provision-env); sub-steps selectable
          via --only foundation|databases|functions|eventgrid|containerapp

Usage:
  provision.py                       # interactive menu (TTY) or 'all' (non-TTY)
  provision.py [target] [flags]
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

# Ensure sibling modules importable.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _azure  # noqa: E402
from _azure import (  # noqa: E402
    fetch_deployment_outputs,
    run_deployment,
    subscription_name,
)
from _common import (  # noqa: E402
    BASE_NAME,
    CACHE_DIR,
    COSMOS_ACCOUNT_NAME,
    COSMOS_DATABASE,
    ENVIRONMENT,
    LOCATION,
    RG_NAME,
    ROOT,
    SHARED_ACR_NAME,
    SHARED_RG_NAME,
    SUBSCRIPTION_ID,
    VAULT_NAME,
    deployment_name,
    login_server,
    registry_name,
)
from _log import (  # noqa: E402
    CI,
    debug,
    error,
    info,
    init_command_log,
    log_vars,
    progress_steps,
    progress_wait,
    run,
    run_capture,
    step,
    success,
    warn,
)
from _log import (
    action as log_action,
)

# Optional publish module (reused for inline publication during provisioning).
try:
    import publish as _publish_module
except Exception:  # pragma: no cover - import guard
    _publish_module = None

publish = _publish_module

_ORIGINAL_PUBLISH_FNS = {}
if _publish_module is not None:
    for _name in ("publish_containers", "publish_functions", "publish_bff", "publish_web"):
        _ORIGINAL_PUBLISH_FNS[_name] = getattr(_publish_module, _name, None)

# Module-level aliases so callers/tests can patch either provision.<fn> or
# provision.publish.<fn>.
publish_containers = getattr(_publish_module, "publish_containers", None)
publish_functions = getattr(_publish_module, "publish_functions", None)
publish_bff = getattr(_publish_module, "publish_bff", None)
publish_web = getattr(_publish_module, "publish_web", None)

# Optional validate module (reused for post-deploy smoke validation).
try:
    import validate as _validate_module
except Exception:  # pragma: no cover - import guard
    _validate_module = None

validate_resources = getattr(_validate_module, "validate_resources", None)


def _validate_fn():
    local = globals().get("validate_resources")
    mod = globals().get("_validate_module")
    mod_fn = getattr(mod, "validate_resources", None) if mod is not None else None
    if local is not None and (mod_fn is None or local is not mod_fn):
        return local
    return local if local is not None else mod_fn


def _publish_fn(name: str):
    """Resolve a publish helper, honouring monkeypatches on either module."""
    local = globals().get(name)
    mod = globals().get("publish")
    mod_fn = getattr(mod, name, None) if mod is not None else None
    orig = _ORIGINAL_PUBLISH_FNS.get(name)
    if local is not None and local is not orig:
        return local
    if mod_fn is not None and mod_fn is not orig:
        return mod_fn
    return local if local is not None else mod_fn


OUTPUTS_FILE = ROOT / ".provision-outputs.json"

# Non-interactive override for destructive-change confirmations.
YES = False

PROVISION_CACHE_FILE = Path(
    os.environ.get(
        "PROVISION_CACHE_FILE",
        str(CACHE_DIR / f"memorywell-{BASE_NAME}-{ENVIRONMENT}-provision-cache.json"),
    )
)


PROV_STATE_QUERY = "properties.provisioningState"


def _load_outputs() -> dict[str, Any]:
    if OUTPUTS_FILE.is_file():
        try:
            return json.loads(OUTPUTS_FILE.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def _is_dry_run() -> bool:
    try:
        from _log import DRY_RUN as _DRY
    except ImportError:
        try:
            from ._log import DRY_RUN as _DRY
        except ImportError:
            _DRY = False
    return bool(_DRY)


def _save_outputs(data: dict[str, Any]) -> None:
    if _is_dry_run():
        return
    OUTPUTS_FILE.write_text(json.dumps(data, indent=2) + "\n")


def _load_provision_cache() -> dict[str, Any]:
    if PROVISION_CACHE_FILE.is_file():
        try:
            return json.loads(PROVISION_CACHE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_provision_cache(data: dict[str, Any]) -> None:
    if _is_dry_run():
        return
    try:
        PROVISION_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        PROVISION_CACHE_FILE.write_text(json.dumps(data, indent=2) + "\n")
    except OSError:
        pass


def _file_fingerprint(paths) -> str:
    h = hashlib.sha256()
    for p in paths:
        pp = Path(p)
        if pp.is_file():
            try:
                h.update(pp.read_bytes())
            except OSError:
                h.update(b"<unreadable>")
        else:
            h.update(b"<missing>")
    return h.hexdigest()


def _cache_ignored(ignore_cache: bool) -> bool:
    if ignore_cache:
        return True
    for var in ("IGNORE_PROVISION_CACHE", "NO_PROVISION_CACHE", "SKIP_PROVISION_CACHE"):
        if os.environ.get(var, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def _should_skip_provision(unit: str, fingerprint: str, ignore_cache: bool) -> bool:
    if _cache_ignored(ignore_cache):
        return False
    cache = _load_provision_cache()
    entry = cache.get(unit)
    if not isinstance(entry, dict) or not entry.get("success"):
        return False
    if entry.get("fingerprint") != fingerprint:
        return False
    # Sanity check: ensure the resource group still exists before trusting cache.
    rg_name = SHARED_RG_NAME if unit == "shared" else RG_NAME
    check = run_capture(
        "az",
        "group",
        "show",
        "--name",
        rg_name,
        "--query",
        "name",
        "-o",
        "tsv",
        report_failure=False,
    )
    if check.returncode != 0:
        warn(f"Cache hit for {unit} but resource group {rg_name} is missing; ignoring cache.")
        cache = _load_provision_cache()
        cache.pop(unit, None)
        _save_provision_cache(cache)
        return False
    success(
        f"Skipping {unit}: previous provision succeeded [cache-hit] (use --ignore-cache to force)."
    )
    return True


def _record_provision_success(unit: str, fingerprint: str) -> None:
    if _is_dry_run():
        return
    cache = _load_provision_cache()
    cache[unit] = {
        "success": True,
        "fingerprint": fingerprint,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _save_provision_cache(cache)


def _jq(data: dict[str, Any], *keys: str) -> Any:
    cur: Any = data
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return ""
        cur = cur[k]
    return "" if cur is None else cur


def _missing_what_if_outputs(data: dict[str, Any], required: list[str]) -> list[str]:
    return [p for p in required if not _jq(data, *p.split("."))]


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


def confirm_destructive(
    changes=None, yes: bool = False, non_interactive: bool = False, **kwargs
) -> bool:
    """Return True if destructive changes may proceed."""
    if yes or non_interactive or os.environ.get("CI") == "true" or not sys.stdin.isatty():
        return True
    try:
        answer = input("Proceed with destructive changes? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


confirm_destructive_changes = confirm_destructive
require_confirmation = confirm_destructive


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


def has_destructive_changes(text: str) -> bool:
    return analyze_what_if_output(text)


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


def prompt_destructive_confirmation(text: str, yes: bool = False) -> bool:
    """Prompt on TTY unless --yes/CI/non-interactive."""
    if yes or os.environ.get("CI") == "true" or not sys.stdin.isatty():
        return True
    summary = summarize_what_if_drift(text)
    if not summary:
        return True
    info("Destructive changes detected:")
    for line in summary:
        warn(f"  {line}")
    return confirm_destructive(yes=yes)


def _run_az_account_set() -> None:
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)


def _curl_client_ip() -> str:
    try:
        r = run_capture("curl", "-s", "https://ifconfig.me", timeout=30, report_failure=False)
        return (r.stdout or "").strip()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# shared
# ---------------------------------------------------------------------------
SHARED_DEPLOYMENT_FILE = CACHE_DIR / f"memorywell-{BASE_NAME}-shared.deployment"


def _shared_deployment_name() -> str:
    if os.environ.get("REUSE_DEPLOYMENT") and SHARED_DEPLOYMENT_FILE.is_file():
        return SHARED_DEPLOYMENT_FILE.read_text().strip()
    name = f"{BASE_NAME}-shared-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    SHARED_DEPLOYMENT_FILE.write_text(name)
    return name


def _shared_rg_state() -> str:
    r = run_capture(
        "az",
        "group",
        "show",
        "--name",
        SHARED_RG_NAME,
        "--query",
        PROV_STATE_QUERY,
        "-o",
        "tsv",
        report_failure=False,
    )
    return (r.stdout or "").strip() if r.returncode == 0 else "absent"


def _wait_for_shared_deployment(shared_dep: str, max_attempts: int = 60) -> int:
    try:
        from _log import DRY_RUN as _DRY
    except ImportError:
        from _log import DRY_RUN as _DRY
    if _DRY:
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
                PROV_STATE_QUERY,
                "-o",
                "tsv",
                report_failure=False,
            )
            state = (r.stdout or "").strip()
            if state == "Succeeded":
                return 0
            if state in ("Failed", "Canceled"):
                error(f"Shared deployment {shared_dep} ended with state: {state}.")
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
                    f"Attempt {attempt}/{max_attempts}: state is {state or 'unknown'}, "
                    "retrying in 15s..."
                )
            time.sleep(15)
            attempt += 1


def provision_shared(
    action: str, bicep_only: bool, ignore_cache: bool = False, skip_verify: bool = False
) -> int:
    init_command_log("provision-shared")
    _shared_fp = _file_fingerprint(
        [ROOT / "infra" / "shared.bicep", ROOT / "infra" / "shared.bicepparam"]
    )
    if (
        action == "create"
        and not bicep_only
        and _should_skip_provision("shared", _shared_fp, ignore_cache)
    ):
        return 0
    shared_dep = _shared_deployment_name()

    _run_az_account_set()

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
        f"Deployment={shared_dep}",
    )

    rc = run_deployment(
        SHARED_RG_NAME,
        shared_dep,
        action,
        "--location",
        LOCATION,
        "--name",
        shared_dep,
        "--template-file",
        str(ROOT / "infra" / "shared.bicep"),
        "--parameters",
        str(ROOT / "infra" / "shared.bicepparam"),
    )
    if rc != 0:
        return rc

    if action == "what-if":
        if not prompt_destructive_confirmation(
            getattr(_azure, "LAST_DEPLOYMENT_OUTPUT", ""), yes=YES
        ):
            return 1
        success("What-if analysis completed. No changes were made.")
        return 0

    if bicep_only:
        success("Bicep deployment submitted. Stopping due to --bicep-only flag.")
        return 0

    rc = _wait_for_shared_deployment(shared_dep)
    if rc != 0:
        return rc

    out = fetch_deployment_outputs(
        shared_dep,
        "[properties.outputs.registryName.value, properties.outputs.loginServer.value]",
        2,
    )
    parts = out.split("\t")
    login = parts[1]
    if login_server() != login:
        error(f"Login server mismatch (expected {login_server()})")
        return 1
    # Persist so later runs (which may skip this deployment via cache) can
    # still resolve the registry without a deployment lookup.
    data = _load_outputs()
    data["shared"] = {"registryName": parts[0], "loginServer": login}
    _save_outputs(data)
    success("Shared resources deployed.")
    if action == "create" and not bicep_only:
        _record_provision_success("shared", _shared_fp)
    if action == "create" and not bicep_only and not skip_verify and not _is_dry_run():
        vf = _validate_fn()
        if vf is not None:
            rc = vf()
            if rc != 0:
                return rc
    return 0


# ---------------------------------------------------------------------------
# foundation
# ---------------------------------------------------------------------------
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


def provision_foundation(action: str, ignore_cache: bool = False) -> int:
    init_command_log("provision-foundation")
    _foundation_fp = _file_fingerprint([ROOT / "infra" / "foundation.bicep"])
    if action == "create" and _should_skip_provision(
        "env:foundation", _foundation_fp, ignore_cache
    ):
        return 0
    # Actually bash uses DEPLOYMENT_NAME-foundation where DEPLOYMENT_NAME is deployment_name()
    base_dep = deployment_name()
    dep_name = f"{base_dep}-foundation"

    _run_az_account_set()

    info(f"Checking resource group {RG_NAME} state...")
    r = run_capture(
        "az",
        "group",
        "show",
        "--name",
        RG_NAME,
        "--query",
        PROV_STATE_QUERY,
        "-o",
        "tsv",
        report_failure=False,
    )
    if r.returncode == 0:
        rg_state = (r.stdout or "").strip()
        success(f"Resource group {RG_NAME} exists (provisioningState: {rg_state}).")
        if rg_state == "Deleting":
            error(f"RG {RG_NAME} still deleting (managed env teardown slow).")
            error("Wait until it is gone, then retry.")
            return 1
    else:
        info(f"Resource group {RG_NAME} does not exist (expected on first deploy).")
        rg_state = "absent"

    info(f"Ensuring resource group {RG_NAME} exists...")
    if rg_state == "absent":
        run("az", "group", "create", "--name", RG_NAME, "--location", LOCATION)

    if ENVIRONMENT == "dev":
        info(f"Granting Key Vault write access in {RG_NAME}...")
        rg_scope = f"/subscriptions/{SUBSCRIPTION_ID}/resourceGroups/{RG_NAME}"
        _grant_kv_write_access(rg_scope)
    else:
        info("Skipping interactive developer Key Vault grant (non-dev environment).")

    rc = run_deployment(
        RG_NAME,
        dep_name,
        action,
        "--location",
        LOCATION,
        "--name",
        dep_name,
        "--template-file",
        str(ROOT / "infra" / "foundation.bicep"),
        "--parameters",
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"sharedResourceGroupName={SHARED_RG_NAME}",
        f"acrName={registry_name()}",
        f"developerPrincipalObjectId={os.environ.get('DEVELOPER_OBJECT_ID', '')}",
    )
    if rc != 0:
        return rc

    if action == "what-if":
        if not prompt_destructive_confirmation(
            getattr(_azure, "LAST_DEPLOYMENT_OUTPUT", ""), yes=YES
        ):
            return 1
        info("Foundation what-if completed.")
        return 0

    query = (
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
    out = fetch_deployment_outputs(dep_name, query, 12)
    fields = out.split("\t")
    (idv, client, principal, stor, storid, depc, bffdep, dlq, monc, monw, mona, aics) = fields[:12]
    data = _load_outputs()
    data.setdefault("foundation", {})
    data["foundation"] = {
        "identityId": idv,
        "identityClientId": client,
        "identityPrincipalId": principal,
        "storageAccountName": stor,
        "storageAccountId": storid,
        "deploymentContainerName": depc,
        "bffDeploymentContainerName": bffdep,
        "dlqContainerName": dlq,
        "monitorCustomerId": monc,
        "monitorWorkspaceId": monw,
        "monitorApiVersion": mona,
        "appInsightsConnectionString": aics,
    }
    _save_outputs(data)
    success("Foundation provisioned.")
    if action == "create":
        _record_provision_success("env:foundation", _foundation_fp)
    return 0


# ---------------------------------------------------------------------------
# databases
# ---------------------------------------------------------------------------
def provision_databases(action: str, ignore_cache: bool = False) -> int:
    init_command_log("provision-databases")
    _databases_fp = _file_fingerprint([ROOT / "infra" / "databases.bicep"])
    if action == "create" and _should_skip_provision("env:databases", _databases_fp, ignore_cache):
        return 0
    step("Provisioning databases...")
    base_dep = deployment_name()
    dep_name = f"{base_dep}-databases"
    data = _load_outputs()
    if action == "what-if":
        _missing = _missing_what_if_outputs(data, ["foundation.identityPrincipalId"])
        if _missing:
            error("Missing dependent outputs for what-if: " + ", ".join(_missing))
            error("Run a create deployment first or supply .provision-outputs.json.")
            return 1
    fid = _jq(data, "foundation", "identityPrincipalId")

    _run_az_account_set()
    client_ip = os.environ.get("CLIENT_IP") or _curl_client_ip()

    rc = run_deployment(
        RG_NAME,
        dep_name,
        action,
        "--location",
        LOCATION,
        "--name",
        dep_name,
        "--template-file",
        str(ROOT / "infra" / "databases.bicep"),
        "--parameters",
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
    )
    if rc != 0:
        return rc

    if action == "what-if":
        if not prompt_destructive_confirmation(
            getattr(_azure, "LAST_DEPLOYMENT_OUTPUT", ""), yes=YES
        ):
            return 1
        info("Databases what-if completed.")
        return 0

    q = (
        "[properties.outputs.keyVaultUri.value, "
        "properties.outputs.cosmosAccountEndpoint.value, "
        "properties.outputs.cosmosDatabaseName.value, "
        "properties.outputs.postgresServerName.value]"
    )
    out = fetch_deployment_outputs(dep_name, q, 4)
    parts = out.split("\t")
    kv, ce, cd, ps = parts[:4]
    data = _load_outputs()
    data["databases"] = {
        "keyVaultUri": kv,
        "cosmosAccountEndpoint": ce,
        "cosmosDatabaseName": cd,
        "postgresServerName": ps,
    }
    _save_outputs(data)
    success("Databases provisioned.")
    if action == "create":
        _record_provision_success("env:databases", _databases_fp)
    return 0


# ---------------------------------------------------------------------------
# functions
# ---------------------------------------------------------------------------
def provision_functions(action: str, ignore_cache: bool = False) -> int:
    init_command_log("provision-functions")
    _functions_fp = _file_fingerprint([ROOT / "infra" / "functions.bicep"])
    if action == "create" and _should_skip_provision("env:functions", _functions_fp, ignore_cache):
        return 0
    step("Provisioning functions...")
    base_dep = deployment_name()
    dep_name = f"{base_dep}-functions"
    data = _load_outputs()
    if action == "what-if":
        _missing = _missing_what_if_outputs(
            data,
            [
                "foundation.identityId",
                "foundation.identityClientId",
                "foundation.storageAccountName",
                "foundation.deploymentContainerName",
                "foundation.bffDeploymentContainerName",
                "foundation.appInsightsConnectionString",
                "databases.cosmosAccountEndpoint",
                "databases.cosmosDatabaseName",
            ],
        )
        if _missing:
            error("Missing dependent outputs for what-if: " + ", ".join(_missing))
            error("Run a create deployment first or supply .provision-outputs.json.")
            return 1
    fid = _jq(data, "foundation", "identityId")
    fcl = _jq(data, "foundation", "identityClientId")
    stor = _jq(data, "foundation", "storageAccountName")
    depc = _jq(data, "foundation", "deploymentContainerName")
    bffdep = _jq(data, "foundation", "bffDeploymentContainerName")
    aics = _jq(data, "foundation", "appInsightsConnectionString")
    ce = _jq(data, "databases", "cosmosAccountEndpoint")
    cdb = _jq(data, "databases", "cosmosDatabaseName")

    _run_az_account_set()
    rc = run_deployment(
        RG_NAME,
        dep_name,
        action,
        "--location",
        LOCATION,
        "--name",
        dep_name,
        "--template-file",
        str(ROOT / "infra" / "functions.bicep"),
        "--parameters",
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
    )
    if rc != 0:
        return rc

    if action == "what-if":
        if not prompt_destructive_confirmation(
            getattr(_azure, "LAST_DEPLOYMENT_OUTPUT", ""), yes=YES
        ):
            return 1
        info("Functions what-if completed.")
        return 0

    q = (
        "[properties.outputs.functionAppName.value, "
        "properties.outputs.functionAppFqdn.value, "
        "properties.outputs.functionLogUrl.value, "
        "properties.outputs.serviceBusNamespaceName.value, "
        "properties.outputs.bffFunctionAppName.value, "
        "properties.outputs.bffFunctionAppFqdn.value]"
    )
    out = fetch_deployment_outputs(dep_name, q, 6)
    parts = out.split("\t")
    fan, faf, flu, sbn, bfan, bfaf = parts[:6]
    data = _load_outputs()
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
    _save_outputs(data)
    success("Functions provisioned.")
    if action == "create":
        _record_provision_success("env:functions", _functions_fp)
    return 0


# ---------------------------------------------------------------------------
# eventgrid
# ---------------------------------------------------------------------------
def provision_eventgrid(action: str, ignore_cache: bool = False) -> int:
    init_command_log("provision-eventgrid")
    _eventgrid_fp = _file_fingerprint([ROOT / "infra" / "eventgrid.bicep"])
    if action == "create" and _should_skip_provision("env:eventgrid", _eventgrid_fp, ignore_cache):
        return 0
    step("Provisioning eventgrid...")
    base_dep = deployment_name()
    dep_name = f"{base_dep}-eventgrid"
    data = _load_outputs()
    if action == "what-if":
        _missing = _missing_what_if_outputs(
            data,
            [
                "foundation.storageAccountId",
                "foundation.dlqContainerName",
                "functions.functionLogUrl",
            ],
        )
        if _missing:
            error("Missing dependent outputs for what-if: " + ", ".join(_missing))
            error("Run a create deployment first or supply .provision-outputs.json.")
            return 1
    storid = _jq(data, "foundation", "storageAccountId")
    dlq = _jq(data, "foundation", "dlqContainerName")
    flu = _jq(data, "functions", "functionLogUrl")

    _run_az_account_set()
    rc = run_deployment(
        RG_NAME,
        dep_name,
        action,
        "--location",
        LOCATION,
        "--name",
        dep_name,
        "--template-file",
        str(ROOT / "infra" / "eventgrid.bicep"),
        "--parameters",
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"storageAccountId={storid}",
        f"dlqContainerName={dlq}",
        f"functionLogUrl={flu}",
        "deployEventSubscriptions=true",
    )
    if rc != 0:
        return rc

    if action == "what-if":
        if not prompt_destructive_confirmation(
            getattr(_azure, "LAST_DEPLOYMENT_OUTPUT", ""), yes=YES
        ):
            return 1
        info("Event Grid what-if completed.")
        return 0

    success("Event Grid provisioned.")
    if action == "create":
        _record_provision_success("env:eventgrid", _eventgrid_fp)
    return 0


# ---------------------------------------------------------------------------
# containerapp
# ---------------------------------------------------------------------------
def provision_containerapp(action: str, ignore_cache: bool = False) -> int:
    init_command_log("provision-containerapp")
    _containerapp_fp = _file_fingerprint([ROOT / "infra" / "containerapp.bicep"])
    if action == "create" and _should_skip_provision(
        "env:containerapp", _containerapp_fp, ignore_cache
    ):
        return 0
    step("Provisioning containerapp...")
    base_dep = deployment_name()
    dep_name = f"{base_dep}-containerapp"
    data = _load_outputs()
    if action == "what-if":
        _missing = _missing_what_if_outputs(
            data,
            [
                "foundation.identityId",
                "foundation.monitorCustomerId",
                "foundation.monitorWorkspaceId",
                "foundation.monitorApiVersion",
                "foundation.appInsightsConnectionString",
                "databases.keyVaultUri",
                "databases.cosmosAccountEndpoint",
                "databases.cosmosDatabaseName",
            ],
        )
        if _missing:
            error("Missing dependent outputs for what-if: " + ", ".join(_missing))
            error("Run a create deployment first or supply .provision-outputs.json.")
            return 1
    fid = _jq(data, "foundation", "identityId")
    mc = _jq(data, "foundation", "monitorCustomerId")
    mw = _jq(data, "foundation", "monitorWorkspaceId")
    ma = _jq(data, "foundation", "monitorApiVersion")
    aics = _jq(data, "foundation", "appInsightsConnectionString")
    ls = login_server()
    kv = _jq(data, "databases", "keyVaultUri")
    ce = _jq(data, "databases", "cosmosAccountEndpoint")
    cdb = _jq(data, "databases", "cosmosDatabaseName")
    image = os.environ.get("IMAGE", "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest")

    _run_az_account_set()
    rc = run_deployment(
        RG_NAME,
        dep_name,
        action,
        "--location",
        LOCATION,
        "--name",
        dep_name,
        "--template-file",
        str(ROOT / "infra" / "containerapp.bicep"),
        "--parameters",
        f"location={LOCATION}",
        f"baseName={BASE_NAME}",
        f"environment={ENVIRONMENT}",
        f"resourceGroupName={RG_NAME}",
        f"acrLoginServer={ls}",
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
    )
    if rc != 0:
        return rc

    if action == "what-if":
        if not prompt_destructive_confirmation(
            getattr(_azure, "LAST_DEPLOYMENT_OUTPUT", ""), yes=YES
        ):
            return 1
        info("Container app what-if completed.")
        return 0

    q = (
        "[properties.outputs.appName.value, "
        "properties.outputs.fqdn.value, "
        "properties.outputs.webAppUrl.value, "
        "properties.outputs.managedEnvironmentId.value]"
    )
    out = fetch_deployment_outputs(dep_name, q, 4)
    parts = out.split("\t")
    app, fqdn, web, me = parts[:4]
    data = _load_outputs()
    data["containerapp"] = {
        "appName": app,
        "fqdn": fqdn,
        "webAppUrl": web,
        "managedEnvironmentId": me,
    }
    _save_outputs(data)
    success("Container app provisioned.")
    if action == "create":
        _record_provision_success("env:containerapp", _containerapp_fp)
    return 0


# ---------------------------------------------------------------------------
# env orchestration
# ---------------------------------------------------------------------------
ENV_SUBSTEPS = ("foundation", "databases", "functions", "eventgrid", "containerapp")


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


def _step_databases(action, deployment_mode, only, completed, bicep_only, ignore_cache=False):
    if not (deployment_mode in ("all", "databases") and (not only or only == "databases")):
        return None
    with log_action("provision-databases"):
        rc = provision_databases(action, ignore_cache=ignore_cache)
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


def _step_functions(action, deployment_mode, only, completed, bicep_only, ignore_cache=False):
    if not (deployment_mode in ("all", "container-apps") and (not only or only == "functions")):
        return None
    with log_action("provision-functions"):
        rc = provision_functions(action, ignore_cache=ignore_cache)
    if rc != 0:
        _report_failure(rc, completed, "provision-functions")
        return rc
    if action == "create" and not bicep_only:
        rc = _invoke_publish(
            "publish-functions",
            lambda: _publish_fn("publish_functions")(ignore_cache=ignore_cache),
        )
        if rc != 0:
            _report_failure(rc, completed, "publish-functions")
            return rc
        rc = _invoke_publish(
            "publish-bff",
            lambda: _publish_fn("publish_bff")(ignore_cache=ignore_cache),
        )
        if rc != 0:
            _report_failure(rc, completed, "publish-bff")
            return rc
    completed.append("provision-functions + publish-functions")
    return 0


def _step_eventgrid(action, deployment_mode, only, completed, bicep_only, ignore_cache=False):
    if not (deployment_mode in ("all", "container-apps") and (not only or only == "eventgrid")):
        return None
    with log_action("provision-eventgrid"):
        rc = provision_eventgrid(action, ignore_cache=ignore_cache)
    if rc != 0:
        _report_failure(rc, completed, "provision-eventgrid")
        return rc
    completed.append("provision-eventgrid")
    return 0


def _step_containerapp(action, deployment_mode, only, completed, bicep_only, ignore_cache=False):
    if not (deployment_mode in ("all", "container-apps") and (not only or only == "containerapp")):
        return None
    with log_action("provision-containerapp"):
        rc = provision_containerapp(action, ignore_cache=ignore_cache)
    if rc != 0:
        _report_failure(rc, completed, "provision-containerapp")
        return rc
    if action == "create" and not bicep_only:
        rc = _invoke_publish(
            "publish-containers",
            functools.partial(_publish_fn("publish_containers"), tag="latest", update_apps=True),
        )
        if rc != 0:
            _report_failure(rc, completed, "publish-containers")
            return rc
        rc = _invoke_publish("publish-web", _publish_fn("publish_web"))
        if rc != 0:
            _report_failure(rc, completed, "publish-web")
            return rc
    completed.append("provision-containerapp + publish-web")
    return 0


def provision_env(
    action: str,
    bicep_only: bool,
    deployment_mode: str,
    only: str | None,
    ignore_cache: bool = False,
    skip_verify: bool = False,
) -> int:
    init_command_log("provision-env")

    rc = _validate_env_args(action, deployment_mode, bicep_only)
    if rc is not None:
        return rc

    _run_az_account_set()

    with progress_steps(5, "Provisioning environment") as _p:
        rc = provision_foundation(action, ignore_cache=ignore_cache)
        if rc != 0:
            return rc
        _p.advance()

        completed: list[str] = ["provision-foundation"]

        for step_fn in (_step_databases, _step_functions, _step_eventgrid, _step_containerapp):
            r = step_fn(action, deployment_mode, only, completed, bicep_only, ignore_cache)
            if r is not None and r != 0:
                return r
            _p.advance()

    if action == "create" and not bicep_only and not skip_verify and not _is_dry_run():
        vf = _validate_fn()
        if vf is not None:
            rc = vf()
            if rc != 0:
                return rc
    success(f"Provisioning complete. Outputs: {OUTPUTS_FILE}")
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


# ---------------------------------------------------------------------------
# all orchestration (provision-all)
# ---------------------------------------------------------------------------
def provision_all(
    action: str,
    bicep_only: bool,
    deployment_mode: str,
    ignore_cache: bool = False,
    skip_verify: bool = False,
) -> int:
    init_command_log("provision-all")

    with progress_steps(2, "Provisioning all") as _p:
        # shared
        with log_action("Provisioning shared resources...", group=True):
            rc = provision_shared(
                action, bicep_only, ignore_cache=ignore_cache, skip_verify=skip_verify
            )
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
                ignore_cache=ignore_cache,
                skip_verify=skip_verify,
            )
        if rc != 0:
            return rc
        _p.advance()

    success("All deployments completed successfully.")
    return 0


# ---------------------------------------------------------------------------
# CLI + interactive
# ---------------------------------------------------------------------------
def _interactive_menu() -> list[str]:
    try:
        import questionary
    except ImportError:
        warn("questionary missing; defaulting to 'all'.")
        return ["all"]

    target = questionary.select(
        "What would you like to provision?",
        choices=[
            questionary.Choice("all — shared + environment (default)", value="all"),
            questionary.Choice("shared — shared resource group + ACR", value="shared"),
            questionary.Choice("env — environment resource group", value="env"),
        ],
    ).ask()
    if target is None:
        sys.exit(0)

    # If env, allow multi-select substeps
    only_list = None
    if target == "env":
        sub = questionary.checkbox(
            "Which env sub-steps? (empty = all)",
            choices=[questionary.Choice(s, value=s) for s in ENV_SUBSTEPS],
        ).ask()
        if sub:
            only_list = sub

    # Build equivalent command string
    cmd = ["provision.py", target]
    if only_list and len(only_list) == 1:
        cmd += ["--only", only_list[0]]
    # (multi not expressible via single --only; leave as all)
    print("Equivalent command:", " ".join(cmd))

    # Store selection on a global-ish via return
    return [target] + (["--only", only_list[0]] if (only_list and len(only_list) == 1) else [])


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="provision.py", description="Provision MemoryWell Azure resources."
    )
    p.add_argument(
        "target",
        nargs="?",
        default=None,
        choices=["all", "shared", "env"],
        help="Target to provision (default: all when non-interactive).",
    )
    p.add_argument("--action", default="create", choices=["create", "what-if"])
    p.add_argument("--bicep-only", action="store_true")
    p.add_argument(
        "--deployment-mode", default="all", choices=["all", "container-apps", "databases"]
    )
    p.add_argument(
        "--only",
        default=None,
        choices=["foundation", "databases", "functions", "eventgrid", "containerapp"],
    )
    p.add_argument(
        "--ignore-cache",
        "--no-cache",
        "--skip-cache",
        "--force",
        dest="ignore_cache",
        action="store_true",
        help="Ignore cached successful provision results and re-run.",
    )
    p.add_argument(
        "--skip-verify",
        dest="skip_verify",
        action="store_true",
        help="Skip post-deploy smoke validation.",
    )
    p.add_argument(
        "--skip-preflight",
        dest="skip_preflight",
        action="store_true",
        help="Skip prerequisite checks.",
    )
    p.add_argument(
        "-y",
        "--yes",
        "--non-interactive",
        "--ci",
        dest="yes",
        action="store_true",
        help="Non-interactive mode: skip destructive-change confirmations.",
    )
    p.add_argument(
        "--clear-cache",
        action="store_true",
        help="Delete provision (and publish) cache files before running.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Mock shell commands (sleep instead of running) for testing progress UI.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Interactive only when zero args and TTY.
    if not argv and sys.stdin.isatty():
        sel = _interactive_menu()
        argv = sel

    # If still no target, default to all (non-TTY).
    if not argv:
        argv = ["all"]

    parser = build_parser()
    args = parser.parse_args(argv)

    if getattr(args, "dry_run", False):
        import _log as _log_mod

        _log_mod.DRY_RUN = True
        os.environ["DRY_RUN"] = "1"

    if getattr(args, "clear_cache", False):
        for _cf in (PROVISION_CACHE_FILE, ROOT / ".publish-cache.json"):
            try:
                _cf.unlink(missing_ok=True)
            except OSError:
                pass

    skip_verify = getattr(args, "skip_verify", False)
    globals()["YES"] = getattr(args, "yes", False)

    # Preflight checks before mutating resources (unless skipped or under test).
    if not getattr(args, "skip_preflight", False) and not os.environ.get("PYTEST_CURRENT_TEST"):
        rc = preflight(args.target or "all")
        if rc != 0:
            return rc

    if args.target == "shared":
        return provision_shared(
            args.action, args.bicep_only, ignore_cache=args.ignore_cache, skip_verify=skip_verify
        )
    if args.target == "env":
        return provision_env(
            args.action,
            args.bicep_only,
            args.deployment_mode,
            args.only,
            ignore_cache=args.ignore_cache,
            skip_verify=skip_verify,
        )
    # all
    return provision_all(
        args.action,
        args.bicep_only,
        args.deployment_mode,
        ignore_cache=args.ignore_cache,
        skip_verify=skip_verify,
    )


if __name__ == "__main__":
    sys.exit(main())
