"""Output sinks: destinations for one log record.

Sinks decide *where* a record goes; backends decide *how* it looks.

- :class:`ConsoleSink` delegates to the selected backend (stderr).
- :class:`RunLogFileSink` appends timestamped sections to the combined run log.
- :class:`GitHubSummarySink` writes markdown to ``$GITHUB_STEP_SUMMARY`` when set.

:func:`default_sinks` wires the standard set, so a new destination is one class
and one line rather than an edit to every printer.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from . import config
from .backends import OutputBackend, Record, select_backend, status_marker
from .state import run_log_path


@runtime_checkable
class Sink(Protocol):
    """Consumes a record; implementations decide where it lands."""

    def emit(self, record: Record) -> None: ...


class ConsoleSink:
    """Render a record to the console through an output backend."""

    def __init__(self, backend: OutputBackend) -> None:
        self._backend = backend

    def emit(self, record: Record) -> None:
        self._backend.emit(record)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def run_log_payload(record: Record) -> tuple[str, str] | None:
    """Map a record to ``(section, text)`` for the run log, or ``None`` to skip."""
    kind, msg = record.kind, record.message
    marker = status_marker("error" if kind == "action_error" else kind)
    github = config.is_github()
    if kind == "step":
        return ("step", f"##[group]{msg}" if github else f"{marker} {msg}")
    if kind == "success":
        return ("success", f"::notice::{msg}" if github else f"{marker} {msg}")
    if kind == "warn":
        return ("warn", msg if github else f"{marker} {msg}")
    if kind == "error":
        return ("error", msg if github else f"{marker} {msg}")
    if kind == "debug":
        return ("debug", msg) if config.VERBOSE else None
    if kind == "group":
        return ("group", f"##[group]{msg}" if github else msg)
    if kind == "endgroup":
        return None  # An empty payload was never written.
    if kind == "summary":
        return ("summary", msg)
    if kind == "action_error":
        return ("error", f"{marker} {msg}")
    if kind == "action":
        return None
    return (kind, msg)


class RunLogFileSink:
    """Append records to the combined run log, one timestamped section each."""

    def __init__(
        self,
        path_provider: Callable[[], str] = run_log_path,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._path_provider = path_provider
        self._clock = clock

    def emit(self, record: Record) -> None:
        payload = run_log_payload(record)
        if payload is not None:
            self.append(*payload)

    def append(self, section: str, data: str) -> None:
        path = self._path_provider()
        if not path or not data:
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        stamp = self._clock().strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"\n[{stamp}] --- {section} ---\n")
            if not data.endswith("\n"):
                data += "\n"
            handle.write(data)


class GitHubSummarySink:
    """Write summary records to the GitHub step summary when configured."""

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env = os.environ if env is None else env

    def emit(self, record: Record) -> None:
        if record.kind != "summary":
            return
        path = self._env.get("GITHUB_STEP_SUMMARY")
        if not path:
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(record.message + "\n")


def default_sinks(backend: OutputBackend | None = None) -> list[Sink]:
    """The standard sink set for the current run."""
    sinks: list[Sink] = [ConsoleSink(backend if backend is not None else select_backend())]
    if run_log_path():
        sinks.append(RunLogFileSink())
    sinks.append(GitHubSummarySink())
    return sinks
