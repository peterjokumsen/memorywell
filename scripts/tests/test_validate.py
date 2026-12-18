"""Unit tests for scripts/validate.py helpers and probes."""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _bicep_validator import BicepValidator
from _resource_validator import ResourceValidator
from _validate_probes import (
    AcrProbe,
    ApiProbe,
    BffProbe,
    ContainerAppProbe,
    FunctionAppProbe,
    WebProbe,
    _is_safe_host,
    _validated_request,
)

# ---------------------------------------------------------------------------
# _is_safe_host
# ---------------------------------------------------------------------------


def test_is_safe_host_valid():
    assert _is_safe_host("example.azurewebsites.net") is True
    assert _is_safe_host("my-app.azurewebsites.net") is True


def test_is_safe_host_rejects_injection():
    for bad in ("", "a/b", "a?b", "a#b", "a@b", "a b", ".leading", "trailing."):
        assert _is_safe_host(bad) is False, bad


# ---------------------------------------------------------------------------
# _validated_request
# ---------------------------------------------------------------------------


def test_validated_request_refuses_unsafe_host():
    code, body = _validated_request("https://evil.com/x")
    assert code == 0
    assert body == ""


def test_validated_request_success(monkeypatch):
    class FakeResp:
        status = 200

        def read(self):
            return b'{"ok":true}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout=20: FakeResp())
    code, body = _validated_request("https://safe.example.com/path")
    assert code == 200
    assert '"ok"' in body


def test_validated_request_failure(monkeypatch):
    def boom(url, timeout=20):
        raise RuntimeError("network down")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    code, body = _validated_request("https://safe.example.com/path")
    assert code == 0
    assert body == ""


# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------


def _completed(returncode=0, stdout="", stderr=""):
    r = subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)
    return r


def test_function_app_probe_skips_empty():
    p = FunctionAppProbe("", "rg")
    assert p.run() == (0, 1)


def test_function_app_probe_missing(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _completed(1))
    p = FunctionAppProbe("app", "rg")
    assert p.run() == (0, 1)


def test_function_app_probe_running(monkeypatch):
    calls = iter([_completed(0, "app\n"), _completed(0, "Running\n")])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: next(calls))
    p = FunctionAppProbe("app", "rg")
    assert p.run() == (0, 0)


def test_function_app_probe_not_running(monkeypatch):
    calls = iter([_completed(0, "app\n"), _completed(0, "Stopped\n")])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: next(calls))
    p = FunctionAppProbe("app", "rg")
    assert p.run() == (1, 0)


def test_container_app_probe_skips_empty():
    assert ContainerAppProbe("", "rg").run() == (0, 1)


def test_container_app_probe_ready(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _completed(0, "Ready\n"))
    assert ContainerAppProbe("app", "rg").run() == (0, 0)


def test_container_app_probe_bad(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _completed(0, "Failed\n"))
    assert ContainerAppProbe("app", "rg").run() == (1, 0)


def test_acr_probe_skips_missing(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _completed(1))
    assert AcrProbe("acr").run() == (0, 1)


def test_acr_probe_healthy(monkeypatch):
    calls = iter([_completed(0, "acr\n"), _completed(0)])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: next(calls))
    assert AcrProbe("acr").run() == (0, 0)


def test_acr_probe_unhealthy(monkeypatch):
    calls = iter([_completed(0, "acr\n"), _completed(1)])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: next(calls))
    assert AcrProbe("acr").run() == (1, 0)


def test_api_probe_skips_empty():
    assert ApiProbe("").run() == (0, 1)


def test_api_probe_unsafe_host():
    assert ApiProbe("evil.com/../x").run() == (1, 0)


def test_api_probe_ok(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (200, '{"status":"ok"}'),
    )
    assert ApiProbe("safe.example.com").run() == (0, 0)


def test_api_probe_bad_status(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (200, '{"status":"down"}'),
    )
    assert ApiProbe("safe.example.com").run() == (2, 0)


def test_api_probe_http_error(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (500, ""),
    )
    assert ApiProbe("safe.example.com").run() == (2, 0)


def test_bff_probe_skips_empty():
    assert BffProbe("").run() == (0, 1)


def test_bff_probe_unsafe_host():
    assert BffProbe("evil.com/bad").run() == (1, 0)


def test_bff_probe_ok(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (200, '{"openapi": "3.0"}'),
    )
    assert BffProbe("safe.example.com").run() == (0, 0)


def test_bff_probe_not_openapi(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (200, "no marker here"),
    )
    assert BffProbe("safe.example.com").run() == (1, 0)


def test_bff_probe_http_error(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (404, ""),
    )
    assert BffProbe("safe.example.com").run() == (1, 0)


def test_web_probe_skips_empty():
    assert WebProbe("").run() == (0, 1)


def test_web_probe_unsafe_url():
    assert WebProbe("http://evil.com").run() == (1, 0)


def test_web_probe_ok(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (200, ""),
    )
    assert WebProbe("https://safe.example.com").run() == (0, 0)


def test_web_probe_bad(monkeypatch):
    monkeypatch.setattr(
        "_validate_probes._validated_request",
        lambda url: (500, ""),
    )
    assert WebProbe("https://safe.example.com").run() == (1, 0)


# ---------------------------------------------------------------------------
# BicepValidator
# ---------------------------------------------------------------------------


def test_bicep_select_compiler_explicit(monkeypatch):
    v = BicepValidator()
    assert v._select_compiler("bicep") == "bicep"
    assert v._select_compiler("az") == "az"


def test_bicep_select_compiler_unknown():
    v = BicepValidator()
    assert v._select_compiler("nope") is None


def test_bicep_select_compiler_auto_with_az(monkeypatch):
    def fake(cmd, **k):
        return _completed(0)

    monkeypatch.setattr(subprocess, "run", fake)
    v = BicepValidator()
    assert v._select_compiler("auto") == "az"


def test_bicep_select_compiler_auto_none(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _completed(1))
    v = BicepValidator()
    assert v._select_compiler("auto") is None


# ---------------------------------------------------------------------------
# ResourceValidator
# ---------------------------------------------------------------------------


def test_resource_validator_outputs_get_missing(tmp_path):
    rv = ResourceValidator()
    rv.outputs_file = tmp_path / "nope.json"
    assert rv.outputs_get(".a.b") == ""


def test_resource_validator_outputs_get_nested(tmp_path):
    f = tmp_path / "out.json"
    f.write_text(json.dumps({"a": {"b": "val", "c": None}}))
    rv = ResourceValidator()
    rv.outputs_file = f
    assert rv.outputs_get(".a.b") == "val"
    assert rv.outputs_get(".a.c") == ""
    assert rv.outputs_get(".a.missing") == ""


def test_resource_validator_outputs_get_invalid_json(tmp_path):
    f = tmp_path / "out.json"
    f.write_text("{not json")
    rv = ResourceValidator()
    rv.outputs_file = f
    assert rv.outputs_get(".a") == ""


# ---------------------------------------------------------------------------
# Retry behaviour
# ---------------------------------------------------------------------------


def test_api_probe_retries_on_http_error(monkeypatch):
    import _validate_probes as vp

    monkeypatch.setattr(vp, "PROBE_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(vp, "PROBE_RETRY_DELAY", 0)
    calls = {"n": 0}

    def fake(url):
        calls["n"] += 1
        if calls["n"] == 1:
            return (500, "")
        return (200, '{"status":"ok"}')

    monkeypatch.setattr(vp, "_validated_request", fake)
    assert ApiProbe("safe.example.com").run() == (0, 0)
    assert calls["n"] == 3


def test_web_probe_retries_exhausted(monkeypatch):
    import _validate_probes as vp

    monkeypatch.setattr(vp, "PROBE_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(vp, "PROBE_RETRY_DELAY", 0)
    calls = {"n": 0}

    def fake(url):
        calls["n"] += 1
        return (500, "")

    monkeypatch.setattr(vp, "_validated_request", fake)
    assert WebProbe("https://safe.example.com").run() == (1, 0)
    assert calls["n"] == 2


def test_bff_probe_no_retry_on_bad_openapi(monkeypatch):
    import _validate_probes as vp

    monkeypatch.setattr(vp, "PROBE_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(vp, "PROBE_RETRY_DELAY", 0)
    calls = {"n": 0}

    def fake(url):
        calls["n"] += 1
        return (200, "not openapi")

    monkeypatch.setattr(vp, "_validated_request", fake)
    assert BffProbe("safe.example.com").run() == (1, 0)
    assert calls["n"] == 1


def test_resource_validator_run_uses_fallback_imports(monkeypatch, tmp_path):
    import _resource_validator as rv_mod
    import _validate_probes as probes

    monkeypatch.setattr(rv_mod, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(rv_mod, "run", lambda *a, **k: None)
    monkeypatch.setattr(rv_mod, "run_capture", lambda *a, **k: _completed(0, ""))
    monkeypatch.setattr(probes, "run_capture", lambda *a, **k: _completed(0, ""))
    rv = rv_mod.ResourceValidator()
    rv.outputs_file = tmp_path / "missing.json"
    assert rv.run() == 0
