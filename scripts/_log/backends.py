"""Output backends: presentation strategies for one log record.

A backend owns *how* a record looks for one presentation mode:

- :class:`StdlibBackend` - plain local output with ANSI markers when supported
- :class:`RichBackend` - local TTY output rendered through Rich
- :class:`GitHubActionsBackend` - CI annotations, ``##[group]`` and summaries

:func:`select_backend` is the only place that decides which mode applies, so
adding a mode means adding a class here rather than branching in
:mod:`_log.console`.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from . import config


@dataclass(frozen=True)
class Record:
    """One log event, independent of where or how it is rendered."""

    kind: str
    message: str
    group_depth: int = 0
    action_depth: int = 0


@runtime_checkable
class OutputBackend(Protocol):
    """Renders a record for one presentation mode."""

    def emit(self, record: Record) -> None: ...


_UNICODE_MARKERS = {
    "step": "▶",
    "success": "✓",
    "warn": "⚠",
    "error": "✗",
    "info": "ℹ",
    "debug": "·",
}
_ASCII_MARKERS = {
    "step": "==>",
    "success": "OK:",
    "warn": "WARN:",
    "error": "ERROR:",
    "info": "INFO:",
    "debug": "DEBUG:",
}


def status_marker(kind: str) -> str:
    """The marker for a record kind, honoring the unicode capability."""
    markers = _UNICODE_MARKERS if config.UNICODE else _ASCII_MARKERS
    return markers.get(kind, "•" if config.UNICODE else "-")


def _color(kind: str) -> str:
    return {
        "step": config._CYAN,
        "success": config._GREEN,
        "warn": config._YELLOW,
        "error": config._RED,
        "debug": config._DIM,
    }.get(kind, "")


def _bold(kind: str) -> str:
    return config._BOLD if kind in ("step", "success", "warn", "error") else ""


class StdlibBackend:
    """Plain local output: markers on stderr, no Rich dependency."""

    def emit(self, record: Record) -> None:
        line = self.render(record)
        if line is not None:
            self.write(line)

    def write(self, line: str) -> None:
        print(line, file=sys.stderr)

    def render(self, record: Record) -> str | None:
        kind, msg = record.kind, record.message
        indent = "  " * record.group_depth
        if kind == "group":
            return f"{indent}--- {msg} ---"
        if kind == "endgroup":
            return f"{indent}---"
        if kind in ("summary", "raw"):
            return f"{indent}{msg}"
        if kind == "action":
            return f"{indent}{'  ' * record.action_depth}{config._DIM}▼{config._RESET} {msg}"

        marker = status_marker("error" if kind == "action_error" else kind)
        if record.action_depth > 0:
            pad = "  " * record.action_depth
            if kind == "action_error":
                return f"{indent}{pad}{config._RED}{config._BOLD}{marker}{config._RESET} {msg}"
            if kind == "warn":
                return f"{indent}{pad}{config._YELLOW}│{config._RESET} {msg}"
            if kind in ("info", "debug"):
                return f"{indent}{pad}{config._DIM}│{config._RESET} {msg}"
            return (
                f"{indent}{pad}{config._DIM}│{config._RESET} "
                f"{_color(kind)}{marker}{config._RESET} {msg}"
            )
        if kind == "info":
            if not config.UNICODE:
                return f"{indent}{msg}"
            return f"{indent}{config._BLUE}{marker}{config._RESET} {msg}"
        return f"{indent}{_color(kind)}{_bold(kind)}{marker}{config._RESET} {msg}"


class RichBackend(StdlibBackend):
    """Local TTY output through a Rich console, falling back to stdlib."""

    def __init__(self, console) -> None:
        self._console = console

    def write(self, line: str) -> None:
        try:
            self._console.print(line)
        except Exception:
            super().write(line)


class GitHubActionsBackend(StdlibBackend):
    """CI output using workflow annotations and group syntax."""

    def render(self, record: Record) -> str | None:
        kind, msg = record.kind, record.message
        if kind in ("step", "group"):
            return f"##[group]{msg}"
        if kind == "endgroup":
            return "::endgroup::"
        if kind == "success":
            return f"::notice::{msg}"
        if kind == "warn":
            return f"::warning::{msg}"
        if kind == "error":
            return f"::error::{msg}"
        if kind == "debug":
            return f"::debug::{msg}"
        if kind == "action":
            return f"{'  ' * record.action_depth}{config._DIM}▼{config._RESET} {msg}"
        if kind == "action_error":
            marker = status_marker("error")
            pad = "  " * record.action_depth
            return f"{pad}{config._RED}{config._BOLD}{marker}{config._RESET} {msg}"
        return msg


def select_backend() -> OutputBackend:
    """Pick the backend for the current environment and TTY capabilities."""
    if config.is_github():
        return GitHubActionsBackend()
    if config.rich_active():
        return RichBackend(config.RICH_CONSOLE)
    return StdlibBackend()
