"""Shared Sonar project, toolchain pin and coverage configuration primitives."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOST_URL = "https://sonarcloud.io"
PROJECT_PROPERTIES_PATH = "sonar-project.properties"
SCANNER_VERSION_PATH = ".github/toolchains/sonarscanner-version"
SCANNER_SHA256_PATH = ".github/toolchains/sonarscanner-sha256"
SCANNER_DISTRIBUTION_BASE = (
    "https://binaries.sonarsource.com/Distribution/sonar-scanner-cli"
)
DEFAULT_SCANNER_CACHE = Path.home() / ".local" / "share" / "memorywell" / "sonarscanner"
MAX_COVERAGE_PATTERNS = 50
SCANNER_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
REPORT_SUFFIXES = ("reportPaths", "reportsPaths")
LANGUAGE_BY_PROPERTY = (
    (".python.", "python"),
    (".javascript.", "javascript"),
    (".typescript.", "javascript"),
    (".go.", "go"),
)


class SonarConfigError(RuntimeError):
    """Raised when Sonar project or toolchain configuration is invalid."""


@dataclass(frozen=True)
class ScannerPin:
    version: str
    sha256: str
    url: str
    cache_root: Path


@dataclass(frozen=True)
class CoverageReportSpec:
    language: str
    pattern: str
    property_key: str


@dataclass(frozen=True)
class SonarProjectConfig:
    project_key: str
    organization: str
    host_url: str
    properties: dict[str, str]
    coverage_specs: tuple[CoverageReportSpec, ...]


def _read_pin(root: Path, relative: str) -> str:
    path = root / relative
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SonarConfigError(f"Cannot read pinned Sonar toolchain file {relative}: {error}") from error
    if not value:
        raise SonarConfigError(f"Pinned Sonar toolchain file is empty: {relative}")
    return value


def load_scanner_pin(
    root: Path, *, cache_root: Path | None = None
) -> ScannerPin:
    """Load the scanner pin/checksum used by CI and mirror its cache layout."""
    version = _read_pin(root, SCANNER_VERSION_PATH)
    if not SCANNER_VERSION_RE.fullmatch(version):
        raise SonarConfigError(f"Invalid SonarScanner version pin: {version!r}")
    checksum = _read_pin(root, SCANNER_SHA256_PATH).lower()
    if not SHA256_RE.fullmatch(checksum):
        raise SonarConfigError("SonarScanner SHA-256 pin must be 64 lowercase hex characters")
    base = cache_root or DEFAULT_SCANNER_CACHE
    return ScannerPin(
        version=version,
        sha256=checksum,
        url=f"{SCANNER_DISTRIBUTION_BASE}/sonar-scanner-cli-{version}.zip",
        cache_root=Path(base),
    )


def parse_properties(text: str, source: str = PROJECT_PROPERTIES_PATH) -> dict[str, str]:
    """Parse a properties file strictly, rejecting drift and duplicate keys."""
    properties: dict[str, str] = {}
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith(("#", "!")):
            continue
        if "=" not in line:
            raise SonarConfigError(f"{source} line {line_number}: expected key=value")
        key, value = (part.strip() for part in line.split("=", 1))
        if not key:
            raise SonarConfigError(f"{source} line {line_number}: empty property key")
        if key in properties:
            raise SonarConfigError(f"{source} line {line_number}: duplicate property {key}")
        properties[key] = value
    return properties


def safe_relative_path(value: object, field: str) -> str:
    text = str(value if value is not None else "").strip()
    path = Path(text)
    if (
        not text
        or path.is_absolute()
        or text.startswith(("/", "~"))
        or "\\" in text
        or ".." in path.parts
        or text != path.as_posix()
    ):
        raise SonarConfigError(f"{field} must be a clean workspace-relative path: {text!r}")
    return text


def _language_for_property(key: str) -> str:
    lowered = key.lower()
    for marker, language in LANGUAGE_BY_PROPERTY:
        if marker in lowered:
            return language
    raise SonarConfigError(f"Unsupported Sonar coverage report property: {key}")


def coverage_specs_from_properties(properties: dict[str, str]) -> tuple[CoverageReportSpec, ...]:
    specs: list[CoverageReportSpec] = []
    seen: set[tuple[str, str]] = set()
    for key, value in properties.items():
        if not key.endswith(REPORT_SUFFIXES):
            continue
        language = _language_for_property(key)
        for raw in value.split(","):
            pattern = safe_relative_path(raw, f"{key} coverage pattern")
            marker = (language, pattern)
            if marker in seen:
                continue
            if len(specs) >= MAX_COVERAGE_PATTERNS:
                raise SonarConfigError(
                    f"Sonar properties contain more than {MAX_COVERAGE_PATTERNS} coverage patterns."
                )
            seen.add(marker)
            specs.append(CoverageReportSpec(language, pattern, key))
    if not specs:
        raise SonarConfigError("No Sonar coverage report patterns were found.")
    return tuple(specs)


def load_sonar_project(root: Path) -> SonarProjectConfig:
    """Load canonical project identity and coverage report declarations."""
    path = root / PROJECT_PROPERTIES_PATH
    try:
        properties = parse_properties(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise SonarConfigError(f"Cannot read {PROJECT_PROPERTIES_PATH}: {error}") from error
    project_key = properties.get("sonar.projectKey", "").strip()
    organization = properties.get("sonar.organization", "").strip()
    host_url = (properties.get("sonar.host.url") or DEFAULT_HOST_URL).strip().rstrip("/")
    if not PROJECT_ID_RE.fullmatch(organization):
        raise SonarConfigError(f"sonar.organization {organization!r} is invalid")
    if not PROJECT_ID_RE.fullmatch(project_key):
        raise SonarConfigError(f"sonar.projectKey {project_key!r} is invalid")
    if host_url != DEFAULT_HOST_URL:
        raise SonarConfigError(f"sonar.host.url must be {DEFAULT_HOST_URL}")
    return SonarProjectConfig(
        project_key=project_key,
        organization=organization,
        host_url=host_url,
        properties=properties,
        coverage_specs=coverage_specs_from_properties(properties),
    )
