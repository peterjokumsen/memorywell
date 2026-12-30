"""Pinned SonarScanner CLI config, invocation and structured scanner evidence."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .sonar_config import SonarConfigError, ScannerPin, load_scanner_pin
from .validation import sanitize_text

SCANNER_TOOL = "sonarscanner-cli"
MODE_FULL = "full-sonarscanner-cli"
MODE_UNKNOWN = "unknown"
MODES = {MODE_FULL, MODE_UNKNOWN}
CLASSIFICATION_FULL = "full-scope"
CLASSIFICATION_UNKNOWN = "unknown"
CLASSIFICATIONS = {CLASSIFICATION_FULL, CLASSIFICATION_UNKNOWN}
DEFAULT_METADATA_PATH = ".sonarqube/report-task.txt"
MAX_REASON_CHARS = 200
MAX_VALUE_CHARS = 500
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_EXTRACTED_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 10_000
DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_TIMEOUT_SECONDS = 120
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
UNSAFE_ARG_PATTERNS = ("sonar.token", "sonar.login", "sonar.password")


class ScannerToolError(RuntimeError):
    """Raised when the pinned SonarScanner tool cannot be verified or installed."""


@dataclass(frozen=True)
class ScannerTool:
    path: Path
    version: str
    cache_root: Path
    cached: bool
    sha256: str


Downloader = Callable[[str, Path], None]


def _bounded(value: Any, default: str, limit: int = MAX_REASON_CHARS) -> str:
    return sanitize_text(str(value or ""), limit) or default


def _allowed(value: Any, allowed: set[str], fallback: str) -> str:
    normalized = str(value or "").strip()
    return normalized if normalized in allowed else fallback


def _proof(env: Mapping[str, str]) -> dict[str, Any]:
    return {
        "eventName": _bounded(env.get("GITHUB_EVENT_NAME"), "unknown", 100),
        "eventRef": _bounded(env.get("GITHUB_REF"), "", 300),
        "candidateSha": _bounded(env.get("CANDIDATE_SHA"), "", 40),
        "baseSha": _bounded(env.get("BASE_SHA"), "", 40),
        "pullRequest": _bounded(env.get("PR_NUMBER"), "", 40),
    }


def scanner_evidence(env: Mapping[str, str]) -> dict[str, Any]:
    """Normalize scanner metadata from the pinned generic CLI scan step."""
    mode = _allowed(env.get("SONAR_SCANNER_MODE"), MODES, MODE_UNKNOWN)
    classification = _allowed(
        env.get("SONAR_SCANNER_CLASSIFICATION"),
        CLASSIFICATIONS,
        CLASSIFICATION_UNKNOWN,
    )
    reason = _bounded(
        env.get("SONAR_SCANNER_REASON"), "scanner-evidence-unavailable"
    )
    tool = _allowed(
        env.get("SONAR_SCANNER_TOOL"),
        {SCANNER_TOOL, MODE_UNKNOWN},
        MODE_UNKNOWN,
    )
    version = _bounded(env.get("SONAR_SCANNER_VERSION"), "", 100)
    metadata_path = _bounded(
        env.get("SONAR_SCANNER_METADATA_PATH"),
        DEFAULT_METADATA_PATH,
        MAX_VALUE_CHARS,
    )
    return {
        "mode": mode,
        "classification": classification,
        "reason": reason,
        "scannerTool": tool,
        "scannerVersion": version,
        "metadataPath": metadata_path,
        "proof": _proof(env),
    }


def is_compatible_nodejs_version(version: str) -> bool:
    """Return whether a Node version is supported for Sonar JS/TS/CSS analysis."""
    raw = str(version or "").strip().lstrip("v")
    match = re.fullmatch(r"([0-9]+)\.([0-9]+)(?:\.[0-9]+)?.*", raw)
    if not match:
        return False
    major, minor = int(match.group(1)), int(match.group(2))
    return major == 24 or (major == 22 and minor >= 12)


def detect_nodejs_executable(
    *,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> str | None:
    node_bin = which("node")
    if not node_bin:
        return None
    try:
        completed = run(
            [node_bin, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return node_bin if is_compatible_nodejs_version(completed.stdout or "") else None


def build_scanner_args(
    *,
    project_key: str,
    organization: str,
    host_url: str,
    metadata_path: str,
    quality_gate_wait: bool = True,
    quality_gate_timeout: int = 300,
    nodejs_executable: str | None = None,
    scm_revision: str | None = None,
    pull_request: Mapping[str, str] | None = None,
    branch_name: str | None = None,
    branch_target: str | None = None,
    working_directory: str | None = None,
    project_base_dir: str | None = None,
) -> list[str]:
    """Build canonical SonarScanner CLI arguments without credentials."""
    args = [
        f"-Dsonar.host.url={host_url}",
        f"-Dsonar.projectKey={project_key}",
        f"-Dsonar.organization={organization}",
        f"-Dsonar.scanner.metadataFilePath={metadata_path}",
    ]
    if project_base_dir:
        args.append(f"-Dsonar.projectBaseDir={project_base_dir}")
    if working_directory:
        args.append(f"-Dsonar.working.directory={working_directory}")
    if quality_gate_wait:
        args.extend(
            [
                "-Dsonar.qualitygate.wait=true",
                f"-Dsonar.qualitygate.timeout={quality_gate_timeout}",
            ]
        )
    if nodejs_executable:
        args.append(f"-Dsonar.nodejs.executable={nodejs_executable}")
    if scm_revision is not None:
        revision = scm_revision.strip().lower()
        if not SHA40_RE.fullmatch(revision):
            raise ScannerToolError("Sonar SCM revision must be a 40-character lowercase commit SHA")
        args.append(f"-Dsonar.scm.revision={revision}")
    if pull_request is not None:
        args.extend(_pull_request_args(pull_request))
    if branch_name:
        args.extend([f"-Dsonar.branch.name={branch_name}"])
    if branch_target:
        args.append(f"-Dsonar.branch.target={branch_target}")
    _reject_unsafe_args(args)
    return args


def _pull_request_args(values: Mapping[str, str]) -> list[str]:
    required = ("key", "branch", "base", "repository")
    missing = [key for key in required if not str(values.get(key, "")).strip()]
    if missing:
        raise ScannerToolError(
            "Sonar pull-request arguments require: " + ", ".join(missing)
        )
    return [
        f"-Dsonar.pullrequest.key={values['key']}",
        f"-Dsonar.pullrequest.branch={values['branch']}",
        f"-Dsonar.pullrequest.base={values['base']}",
        "-Dsonar.pullrequest.provider=github",
        f"-Dsonar.pullrequest.github.repository={values['repository']}",
    ]


def _reject_unsafe_args(args: list[str]) -> None:
    for arg in args:
        lowered = arg.lower()
        if any(marker in lowered for marker in UNSAFE_ARG_PATTERNS):
            raise ScannerToolError("Refusing scanner argument containing credentials")


def _default_downloader(url: str, destination: Path) -> None:
    last_error: Exception | None = None
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            _download_once(url, destination)
            return
        except (OSError, urllib.error.URLError, TimeoutError) as error:
            last_error = error
            if attempt < DOWNLOAD_ATTEMPTS:
                time.sleep(attempt)
    raise ScannerToolError(f"Scanner archive download failed: {last_error}") from last_error


def _download_once(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "memorywell-ci-cli"})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        written = 0
        with destination.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_ARCHIVE_BYTES:
                    raise ScannerToolError(
                        f"Scanner archive exceeds {MAX_ARCHIVE_BYTES} byte limit"
                    )
                handle.write(chunk)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_zip_target(base: Path, info: zipfile.ZipInfo) -> Path:
    name = info.filename
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or ".." in Path(name).parts
        or (info.external_attr >> 16) & 0o170000 == 0o120000
    ):
        raise ScannerToolError(f"Scanner archive contains unsafe path {name!r}")
    target = (base / name).resolve()
    try:
        target.relative_to(base.resolve())
    except ValueError as error:
        raise ScannerToolError(
            f"Scanner archive path escapes extraction root: {name!r}"
        ) from error
    return target


def _extract_zip_safely(archive: Path, destination: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            if not entries or len(entries) > MAX_ARCHIVE_ENTRIES:
                raise ScannerToolError("Scanner archive has an invalid number of entries")
            total = 0
            for info in entries:
                total += info.file_size
                if total > MAX_EXTRACTED_BYTES:
                    raise ScannerToolError("Scanner archive exceeds extracted size limit")
                target = _safe_zip_target(destination, info)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
                mode = (info.external_attr >> 16) & 0o777
                if mode:
                    target.chmod(mode | 0o600)
    except zipfile.BadZipFile as error:
        raise ScannerToolError(f"Invalid scanner archive: {error}") from error


def _cached_scanner(home: Path, expected_sha: str) -> Path | None:
    scanner = home / "bin" / "sonar-scanner"
    marker = home / ".distribution-sha256"
    try:
        marker_value = marker.read_text(encoding="utf-8").strip()
    except OSError:
        marker_value = ""
    if marker_value == expected_sha and scanner.is_file() and os.access(scanner, os.X_OK):
        return scanner
    return None


def ensure_scanner_tool(
    root: Path,
    *,
    pin: ScannerPin | None = None,
    cache_root: Path | None = None,
    downloader: Downloader | None = None,
) -> ScannerTool:
    """Ensure the pinned scanner is verified in the shared CI cache layout."""
    resolved_pin = pin or load_scanner_pin(root, cache_root=cache_root)
    cache = Path(cache_root or resolved_pin.cache_root)
    scan_home = cache / resolved_pin.version
    scanner = _cached_scanner(scan_home, resolved_pin.sha256)
    if scanner is not None:
        return ScannerTool(
            path=scanner,
            version=resolved_pin.version,
            cache_root=cache,
            cached=True,
            sha256=resolved_pin.sha256,
        )
    if scan_home.exists():
        shutil.rmtree(scan_home)
    cache.mkdir(parents=True, exist_ok=True)
    selected_downloader = downloader or _default_downloader
    handle, archive_name = tempfile.mkstemp(prefix=".scanner-", suffix=".zip", dir=cache)
    os.close(handle)
    archive = Path(archive_name)
    extract_dir = Path(tempfile.mkdtemp(prefix=".extract-", dir=cache))
    try:
        selected_downloader(resolved_pin.url, archive)
        actual = _sha256_file(archive)
        if actual != resolved_pin.sha256:
            raise ScannerToolError(
                f"Scanner archive SHA-256 mismatch: expected {resolved_pin.sha256}, got {actual}"
            )
        _extract_zip_safely(archive, extract_dir)
        distribution = extract_dir / f"sonar-scanner-{resolved_pin.version}"
        if not distribution.is_dir():
            raise ScannerToolError(
                f"Scanner archive is missing sonar-scanner-{resolved_pin.version}"
            )
        shutil.move(str(distribution), str(scan_home))
        (scan_home / ".distribution-sha256").write_text(
            resolved_pin.sha256 + "\n", encoding="utf-8"
        )
        installed = scan_home / "bin" / "sonar-scanner"
        if not installed.is_file():
            raise ScannerToolError("Scanner archive did not contain bin/sonar-scanner")
        installed.chmod(0o755)
        return ScannerTool(
            path=installed,
            version=resolved_pin.version,
            cache_root=cache,
            cached=False,
            sha256=resolved_pin.sha256,
        )
    except OSError as error:
        raise ScannerToolError(f"Scanner tool installation failed: {error}") from error
    finally:
        for leftover in (archive, extract_dir):
            if leftover.is_dir():
                shutil.rmtree(leftover, ignore_errors=True)
            else:
                leftover.unlink(missing_ok=True)


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sonar-tool", help="Install or verify the pinned SonarScanner CLI"
    )
    commands = parser.add_subparsers(dest="sonar_tool_command", required=True)
    install = commands.add_parser(
        "install", help="Download/verify the pinned scanner and update runner paths"
    )
    install.add_argument("--root", default=".")
    install.add_argument("--cache-root", default="")
    install.add_argument("--github-output", default="")
    install.add_argument("--github-env", default="")
    install.add_argument("--github-path", default="")
    install.set_defaults(func=_cmd_install)


def _append_line(path_value: str, line: str) -> None:
    if not path_value:
        return
    path = Path(path_value)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def _link_scanner(tool: ScannerTool, path_file: str) -> Path:
    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    link = bin_dir / "sonar-scanner"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(tool.path)
    if path_file:
        _append_line(path_file, str(bin_dir))
    return link


def _cmd_install(args: Any) -> int:
    root = Path(getattr(args, "root") or ".").resolve()
    cache = getattr(args, "cache_root", "")
    try:
        tool = ensure_scanner_tool(
            root, cache_root=Path(cache).expanduser() if cache else None
        )
        _link_scanner(tool, getattr(args, "github_path", ""))
        _append_line(getattr(args, "github_output", ""), f"version={tool.version}")
        _append_line(getattr(args, "github_env", ""), f"SONAR_SCANNER_VERSION={tool.version}")
        completed = subprocess.run(
            [str(tool.path), "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        if completed.returncode != 0:
            raise ScannerToolError(
                "SonarScanner version check failed: " + sanitize_text(output, 500)
            )
        print(output.strip())
        return 0
    except (OSError, SonarConfigError, ScannerToolError, subprocess.SubprocessError) as error:
        print(f"::error::{sanitize_text(str(error), 500)}", flush=True)
        return 1
