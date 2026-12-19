"""Isolated tests for _log.sinks destinations."""

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.usefixtures("fresh_log")


def _clock() -> datetime:
    return datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def test_run_log_sink_appends_timestamped_sections(tmp_path, monkeypatch):
    from _log import config, sinks
    from _log.backends import Record

    monkeypatch.setattr(config, "UNICODE", False)
    path = tmp_path / "run.log"
    sink = sinks.RunLogFileSink(lambda: str(path), _clock)
    sink.emit(Record("info", "hello"))
    sink.emit(Record("step", "doing"))
    text = path.read_text()
    assert text.count("[2026-01-02T03:04:05Z]") == 2
    assert "--- info ---\nhello" in text
    assert "--- step ---\n==> doing" in text


def test_run_log_sink_without_path_is_noop():
    from _log import sinks
    from _log.backends import Record

    sinks.RunLogFileSink(lambda: "", _clock).emit(Record("info", "ignored"))


def test_run_log_sink_skips_empty_payloads(tmp_path):
    from _log import sinks
    from _log.backends import Record

    path = tmp_path / "run.log"
    sink = sinks.RunLogFileSink(lambda: str(path), _clock)
    sink.emit(Record("endgroup", ""))
    sink.emit(Record("action", "header"))
    assert not path.exists()


def test_run_log_sink_debug_honors_verbose(tmp_path, monkeypatch):
    from _log import config, sinks
    from _log.backends import Record

    path = tmp_path / "run.log"
    sink = sinks.RunLogFileSink(lambda: str(path), _clock)
    monkeypatch.setattr(config, "VERBOSE", False)
    sink.emit(Record("debug", "hidden"))
    assert not path.exists()
    monkeypatch.setattr(config, "VERBOSE", True)
    sink.emit(Record("debug", "shown"))
    assert "shown" in path.read_text()


def test_github_summary_sink_writes_only_when_configured(tmp_path):
    from _log import sinks
    from _log.backends import Record

    env: dict[str, str] = {}
    sink = sinks.GitHubSummarySink(env)
    sink.emit(Record("summary", "ignored"))
    assert not (tmp_path / "summary.md").exists()

    target = tmp_path / "nested" / "summary.md"
    env["GITHUB_STEP_SUMMARY"] = str(target)
    sink.emit(Record("summary", "hello"))
    sink.emit(Record("info", "not a summary"))
    assert target.read_text() == "hello\n"


def test_console_sink_delegates_to_backend():
    from _log import sinks
    from _log.backends import Record

    class RecordingBackend:
        def __init__(self):
            self.records = []

        def emit(self, record):
            self.records.append(record)

    backend = RecordingBackend()
    sink = sinks.ConsoleSink(backend)
    record = Record("info", "x")
    sink.emit(record)
    assert backend.records == [record]


def test_default_sinks_composition(tmp_path):
    from _log import sinks, state

    assert [type(s) for s in sinks.default_sinks()] == [
        sinks.ConsoleSink,
        sinks.GitHubSummarySink,
    ]
    state.set_log_paths(str(tmp_path / "run.log"))
    assert [type(s) for s in sinks.default_sinks()] == [
        sinks.ConsoleSink,
        sinks.RunLogFileSink,
        sinks.GitHubSummarySink,
    ]


def test_sinks_satisfy_sink_protocol():
    from _log import sinks

    class FakeBackend:
        def emit(self, record):
            pass

    assert isinstance(sinks.ConsoleSink(FakeBackend()), sinks.Sink)
    assert isinstance(sinks.RunLogFileSink(lambda: ""), sinks.Sink)
    assert isinstance(sinks.GitHubSummarySink({}), sinks.Sink)
