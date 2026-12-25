"""Bounded structured evidence for the pinned generic SonarScanner CLI."""

from __future__ import annotations

from typing import Any, Mapping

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
