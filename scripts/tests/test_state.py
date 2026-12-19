"""Tests for provision state, outputs, cache and atomic writes."""

import os
from dataclasses import FrozenInstanceError

import pytest
from provision_helpers import result

pytestmark = pytest.mark.usefixtures("provision_env")


def test_run_context_is_immutable():
    from provision.context import RunContext

    ctx = RunContext(yes=True, dry_run=True, ignore_cache=True)
    with pytest.raises(FrozenInstanceError):
        ctx.yes = False


def test_context_from_legacy_args():
    import provision.state as state

    ctx = state._context(None, ignore_cache=True)
    assert ctx.ignore_cache is True
    assert ctx.yes is False
    existing = state.RunContext(yes=True)
    assert state._context(existing) is existing


def test_load_outputs_missing_and_invalid(monkeypatch, tmp_path):
    import provision.state as state

    f = tmp_path / "out.json"
    monkeypatch.setattr(state, "OUTPUTS_FILE", f)
    assert state._load_outputs() == {}
    f.write_text("{not json")
    assert state._load_outputs() == {}
    f.write_text('{"a": 1}')
    assert state._load_outputs() == {"a": 1}


def test_save_outputs_skips_in_dry_run(monkeypatch, tmp_path):
    import provision.state as state

    f = tmp_path / "out.json"
    monkeypatch.setattr(state, "OUTPUTS_FILE", f)
    state._save_outputs({"a": 1}, state.RunContext(dry_run=True))
    assert not f.exists()
    state._save_outputs({"a": 1}, state.RunContext())
    assert f.is_file()


def test_save_outputs_cleans_temp_file_on_failure(monkeypatch, tmp_path):
    import provision.state as state

    target = tmp_path / "out.json"
    monkeypatch.setattr(state, "OUTPUTS_FILE", target)

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(state.os, "replace", boom)
    with pytest.raises(OSError):
        state._save_outputs({"a": 1}, state.RunContext())
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_save_outputs_preserves_existing_mode(monkeypatch, tmp_path):
    import provision.state as state

    target = tmp_path / "out.json"
    target.write_text("{}")
    target.chmod(0o640)
    monkeypatch.setattr(state, "OUTPUTS_FILE", target)
    state._save_outputs({"a": 1}, state.RunContext())
    assert target.stat().st_mode & 0o777 == 0o640


def test_save_provision_cache_swallows_write_errors(monkeypatch, tmp_path):
    import provision.state as state

    cache_dir = tmp_path / "cache"
    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", cache_dir / "cache.json")

    def boom(src, dst):
        raise OSError("nope")

    monkeypatch.setattr(state.os, "replace", boom)
    state._save_provision_cache({"a": 1}, state.RunContext())  # must not raise
    assert list(cache_dir.iterdir()) == []


def test_load_provision_cache_invalid(monkeypatch, tmp_path):
    import provision.state as state

    f = tmp_path / "cache.json"
    f.write_text("{bad")
    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", f)
    assert state._load_provision_cache() == {}


def test_file_fingerprint_differs_for_missing(tmp_path):
    import provision.state as state

    real = tmp_path / "a.txt"
    real.write_text("hello")
    missing = tmp_path / "missing.txt"
    assert state._file_fingerprint([real]) != state._file_fingerprint([missing])


def test_file_fingerprint_includes_upstream_outputs():
    import provision.state as state

    paths = []
    assert state._file_fingerprint(paths) != state._file_fingerprint(
        paths, {"foundation.identityId": "abc"}
    )
    assert state._file_fingerprint(paths, {"a": "1"}) == state._file_fingerprint(paths, {"a": "1"})


def test_cache_ignored_env(monkeypatch):
    import provision.state as state

    monkeypatch.setenv("IGNORE_PROVISION_CACHE", "1")
    assert state._cache_ignored(False) is True
    monkeypatch.delenv("IGNORE_PROVISION_CACHE")
    assert state._cache_ignored(False) is False
    assert state._cache_ignored(True) is True


def test_should_skip_provision_cache_hit(monkeypatch, tmp_path):
    import provision.state as state

    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(state, "run_capture", lambda *a, **k: result(0, "rg"))
    state._save_provision_cache(
        {"env:foundation": {"success": True, "fingerprint": "fp"}}, state.RunContext()
    )
    assert state._should_skip_provision("env:foundation", "fp", state.RunContext()) is True


def test_should_skip_provision_honours_ignore_cache(monkeypatch, tmp_path):
    import provision.state as state

    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(state, "run_capture", lambda *a, **k: pytest.fail("must not query Azure"))
    state._save_provision_cache(
        {"env:foundation": {"success": True, "fingerprint": "fp"}}, state.RunContext()
    )
    ctx = state.RunContext(ignore_cache=True)
    assert state._should_skip_provision("env:foundation", "fp", ctx) is False


def test_should_skip_provision_drops_cache_when_rg_missing(monkeypatch, tmp_path):
    import provision.state as state

    monkeypatch.setattr(state, "PROVISION_CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(state, "run_capture", lambda *a, **k: result(1))
    state._save_provision_cache(
        {"env:foundation": {"success": True, "fingerprint": "fp"}}, state.RunContext()
    )
    assert state._should_skip_provision("env:foundation", "fp", state.RunContext()) is False
    assert state._load_provision_cache() == {}


def test_jq_missing_keys_are_empty():
    from provision.state import _jq

    assert _jq({}, "foundation", "identityId") == ""
    assert _jq({"a": {"b": None}}, "a", "b") == ""
    assert _jq({"a": {"b": "v"}}, "a", "b") == "v"


def test_missing_what_if_outputs():
    from provision.state import _missing_what_if_outputs

    data = {"foundation": {"identityId": "x"}}
    assert _missing_what_if_outputs(data, ["foundation.identityId", "databases.keyVaultUri"]) == [
        "databases.keyVaultUri"
    ]
