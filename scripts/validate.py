#!/usr/bin/env python3
"""Validate MemoryWell Bicep templates and provisioned Azure resources.

Single entry point for the former validate-*.sh scripts. Targets:
  bicep      (default) compile every Bicep file in infra/
  resources  read-only probes of provisioned Azure resources

Usage:
  validate.py [target] [flags]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
BASE_NAME = RG_NAME = SHARED_ACR_NAME = SUBSCRIPTION_ID = ""
from _log import (  # noqa: E402
    endgroup,
    error,
    group,
    info,
    init_command_log,
    log_vars,
    run,
    step,
    success,
    warn,
)

OUTPUTS_FILE = ROOT / ".provision-outputs.json"


def _select_bicep_compiler(mode: str) -> str | None:
    if mode == "auto":
        if subprocess.run(["which", "az"], capture_output=True).returncode == 0:  # NOSONAR
            mode = "az"
        elif subprocess.run(["which", "bicep"], capture_output=True).returncode == 0:  # NOSONAR
            mode = "bicep"
        else:
            error("Neither 'az' nor 'bicep' is on PATH.")
            return None
    if mode not in ("az", "bicep"):
        error(f"Unknown BICEP_MODE: {mode}")
        return None
    return mode


def _run_bicep(mode: str, bicep_file: Path) -> subprocess.CompletedProcess:
    if mode == "az":
        return subprocess.run(  # NOSONAR
            ["az", "bicep", "build", "--file", str(bicep_file), "--stdout"],
            capture_output=True,
            text=True,
        )
    return subprocess.run(  # NOSONAR
        ["bicep", "build", str(bicep_file), "--stdout"], capture_output=True, text=True
    )


def _run_bicep_params(mode: str, param_file: Path) -> subprocess.CompletedProcess:
    if mode == "bicep":
        return subprocess.run(  # NOSONAR
            ["bicep", "build-params", str(param_file), "--stdout"],
            capture_output=True,
            text=True,
        )
    return subprocess.run(  # NOSONAR
        ["az", "bicep", "build-params", "--file", str(param_file), "--stdout"],
        capture_output=True,
        text=True,
    )


def _build_one_bicep(bicep_file: Path, mode: str, outdir_path: Path, root: Path) -> bool:
    rel = bicep_file.relative_to(root)
    group(f"build {rel}")
    out = (outdir_path / rel).with_suffix(".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = _run_bicep(mode, bicep_file)
        if r.returncode != 0:
            raise RuntimeError(r.stderr)
        out.write_text(r.stdout)
        success(f"ok {rel}")
        ok = True
    except Exception:
        error(f"build failed: {rel}")
        ok = False
    endgroup()
    return ok


def _build_one_param(param_file: Path, mode: str, outdir_path: Path, root: Path) -> bool:
    rel = param_file.relative_to(root)
    group(f"build-params {rel}")
    out = (outdir_path / rel).with_suffix(".parameters.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = _run_bicep_params(mode, param_file)
        if r.returncode != 0:
            raise RuntimeError(r.stderr)
        out.write_text(r.stdout)
        success(f"ok {rel}")
        ok = True
    except Exception:
        error(f"build-params failed: {rel}")
        ok = False
    endgroup()
    return ok


def validate_bicep(outdir: str = "build/bicep", skip_params: bool = False) -> int:
    init_command_log("validate-bicep")

    outdir_path = Path(outdir)
    if not outdir_path.is_absolute():
        outdir_path = ROOT / outdir_path

    mode = _select_bicep_compiler(os.environ.get("BICEP_MODE", "auto"))
    if mode is None:
        return 1

    info(f"Compiler: {mode}")
    info(f"Output: {outdir_path}")

    failures = 0
    count = 0

    bicep_files = sorted((ROOT / "infra").rglob("*.bicep"))
    for f in bicep_files:
        count += 1
        if not _build_one_bicep(f, mode, outdir_path, ROOT):
            failures += 1

    if not skip_params:
        param_files = sorted((ROOT / "infra").rglob("*.bicepparam"))
        for f in param_files:
            count += 1
            if not _build_one_param(f, mode, outdir_path, ROOT):
                failures += 1

    step("Summary")
    log_vars(
        "Compiler=" + mode, f"Files={count}", f"Failed={failures}", "Output=" + str(outdir_path)
    )
    if failures > 0:
        error(f"{failures} of {count} file(s) failed to build.")
        return 1
    success(f"All {count} file(s) compiled cleanly.")
    return 0


def _outputs_get(outputs_file: Path, path: str) -> str:
    if not outputs_file.is_file():
        return ""
    try:
        data = json.loads(outputs_file.read_text())
    except json.JSONDecodeError:
        return ""
    cur = data
    for part in path.strip(".").split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return ""
    return "" if cur is None else str(cur)


_SAFE_HOST_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$")


def _is_safe_host(host: str) -> bool:
    if not host or "/" in host or "?" in host or "#" in host or "@" in host:
        return False
    return bool(_SAFE_HOST_RE.match(host))


def _validated_request(url: str) -> tuple[int, str]:
    """Validate the URL host and issue a GET, returning (status_code, body).

    Centralises SSRF protection (host allow-list via ``_is_safe_host``) and
    request/response logging so callers do not invoke ``urllib`` directly.
    """
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not _is_safe_host(host):
        error(f"Refusing request to unsafe URL: {url}")
        return 0, ""
    info(f"Requesting {url}")
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            body = resp.read().decode()
            code = resp.status
            info(f"Response {code} from {host}")
            return code, body
    except Exception as exc:
        warn(f"Request failed for {url}: {exc}")
        return 0, ""


def _probe_function_app(app: str, rg_name: str) -> tuple[int, int]:
    """Return (failures, skips) delta."""
    if not app:
        info("Function App: skipped (not provisioned yet).")
        return 0, 1
    r = subprocess.run(  # NOSONAR
        [
            "az",
            "functionapp",
            "show",
            "--name",
            app,
            "--resource-group",
            rg_name,
            "--query",
            "name",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        info(f"Function App {app}: skipped (not provisioned yet).")
        return 0, 1
    r2 = subprocess.run(  # NOSONAR
        [
            "az",
            "functionapp",
            "show",
            "--name",
            app,
            "--resource-group",
            rg_name,
            "--query",
            "properties.state",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    state = (r2.stdout or "").strip()
    if state == "Running":
        success(f"Function App {app}: Running.")
        return 0, 0
    error(f"Function App {app}: state={state or 'unknown'}.")
    return 1, 0


def _probe_container_app(app: str, rg_name: str) -> tuple[int, int]:
    if not app:
        info("Container App: skipped (not provisioned yet).")
        return 0, 1
    r = subprocess.run(  # NOSONAR
        [
            "az",
            "containerapp",
            "show",
            "--name",
            app,
            "--resource-group",
            rg_name,
            "--query",
            "properties.runningStatus",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    status = (r.stdout or "").strip()
    if status in ("Running", "Ready"):
        success(f"Container App {app}: {status}.")
        return 0, 0
    error(f"Container App {app}: runningStatus={status or 'unknown'}.")
    return 1, 0


def _probe_acr(shared_acr_name: str) -> tuple[int, int]:
    r = subprocess.run(  # NOSONAR
        ["az", "acr", "show", "--name", shared_acr_name, "--query", "name", "-o", "tsv"],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        info(f"ACR {shared_acr_name}: skipped (not provisioned yet).")
        return 0, 1
    rr = subprocess.run(  # NOSONAR
        ["az", "acr", "check-health", "--name", shared_acr_name, "--yes", "--ignore-errors"],
        capture_output=True,
        text=True,
    )
    if rr.returncode == 0:
        success(f"ACR {shared_acr_name}: healthy.")
        return 0, 0
    error(f"ACR {shared_acr_name}: health check failed.")
    return 1, 0


def _probe_api(fqdn: str) -> tuple[int, int]:
    if not fqdn:
        info("API: skipped (container app not provisioned yet).")
        return 0, 1
    if not _is_safe_host(fqdn):
        error(f"API host is not a valid hostname: {fqdn}")
        return 1, 0
    failures = 0
    skips = 0
    for path in ("/health", "/ready"):
        code, body = _validated_request(f"https://{fqdn}{path}")
        if code == 200:
            try:
                status = json.loads(body).get("status", "")
            except Exception:
                status = ""
            if status == "ok":
                success(f"API {path}: HTTP 200 (status=ok).")
            else:
                error(f"API {path}: HTTP 200 but status={status or '<missing>'}.")
                failures += 1
        else:
            error(f"API {path}: HTTP {code}.")
            failures += 1
    return failures, skips


def _probe_bff(bff_fqdn: str) -> tuple[int, int]:
    if not bff_fqdn:
        info("BFF: skipped (not provisioned yet).")
        return 0, 1
    if not _is_safe_host(bff_fqdn):
        error(f"BFF host is not a valid hostname: {bff_fqdn}")
        return 1, 0
    code, body = _validated_request(f"https://{bff_fqdn}/api/openapi.json")
    if code != 200:
        error(f"BFF /api/openapi.json: HTTP {code}.")
        return 1, 0
    try:
        json.loads(body)
        if '"openapi"' in body:
            success("BFF /api/openapi.json: HTTP 200 (valid OpenAPI).")
            return 0, 0
        error("BFF /api/openapi.json: HTTP 200 but body is not valid OpenAPI.")
        return 1, 0
    except Exception:
        error("BFF /api/openapi.json: HTTP 200 but body is not valid OpenAPI.")
        return 1, 0


def _probe_web(web_url: str) -> tuple[int, int]:
    if not web_url:
        info("Web app: skipped (not provisioned yet).")
        return 0, 1
    from urllib.parse import urlparse

    parsed = urlparse(web_url)
    if parsed.scheme != "https" or not _is_safe_host(parsed.hostname or ""):
        error(f"Web app URL is not a safe https URL: {web_url}")
        return 1, 0
    code, _body = _validated_request(web_url)
    if code == 200:
        success(f"Web app {web_url}: HTTP 200.")
        return 0, 0
    error(f"Web app {web_url}: HTTP {code}.")
    return 1, 0


def validate_resources() -> int:
    global BASE_NAME, RG_NAME, SHARED_ACR_NAME, SUBSCRIPTION_ID
    try:
        import _common as _c

        BASE_NAME = _c.BASE_NAME
        RG_NAME = _c.RG_NAME
        SHARED_ACR_NAME = _c.SHARED_ACR_NAME
        SUBSCRIPTION_ID = _c.SUBSCRIPTION_ID
    except Exception:
        pass
    init_command_log("validate-resources")
    outputs_file = ROOT / ".provision-outputs.json"

    def outputs_get(path: str) -> str:
        return _outputs_get(outputs_file, path)

    failures = 0
    skips = 0
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

    r = subprocess.run(  # NOSONAR
        [
            "az",
            "group",
            "list",
            "--query",
            f"[?starts_with(name, 'rg-{BASE_NAME}-')].name",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    groups = [g for g in (r.stdout or "").splitlines() if g.strip()]
    if not groups:
        success("Provisioning state: no resource groups found (nothing deployed yet).")
    else:
        check_bin = str(Path(__file__).resolve().parent / "check")
        for g in groups:
            rr = subprocess.run([check_bin, "--rg", g], capture_output=True, text=True)  # NOSONAR
            rc = rr.returncode
            if rc == 0:
                info(f"Resource group {g}: absent.")
                skips += 1
            elif rc == 2:
                success(f"Resource group {g}: all Succeeded.")
            else:
                error(f"Resource group {g}: not all Succeeded.")
                failures += 1

    f_delta, s_delta = _probe_function_app(outputs_get(".functions.functionAppName"), RG_NAME)
    failures += f_delta
    skips += s_delta
    f_delta, s_delta = _probe_function_app(outputs_get(".bff.functionAppName"), RG_NAME)
    failures += f_delta
    skips += s_delta

    f_delta, s_delta = _probe_container_app(outputs_get(".containerapp.appName"), RG_NAME)
    failures += f_delta
    skips += s_delta

    f_delta, s_delta = _probe_acr(SHARED_ACR_NAME)
    failures += f_delta
    skips += s_delta

    f_delta, s_delta = _probe_api(outputs_get(".containerapp.fqdn"))
    failures += f_delta
    skips += s_delta

    f_delta, s_delta = _probe_bff(outputs_get(".bff.functionAppFqdn"))
    failures += f_delta
    skips += s_delta

    f_delta, s_delta = _probe_web(outputs_get(".containerapp.webAppUrl"))
    failures += f_delta
    skips += s_delta

    step("Summary")
    info(f"Skipped (not yet provisioned): {skips}")
    if failures == 0:
        success("All checks passed.")
    else:
        error(f"{failures} check(s) FAILED.")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="validate.py")
    parser.add_argument("target", nargs="?", default="bicep", choices=["bicep", "resources"])
    parser.add_argument("--outdir", default="build/bicep")
    parser.add_argument("--skip-params", action="store_true")
    args = parser.parse_args(argv)
    if args.target == "bicep":
        return validate_bicep(args.outdir, args.skip_params)
    return validate_resources()


if __name__ == "__main__":
    sys.exit(main())
