"""Pinned SonarScanner CLI installation and structured scanner evidence."""

from __future__ import annotations

import hashlib
import os
import shutil
import ssl
import subprocess
import tempfile
import time
import urllib.parse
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


def _require_https_url(url: str, label: str) -> None:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as error:
        raise ScannerToolError(f"Invalid scanner download {label}") from error
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ScannerToolError(f"Refusing non-HTTPS scanner download {label}")
    if parsed.username is not None or parsed.password is not None:
        raise ScannerToolError(
            f"Refusing scanner download {label} with embedded credentials"
        )


def _scanner_tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_https_url(newurl, "redirect target")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_scanner_tls_context()),
        _HttpsOnlyRedirectHandler(),
    )


def _default_downloader(url: str, destination: Path) -> None:
    last_error: OSError | None = None
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            _download_once(url, destination)
            return
        except OSError as error:
            last_error = error
            if attempt < DOWNLOAD_ATTEMPTS:
                time.sleep(attempt)
    raise ScannerToolError(
        f"Scanner archive download failed: {last_error}"
    ) from last_error


def _download_once(url: str, destination: Path) -> None:
    _require_https_url(url, "initial URL")
    request = urllib.request.Request(url, headers={"User-Agent": "memorywell-ci-cli"})
    opener = _download_opener()
    with opener.open(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        _require_https_url(response.geturl(), "final URL")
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
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"::error::{sanitize_text(str(error), 500)}", flush=True)
        return 1
