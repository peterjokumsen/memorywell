"""Rich-backed progress handles and context managers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol, runtime_checkable

from . import config
from .config import CI
from .console import info
from .state import get_active_progress, pop_progress, push_progress


@runtime_checkable
class ProgressHandle(Protocol):
    """Minimal progress-task surface shared by Rich and null handles.

    Both :class:`_ProgressHandle` and :class:`_NullProgressHandle` satisfy it,
    so callers can treat them interchangeably (LSP).
    """

    _description: str

    def set_description(self, text: str) -> None: ...

    def advance(self, n: int = 1) -> None: ...

    def add_task(self, description: str, total=None): ...

    def remove_task(self, task_id) -> None: ...


try:
    from rich.progress import (
        BarColumn,
        Progress,
        SpinnerColumn,
        TaskProgressColumn,
        TextColumn,
        TimeElapsedColumn,
    )
    from rich.table import Column

    RICH_PROGRESS_AVAILABLE = True
except Exception:  # pragma: no cover
    RICH_PROGRESS_AVAILABLE = False


def _progress_tty() -> bool:
    return bool(
        config.RICH_AVAILABLE
        and RICH_PROGRESS_AVAILABLE
        and config.RICH_CONSOLE is not None
        and not CI
        and config.IS_TTY
        and config.COLOR
    )


class _ProgressHandle:
    """Thin wrapper around a Rich Progress task, extensible for command reporting."""

    def __init__(self, progress, task_id) -> None:
        self._progress = progress
        self._task_id = task_id
        self._description = ""

    def set_description(self, text: str) -> None:
        # Truncate long action text so the bar/timer keep a stable placement.
        if text and len(text) > 60:
            text = text[:57] + "..."
        self._description = text
        try:
            self._progress.update(self._task_id, description=text)
        except Exception:
            pass

    def advance(self, n: int = 1) -> None:
        try:
            self._progress.advance(self._task_id, n)
        except Exception:
            pass

    def add_task(self, description: str, total=None):
        try:
            return self._progress.add_task(description, total=total)
        except Exception:
            return None

    def remove_task(self, task_id) -> None:
        try:
            self._progress.remove_task(task_id)
        except Exception:
            pass


class _NullProgressHandle:
    """No-op handle used when no Rich progress bar is active."""

    def __init__(self) -> None:
        self._description = ""

    def set_description(self, text: str) -> None:
        self._description = text

    def advance(self, *_args) -> None:
        # No Rich task exists, so there is nothing to advance.
        pass

    def add_task(self, *_args, **_kwargs):
        # No Rich task exists, so there is nothing to create.
        return None

    def remove_task(self, *_args) -> None:
        # No Rich task exists, so there is nothing to remove.
        pass


@contextmanager
def progress_wait(msg: str) -> Iterator[ProgressHandle]:
    active = get_active_progress()
    if active is not None and not isinstance(active, _NullProgressHandle):
        prev = active._description
        active.set_description(msg)
        try:
            yield active
        finally:
            active.set_description(prev)
        return
    if _progress_tty():
        progress = Progress(
            SpinnerColumn(),
            TimeElapsedColumn(),
            TextColumn(
                "{task.description}",
                table_column=Column(no_wrap=True, overflow="ellipsis", max_width=50),
            ),
            console=config.RICH_CONSOLE,
            transient=True,
            expand=False,
        )
        with progress:
            task_id = progress.add_task(msg, total=None)
            handle = _ProgressHandle(progress, task_id)
            handle.set_description(msg)
            push_progress(handle)
            try:
                yield handle
            finally:
                pop_progress(handle)
    else:
        info(msg)
        handle = _NullProgressHandle()
        push_progress(handle)
        try:
            yield handle
        finally:
            pop_progress(handle)


@contextmanager
def progress_steps(total: int, description: str) -> Iterator[ProgressHandle]:
    active = get_active_progress()
    if active is not None and not isinstance(active, _NullProgressHandle):
        task_id = active.add_task(description, total=total)
        handle = _ProgressHandle(active._progress, task_id)
        handle.set_description(description)
        push_progress(handle)
        try:
            yield handle
        finally:
            try:
                active.remove_task(task_id)
            except Exception:
                pass
            pop_progress(handle)
        return
    if _progress_tty():
        progress = Progress(
            BarColumn(bar_width=30),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            TextColumn(
                "{task.description}",
                table_column=Column(no_wrap=True, overflow="ellipsis", max_width=50),
            ),
            console=config.RICH_CONSOLE,
            transient=True,
            expand=False,
        )
        with progress:
            task_id = progress.add_task(description, total=total)
            handle = _ProgressHandle(progress, task_id)
            handle.set_description(description)
            push_progress(handle)
            try:
                yield handle
            finally:
                pop_progress(handle)
    else:
        info(description)
        handle = _NullProgressHandle()
        push_progress(handle)
        try:
            yield handle
        finally:
            pop_progress(handle)
