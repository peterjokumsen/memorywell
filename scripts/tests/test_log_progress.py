"""Focused tests for _log.progress_ui handles and context managers."""

import pytest

pytestmark = pytest.mark.usefixtures("fresh_log")


class _FakeProgress:
    def __init__(self):
        self.updates = []
        self.advanced = []
        self.added = []
        self.removed = []

    def update(self, task_id, description=None):
        self.updates.append((task_id, description))

    def advance(self, task_id, n):
        self.advanced.append((task_id, n))

    def add_task(self, description, total=None):
        self.added.append((description, total))
        return len(self.added)

    def remove_task(self, task_id):
        self.removed.append(task_id)


def test_progress_handle_truncates_description():
    from _log.progress_ui import _ProgressHandle

    fake = _FakeProgress()
    handle = _ProgressHandle(fake, 7)
    handle.set_description("x" * 70)
    assert fake.updates == [(7, "x" * 57 + "...")]
    assert handle._description == "x" * 57 + "..."


def test_progress_handle_delegates():
    from _log.progress_ui import _ProgressHandle

    fake = _FakeProgress()
    handle = _ProgressHandle(fake, 3)
    handle.advance(2)
    task = handle.add_task("sub", total=5)
    handle.remove_task(task)
    assert fake.advanced == [(3, 2)]
    assert fake.added == [("sub", 5)]
    assert fake.removed == [1]


def test_progress_handle_swallows_backend_errors():
    from _log.progress_ui import _ProgressHandle

    class Broken:
        def update(self, *a, **k):
            raise RuntimeError

        def advance(self, *a, **k):
            raise RuntimeError

        def add_task(self, *a, **k):
            raise RuntimeError

        def remove_task(self, *a, **k):
            raise RuntimeError

    handle = _ProgressHandle(Broken(), 1)
    handle.set_description("x")
    handle.advance()
    assert handle.add_task("y") is None
    handle.remove_task(1)


def test_progress_wait_pushes_and_pops(capsys):
    import _log
    from _log import state

    with _log.progress_wait("waiting") as handle:
        assert state.get_active_progress() is handle
    assert state.get_active_progress() is None
    assert "waiting" in capsys.readouterr().err


def test_progress_steps_pushes_and_pops(capsys):
    import _log
    from _log import state

    with _log.progress_steps(3, "stepping") as handle:
        assert state.get_active_progress() is handle
    assert state.get_active_progress() is None
    assert "stepping" in capsys.readouterr().err


def test_progress_contexts_nest_lifo(capsys):
    import _log
    from _log import state

    with _log.progress_wait("outer") as outer:
        with _log.progress_wait("inner") as inner:
            assert state.get_active_progress() is inner
        assert state.get_active_progress() is outer
    assert state.get_active_progress() is None


def test_null_progress_handle_is_inert():
    from _log.progress_ui import _NullProgressHandle

    handle = _NullProgressHandle()
    handle.set_description("x")
    assert handle._description == "x"
    handle.advance()
    assert handle.add_task("y") is None
    handle.remove_task(1)


def test_progress_handles_are_substitutable():
    from _log.progress_ui import ProgressHandle, _NullProgressHandle, _ProgressHandle

    assert isinstance(_NullProgressHandle(), ProgressHandle)
    assert isinstance(_ProgressHandle(_FakeProgress(), 1), ProgressHandle)


def test_progress_wait_reuses_active_rich_handle():
    from _log import progress_ui, state

    fake = _FakeProgress()
    handle = progress_ui._ProgressHandle(fake, 1)
    state.push_progress(handle)
    try:
        with progress_ui.progress_wait("waiting") as active:
            assert active is handle
            assert handle._description == "waiting"
        assert handle._description == ""
    finally:
        state.pop_progress(handle)


def test_progress_steps_reuses_active_rich_handle():
    from _log import progress_ui, state

    fake = _FakeProgress()
    parent = progress_ui._ProgressHandle(fake, 1)
    state.push_progress(parent)
    try:
        with progress_ui.progress_steps(2, "steps") as handle:
            assert state.get_active_progress() is handle
            handle.advance()
        assert state.get_active_progress() is parent
    finally:
        state.pop_progress(parent)


class _FakeProgressCtx:
    def __init__(self, *columns, **kwargs):
        self.added = []
        self.removed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def add_task(self, description, total=None):
        self.added.append((description, total))
        return len(self.added)

    def update(self, task_id, description=None):
        pass

    def advance(self, task_id, n=1):
        pass

    def remove_task(self, task_id):
        self.removed.append(task_id)


def test_progress_wait_tty_branch(monkeypatch):
    from _log import progress_ui, state

    if not progress_ui.RICH_PROGRESS_AVAILABLE:
        pytest.skip("rich.progress not available")
    monkeypatch.setattr(progress_ui, "_progress_tty", lambda: True)
    monkeypatch.setattr(progress_ui, "Progress", _FakeProgressCtx)
    with progress_ui.progress_wait("tty wait") as handle:
        assert isinstance(handle, progress_ui._ProgressHandle)
        assert state.get_active_progress() is handle
    assert state.get_active_progress() is None


def test_progress_steps_tty_branch(monkeypatch):
    from _log import progress_ui, state

    if not progress_ui.RICH_PROGRESS_AVAILABLE:
        pytest.skip("rich.progress not available")
    monkeypatch.setattr(progress_ui, "_progress_tty", lambda: True)
    monkeypatch.setattr(progress_ui, "Progress", _FakeProgressCtx)
    with progress_ui.progress_steps(2, "tty steps") as handle:
        assert isinstance(handle, progress_ui._ProgressHandle)
        handle.advance()
    assert state.get_active_progress() is None
