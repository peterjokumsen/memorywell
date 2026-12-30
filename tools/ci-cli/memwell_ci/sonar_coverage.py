"""Pure coverage report validation and evidence helpers for local Sonar runs."""

from __future__ import annotations

import dataclasses
import glob
import hashlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable

from .sonar_config import CoverageReportSpec, safe_relative_path

STATUS_AVAILABLE = "available"
STATUS_MISSING = "missing"
STATUS_INVALID = "invalid"
STATUS_STALE = "stale"
COVERAGE_FULL = "full"
COVERAGE_PARTIAL = "partial"
COVERAGE_UNAVAILABLE = "unavailable"
MAX_REPORT_BYTES = 64 * 1024 * 1024
MAX_REPORTS = 500
GO_MODE_RE = re.compile(r"^mode: (set|count|atomic)$")
GO_RECORD_RE = re.compile(r"^.+:[0-9]+\.[0-9]+,[0-9]+\.[0-9]+ [0-9]+ [0-9]+$")


@dataclasses.dataclass(frozen=True)
class CoverageReportEvidence:
    language: str
    path: str
    status: str
    bytes: int
    sha256: str

    def as_contract(self) -> dict[str, object]:
        return {
            "language": self.language,
            "path": self.path,
            "status": self.status,
            "bytes": self.bytes,
            "sha256": self.sha256,
        }


class CoverageReportError(ValueError):
    """Raised when a coverage report payload is malformed."""


def parse_go_coverage(data: bytes) -> None:
    text = data.decode("utf-8", errors="strict").replace("\r\n", "\n")
    lines = text.splitlines()
    if not lines or not GO_MODE_RE.fullmatch(lines[0].strip()):
        raise CoverageReportError("missing or invalid Go coverage mode header")
    records = 0
    for index, line in enumerate(lines[1:], start=2):
        stripped = line.strip()
        if not stripped:
            continue
        if not GO_RECORD_RE.fullmatch(stripped):
            raise CoverageReportError(f"invalid Go coverage record on line {index}")
        records += 1
    if records == 0:
        raise CoverageReportError("Go coverage profile contains no records")


def parse_lcov(data: bytes) -> None:
    text = data.decode("utf-8", errors="strict")
    sources = records = ends = 0
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("SF:"):
            if not stripped[3:].strip():
                raise CoverageReportError("LCOV contains an empty SF source entry")
            sources += 1
        elif stripped.startswith("DA:"):
            if not stripped[3:].strip():
                raise CoverageReportError("LCOV contains an empty DA record")
            records += 1
        elif stripped == "end_of_record":
            ends += 1
    if sources == 0 or records == 0:
        raise CoverageReportError("LCOV report contains no source/line coverage records")
    if ends != sources:
        raise CoverageReportError("LCOV report is incomplete: mismatched end_of_record markers")


def parse_cobertura(data: bytes) -> None:
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise CoverageReportError("Cobertura XML must not contain DTD or entity declarations")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise CoverageReportError(f"invalid Cobertura XML: {error}") from error
    if root.tag.rsplit("}", 1)[-1] != "coverage":
        raise CoverageReportError("Cobertura XML root element must be coverage")
    classes = list(root.iter("class"))
    if not classes:
        raise CoverageReportError("Cobertura XML contains no class coverage records")


VALIDATORS = {
    "go": parse_go_coverage,
    "javascript": parse_lcov,
    "python": parse_cobertura,
}


def validate_coverage_data(language: str, data: bytes) -> None:
    validator = VALIDATORS.get(language)
    if validator is None:
        raise CoverageReportError(f"Unsupported coverage language: {language}")
    try:
        validator(data)
    except UnicodeDecodeError as error:
        raise CoverageReportError(f"{language} coverage report is not valid UTF-8") from error


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _report_for_file(
    language: str,
    relative: str,
    path: Path,
    started_ns: int | None,
) -> CoverageReportEvidence:
    try:
        info = path.stat()
    except OSError:
        return CoverageReportEvidence(language, relative, STATUS_MISSING, 0, "")
    if not path.is_file() or info.st_size <= 0:
        return CoverageReportEvidence(language, relative, STATUS_INVALID, max(0, info.st_size), "")
    if info.st_size > MAX_REPORT_BYTES:
        return CoverageReportEvidence(language, relative, STATUS_INVALID, info.st_size, "")
    if started_ns is not None and info.st_mtime_ns < started_ns:
        return CoverageReportEvidence(language, relative, STATUS_STALE, info.st_size, "")
    try:
        data = path.read_bytes()
    except OSError:
        return CoverageReportEvidence(language, relative, STATUS_INVALID, info.st_size, "")
    try:
        validate_coverage_data(language, data)
    except CoverageReportError:
        return CoverageReportEvidence(language, relative, STATUS_INVALID, len(data), "")
    return CoverageReportEvidence(
        language, relative, STATUS_AVAILABLE, len(data), _digest(data)
    )


def collect_configured_reports(
    root: Path,
    specs: Iterable[CoverageReportSpec],
    *,
    started_ns: int | None = None,
) -> list[CoverageReportEvidence]:
    """Collect fresh validated evidence for every configured report pattern."""
    workspace = root.resolve()
    reports: list[CoverageReportEvidence] = []
    for spec in specs:
        matches = sorted(
            path
            for path in (Path(item) for item in glob.glob(str(workspace / spec.pattern), recursive=True))
            if path.is_file() or path.is_symlink()
        )
        if not matches:
            pattern = safe_relative_path(spec.pattern, "coverage pattern")
            reports.append(
                CoverageReportEvidence(spec.language, pattern, STATUS_MISSING, 0, "")
            )
            continue
        for match in matches:
            relative = match.resolve().relative_to(workspace).as_posix()
            reports.append(
                _report_for_file(spec.language, relative, match, started_ns)
            )
            if len(reports) > MAX_REPORTS:
                raise CoverageReportError(
                    f"Configured coverage reports exceed {MAX_REPORTS} files"
                )
    return reports


def coverage_scope_status(
    reports: Iterable[CoverageReportEvidence],
    expected_languages: Iterable[str],
) -> str:
    """Compute full/partial/unavailable without claiming affected-only parity."""
    items = list(reports)
    expected = set(expected_languages)
    languages_with_available: set[str] = set()
    any_available = False
    for report in items:
        if report.status == STATUS_AVAILABLE:
            languages_with_available.add(report.language)
            any_available = True
    all_available = bool(items) and all(
        report.status == STATUS_AVAILABLE for report in items
    )
    if all_available and expected.issubset(languages_with_available):
        return COVERAGE_FULL
    if any_available:
        return COVERAGE_PARTIAL
    return COVERAGE_UNAVAILABLE
