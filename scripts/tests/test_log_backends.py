"""Isolated tests for _log.backends presentation strategies."""

import pytest

pytestmark = pytest.mark.usefixtures("fresh_log")


def emit(backend, kind, message, **kwargs):
    from _log.backends import Record

    backend.emit(Record(kind, message, **kwargs))


def test_stdlib_backend_ascii_markers(monkeypatch, capsys):
    from _log import backends, config

    monkeypatch.setattr(config, "UNICODE", False)
    backend = backends.StdlibBackend()
    for kind in ("step", "success", "warn", "error", "debug"):
        emit(backend, kind, f"{kind} message")
    emit(backend, "info", "info message")
    err = capsys.readouterr().err
    assert "==>" in err
    assert "OK:" in err
    assert "WARN:" in err
    assert "ERROR:" in err
    assert "DEBUG:" in err
    assert "info message" in err
    assert "INFO:" not in err


def test_stdlib_backend_unicode_markers(monkeypatch, capsys):
    from _log import backends, config

    monkeypatch.setattr(config, "UNICODE", True)
    backend = backends.StdlibBackend()
    emit(backend, "step", "working")
    emit(backend, "info", "noted")
    err = capsys.readouterr().err
    assert "▶" in err
    assert "ℹ" in err


def test_stdlib_backend_group_indentation(monkeypatch, capsys):
    from _log import backends, config

    monkeypatch.setattr(config, "UNICODE", False)
    backend = backends.StdlibBackend()
    emit(backend, "group", "section")
    emit(backend, "info", "nested", group_depth=1)
    emit(backend, "endgroup", "", group_depth=1)
    err = capsys.readouterr().err
    assert "--- section ---" in err
    assert "  nested" in err
    assert "---" in err


def test_stdlib_backend_action_indentation(monkeypatch, capsys):
    from _log import backends, config

    monkeypatch.setattr(config, "UNICODE", False)
    backend = backends.StdlibBackend()
    emit(backend, "action", "outer")
    emit(backend, "info", "inside", action_depth=1)
    emit(backend, "warn", "careful", action_depth=1)
    emit(backend, "error", "broken", action_depth=1)
    emit(backend, "action_error", "outer", action_depth=1)
    err = capsys.readouterr().err
    assert "▼ outer" in err
    assert "  │ inside" in err
    assert "  │ careful" in err
    assert "  │ ERROR: broken" in err
    assert "  ERROR: outer" in err


def test_stdlib_backend_summary_and_raw(monkeypatch, capsys):
    from _log import backends, config

    monkeypatch.setattr(config, "UNICODE", False)
    backend = backends.StdlibBackend()
    emit(backend, "summary", "the summary")
    emit(backend, "raw", "raw line", group_depth=1)
    err = capsys.readouterr().err
    assert "the summary" in err
    assert "  raw line" in err


def test_github_backend_annotations(capsys):
    from _log import backends

    backend = backends.GitHubActionsBackend()
    emit(backend, "step", "heading")
    emit(backend, "group", "grouped")
    emit(backend, "endgroup", "")
    emit(backend, "success", "ok")
    emit(backend, "warn", "careful")
    emit(backend, "error", "bad")
    emit(backend, "debug", "detail")
    emit(backend, "info", "plain info")
    emit(backend, "summary", "plain summary")
    err = capsys.readouterr().err
    assert "##[group]heading" in err
    assert "##[group]grouped" in err
    assert "::endgroup::" in err
    assert "::notice::ok" in err
    assert "::warning::careful" in err
    assert "::error::bad" in err
    assert "::debug::detail" in err
    assert "plain info" in err
    assert "plain summary" in err


def test_github_backend_ignores_group_indent(capsys):
    from _log import backends

    backend = backends.GitHubActionsBackend()
    emit(backend, "info", "nested", group_depth=3)
    assert capsys.readouterr().err.strip() == "nested"


class _FakeConsole:
    def __init__(self):
        self.lines = []

    def print(self, msg):
        self.lines.append(msg)


def test_rich_backend_delegates_to_console(monkeypatch):
    from _log import backends, config

    monkeypatch.setattr(config, "UNICODE", False)
    fake = _FakeConsole()
    backends.RichBackend(fake).emit(backends.Record("info", "hello"))
    assert fake.lines == ["hello"]


def test_rich_backend_falls_back_when_console_fails(monkeypatch, capsys):
    from _log import backends, config

    monkeypatch.setattr(config, "UNICODE", False)

    class Broken:
        def print(self, msg):
            raise RuntimeError("no tty")

    backends.RichBackend(Broken()).emit(backends.Record("info", "fallback"))
    assert "fallback" in capsys.readouterr().err


def test_select_backend_prefers_github(monkeypatch):
    from _log import backends, config

    monkeypatch.setattr(config, "LOG_FORMAT", "github")
    assert isinstance(backends.select_backend(), backends.GitHubActionsBackend)


def test_select_backend_uses_rich_when_active(monkeypatch):
    from _log import backends, config

    monkeypatch.setattr(config, "LOG_FORMAT", "local")
    monkeypatch.setattr(config, "rich_active", lambda: True)
    monkeypatch.setattr(config, "RICH_CONSOLE", _FakeConsole())
    assert isinstance(backends.select_backend(), backends.RichBackend)


def test_select_backend_defaults_to_stdlib(monkeypatch):
    from _log import backends, config

    monkeypatch.setattr(config, "LOG_FORMAT", "local")
    monkeypatch.setattr(config, "rich_active", lambda: False)
    assert isinstance(backends.select_backend(), backends.StdlibBackend)


def test_backends_satisfy_output_backend_protocol():
    from _log import backends

    assert isinstance(backends.StdlibBackend(), backends.OutputBackend)
    assert isinstance(backends.GitHubActionsBackend(), backends.OutputBackend)
    assert isinstance(backends.RichBackend(_FakeConsole()), backends.OutputBackend)
