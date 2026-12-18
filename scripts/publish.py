#!/usr/bin/env python3
"""Publish MemoryWell deployable artifacts.

Single entry point for the former publish-* scripts. Targets:
  all         (default) containers, functions, bff, web (publish-all)
  containers  container images (+ optional app update)
  functions   .NET isolated Functions
  bff         .NET isolated BFF
  web         web micro-frontends

Usage:
  publish.py                       # interactive menu (TTY) or 'all' (non-TTY)
  publish.py [target] [flags]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import (
    BASE_NAME,
    ENVIRONMENT,
    FUNCTION_APP_NAME,
    RG_NAME,
    ROOT,
    SHARED_ACR_NAME,
    SUBSCRIPTION_ID,
    login_server,
)
from _log import (
    action,
    debug,
    error,
    info,
    init_command_log,
    log_vars,
    progress_wait,
    run,
    run_capture,
    step,
    success,
    warn,
)

OUTPUTS_FILE = ROOT / ".provision-outputs.json"
PUBLISH_CACHE_FILE = ROOT / ".publish-cache.json"


def _dir_fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    skip_dirs = {".git", "bin", "obj", "node_modules", "__pycache__", "dist", "out"}
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.is_file() and not any(part in skip_dirs for part in p.relative_to(path).parts):
                # Only fingerprint source/config files, not build artifacts.
                src_suffixes = {
                    ".cs",
                    ".csproj",
                    ".json",
                    ".config",
                    ".xml",
                    ".props",
                    ".targets",
                    ".razor",
                    ".html",
                    ".ts",
                    ".js",
                }
                if p.suffix.lower() in src_suffixes or p.name in {"Dockerfile", ".env"}:
                    try:
                        h.update(str(p.relative_to(path)).encode())
                        h.update(p.read_bytes())
                    except OSError:
                        h.update(b"<unreadable>")
    elif path.is_file():
        try:
            h.update(path.read_bytes())
        except OSError:
            h.update(b"<unreadable>")
    return h.hexdigest()


def _load_publish_cache() -> dict[str, Any]:
    if PUBLISH_CACHE_FILE.is_file():
        try:
            return json.loads(PUBLISH_CACHE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_publish_cache(data: dict[str, Any]) -> None:
    try:
        PUBLISH_CACHE_FILE.write_text(json.dumps(data, indent=2) + "\n")
    except OSError:
        pass


def _should_skip_publish(unit: str, fingerprint: str, ignore_cache: bool = False) -> bool:
    if ignore_cache:
        return False
    try:
        from _log import DRY_RUN as _DRY
    except ImportError:
        from ._log import DRY_RUN as _DRY
    if _DRY:
        return False
    cache = _load_publish_cache()
    entry = cache.get(unit)
    if not isinstance(entry, dict) or not entry.get("success"):
        return False
    if entry.get("fingerprint") != fingerprint:
        return False
    return True


def _record_publish_success(unit: str, fingerprint: str) -> None:
    try:
        from _log import DRY_RUN as _DRY
    except ImportError:
        from ._log import DRY_RUN as _DRY
    if _DRY:
        return
    cache = _load_publish_cache()
    cache[unit] = {"success": True, "fingerprint": fingerprint}
    _save_publish_cache(cache)


def _load_outputs() -> dict[str, Any]:
    if OUTPUTS_FILE.is_file():
        try:
            return json.loads(OUTPUTS_FILE.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def _bruno_set_var(path: Path, var: str, value: str) -> bool:
    """Port of _bruno.sh bruno_set_var."""
    text = path.read_text() if path.is_file() else ""
    lines = text.splitlines(keepends=True)
    i = 0
    found = False
    while i < len(lines):
        if f"name: {var}" in lines[i]:
            j = i + 1
            while j < len(lines) and "value:" not in lines[j]:
                j += 1
            if j < len(lines):
                indent = lines[j][: len(lines[j]) - len(lines[j].lstrip())]
                lines[j] = f"{indent}value: {value}\n"
                found = True
            break
        i += 1
    if found:
        path.write_text("".join(lines))
    return found


def _app_name_for_role(role: str) -> str:
    if role == "-":
        return ""
    if role == "":
        return f"ca-{BASE_NAME}-{ENVIRONMENT}"
    return f"ca-{BASE_NAME}-{ENVIRONMENT}-{role}"


def _parse_manifest(manifest) -> dict | None:
    try:
        return json.loads(manifest.read_text())
    except json.JSONDecodeError:
        error(f"Invalid container manifest: {manifest.relative_to(ROOT)}")
        return None


def _normalize_manifest(m: dict, name: str):
    image = m.get("image") or name
    context = m.get("context", ".")
    dockerfile = m.get("dockerfile", "Dockerfile")
    app_role = m.get("appRole", "-")
    if app_role is None or app_role == "":
        app_role = ""
    if "appRole" not in m:
        app_role = "-"
    health_path = m.get("healthPath", "")
    bruno_var = m.get("brunoVar", "")
    if not image:
        image = name
    if not context:
        context = "."
    if not dockerfile:
        dockerfile = "Dockerfile"
    return image, context, dockerfile, app_role, health_path, bruno_var


def _validate_manifest_fields(image, app_role, health_path, bruno_var, manifest) -> bool:
    if not re.match(r"^[a-z0-9]+([._/-][a-z0-9]+)*$", image):
        error(f"Invalid image name '{image}' in {manifest.relative_to(ROOT)}")
        return False
    if app_role not in ("-", "") and not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", app_role):
        error(f"Invalid appRole '{app_role}' in {manifest.relative_to(ROOT)}")
        return False
    if health_path and not re.match(r"^/[\w/.-]*$", health_path):
        error(f"Invalid healthPath '{health_path}'")
        return False
    if bruno_var and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", bruno_var):
        error(f"Invalid brunoVar '{bruno_var}'")
        return False
    return True


def _resolve_context(container_dir, context, dockerfile) -> Path | None:
    context_path = (container_dir / context).resolve()
    try:
        context_path.relative_to(ROOT)
    except ValueError:
        error(f"Build context escapes {ROOT}")
        return None
    if not context_path.is_dir():
        error(f"Build context '{context}' does not exist")
        return None
    if not (context_path / dockerfile).is_file():
        error(f"Dockerfile '{dockerfile}' not found")
        return None
    return context_path


def _process_manifest(manifest, only, seen_images):
    """Validate one manifest; return collected tuple, 'skip', or None on error."""
    container_dir = manifest.parent
    name = container_dir.name
    m = _parse_manifest(manifest)
    if m is None:
        return None
    image, context, dockerfile, app_role, health_path, bruno_var = _normalize_manifest(m, name)

    if image in seen_images:
        error(f"Duplicate image '{image}'")
        return None
    if not _validate_manifest_fields(image, app_role, health_path, bruno_var, manifest):
        return None
    seen_images.add(image)

    context_path = _resolve_context(container_dir, context, dockerfile)
    if context_path is None:
        return None

    if only and name not in only and image not in only:
        return "skip"

    return name, image, context_path, dockerfile, app_role, health_path, bruno_var


def _collect_entries(manifests, only, seen_images):
    entries = []
    for manifest in manifests:
        processed = _process_manifest(manifest, only, seen_images)
        if processed is None:
            return None
        if processed == "skip":
            continue
        entries.append(processed)
    return entries


def _collect_containers(only: list[str]) -> tuple | None:
    """Discover and validate container manifests. Return collected lists or None on error."""
    manifests: list[Path] = []
    for pattern in ("*/container.json", "*/*/container.json"):
        manifests.extend(sorted(ROOT.glob(pattern)))

    seen_images: set = set()
    entries = _collect_entries(manifests, only, seen_images)
    if entries is None:
        return None

    dirs: list[str] = []
    images: list[str] = []
    contexts: list[Path] = []
    dockerfiles: list[str] = []
    app_roles: list[str] = []
    health_paths: list[str] = []
    bruno_vars: list[str] = []
    for entry in entries:
        name, image, context_path, dockerfile, app_role, health_path, bruno_var = entry
        dirs.append(name)
        images.append(image)
        contexts.append(context_path)
        dockerfiles.append(dockerfile)
        app_roles.append(app_role)
        health_paths.append(health_path)
        bruno_vars.append(bruno_var)

    if only and not dirs:
        error(f"No container matched: {' '.join(only)}")
        return None
    if not dirs:
        error(f"No containers discovered under {ROOT}")
        return None

    return dirs, images, contexts, dockerfiles, app_roles, health_paths, bruno_vars


def _print_container_list(dirs, images, dockerfiles, app_roles, health_paths, bruno_vars) -> None:
    for i, d in enumerate(dirs):
        info(
            f"  {d:12s} {images[i]:22s} {dockerfiles[i]:18s} "
            f"{_app_name_for_role(app_roles[i]) or '<none>':22s} "
            f"{health_paths[i] or '<none>':14s} "
            f"{bruno_vars[i] or '<none>'}"
        )


def _dry_run_containers(dirs, contexts, dockerfiles, images, tag, image_tag) -> None:
    for i in range(len(dirs)):
        info(
            f"  (cd {contexts[i]} && az acr build -r {SHARED_ACR_NAME} "
            f"--file {dockerfiles[i]} -t {images[i]}:{tag} "
            f"-t {images[i]}:{image_tag} .)"
        )


def _wait_for_health(url: str, max_attempts: int = 12) -> bool:
    import re
    import urllib.request
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$", host):
        error(f"Refusing health check for unsafe URL: {url}")
        return False
    if "/" in host or "?" in host or "#" in host or "@" in host:
        error(f"Refusing health check for unsafe URL: {url}")
        return False
    step(f"Waiting for {url} ...")
    for attempt in range(1, max_attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:  # NOSONAR
                if 200 <= resp.status < 400:
                    success(f"  Healthy: {url}")
                    return True
        except Exception:
            pass
        warn(f"  Attempt {attempt}/{max_attempts} failed, retrying in 5s...")
        time.sleep(5)
    error(f"Health check failed after {max_attempts} attempts: {url}")
    return False


def _fetch_deployment_info() -> tuple[str, str] | None:
    # Prefer registry info recorded during provisioning. A cache-hit provision
    # run skips the shared deployment entirely, so its outputs cannot be
    # fetched afterwards by deployment name.
    shared = _load_outputs().get("shared") or {}
    registry = shared.get("registryName") or SHARED_ACR_NAME
    login_srv = shared.get("loginServer") or ""
    if not login_srv:
        r = run_capture(
            "az",
            "acr",
            "show",
            "--name",
            registry,
            "--query",
            "loginServer",
            "-o",
            "tsv",
            report_failure=False,
        )
        if r.returncode == 0:
            login_srv = (r.stdout or "").strip()
    if not login_srv:
        error(f"Could not resolve the ACR login server for {registry}.")
        return None
    log_vars(f"REGISTRY={registry}", f"LOGIN_SERVER={login_srv}")
    if login_server() != login_srv:
        error("Login server mismatch")
        return None
    return registry, login_srv


def _update_container_apps(dirs, images, app_roles, health_paths, bruno_vars, image_tag) -> None:
    r = run_capture(
        "az",
        "group",
        "show",
        "--name",
        RG_NAME,
        "--query",
        "properties.provisioningState",
        "-o",
        "tsv",
    )
    if r.returncode != 0:
        error(f"Resource group {RG_NAME} does not exist. Run provision-env first.")
        return
    if (r.stdout or "").strip() == "Deleting":
        error("Resource group is still deleting.")
        return

    info_result = _fetch_deployment_info()
    if info_result is None:
        return
    _registry, login_srv = info_result

    bruno_dev_env = ROOT / "bruno" / "environments" / "dev.yml"
    bruno_updated = False

    bruno_updated = False

    for i in range(len(dirs)):
        updated = _update_one_app(
            i,
            images,
            app_roles,
            health_paths,
            bruno_vars,
            image_tag,
            login_srv,
            bruno_dev_env,
        )
        if updated:
            bruno_updated = True

    if bruno_updated:
        success("Bruno dev environment updated.")
    success("Container deployment completed successfully.")


def _update_one_app(
    i,
    images,
    app_roles,
    health_paths,
    bruno_vars,
    image_tag,
    login_srv,
    bruno_dev_env,
) -> bool:
    app_role = app_roles[i]
    if app_role == "-":
        return False
    app_name = _app_name_for_role(app_role)
    r = run_capture(
        "az",
        "containerapp",
        "show",
        "--name",
        app_name,
        "--resource-group",
        RG_NAME,
        "--query",
        "properties.configuration.ingress.fqdn",
        "-o",
        "tsv",
    )
    app_fqdn = (r.stdout or "").strip()
    if r.returncode != 0 or not app_fqdn:
        warn(f"  Container App {app_name} not found or has no ingress; skipping {images[i]}")
        return False
    step(f"Deploying {app_name} ({login_srv}/{images[i]}:{image_tag})...")
    run(
        "az",
        "containerapp",
        "update",
        "--name",
        app_name,
        "--resource-group",
        RG_NAME,
        "--image",
        f"{login_srv}/{images[i]}:{image_tag}",
    )
    hp = health_paths[i]
    if hp:
        _wait_for_health(f"https://{app_fqdn}{hp}")
    bv = bruno_vars[i]
    bruno_updated = False
    if bv and bruno_dev_env.is_file():
        if _bruno_set_var(bruno_dev_env, bv, f"https://{app_fqdn}"):
            success(f"  Bruno {bv} -> https://{app_fqdn}")
            bruno_updated = True
        else:
            warn(f"  Bruno variable '{bv}' not found")
    elif bv:
        warn("  Bruno dev environment not found")
    return bruno_updated


# ---------------------------------------------------------------------------
# containers
# ---------------------------------------------------------------------------
def publish_containers(
    tag: str = "latest",
    update_apps: bool = False,
    only: list[str] | None = None,
    list_only: bool = False,
    dry_run: bool = False,
) -> int:
    init_command_log("publish-containers")
    only = only or []

    collected = _collect_containers(only)
    if collected is None:
        return 1
    dirs, images, contexts, dockerfiles, app_roles, health_paths, bruno_vars = collected

    success(f"Discovered {len(dirs)} container(s): {' '.join(dirs)}")

    if list_only:
        _print_container_list(dirs, images, dockerfiles, app_roles, health_paths, bruno_vars)
        return 0

    image_tag = f"{ENVIRONMENT}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-publish"

    if dry_run:
        _dry_run_containers(dirs, contexts, dockerfiles, images, tag, image_tag)
        return 0

    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

    for i in range(len(dirs)):
        step(f"Building and pushing {images[i]} image to ACR...")
        rc = run(
            "az",
            "acr",
            "build",
            "-r",
            SHARED_ACR_NAME,
            "--file",
            dockerfiles[i],
            "-t",
            f"{images[i]}:{tag}",
            "-t",
            f"{images[i]}:{image_tag}",
            ".",
            cwd=str(contexts[i]),
        )
        if rc != 0:
            return rc

    if not update_apps:
        success(f"Container images built and pushed with tags: {tag}, {image_tag}")
        success("Run with --update-apps to update Container Apps and run health checks.")
        return 0

    _update_container_apps(dirs, images, app_roles, health_paths, bruno_vars, image_tag)
    return 0


def _ensure_dotnet_runtime(project_dir: Path) -> None:
    """Ensure local.settings.json declares the .NET isolated worker runtime.

    `func azure functionapp publish` infers the worker runtime from
    local.settings.json; a stale/missing value (e.g. 'python') makes the CLI
    refuse to publish a .NET project. Repair the file in place, preserving
    any other settings.
    """
    settings_path = project_dir / "local.settings.json"
    data: dict[str, Any] = {}
    if settings_path.is_file():
        try:
            data = json.loads(settings_path.read_text())
        except (json.JSONDecodeError, OSError):
            data = {}
    data.setdefault("IsEncrypted", False)
    values = data.setdefault("Values", {})
    if not isinstance(values, dict):
        values = {}
        data["Values"] = values
    values["FUNCTIONS_WORKER_RUNTIME"] = "dotnet-isolated"
    settings_path.write_text(json.dumps(data, indent=2) + "\n")


def publish_functions(ignore_cache: bool = False) -> int:
    init_command_log("publish-functions")
    _fp = _dir_fingerprint(ROOT / "backends" / "functions")
    if _should_skip_publish("publish:functions", _fp, ignore_cache):
        success("Skipping publish-functions: code unchanged [cache-hit].")
        return 0
    _ensure_dotnet_runtime(ROOT / "backends" / "functions")
    if run_capture("which", "func").returncode != 0:
        error("Azure Functions Core Tools (func) not found.")
        error("Install it with: npm install -g azure-functions-core-tools@4 --unsafe-perm")
        return 1

    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

    with action(f"Checking {FUNCTION_APP_NAME} prerequisites..."):
        debug(f"Checking resource group {RG_NAME}...")
        r = run_capture(
            "az",
            "group",
            "show",
            "--name",
            RG_NAME,
            "--query",
            "properties.provisioningState",
            "-o",
            "tsv",
        )
        if r.returncode != 0:
            error(f"Resource group {RG_NAME} does not exist. Run provision first.")
            return 1
        if (r.stdout or "").strip() == "Deleting":
            error("Resource group is still deleting.")
            return 1

        debug(f"Checking Function App {FUNCTION_APP_NAME}...")
        r = run_capture(
            "az",
            "functionapp",
            "show",
            "--name",
            FUNCTION_APP_NAME,
            "--resource-group",
            RG_NAME,
            "--query",
            "properties.state",
            "-o",
            "tsv",
        )
        app_state = (r.stdout or "").strip()
        if r.returncode != 0 or not app_state:
            error(f"Function App {FUNCTION_APP_NAME} not found in {RG_NAME}.")
            error("Deploy the infrastructure first: provision.py env --bicep-only")
            return 1
        success(f"Function App state: {app_state}")

    csproj = ROOT / "backends" / "functions" / "MemoryWell.Functions.csproj"
    if not csproj.is_file():
        error(f"Missing {csproj}")
        return 1

    with action(f"Publishing .NET isolated Functions to {FUNCTION_APP_NAME}..."):
        with progress_wait(f"publishing {FUNCTION_APP_NAME}"):
            rc = run(
                "func",
                "azure",
                "functionapp",
                "publish",
                FUNCTION_APP_NAME,
                "--dotnet-version",
                "10.0",
                cwd=str(ROOT / "backends" / "functions"),
            )
    if rc != 0:
        return rc

    step("Reading the deployed hostname...")
    r = run_capture(
        "az",
        "functionapp",
        "show",
        "--name",
        FUNCTION_APP_NAME,
        "--resource-group",
        RG_NAME,
        "--query",
        "properties.defaultHostName",
        "-o",
        "tsv",
    )
    hostname = (r.stdout or "").strip()
    if not hostname:
        warn(f"Could not read defaultHostName for {FUNCTION_APP_NAME}.")
    else:
        log_vars(
            "FunctionApp=" + FUNCTION_APP_NAME,
            "Hostname=" + hostname,
            "LogUrl=https://" + hostname + "/api/log",
        )
        bruno_dev_env = ROOT / "bruno" / "environments" / "dev.yml"
        if bruno_dev_env.is_file():
            if _bruno_set_var(bruno_dev_env, "fns_url", f"https://{hostname}"):
                success(f"  Bruno fns_url -> https://{hostname}")
            else:
                warn("  Bruno variable 'fns_url' not found")
        else:
            warn("  Bruno dev environment not found")
    success(f"Function App code published: {FUNCTION_APP_NAME}")
    _record_publish_success("publish:functions", _fp)
    return 0


def publish_bff(outputs_path: str | None = None, ignore_cache: bool = False) -> int:
    init_command_log("publish-bff")
    _fp = _dir_fingerprint(ROOT / "bffs" / "web-bff")
    if _should_skip_publish("publish:bff", _fp, ignore_cache):
        success("Skipping publish-bff: code unchanged [cache-hit].")
        return 0
    _ensure_dotnet_runtime(ROOT / "bffs" / "web-bff")
    if outputs_path:
        candidate = Path(outputs_path).resolve()
        if ROOT.resolve() not in candidate.parents and candidate != OUTPUTS_FILE.resolve():
            error("outputs path must be within the repository root")
            return 1
        outputs = candidate
    else:
        outputs = OUTPUTS_FILE  # NOSONAR
    if outputs.is_file():
        try:
            bff_app_name = json.loads(outputs.read_text()).get("bff", {}).get("functionAppName", "")
        except json.JSONDecodeError:
            bff_app_name = ""
    if not bff_app_name:
        bff_app_name = os.environ.get("BFF_FUNCTION_APP_NAME", "")
    if not bff_app_name:
        error("BFF function app name must be provided via outputs or BFF_FUNCTION_APP_NAME")
        return 1
    if run_capture("which", "func").returncode != 0:
        error("Azure Functions Core Tools (func) not found.")
        return 1
    with action(f"Publishing .NET isolated BFF to {bff_app_name}..."):
        with progress_wait(f"publishing {bff_app_name}"):
            rc = run(
                "func",
                "azure",
                "functionapp",
                "publish",
                bff_app_name,
                "--dotnet-version",
                "10.0",
                cwd=str(ROOT / "bffs" / "web-bff"),
            )
    if rc != 0:
        return rc
    success("Published .NET isolated BFF")
    _record_publish_success("publish:bff", _fp)
    return 0


def _deploy_remote(app: str, storage_account: str, root: Path) -> int:
    if not storage_account:
        info(f"Skipping remote {app} upload: storage not set")
        return 0
    step(f"Building remote {app}...")
    rc = run(
        "pnpm",
        "exec",
        "nx",
        "build",
        app,
        cwd=str(root),
        env={**os.environ, "CI": "true"},
    )
    if rc != 0:
        return rc
    step(f"Uploading remote {app} to $web/remotes/{app}...")
    rc = run(
        "az",
        "storage",
        "blob",
        "upload-batch",
        "--account-name",
        storage_account,
        "--auth-mode",
        "login",
        "--destination",
        "$web",
        "--destination-path",
        f"remotes/{app}",
        "--source",
        str(root / "dist" / "apps" / app / "browser"),
        "--overwrite",
    )
    return rc


def _ensure_storage_access(storage_account: str) -> None:
    """Grant blob data access to the interactive principal in dev.

    `az storage blob upload --auth-mode login` needs a data-plane role; the
    deployment identity has none by default. Grants are dev-only and skipped
    silently when the principal or account cannot be resolved.
    """
    if ENVIRONMENT != "dev" or not storage_account:
        return
    r = run_capture(
        "az",
        "storage",
        "account",
        "show",
        "--name",
        storage_account,
        "--resource-group",
        RG_NAME,
        "--query",
        "id",
        "-o",
        "tsv",
        report_failure=False,
    )
    scope = (r.stdout or "").strip() if r.returncode == 0 else ""
    if not scope:
        return
    role = "Storage Blob Data Contributor"
    sp_oid = os.environ.get("DEPLOYMENT_SP_OBJECT_ID")
    if sp_oid:
        run(
            "az",
            "role",
            "assignment",
            "create",
            "--role",
            role,
            "--assignee-object-id",
            sp_oid,
            "--assignee-principal-type",
            "ServicePrincipal",
            "--scope",
            scope,
        )
    u = run_capture(
        "az", "ad", "signed-in-user", "show", "--query", "id", "-o", "tsv", report_failure=False
    )
    oid = (u.stdout or "").strip() if u.returncode == 0 else ""
    if oid:
        run(
            "az",
            "role",
            "assignment",
            "create",
            "--role",
            role,
            "--assignee-object-id",
            oid,
            "--assignee-principal-type",
            "User",
            "--scope",
            scope,
        )
    else:
        warn("No signed-in user found; skipping the interactive storage grant.")


def _storage_data_access_ok(storage_account: str) -> bool:
    r = run_capture(
        "az",
        "storage",
        "container",
        "list",
        "--account-name",
        storage_account,
        "--auth-mode",
        "login",
        "--query",
        "length(@)",
        "-o",
        "tsv",
        report_failure=False,
    )
    return r.returncode == 0


def _wait_for_storage_access(
    storage_account: str,
    timeout: int = 300,
    interval: int = 15,
) -> bool:
    """Poll until the granted blob role has propagated (dev only, 5m max)."""
    if ENVIRONMENT != "dev" or not storage_account:
        return True
    waited = 0
    while True:
        if _storage_data_access_ok(storage_account):
            if waited:
                success(f"Storage data access available after ~{waited}s.")
            return True
        if waited >= timeout:
            warn(f"Storage data access not available after {timeout}s; uploads may fail.")
            return False
        warn(f"Waiting for storage role assignment to propagate ({waited}s/{timeout}s)...")
        time.sleep(interval)
        waited += interval


def publish_web(outputs_path: str | None = None) -> int:
    init_command_log("publish-web")
    if outputs_path:
        candidate = Path(outputs_path).resolve()
        if ROOT.resolve() not in candidate.parents and candidate != OUTPUTS_FILE.resolve():
            error("outputs path must be within the repository root")
            return 1
        outputs = candidate
    else:
        outputs = OUTPUTS_FILE  # NOSONAR
    data = {}
    if outputs.is_file():
        try:
            data = json.loads(outputs.read_text())
        except json.JSONDecodeError:
            data = {}
    storage_account = (
        os.environ.get("MFE_STORAGE_ACCOUNT")
        or data.get("storage", {}).get("storageAccountName", "")
        or data.get("foundation", {}).get("storageAccountName", "")
    )
    remotes_base_url = os.environ.get("REMOTES_BASE_URL", "")
    apps_to_deploy = os.environ.get("PUBLISH_APPS", "all")

    _ensure_storage_access(storage_account)
    _wait_for_storage_access(storage_account)

    remotes = [
        "web-dashboard",
        "web-timeline",
        "web-capture",
        "web-chat",
        "web-review",
        "web-admin",
        "web-admin-invite-claim",
    ]

    if storage_account and not remotes_base_url:
        run(
            "az",
            "storage",
            "blob",
            "service-properties",
            "update",
            "--account-name",
            storage_account,
            "--auth-mode",
            "login",
            "--static-website",
            "--index-document",
            "index.html",
        )
        r = run_capture(
            "az",
            "storage",
            "account",
            "show",
            "--name",
            storage_account,
            "--resource-group",
            RG_NAME,
            "--query",
            "primaryEndpoints.web",
            "-o",
            "tsv",
        )
        web_endpoint = (r.stdout or "").strip()
        if web_endpoint:
            remotes_base_url = web_endpoint.rstrip("/") + "/remotes"

    if apps_to_deploy == "all" or "web-shell" in apps_to_deploy:
        rc = _deploy_web_shell(
            base_name=BASE_NAME,
            rg_name=RG_NAME,
            remotes_base_url=remotes_base_url,
            data=data,
            root=ROOT,
        )
        if rc != 0:
            return rc

    for remote in remotes:
        if apps_to_deploy == "all" or remote in apps_to_deploy:
            rc = _deploy_remote(remote, storage_account, ROOT)
            if rc != 0:
                return rc

    success("Published web micro-frontends")
    return 0


def _deploy_web_shell(base_name, rg_name, remotes_base_url, data, root) -> int:
    step("Acquiring SWA token...")
    r = run_capture(
        "az",
        "staticwebapp",
        "secrets",
        "list",
        "--name",
        f"web-{base_name}",
        "--resource-group",
        rg_name,
        "--query",
        "properties.apiKey",
        "-o",
        "tsv",
    )
    token = (r.stdout or "").strip()
    step("Building web-shell...")
    rc = run(
        "pnpm",
        "exec",
        "nx",
        "build",
        "web-shell",
        cwd=str(root),
        env={**os.environ, "CI": "true"},
    )
    if rc != 0:
        return rc
    shell_dist = root / "dist" / "apps" / "web-shell" / "browser"
    manifest = shell_dist / "federation.manifest.prod.json"
    if remotes_base_url and manifest.is_file():
        content = manifest.read_text()
        content = content.replace("__REMOTES_BASE_URL__", remotes_base_url)
        (shell_dist / "federation.manifest.json").write_text(content)
    step("Deploying web-shell to Azure Static Web Apps...")
    rc = run(
        "npx",
        "-y",
        "@azure/static-web-apps-cli",
        "deploy",
        str(shell_dist),
        "--deployment-token",
        token,
        "--env",
        "production",
    )
    if rc != 0:
        return rc
    bff_app_name = data.get("bff", {}).get("functionAppName", "")
    if bff_app_name:
        rc = _link_bff(base_name, rg_name, bff_app_name)
        if rc != 0:
            return rc
    return 0


def _link_bff(base_name, rg_name, bff_app_name) -> int:
    step("Linking BFF as bring-your-own API...")
    r1 = run_capture("az", "account", "show", "--query", "id", "-o", "tsv")
    sub_id = (r1.stdout or "").strip()
    bff_resource_id = (
        f"/subscriptions/{sub_id}/resourceGroups/{rg_name}"
        f"/providers/Microsoft.Web/sites/{bff_app_name}"
    )
    r2 = run_capture(
        "az",
        "staticwebapp",
        "show",
        "--name",
        f"web-{base_name}",
        "--resource-group",
        rg_name,
        "--query",
        "location",
        "-o",
        "tsv",
    )
    region = (r2.stdout or "").strip()
    rc = run(
        "az",
        "staticwebapp",
        "backends",
        "link",
        "--name",
        f"web-{base_name}",
        "--resource-group",
        rg_name,
        "--backend-resource-id",
        bff_resource_id,
        "--backend-region",
        region,
    )
    return rc


def publish_all() -> int:
    init_command_log("publish-all")
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)
    step("Publishing containers...")
    rc = publish_containers(tag="latest", update_apps=True)
    if rc != 0:
        return rc
    step("Publishing Functions...")
    rc = publish_functions()
    if rc != 0:
        return rc
    step("Publishing BFF...")
    rc = publish_bff()
    if rc != 0:
        return rc
    step("Publishing web...")
    rc = publish_web()
    if rc != 0:
        return rc
    success("All publishes completed successfully.")
    return 0


def _interactive_menu() -> list[str]:
    try:
        import questionary
    except ImportError:
        warn("questionary missing; defaulting to 'all'.")
        return ["all"]
    target = questionary.select(
        "What would you like to publish?",
        choices=[
            questionary.Choice("all — containers, functions, bff, web", value="all"),
            questionary.Choice("containers", value="containers"),
            questionary.Choice("functions", value="functions"),
            questionary.Choice("bff", value="bff"),
            questionary.Choice("web", value="web"),
        ],
    ).ask()
    if target is None:
        sys.exit(0)
    info("Equivalent command: publish.py " + target)
    return [target]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="publish.py", description="Publish MemoryWell artifacts.")
    p.add_argument(
        "target", nargs="?", default=None, choices=["all", "containers", "functions", "bff", "web"]
    )
    p.add_argument("--tag", default="latest")
    p.add_argument("--update-apps", action="store_true")
    p.add_argument("--only", action="append", default=[])
    p.add_argument("--list", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--outputs", default=None)
    p.add_argument(
        "--ignore-cache",
        "--no-cache",
        action="store_true",
        help="Ignore cached publish results and re-run.",
    )
    p.add_argument(
        "--clear-cache",
        action="store_true",
        help="Delete publish cache file before running.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv and sys.stdin.isatty():
        argv = _interactive_menu()
    if not argv:
        argv = ["all"]
    args = build_parser().parse_args(argv)

    if getattr(args, "clear_cache", False):
        try:
            (ROOT / ".publish-cache.json").unlink(missing_ok=True)
        except OSError:
            pass

    if args.target == "containers":
        return publish_containers(
            tag=args.tag,
            update_apps=args.update_apps,
            only=args.only,
            list_only=args.list,
            dry_run=args.dry_run,
        )
    if args.target == "functions":
        return publish_functions(ignore_cache=args.ignore_cache)
    if args.target == "bff":
        return publish_bff(args.outputs, ignore_cache=args.ignore_cache)
    if args.target == "web":
        return publish_web(args.outputs)
    return publish_all()


if __name__ == "__main__":
    sys.exit(main())
