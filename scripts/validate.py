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
import subprocess
import sys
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
)

OUTPUTS_FILE = ROOT / ".provision-outputs.json"


def validate_bicep(outdir: str = "build/bicep", skip_params: bool = False) -> int:
    init_command_log("validate-bicep")

    outdir_path = Path(outdir)
    if not outdir_path.is_absolute():
        outdir_path = ROOT / outdir_path

    # compiler selection
    mode = os.environ.get("BICEP_MODE", "auto")
    if mode == "auto":
        if subprocess.run(["which", "az"], capture_output=True).returncode == 0:  # NOSONAR
            mode = "az"
        elif subprocess.run(["which", "bicep"], capture_output=True).returncode == 0:  # NOSONAR
            mode = "bicep"
        else:
            error("Neither 'az' nor 'bicep' is on PATH.")
            return 1
    if mode not in ("az", "bicep"):
        error(f"Unknown BICEP_MODE: {mode}")
        return 64

    info(f"Compiler: {mode}")
    info(f"Output: {outdir_path}")

    failures = 0
    count = 0

    bicep_files = sorted((ROOT / "infra").rglob("*.bicep"))
    for f in bicep_files:
        count += 1
        rel = f.relative_to(ROOT)
        group(f"build {rel}")
        out = outdir_path / rel
        out = out.with_suffix(".json")
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            if mode == "az":
                r = subprocess.run(  # NOSONAR
                    ["az", "bicep", "build", "--file", str(f), "--stdout"],
                    capture_output=True,
                    text=True,
                )
            else:
                r = subprocess.run(  # NOSONAR
                    ["bicep", "build", str(f), "--stdout"], capture_output=True, text=True
                )
            if r.returncode != 0:
                raise RuntimeError(r.stderr)
            out.write_text(r.stdout)
            success(f"ok {rel}")
        except Exception:
            error(f"build failed: {rel}")
            failures += 1
        endgroup()

    if not skip_params:
        param_files = sorted((ROOT / "infra").rglob("*.bicepparam"))
        for f in param_files:
            count += 1
            rel = f.relative_to(ROOT)
            group(f"build-params {rel}")
            out = outdir_path / rel
            out = out.with_suffix(".parameters.json")
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                if mode == "bicep":
                    r = subprocess.run(  # NOSONAR
                        ["bicep", "build-params", str(f), "--stdout"],
                        capture_output=True,
                        text=True,
                    )
                else:
                    r = subprocess.run(  # NOSONAR
                        ["az", "bicep", "build-params", "--file", str(f), "--stdout"],
                        capture_output=True,
                        text=True,
                    )
                if r.returncode != 0:
                    raise RuntimeError(r.stderr)
                out.write_text(r.stdout)
                success(f"ok {rel}")
            except Exception:
                error(f"build-params failed: {rel}")
                failures += 1
            endgroup()

    step("Summary")
    log_vars(
        "Compiler=" + mode, f"Files={count}", f"Failed={failures}", "Output=" + str(outdir_path)
    )
    if failures > 0:
        error(f"{failures} of {count} file(s) failed to build.")
        return 1
    success(f"All {count} file(s) compiled cleanly.")
    return 0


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
    # port of validate-resources.sh checks (read-only)
    import urllib.request

    OUTPUTS_FILE_LOCAL = ROOT / ".provision-outputs.json"

    def outputs_get(path: str) -> str:
        if not OUTPUTS_FILE_LOCAL.is_file():
            return ""
        try:
            data = json.loads(OUTPUTS_FILE_LOCAL.read_text())
        except json.JSONDecodeError:
            return ""
        cur = data
        for part in path.strip(".").split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return ""
        return "" if cur is None else str(cur)

    failures = 0
    skips = 0
    run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

    def fail(msg):
        nonlocal failures
        error(msg)
        failures += 1

    def skip(msg):
        nonlocal skips
        info(msg)
        skips += 1

    # provisioning state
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
        for g in groups:
            check_bin = str(Path(__file__).resolve().parent / "check")
            rr = subprocess.run([check_bin, "--rg", g], capture_output=True, text=True)  # NOSONAR
            rc = rr.returncode
            if rc == 0:
                skip(f"Resource group {g}: absent.")
            elif rc == 2:
                success(f"Resource group {g}: all Succeeded.")
            else:
                fail(f"Resource group {g}: not all Succeeded.")

    # function apps
    for app in (outputs_get(".functions.functionAppName"), outputs_get(".bff.functionAppName")):
        if not app:
            skip("Function App: skipped (not provisioned yet).")
            continue
        r = subprocess.run(  # NOSONAR
            [
                "az",
                "functionapp",
                "show",
                "--name",
                app,
                "--resource-group",
                RG_NAME,
                "--query",
                "name",
                "-o",
                "tsv",
            ],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            skip(f"Function App {app}: skipped (not provisioned yet).")
            continue
        r2 = subprocess.run(  # NOSONAR
            [
                "az",
                "functionapp",
                "show",
                "--name",
                app,
                "--resource-group",
                RG_NAME,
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
        else:
            fail(f"Function App {app}: state={state or 'unknown'}.")

    # container app
    app = outputs_get(".containerapp.appName")
    if not app:
        skip("Container App: skipped (not provisioned yet).")
    else:
        r = subprocess.run(  # NOSONAR
            [
                "az",
                "containerapp",
                "show",
                "--name",
                app,
                "--resource-group",
                RG_NAME,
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
        else:
            fail(f"Container App {app}: runningStatus={status or 'unknown'}.")

    # acr
    r = subprocess.run(  # NOSONAR
        ["az", "acr", "show", "--name", SHARED_ACR_NAME, "--query", "name", "-o", "tsv"],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        skip(f"ACR {SHARED_ACR_NAME}: skipped (not provisioned yet).")
    else:
        rr = subprocess.run(  # NOSONAR
            ["az", "acr", "check-health", "--name", SHARED_ACR_NAME, "--yes", "--ignore-errors"],
            capture_output=True,
            text=True,
        )
        if rr.returncode == 0:
            success(f"ACR {SHARED_ACR_NAME}: healthy.")
        else:
            fail(f"ACR {SHARED_ACR_NAME}: health check failed.")

    # api health
    fqdn = outputs_get(".containerapp.fqdn")
    if not fqdn:
        skip("API: skipped (container app not provisioned yet).")
    else:
        for path in ("/health", "/ready"):
            try:
                with urllib.request.urlopen(f"https://{fqdn}{path}", timeout=20) as resp:  # NOSONAR
                    body = resp.read().decode()
                    code = resp.status
            except Exception:
                code = "000"
                body = ""
            if code == 200:
                try:
                    status = json.loads(body).get("status", "")
                except Exception:
                    status = ""
                if status == "ok":
                    success(f"API {path}: HTTP 200 (status=ok).")
                else:
                    fail(f"API {path}: HTTP 200 but status={status or '<missing>'}.")
            else:
                fail(f"API {path}: HTTP {code}.")

    # bff openapi
    bff_fqdn = outputs_get(".bff.functionAppFqdn")
    if not bff_fqdn:
        skip("BFF: skipped (not provisioned yet).")
    else:
        try:
            with urllib.request.urlopen(  # NOSONAR
                f"https://{bff_fqdn}/api/openapi.json", timeout=20
            ) as resp:
                body = resp.read().decode()
                code = resp.status
        except Exception:
            code = "000"
            body = ""
        if code != 200:
            fail(f"BFF /api/openapi.json: HTTP {code}.")
        else:
            try:
                json.loads(body)
                if '"openapi"' in body:
                    success("BFF /api/openapi.json: HTTP 200 (valid OpenAPI).")
                else:
                    fail("BFF /api/openapi.json: HTTP 200 but body is not valid OpenAPI.")
            except Exception:
                fail("BFF /api/openapi.json: HTTP 200 but body is not valid OpenAPI.")

    # web app
    web_url = outputs_get(".containerapp.webAppUrl")
    if not web_url:
        skip("Web app: skipped (not provisioned yet).")
    else:
        try:
            with urllib.request.urlopen(web_url, timeout=20) as resp:  # NOSONAR
                code = resp.status
        except Exception:
            code = "000"
        if code == 200:
            success(f"Web app {web_url}: HTTP 200.")
        else:
            fail(f"Web app {web_url}: HTTP {code}.")

    step("Summary")
    info(f"Skipped (not yet provisioned): {skips}")
    if failures == 0:
        success("All checks passed.")
    else:
        error(f"{failures} check(s) FAILED.")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # interactive? validate has no interactive menu requirement beyond default all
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
