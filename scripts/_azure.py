"""Azure CLI helpers for the MemoryWell scripts (port of _azure.sh).

Thin Python wrappers around `az` that preserve the bash semantics and exit
codes. Commands are executed via the shared `_log.run*` helpers so traces and
logs are recorded identically.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

try:
    from ._common import CACHE_DIR, SUBSCRIPTION_ID, VAULT_NAME
    from ._log import (
        DRY_RUN_DELAY,
        endgroup,
        error,
        group,
        info,
        progress_wait,
        run_capture,
        warn,
    )
except ImportError:
    from _common import CACHE_DIR, SUBSCRIPTION_ID, VAULT_NAME
    from _log import (
        DRY_RUN_DELAY,
        endgroup,
        error,
        group,
        info,
        progress_wait,
        run_capture,
        warn,
    )

SUBSCRIPTION_NAME_FILE = CACHE_DIR / f"memorywell-subscription-name-{SUBSCRIPTION_ID}"

LAST_DEPLOYMENT_OUTPUT = ""


def subscription_name(refresh: bool = False) -> str:
    env_name = os.environ.get("SUBSCRIPTION_NAME")
    if env_name and not refresh:
        return env_name
    if refresh or not (
        SUBSCRIPTION_NAME_FILE.is_file() and SUBSCRIPTION_NAME_FILE.stat().st_size > 0
    ):
        result = run_capture(
            "az",
            "account",
            "show",
            "--subscription",
            SUBSCRIPTION_ID,
            "--query",
            "name",
            "-o",
            "tsv",
        )
        name = (result.stdout or "").strip() or "(unknown)"
        SUBSCRIPTION_NAME_FILE.write_text(name)
    return SUBSCRIPTION_NAME_FILE.read_text().strip()


def group_exists(rg: str) -> str:
    """Return 'true'/'false'. Raise RuntimeError on az failure/unexpected output."""
    result = run_capture("az", "group", "exists", "--name", rg, "-o", "tsv")
    out = (result.stdout or "").strip()
    if result.returncode != 0:
        error(f"Could not check whether resource group {rg} exists (see above).")
        raise RuntimeError("group exists failed")
    if out not in ("true", "false"):
        error(f"Unexpected 'az group exists' output for {rg}: {out}")
        raise RuntimeError("unexpected group exists output")
    return out


def vault_is_soft_deleted() -> bool:
    r = run_capture(
        "az",
        "keyvault",
        "list-deleted",
        "--query",
        f"[?name=='{VAULT_NAME}'].name",
        "-o",
        "tsv",
    )
    out = (r.stdout or "").strip()
    return VAULT_NAME in out


def _outputs_ready(out: str, expected_fields: int) -> bool:
    if not out:
        return False
    fields = out.split("\t")
    if len(fields) != expected_fields:
        return False
    if any(f == "" for f in fields):
        return False
    if "\t\t" in out or out.endswith("\t") or out.startswith("\t"):
        return False
    return True


def _fetch_outputs_once(deployment_name: str, query: str) -> str:
    r = run_capture(
        "az",
        "deployment",
        "sub",
        "show",
        "--name",
        deployment_name,
        "--query",
        query,
        "-o",
        "tsv",
    )
    return (r.stdout or "").replace("\r", "").rstrip("\n").replace("\n", "\t")


def _report_missing_outputs(deployment_name: str) -> None:
    error("Deployment missing expected outputs: " + deployment_name)
    run_capture(
        "az",
        "deployment",
        "sub",
        "show",
        "--name",
        deployment_name,
        "--query",
        "properties.outputs",
        "-o",
        "json",
    )


def fetch_deployment_outputs(
    deployment_name: str, query: str, expected_fields: int, max_attempts: int = 10, delay: int = 10
) -> str:
    try:
        from ._log import DRY_RUN as _DRY
    except ImportError:
        from _log import DRY_RUN as _DRY
    if _DRY:
        if "registryName" in query or "loginServer" in query:
            return "acrmemwell\tacrmemwell.azurecr.io"
        return "\t".join(["mock"] * expected_fields)
    attempt = 1
    while True:
        out = _fetch_outputs_once(deployment_name, query)
        if _outputs_ready(out, expected_fields):
            return out
        if attempt >= max_attempts:
            _report_missing_outputs(deployment_name)
            raise RuntimeError("deployment outputs missing")
        warn(
            f"Attempt {attempt}/{max_attempts}: outputs not yet available, retrying in {delay}s..."
        )
        time.sleep(delay)
        attempt += 1


def _elapsed_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds // 60}m{seconds % 60}s"


def _prepare_tempfiles():
    out_fd, out_file = tempfile.mkstemp(prefix="memorywell-deploy-out.", dir=str(CACHE_DIR))
    err_fd, err_file = tempfile.mkstemp(prefix="memorywell-deploy-err.", dir=str(CACHE_DIR))
    os.close(out_fd)
    os.close(err_fd)
    return out_file, err_file


def _poll_deployment_state(deployment_name: str) -> str:
    st = run_capture(
        "az",
        "deployment",
        "sub",
        "show",
        "--name",
        deployment_name,
        "--query",
        "properties.provisioningState",
        "-o",
        "tsv",
        report_failure=False,
    )
    return (st.stdout or "").strip() or "unknown"


def _read_file_safe(path) -> str:
    try:
        return Path(path).read_text() if Path(path).is_file() else ""
    except Exception:
        return ""


def _append_to_log(log_path, data) -> None:
    if not log_path or not data:
        return
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(data)


def _flush_output(out_file, err_file):
    import sys as _sys

    out_data = _read_file_safe(out_file)
    err_data = _read_file_safe(err_file)

    try:
        from ._log import _append_run_log as _arl
    except ImportError:
        from _log import _append_run_log as _arl
    _arl("deployment stdout", out_data)
    if out_data and os.environ.get("VERBOSE", "0") == "1":
        _sys.stdout.write(out_data)

    _arl("deployment stderr", err_data)
    if err_data and os.environ.get("VERBOSE", "0") == "1":
        _sys.stderr.write(err_data)


def run_deployment(
    rg_name: str, deployment_name: str, *az_args: str, poll_seconds: int = 15
) -> int:
    """Run `az deployment sub ...` with heartbeats. Returns exit code."""
    if not rg_name.startswith("rg-"):
        error(f"Expected a resource group name (rg-…) as the first argument, got: {rg_name}")
        error(f"The deployment name is the second argument: {deployment_name}")
        return 64

    is_what_if = "what-if" in az_args

    out_file, err_file = _prepare_tempfiles()

    cmd = ["az", "deployment", "sub", *az_args]
    try:
        from ._log import log_cmd
    except ImportError:
        from _log import log_cmd

    log_cmd(*cmd)
    proc = subprocess.Popen(cmd, stdout=open(out_file, "w"), stderr=open(err_file, "w"))
    elapsed = 0
    rc = 0
    if is_what_if:
        info("What-if submitted; no resources are created, so reporting elapsed time only.")
    else:
        info(f"Deployment {deployment_name} submitted; polling {rg_name} every {poll_seconds}s.")

    try:
        try:
            from ._log import IS_TTY as _TTY
        except ImportError:
            from _log import IS_TTY as _TTY
        _tty_wait = bool(_TTY) and os.environ.get("GITHUB_ACTIONS") != "true"
        if _tty_wait:
            # Prefer a transient loading symbol over polling lines on TTYs.
            ctx = progress_wait("Deployment submitted; waiting for completion...")
        else:
            ctx = None
        if ctx is not None:
            ctx.__enter__()
        try:
            from ._log import DRY_RUN as _DRY
        except ImportError:
            from _log import DRY_RUN as _DRY
        if _DRY:
            try:
                time.sleep(DRY_RUN_DELAY)
            finally:
                if ctx is not None:
                    ctx.__exit__(None, None, None)
            for p in (out_file, err_file):
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:
                    pass
            return 0
        try:
            while proc.poll() is None:
                time.sleep(poll_seconds)
                if proc.poll() is not None:
                    break
                elapsed += poll_seconds
                if _tty_wait:
                    # Keep periodic (60s) state diagnostics silent-ish: skip.
                    continue
                if is_what_if:
                    info(f"  still running after ~{_elapsed_label(elapsed)}...")
                    continue
                state = _poll_deployment_state(deployment_name)
                msg = (
                    f"  still running after ~{_elapsed_label(elapsed)} (deployment state: {state})."
                )
                info(msg)
                if elapsed % 60 == 0:
                    group(f"Resource group {rg_name}")
                    try:
                        import sys as _sys

                        _sys.path.insert(0, str(Path(__file__).resolve().parent))
                        from check import run_state_check  # type: ignore

                        run_state_check(rg_name, summary=False)
                    except Exception:
                        check_bin = str(Path(__file__).resolve().parent / "check")
                        run_capture(check_bin, "--rg", rg_name)
                    endgroup()
        finally:
            if ctx is not None:
                ctx.__exit__(None, None, None)
        rc = proc.returncode or 0
    except KeyboardInterrupt:
        proc.kill()
        raise

    _flush_output(out_file, err_file)

    try:
        _combined = ""
        for p in (out_file, err_file):
            _combined += _read_file_safe(p) + "\\n"
        global LAST_DEPLOYMENT_OUTPUT
        LAST_DEPLOYMENT_OUTPUT = _combined
    except Exception:
        pass

    for p in (out_file, err_file):
        try:
            Path(p).unlink(missing_ok=True)
        except Exception:
            pass

    if rc != 0:
        try:
            from ._log import error as _err
        except ImportError:
            from _log import error as _err

        _err(f"az deployment sub {deployment_name} exited {rc}; see its output above.")
    return rc
