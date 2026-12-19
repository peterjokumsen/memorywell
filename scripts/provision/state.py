"""Provision state: runtime context, deployment outputs, cache and shared paths.

All filesystem writes are atomic (temp file in the target directory followed by
``os.replace``) so an interrupted run can never leave half-written JSON behind.

``RunContext`` is the immutable carrier for runtime flags. It is threaded from
``cli`` down to ``azure_helpers`` so no module needs a mutable global (the old
``YES`` flag) to know how the run was configured.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypedDict, cast

from _common import BASE_NAME, CACHE_DIR, ENVIRONMENT, RG_NAME, ROOT, SHARED_RG_NAME
from _log import is_dry_run, run_capture, success, warn

from .context import RunContext


class SharedOutputs(TypedDict):
    registryName: str
    loginServer: str


class FoundationOutputs(TypedDict):
    identityId: str
    identityClientId: str
    identityPrincipalId: str
    storageAccountName: str
    storageAccountId: str
    deploymentContainerName: str
    bffDeploymentContainerName: str
    dlqContainerName: str
    monitorCustomerId: str
    monitorWorkspaceId: str
    monitorApiVersion: str
    appInsightsConnectionString: str


class DatabasesOutputs(TypedDict):
    keyVaultUri: str
    cosmosAccountEndpoint: str
    cosmosDatabaseName: str
    postgresServerName: str


class FunctionsOutputs(TypedDict):
    functionAppName: str
    functionAppFqdn: str
    functionLogUrl: str
    serviceBusNamespaceName: str


class BffOutputs(TypedDict):
    functionAppName: str
    functionAppFqdn: str


class ContainerAppOutputs(TypedDict):
    appName: str
    fqdn: str
    webAppUrl: str
    managedEnvironmentId: str


class ProvisionOutputs(TypedDict, total=False):
    """Schema of ``.provision-outputs.json`` (unchanged on disk)."""

    shared: SharedOutputs
    foundation: FoundationOutputs
    databases: DatabasesOutputs
    functions: FunctionsOutputs
    bff: BffOutputs
    containerapp: ContainerAppOutputs


OUTPUTS_FILE = ROOT / ".provision-outputs.json"

PROVISION_CACHE_FILE = Path(
    os.environ.get(
        "PROVISION_CACHE_FILE",
        str(CACHE_DIR / f"memorywell-{BASE_NAME}-{ENVIRONMENT}-provision-cache.json"),
    )
)

PROV_STATE_QUERY = "properties.provisioningState"

SHARED_DEPLOYMENT_FILE = CACHE_DIR / f"memorywell-{BASE_NAME}-shared.deployment"


def _is_dry_run(ctx: RunContext | None = None) -> bool:
    """Return whether commands are being mocked.

    ``ctx`` is authoritative when supplied; the ``_log`` global remains the
    fallback for legacy direct callers.
    """
    if ctx is not None:
        return ctx.dry_run
    return bool(is_dry_run())


def _context(
    ctx: RunContext | None = None,
    *,
    ignore_cache: bool = False,
    yes: bool = False,
) -> RunContext:
    """Return ``ctx`` or build one from legacy keyword arguments."""
    if ctx is not None:
        return ctx
    return RunContext(yes=yes, dry_run=bool(is_dry_run()), ignore_cache=ignore_cache)


def _atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, cleaning up the temp file on failure."""
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        # mkstemp creates the file 0600; keep the permissions a plain write
        # would have produced (the target's mode, or the umask-derived default).
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _load_outputs() -> ProvisionOutputs:
    if OUTPUTS_FILE.is_file():
        try:
            return cast(ProvisionOutputs, json.loads(OUTPUTS_FILE.read_text()))
        except json.JSONDecodeError:
            return {}
    return {}


def _save_outputs(data: ProvisionOutputs, ctx: RunContext) -> None:
    if _is_dry_run(ctx):
        return
    _atomic_write_text(OUTPUTS_FILE, json.dumps(data, indent=2) + "\n")


def _load_provision_cache() -> dict[str, Any]:
    if PROVISION_CACHE_FILE.is_file():
        try:
            return json.loads(PROVISION_CACHE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_provision_cache(data: dict[str, Any], ctx: RunContext) -> None:
    if _is_dry_run(ctx):
        return
    try:
        PROVISION_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(PROVISION_CACHE_FILE, json.dumps(data, indent=2) + "\n")
    except OSError:
        pass


def _file_fingerprint(paths, extra: Mapping[str, Any] | None = None) -> str:
    """Hash deployment inputs: template/parameter files plus upstream outputs."""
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
    if extra:
        h.update(b"\0upstream\0")
        h.update(json.dumps(dict(extra), sort_keys=True, default=str).encode())
    return h.hexdigest()


def _cache_ignored(ignore_cache: bool) -> bool:
    if ignore_cache:
        return True
    for var in ("IGNORE_PROVISION_CACHE", "NO_PROVISION_CACHE", "SKIP_PROVISION_CACHE"):
        if os.environ.get(var, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def _should_skip_provision(unit: str, fingerprint: str, ctx: RunContext) -> bool:
    if _cache_ignored(ctx.ignore_cache):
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
        _save_provision_cache(cache, ctx)
        return False
    success(
        f"Skipping {unit}: previous provision succeeded [cache-hit] (use --ignore-cache to force)."
    )
    return True


def _record_provision_success(unit: str, fingerprint: str, ctx: RunContext) -> None:
    if _is_dry_run(ctx):
        return
    cache = _load_provision_cache()
    cache[unit] = {
        "success": True,
        "fingerprint": fingerprint,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _save_provision_cache(cache, ctx)


def _jq(data: Mapping[str, Any], *keys: str) -> Any:
    cur: Any = data
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return ""
        cur = cur[k]
    return "" if cur is None else cur


def _missing_what_if_outputs(data: ProvisionOutputs, required: list[str]) -> list[str]:
    """Return the required upstream output paths that are missing from ``data``."""
    return [p for p in required if not _jq(data, *p.split("."))]
