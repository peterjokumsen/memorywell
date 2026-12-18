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


def test_publish_web_reads_storage_from_foundation(monkeypatch, tmp_path):
    import json

    import publish

    outputs = tmp_path / "out.json"
    outputs.write_text(json.dumps({"foundation": {"storageAccountName": "stacct"}}))
    monkeypatch.setattr(publish, "OUTPUTS_FILE", outputs)
    monkeypatch.setattr(publish, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(publish, "run", lambda *a, **k: 0)
    monkeypatch.setattr(
        publish, "run_capture", lambda *a, **k: _R(0, "https://x.web.core.windows.net/\n")
    )
    monkeypatch.setenv("PUBLISH_APPS", "web-dashboard")
    monkeypatch.delenv("MFE_STORAGE_ACCOUNT", raising=False)
    monkeypatch.delenv("REMOTES_BASE_URL", raising=False)
    calls = []
    monkeypatch.setattr(
        publish, "_deploy_remote", lambda app, storage, root: calls.append((app, storage)) or 0
    )
    assert publish.publish_web() == 0
    assert calls == [("web-dashboard", "stacct")]


def test_publish_web_env_storage_override(monkeypatch, tmp_path):
    import json

    import publish

    outputs = tmp_path / "out.json"
    outputs.write_text(json.dumps({"foundation": {"storageAccountName": "from-file"}}))
    monkeypatch.setattr(publish, "OUTPUTS_FILE", outputs)
    monkeypatch.setattr(publish, "init_command_log", lambda *a, **k: None)
    monkeypatch.setattr(publish, "run", lambda *a, **k: 0)
    monkeypatch.setattr(
        publish, "run_capture", lambda *a, **k: _R(0, "https://x.web.core.windows.net/\n")
    )
    monkeypatch.setenv("PUBLISH_APPS", "web-dashboard")
    monkeypatch.setenv("MFE_STORAGE_ACCOUNT", "from-env")
    monkeypatch.delenv("REMOTES_BASE_URL", raising=False)
    calls = []
    monkeypatch.setattr(
        publish, "_deploy_remote", lambda app, storage, root: calls.append((app, storage)) or 0
    )
    assert publish.publish_web() == 0
    assert calls == [("web-dashboard", "from-env")]


def test_ensure_storage_access_grants_in_dev(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "ENVIRONMENT", "dev")
    monkeypatch.delenv("DEPLOYMENT_SP_OBJECT_ID", raising=False)

    def fake_capture(*a, **k):
        if "storage" in a:
            return _R(
                0,
                "/subscriptions/s/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/stacct\n",
            )
        return _R(0, "user-oid\n")

    runs = []
    monkeypatch.setattr(publish, "run_capture", fake_capture)
    monkeypatch.setattr(publish, "run", lambda *a, **k: runs.append(a))
    publish._ensure_storage_access("stacct")
    assert any("role" in a and "user-oid" in a for a in runs)


def test_ensure_storage_access_skips_outside_dev(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "ENVIRONMENT", "prod")

    def boom(*a, **k):
        raise AssertionError("must not call az outside dev")

    monkeypatch.setattr(publish, "run_capture", boom)
    publish._ensure_storage_access("stacct")


def test_ensure_storage_access_skips_without_scope(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "ENVIRONMENT", "dev")
    monkeypatch.setattr(publish, "run_capture", lambda *a, **k: _R(1))
    publish._ensure_storage_access("stacct")


def test_wait_for_storage_access_immediate(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "ENVIRONMENT", "dev")
    monkeypatch.setattr(publish, "_storage_data_access_ok", lambda acct: True)
    assert publish._wait_for_storage_access("stacct") is True


def test_wait_for_storage_access_retries_then_succeeds(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "ENVIRONMENT", "dev")
    results = iter([False, False, True])
    monkeypatch.setattr(publish, "_storage_data_access_ok", lambda acct: next(results))
    slept = []
    monkeypatch.setattr(publish.time, "sleep", lambda s: slept.append(s))
    assert publish._wait_for_storage_access("stacct", timeout=300, interval=15) is True
    assert slept == [15, 15]


def test_wait_for_storage_access_times_out(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "ENVIRONMENT", "dev")
    monkeypatch.setattr(publish, "_storage_data_access_ok", lambda acct: False)
    slept = []
    monkeypatch.setattr(publish.time, "sleep", lambda s: slept.append(s))
    assert publish._wait_for_storage_access("stacct", timeout=30, interval=15) is False
    assert slept == [15, 15]


def test_wait_for_storage_access_skips_outside_dev(monkeypatch):
    import publish

    monkeypatch.setattr(publish, "ENVIRONMENT", "prod")
    monkeypatch.setattr(
        publish,
        "_storage_data_access_ok",
        lambda acct: (_ for _ in ()).throw(AssertionError("must not poll")),
    )
    assert publish._wait_for_storage_access("stacct") is True
