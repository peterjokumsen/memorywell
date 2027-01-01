"""Thin repository wrapper around the pinned shared sonar-local CLI."""

from __future__ import annotations

import hashlib
import os
import platform as platform_module
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .validation import sanitize_text

RELEASE_REPO = "peterjokumsen/ci-reporting"
RELEASE_TAG = "v0.8.0"
BINARY_VERSION_OUTPUT = "sonar-local v0.8.0"
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_BINARY_BYTES = 128 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 120
VERSION_CHECK_TIMEOUT_SECONDS = 30
EXIT_UNAVAILABLE = 3
USAGE = """Usage: sonar-local [options]

Thin wrapper for the pinned ci-reporting sonar-local v0.8.0 CLI.
Default mode is read-only local preflight; --submit explicitly authorizes
uploading repository source and coverage/analysis data to SonarCloud.

Pass-through options are owned by the pinned binary:
  --repo-root PATH        Repository root (default: current directory)
  --config PATH           Repository-relative local config (default: sonar-local.json)
  --result PATH           Repository-relative result JSON path
  --target BRANCH         Explicit isolated target (required with --submit)
  --submit                Explicitly request isolated cloud submission
  --scan-timeout DUR      Maximum scanner execution time
  --task-timeout DUR      Maximum wait for the exact Compute Engine task
  --poll-interval DUR     Compute Engine task poll interval
  --max-poll-attempts N   Maximum Compute Engine task polls
  --version               Print the pinned binary version and exit
  --help                  Show this help

Bootstrap failures print a bounded diagnostic to stderr, write no result JSON
and exit 3; never treat a previous result file as evidence for a failed run.
"""


class SonarLocalWrapperError(RuntimeError):
    """Raised when the pinned sonar-local release cannot be verified or run."""


@dataclass(frozen=True)
class ReleaseAsset:
    platform: str
    archive_name: str
    archive_sha256: str
    binary_name: str
    binary_sha256: str


RELEASE_ASSETS: dict[str, ReleaseAsset] = {
    "linux-amd64": ReleaseAsset(
        platform="linux-amd64",
        archive_name="sonar-local-v0.8.0-linux-amd64.tar.gz",
        archive_sha256="7948b54928885cb61571b55f2a12c096b4c0c67f594a87d6fe093a4c9a7ee13f",
        binary_name="sonar-local",
        binary_sha256="6fb1553a6dc9e8469beaa599bd08bda69cb5b3831cfc2cc03a964efeeba39919",
    ),
    "linux-arm64": ReleaseAsset(
        platform="linux-arm64",
        archive_name="sonar-local-v0.8.0-linux-arm64.tar.gz",
        archive_sha256="c0854a350f644fa80c4dd49dfe3210965f38068922790d466191623429028d71",
        binary_name="sonar-local",
        binary_sha256="4dd5b1d496f1208e3cf5b98cc37d7bf80650465cab39cd2700ec19d40ada5011",
    ),
    "darwin-amd64": ReleaseAsset(
        platform="darwin-amd64",
        archive_name="sonar-local-v0.8.0-darwin-amd64.tar.gz",
        archive_sha256="79d55cd12e7fb8ac4cb6902f3706dd12dd8b03433acbd65803973809314721c8",
        binary_name="sonar-local",
        binary_sha256="9205adcbbf94b99402afe4a539d7b257a6b7284de0d40bfe6c1194f78d51c9d6",
    ),
    "darwin-arm64": ReleaseAsset(
        platform="darwin-arm64",
        archive_name="sonar-local-v0.8.0-darwin-arm64.tar.gz",
        archive_sha256="587ec9f8b69b381bedc3b9ed34da3015b6bd4cc8f52b1ec69614734991fae62e",
        binary_name="sonar-local",
        binary_sha256="87e7cab8d77536ced6d6c34b75c2539babe34377b8e7276733351e750be1351c",
    ),
    "windows-amd64": ReleaseAsset(
        platform="windows-amd64",
        archive_name="sonar-local-v0.8.0-windows-amd64.tar.gz",
        archive_sha256="6a95cfa0f8d6c527a242c19aa1087aa99ffd3a0bd21615111220d827a27eb3ad",
        binary_name="sonar-local.exe",
        binary_sha256="1778d58cda5015c4f3826ac20323920043268fdece52663d6dafdbc34e17d5f3",
    ),
}

Downloader = Callable[[str, Path], None]


def _asset_for(platform_key: str) -> ReleaseAsset:
    asset = RELEASE_ASSETS.get(platform_key)
    if asset is None:
        raise SonarLocalWrapperError(
            f"Unsupported platform {platform_key!r} for pinned sonar-local {RELEASE_TAG}"
        )
    return asset


def current_platform() -> str:
    """Map the host platform to one of the release's pinned asset keys."""
    system = sys.platform
    machine = platform_module.machine().lower()
    if system.startswith("linux"):
        name = "linux"
    elif system == "darwin":
        name = "darwin"
    elif system in {"win32", "cygwin"}:
        name = "windows"
    else:
        raise SonarLocalWrapperError(f"Unsupported host system {system!r}")
    arch = {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
    }.get(machine)
    if arch is None:
        raise SonarLocalWrapperError(f"Unsupported host architecture {machine!r}")
    return _asset_for(f"{name}-{arch}").platform


def release_url(asset: ReleaseAsset) -> str:
    return (
        f"https://github.com/{RELEASE_REPO}/releases/download/"
        f"{RELEASE_TAG}/{asset.archive_name}"
    )


def _default_cache_root() -> Path:
    try:
        configured = os.environ.get("XDG_CACHE_HOME", "").strip()
        base = (
            Path(configured).expanduser()
            if configured
            else Path.home() / ".cache"
        )
    except (OSError, RuntimeError) as error:
        raise SonarLocalWrapperError(
            f"Could not resolve sonar-local cache directory: {error}"
        ) from error
    return base / "memorywell" / "sonar-local"


def _sha256_file(path: Path) -> str:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError as error:
        raise SonarLocalWrapperError(
            f"Could not read pinned sonar-local file: {error}"
        ) from error


def _download(url: str, destination: Path) -> None:
    request = urllib.request.Request(
        url, headers={"User-Agent": "memorywell-sonar-local"}
    )
    try:
        with urllib.request.urlopen(
            request, timeout=DOWNLOAD_TIMEOUT_SECONDS
        ) as response, destination.open("wb") as handle:
            written = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_ARCHIVE_BYTES:
                    raise SonarLocalWrapperError(
                        f"Pinned sonar-local archive exceeds {MAX_ARCHIVE_BYTES} bytes"
                    )
                handle.write(chunk)
    except SonarLocalWrapperError:
        raise
    except (OSError, ValueError) as error:
        raise SonarLocalWrapperError(
            f"Could not download pinned sonar-local release asset: {error}"
        ) from error


def _extract_release_binary(
    archive: Path, destination: Path, asset: ReleaseAsset
) -> Path:
    try:
        with tarfile.open(archive, mode="r:gz") as bundle:
            members = bundle.getmembers()
            if len(members) != 1:
                raise SonarLocalWrapperError(
                    "Pinned sonar-local archive must contain exactly one binary"
                )
            member = members[0]
            if not member.isfile() or member.name != asset.binary_name:
                raise SonarLocalWrapperError(
                    "Pinned sonar-local archive contains an unexpected member"
                )
            if member.size <= 0 or member.size > MAX_BINARY_BYTES:
                raise SonarLocalWrapperError(
                    "Pinned sonar-local binary has an invalid size"
                )
            source = bundle.extractfile(member)
            if source is None:
                raise SonarLocalWrapperError(
                    "Pinned sonar-local archive entry is not readable"
                )
            target = destination / asset.binary_name
            with source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)
            target.chmod(0o755)
            return target
    except SonarLocalWrapperError:
        raise
    except (OSError, tarfile.TarError) as error:
        raise SonarLocalWrapperError(
            f"Could not safely extract pinned sonar-local archive: {error}"
        ) from error


def _verify_binary(binary: Path, asset: ReleaseAsset) -> None:
    try:
        link_or_missing = binary.is_symlink() or not binary.is_file()
    except OSError as error:
        raise SonarLocalWrapperError(
            f"Could not inspect cached sonar-local binary: {error}"
        ) from error
    if link_or_missing:
        raise SonarLocalWrapperError(
            "Cached sonar-local binary is missing or not a regular file"
        )
    actual = _sha256_file(binary)
    if actual != asset.binary_sha256:
        raise SonarLocalWrapperError(
            "Cached sonar-local binary checksum mismatch; remove the cache and retry"
        )
    try:
        completed = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=VERSION_CHECK_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SonarLocalWrapperError(
            f"Could not verify pinned sonar-local binary version: {error}"
        ) from error
    if (
        completed.returncode != 0
        or completed.stdout.strip() != BINARY_VERSION_OUTPUT
    ):
        raise SonarLocalWrapperError(
            f"Pinned sonar-local binary version mismatch: expected "
            f"{BINARY_VERSION_OUTPUT!r}, got {completed.stdout.strip()!r}"
        )


def _install_binary(
    asset: ReleaseAsset, binary_path: Path, downloader: Downloader
) -> None:
    temp_dir: Path | None = None
    try:
        cache_dir = binary_path.parent
        if cache_dir.is_symlink():
            raise SonarLocalWrapperError(
                "sonar-local cache directory must not be a symlink"
            )
        cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp_dir = Path(tempfile.mkdtemp(prefix=".install-", dir=cache_dir))
        archive = temp_dir / asset.archive_name
        downloader(release_url(asset), archive)
        actual = _sha256_file(archive)
        if actual != asset.archive_sha256:
            raise SonarLocalWrapperError(
                f"Pinned sonar-local archive checksum mismatch: expected "
                f"{asset.archive_sha256}, got {actual}"
            )
        extracted = _extract_release_binary(archive, temp_dir, asset)
        _verify_binary(extracted, asset)
        if binary_path.is_symlink():
            raise SonarLocalWrapperError(
                "sonar-local binary path must not be a symlink"
            )
        os.replace(extracted, binary_path)
    except SonarLocalWrapperError:
        raise
    except OSError as error:
        raise SonarLocalWrapperError(
            f"Could not install pinned sonar-local binary: {error}"
        ) from error
    finally:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)


def ensure_binary(
    *,
    platform_key: str | None = None,
    cache_root: Path | None = None,
    downloader: Downloader | None = None,
    asset: ReleaseAsset | None = None,
) -> Path:
    """Verify or install the pinned sonar-local binary and return its path."""
    selected = asset or _asset_for(platform_key or current_platform())
    root = Path(cache_root) if cache_root else _default_cache_root()
    binary = root / RELEASE_TAG / selected.platform / selected.binary_name
    try:
        exists = binary.exists() or binary.is_symlink()
    except OSError as error:
        raise SonarLocalWrapperError(
            f"Could not inspect sonar-local cache: {error}"
        ) from error
    if exists:
        _verify_binary(binary, selected)
        return binary
    _install_binary(selected, binary, downloader or _download)
    _verify_binary(binary, selected)
    return binary


def forward_arguments(binary: Path, args: list[str]) -> int:
    """Execute the shared CLI inheriting streams and preserving its exit code."""
    try:
        completed = subprocess.run([str(binary), *args], check=False)
    except OSError as error:
        raise SonarLocalWrapperError(
            f"Could not execute pinned sonar-local binary: {error}"
        ) from error
    return int(completed.returncode)


def _bounded_diagnostic(error: BaseException) -> str:
    return sanitize_text(str(error), 500) or "sonar-local wrapper bootstrap failed"


def run_cli(args: list[str]) -> int:
    if args and args[0] in {"-h", "--help"}:
        print(USAGE, end="")
        return 0
    try:
        binary = ensure_binary()
        return forward_arguments(binary, args)
    except (SonarLocalWrapperError, OSError, subprocess.SubprocessError) as error:
        print(f"sonar-local: {_bounded_diagnostic(error)}", file=sys.stderr)
        return EXIT_UNAVAILABLE


def configure_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sonar-local",
        help="Run the pinned shared sonar-local preflight/submission CLI",
        description="Thin wrapper around the pinned ci-reporting sonar-local v0.8.0 CLI.",
    )
    parser.set_defaults(func=lambda _args: 0)
