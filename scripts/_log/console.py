"""High-level logging: records in, configured sinks out.

This module owns the public printers and the orchestration around them. How a
record is rendered lives in :mod:`_log.backends`; where it goes lives in
:mod:`_log.sinks`. Mutable runtime state stays in :mod:`_log.state`.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

try:  # Imported as part of the ``scripts`` namespace package.
    from .._common import ROOT
except ImportError:  # Imported with ``scripts/`` on sys.path.
    from _common import ROOT

from . import config
from .backends import Record, select_backend
from .config import CI, LOG_FORMAT, VERBOSE
from .sinks import RunLogFileSink, default_sinks
from .state import (
    action_depth,
    group_depth,
    pop_action,
    pop_group,
    push_action,
    push_group,
    run_log_path,
    set_log_paths,
)


def _ensure_parent(path: str) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)


def _append_run_log(section: str, data: str) -> None:
    """Append a raw section to the run log (kept for existing call sites)."""
    RunLogFileSink().append(section, data)


def init_command_log(name: str) -> None:
    # Reuse an already-initialized run log so a whole invocation (e.g. provision all)
    # shares a single log file instead of scattering per-subcommand.
    if run_log_path() and Path(run_log_path()).is_file():
        _append_run_log("section", f"=== {name} ===")
        return
    date_dir = datetime.now(UTC).strftime("%Y%m%d")
    stamp = datetime.now(UTC).strftime("%H%M%S")
    log_dir = ROOT / "logs" / date_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    path = str(log_dir / f"{stamp}-{name}.log")
    set_log_paths(path)
    _ensure_parent(path)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"=== MemoryWell run log: {name} ===\n")
        handle.write(f"started: {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}\n")
        handle.write(f"LOG_FORMAT: {LOG_FORMAT}\n")
        handle.write(f"CI: {CI}\n")
        handle.write(f"VERBOSE: {VERBOSE}\n")
    if VERBOSE:
        info(f"Logs: {path}")


def _emit(record: Record) -> None:
    for sink in default_sinks():
        sink.emit(record)


def _record(kind: str, message: str) -> Record:
    return Record(kind, message, group_depth(), action_depth())


def _log_stderr(msg: str) -> None:
    """Write a raw line to stderr, preserving group indentation locally."""
    select_backend().emit(Record("raw", msg, group_depth()))


def _action_indent() -> str:
    return "  " * action_depth()


def step(msg: str) -> None:
    _emit(_record("step", msg))


def info(msg: str) -> None:
    _emit(_record("info", msg))


def success(msg: str) -> None:
    _emit(_record("success", msg))


def warn(msg: str) -> None:
    _emit(_record("warn", msg))


def error(msg: str) -> None:
    _emit(_record("error", msg))


def debug(msg: str) -> None:
    _emit(_record("debug", msg))


def group(msg: str) -> None:
    _emit(_record("group", msg))
    if not config.is_github():
        push_group()


def endgroup() -> None:
    if not config.is_github():
        pop_group()
    _emit(_record("endgroup", ""))


def summary(msg: str) -> None:
    _emit(_record("summary", msg))


def section(title: str) -> None:
    info(f"\n{title}")


def log_vars(*pairs: str) -> None:
    width = 0
    for kvp in pairs:
        key = kvp.split("=", 1)[0] + ":"
        if len(key) > width:
            width = len(key)
    indent = f"{_action_indent()}  "
    for kvp in pairs:
        key, _, val = kvp.partition("=")
        line = f"{indent}{key + ':':<{width}} {val}"
        info(line)


@contextmanager
def spinner(msg: str):
    status = None
    if config.rich_active():
        try:
            status = config.RICH_CONSOLE.status(msg, spinner="dots")
        except Exception:
            status = None
    if status is not None:
        with status:
            yield
        return
    info(msg)
    yield


@contextmanager
def action(msg: str, group: bool = True):
    """Show a header line that resolves to an error marker on failure."""
    # ``group`` is kept for call-site compatibility; grouping is the caller's job.
    del group
    _emit(_record("action", msg))
    push_action()
    try:
        yield
    except BaseException:
        _emit(_record("action_error", msg))
        raise
    finally:
        pop_action()
