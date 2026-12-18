"""Tests for publish.py deployment-info resolution (az mocked)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class _R:
    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def test_fetch_deployment_info_prefers_recorded_outputs(monkeypatch):
    import publish

    monkeypatch.setattr(
        publish,
        "_load_outputs",
        lambda: {"shared": {"registryName": "acrx", "loginServer": "acrx.azurecr.io"}},
    )
    monkeypatch.setattr(publish, "login_server", lambda: "acrx.azurecr.io")

    def boom(*a, **k):
        raise AssertionError("must not query az when outputs are recorded")

    monkeypatch.setattr(publish, "run_capture", boom)
    assert publish._fetch_deployment_info() == ("acrx", "acrx.azurecr.io")


def test_fetch_deployment_info_falls_back_to_acr(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "_load_outputs", lambda: {})
    monkeypatch.setattr(publish, "SHARED_ACR_NAME", "acrmemwell")
    monkeypatch.setattr(publish, "run_capture", lambda *a, **k: _R(0, "acrmemwell.azurecr.io\n"))
    monkeypatch.setattr(publish, "login_server", lambda: "acrmemwell.azurecr.io")
    assert publish._fetch_deployment_info() == ("acrmemwell", "acrmemwell.azurecr.io")


def test_fetch_deployment_info_login_server_mismatch(monkeypatch):
    import publish

    monkeypatch.setattr(
        publish, "_load_outputs", lambda: {"shared": {"loginServer": "other.azurecr.io"}}
    )
    monkeypatch.setattr(publish, "login_server", lambda: "acrmemwell.azurecr.io")
    assert publish._fetch_deployment_info() is None


def test_fetch_deployment_info_unresolved(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "_load_outputs", lambda: {})
    monkeypatch.setattr(publish, "SHARED_ACR_NAME", "acrmemwell")
    monkeypatch.setattr(publish, "run_capture", lambda *a, **k: _R(1))
    assert publish._fetch_deployment_info() is None
