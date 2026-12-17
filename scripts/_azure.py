"""Azure CLI helpers for the MemoryWell scripts (port of _azure.sh).

Thin Python wrappers around `az` that preserve the bash semantics and exit
codes. Commands are executed via the shared `_log.run*` helpers so traces and
logs are recorded identically.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

try:
    from ._common import CACHE_DIR, SUBSCRIPTION_ID, VAULT_NAME
    from ._log import endgroup, error, group, info, run, run_capture, run_hide_stderr, warn
except ImportError:
    from _common import CACHE_DIR, SUBSCRIPTION_ID, VAULT_NAME
    from _log import endgroup, error, group, info, run, run_capture, run_hide_stderr, warn

SUBSCRIPTION_NAME_FILE = CACHE_DIR / f"memorywell-subscription-name-{SUBSCRIPTION_ID}"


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
    run("az", "group", "exists", "--name", rg, "-o", "tsv")
    # run() doesn't capture; re-run quietly to get output
    result = subprocess.run(  # NOSONAR
        ["az", "group", "exists", "--name", rg, "-o", "tsv"],
        capture_output=True,
        text=True,
    )
    out = (result.stdout or "").strip()
    if result.returncode != 0:
        error(f"Could not check whether resource group {rg} exists (see above).")
        raise RuntimeError("group exists failed")
    if out not in ("true", "false"):
        error(f"Unexpected 'az group exists' output for {rg}: {out}")
        raise RuntimeError("unexpected group exists output")
    return out


def vault_is_soft_deleted() -> bool:
    run_hide_stderr(
        "az", "keyvault", "list-deleted", "--query", f"[?name=='{VAULT_NAME}'].name", "-o", "tsv"
    )
    # run_hide_stderr returns rc; need output. Re-run capture.
    r = subprocess.run(  # NOSONAR
        ["az", "keyvault", "list-deleted", "--query", f"[?name=='{VAULT_NAME}'].name", "-o", "tsv"],
        capture_output=True,
        text=True,
    )
    out = (r.stdout or "").strip()
    return VAULT_NAME in out


def fetch_deployment_outputs(
    deployment_name: str, query: str, expected_fields: int, max_attempts: int = 10, delay: int = 10
) -> str:
    import time as _t

    attempt = 1
    while True:
        run_hide_stderr(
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
        # capture output separately
        r = subprocess.run(  # NOSONAR
            [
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
            ],
            capture_output=True,
            text=True,
        )
        out = (r.stdout or "").replace("\r", "").rstrip("\n").replace("\n", "\t")
        if out:
            fields = out.split("\t")
            has_empty = False
            if len(fields) != expected_fields:
                has_empty = True
            else:
                for f in fields:
                    if f == "":
                        has_empty = True
                        break
            if "\t\t" in out or out.endswith("\t") or out.startswith("\t"):
                has_empty = True
            if not has_empty:
                return out
        if attempt >= max_attempts:
            msg = "Deployment missing expected outputs: " + deployment_name
            error(msg)
            run_hide_stderr(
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
            raise RuntimeError("deployment outputs missing")
        warn(
            f"Attempt {attempt}/{max_attempts}: outputs not yet available, retrying in {delay}s..."
        )
        _t.sleep(delay)
        attempt += 1


def run_deployment(
    rg_name: str, deployment_name: str, *az_args: str, poll_seconds: int = 15
) -> int:
    """Run `az deployment sub ...` with heartbeats. Returns exit code."""
    if not rg_name.startswith("rg-"):
        error(f"Expected a resource group name (rg-…) as the first argument, got: {rg_name}")
        error(f"The deployment name is the second argument: {deployment_name}")
        return 64

    is_what_if = "what-if" in az_args
    import tempfile

    out_fd, out_file = tempfile.mkstemp(prefix="memorywell-deploy-out.", dir=str(CACHE_DIR))
    err_fd, err_file = tempfile.mkstemp(prefix="memorywell-deploy-err.", dir=str(CACHE_DIR))
    os.close(out_fd)
    os.close(err_fd)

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
        while proc.poll() is None:
            time.sleep(poll_seconds)
            if proc.poll() is not None:
                break
            elapsed += poll_seconds
            if is_what_if:
                info(f"  still running after ~{_elapsed_label(elapsed)}...")
                continue
            # deployment state
            st = subprocess.run(  # NOSONAR
                [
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
                ],
                capture_output=True,
                text=True,
            )
            state = (st.stdout or "").strip() or "unknown"
            info(f"  still running after ~{_elapsed_label(elapsed)} (deployment state: {state}).")
            if elapsed % 60 == 0:
                group(f"Resource group {rg_name}")
                try:
                    import sys as _sys

                    _sys.path.insert(0, str(Path(__file__).resolve().parent))
                    from check import run_state_check  # type: ignore

                    run_state_check(rg_name, summary=False)
                except Exception:
                    # fall back to shim
                    check_bin = str(Path(__file__).resolve().parent / "check")
                    subprocess.run([check_bin, "--rg", rg_name], check=False)  # NOSONAR
                endgroup()
        rc = proc.returncode or 0
    except KeyboardInterrupt:
        proc.kill()
        raise
    finally:
        pass

    # flush output
    try:
        out_data = Path(out_file).read_text() if Path(out_file).is_file() else ""
    except Exception:
        out_data = ""
    try:
        err_data = Path(err_file).read_text() if Path(err_file).is_file() else ""
    except Exception:
        err_data = ""
    import sys

    if out_data:
        try:
            from ._log import STDOUT_LOG as _sl
        except ImportError:
            from _log import STDOUT_LOG as _sl

        if _sl:
            Path(_sl).parent.mkdir(parents=True, exist_ok=True)
            with open(_sl, "a", encoding="utf-8") as f:
                f.write(out_data)
        if os.environ.get("VERBOSE", "0") == "1":
            sys.stdout.write(out_data)
    if err_data:
        try:
            from ._log import STDERR_LOG as _el
        except ImportError:
            from _log import STDERR_LOG as _el

        if _el:
            Path(_el).parent.mkdir(parents=True, exist_ok=True)
            with open(_el, "a", encoding="utf-8") as f:
                f.write(err_data)
        if os.environ.get("VERBOSE", "0") == "1":
            sys.stderr.write(err_data)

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


def _elapsed_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds // 60}m{seconds % 60}s"
