"""Probe utilities for `validate resources`.

Each probe is a small, self-contained unit that inspects one aspect of the
deployed Azure estate and reports a (failures, skips) delta. A common
``Probe`` base class keeps them substitutable (LSP) and lets new probes be
added without touching the runner (OCP).
"""

from __future__ import annotations

import abc
import json
import os
import re
import time
import urllib.request
from urllib.parse import urlparse

try:
    from ._log import error, info, run_capture, success, warn
except ImportError:
    from _log import error, info, run_capture, success, warn

_SAFE_HOST_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$")

PROBE_MAX_ATTEMPTS = int(os.environ.get("PROBE_MAX_ATTEMPTS", "3"))
PROBE_RETRY_DELAY = float(os.environ.get("PROBE_RETRY_DELAY", "0"))


def _is_safe_host(host: str) -> bool:
    if not host or "/" in host or "?" in host or "#" in host or "@" in host:
        return False
    return bool(_SAFE_HOST_RE.match(host))


def _validated_request(url: str) -> tuple[int, str]:
    """Validate the URL host and issue a GET, returning (status_code, body).

    Single call site for ``urllib`` (SonarQube S5144) with host validation
    and request/response logging.
    """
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


class Probe(abc.ABC):
    """Abstract base for a single read-only validation probe."""

    name: str = "probe"

    @abc.abstractmethod
    def run(self) -> tuple[int, int]:
        """Execute the probe; return (failures_delta, skips_delta)."""


class FunctionAppProbe(Probe):
    name = "function-app"

    def __init__(self, app: str, rg_name: str) -> None:
        self.app = app
        self.rg_name = rg_name

    def run(self) -> tuple[int, int]:
        if not self.app:
            info("Function App: skipped (not provisioned yet).")
            return 0, 1
        r = run_capture(
            "az",
            "functionapp",
            "show",
            "--name",
            self.app,
            "--resource-group",
            self.rg_name,
            "--query",
            "name",
            "-o",
            "tsv",
            report_failure=False,
        )
        if r.returncode != 0:
            info(f"Function App {self.app}: skipped (not provisioned yet).")
            return 0, 1
        r2 = run_capture(
            "az",
            "functionapp",
            "show",
            "--name",
            self.app,
            "--resource-group",
            self.rg_name,
            "--query",
            "properties.state",
            "-o",
            "tsv",
            report_failure=False,
        )
        state = (r2.stdout or "").strip()
        if state == "Running":
            success(f"Function App {self.app}: Running.")
            return 0, 0
        error(f"Function App {self.app}: state={state or 'unknown'}.")
        return 1, 0


class ContainerAppProbe(Probe):
    name = "container-app"

    def __init__(self, app: str, rg_name: str) -> None:
        self.app = app
        self.rg_name = rg_name

    def run(self) -> tuple[int, int]:
        if not self.app:
            info("Container App: skipped (not provisioned yet).")
            return 0, 1
        r = run_capture(
            "az",
            "containerapp",
            "show",
            "--name",
            self.app,
            "--resource-group",
            self.rg_name,
            "--query",
            "properties.runningStatus",
            "-o",
            "tsv",
            report_failure=False,
        )
        status = (r.stdout or "").strip()
        if status in ("Running", "Ready"):
            success(f"Container App {self.app}: {status}.")
            return 0, 0
        error(f"Container App {self.app}: runningStatus={status or 'unknown'}.")
        return 1, 0


class AcrProbe(Probe):
    name = "acr"

    def __init__(self, shared_acr_name: str) -> None:
        self.shared_acr_name = shared_acr_name

    def run(self) -> tuple[int, int]:
        r = run_capture(
            "az",
            "acr",
            "show",
            "--name",
            self.shared_acr_name,
            "--query",
            "name",
            "-o",
            "tsv",
            report_failure=False,
        )
        if r.returncode != 0:
            info(f"ACR {self.shared_acr_name}: skipped (not provisioned yet).")
            return 0, 1
        rr = run_capture(
            "az",
            "acr",
            "check-health",
            "--name",
            self.shared_acr_name,
            "--yes",
            "--ignore-errors",
            report_failure=False,
        )
        if rr.returncode == 0:
            success(f"ACR {self.shared_acr_name}: healthy.")
            return 0, 0
        error(f"ACR {self.shared_acr_name}: health check failed.")
        return 1, 0


class ApiProbe(Probe):
    name = "api"

    def __init__(self, fqdn: str) -> None:
        self.fqdn = fqdn

    def run(self) -> tuple[int, int]:
        if not self.fqdn:
            info("API: skipped (container app not provisioned yet).")
            return 0, 1
        if not _is_safe_host(self.fqdn):
            error(f"API host is not a valid hostname: {self.fqdn}")
            return 1, 0
        failures = 0
        for path in ("/health", "/ready"):
            code, body = 0, ""
            for attempt in range(1, PROBE_MAX_ATTEMPTS + 1):
                code, body = _validated_request(f"https://{self.fqdn}{path}")
                if code == 200:
                    break
                if attempt < PROBE_MAX_ATTEMPTS:
                    warn(
                        f"API {path}: attempt {attempt}/{PROBE_MAX_ATTEMPTS} "
                        f"failed (HTTP {code}); retrying..."
                    )
                    time.sleep(PROBE_RETRY_DELAY)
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
                error(f"API {path}: HTTP {code} after {PROBE_MAX_ATTEMPTS} attempt(s).")
                failures += 1
        return failures, 0


class BffProbe(Probe):
    name = "bff"

    def __init__(self, bff_fqdn: str) -> None:
        self.bff_fqdn = bff_fqdn

    def run(self) -> tuple[int, int]:
        if not self.bff_fqdn:
            info("BFF: skipped (not provisioned yet).")
            return 0, 1
        if not _is_safe_host(self.bff_fqdn):
            error(f"BFF host is not a valid hostname: {self.bff_fqdn}")
            return 1, 0
        code, body = 0, ""
        for attempt in range(1, PROBE_MAX_ATTEMPTS + 1):
            code, body = _validated_request(f"https://{self.bff_fqdn}/api/openapi.json")
            if code == 200:
                break
            if attempt < PROBE_MAX_ATTEMPTS:
                warn(
                    f"BFF: attempt {attempt}/{PROBE_MAX_ATTEMPTS} failed (HTTP {code}); retrying..."
                )
                time.sleep(PROBE_RETRY_DELAY)
        if code != 200:
            error(f"BFF /api/openapi.json: HTTP {code} after {PROBE_MAX_ATTEMPTS} attempt(s).")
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


class WebProbe(Probe):
    name = "web"

    def __init__(self, web_url: str) -> None:
        self.web_url = web_url

    def run(self) -> tuple[int, int]:
        if not self.web_url:
            info("Web app: skipped (not provisioned yet).")
            return 0, 1
        parsed = urlparse(self.web_url)
        if parsed.scheme != "https" or not _is_safe_host(parsed.hostname or ""):
            error(f"Web app URL is not a safe https URL: {self.web_url}")
            return 1, 0
        code, _body = 0, ""
        for attempt in range(1, PROBE_MAX_ATTEMPTS + 1):
            code, _body = _validated_request(self.web_url)
            if code == 200:
                break
            if attempt < PROBE_MAX_ATTEMPTS:
                warn(
                    f"Web: attempt {attempt}/{PROBE_MAX_ATTEMPTS} failed (HTTP {code}); retrying..."
                )
                time.sleep(PROBE_RETRY_DELAY)
        if code == 200:
            success(f"Web app {self.web_url}: HTTP 200.")
            return 0, 0
        error(f"Web app {self.web_url}: HTTP {code} after {PROBE_MAX_ATTEMPTS} attempt(s).")
        return 1, 0
