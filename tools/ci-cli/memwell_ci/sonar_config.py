"""Pinned SonarScanner toolchain configuration shared by CI tooling."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SCANNER_VERSION_PATH = ".github/toolchains/sonarscanner-version"
SCANNER_SHA256_PATH = ".github/toolchains/sonarscanner-sha256"
SCANNER_DISTRIBUTION_BASE = (
    "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli"
)
DEFAULT_SCANNER_CACHE = Path.home() / ".local" / "share" / "memorywell" / "sonarscanner"
SCANNER_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SonarConfigError(RuntimeError):
    """Raised when Sonar toolchain configuration is invalid."""


@dataclass(frozen=True)
class ScannerPin:
    version: str
    sha256: str
    url: str
    cache_root: Path


def _read_pin(root: Path, relative: str) -> str:
    path = root / relative
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SonarConfigError(
            f"Cannot read pinned Sonar toolchain file {relative}: {error}"
        ) from error
    if not value:
        raise SonarConfigError(f"Pinned Sonar toolchain file is empty: {relative}")
    return value


def load_scanner_pin(root: Path, *, cache_root: Path | None = None) -> ScannerPin:
    """Load the scanner pin/checksum used by CI and mirror its cache layout."""
    version = _read_pin(root, SCANNER_VERSION_PATH)
    if not SCANNER_VERSION_RE.fullmatch(version):
        raise SonarConfigError(f"Invalid SonarScanner version pin: {version!r}")
    checksum = _read_pin(root, SCANNER_SHA256_PATH).lower()
    if not SHA256_RE.fullmatch(checksum):
        raise SonarConfigError(
            "SonarScanner SHA-256 pin must be 64 lowercase hex characters"
        )
    base = cache_root or DEFAULT_SCANNER_CACHE
    return ScannerPin(
        version=version,
        sha256=checksum,
        url=f"{SCANNER_DISTRIBUTION_BASE}/sonar-scanner-cli-{version}.zip",
        cache_root=Path(base),
    )
