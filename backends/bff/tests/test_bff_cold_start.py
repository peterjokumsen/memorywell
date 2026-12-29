from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from memorywell_bff.application import LazyBffService, create_bff_application
from memorywell_bff.http import BffHttpRequest
from memorywell_bff.store import InMemoryBffCosmosStore
from memorywell_core.events import RecordingEventPublisher
from memorywell_core.security import AuthenticatedPrincipal

BACKEND_ROOT = Path(__file__).resolve().parents[1]
HEAVY_MODULES = [
    "memorywell_core.agents",
    "memorywell_core.events",
    "memorywell_core.media",
    "memorywell_core.persistence.processing",
    "memorywell_core.persistence.postgres",
    "psycopg",
    "PIL",
    "azure.storage.blob",
    "azure.eventgrid",
]


def test_function_app_import_and_handlers_stay_light_until_optional_features_are_used() -> None:
    script = """
import json, sys
import function_app
heavy = HEAVY_MODULES_LITERAL
pre = {name: name in sys.modules for name in heavy}
assert function_app.application is None
assert isinstance(function_app.handlers, function_app._LazyHandlers)
handler = function_app.handlers.health
assert handler is not None
assert function_app._resolve_handlers() is function_app.handlers
post = {name: name in sys.modules for name in heavy}
print(json.dumps({"pre": pre, "post": post, "application": function_app.application is not None}))
""".replace("HEAVY_MODULES_LITERAL", repr(HEAVY_MODULES))
    env = {**os.environ, "BFF_USE_IN_MEMORY_STORE": "1"}
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    assert result["application"] is True
    assert result["pre"] == {name: False for name in HEAVY_MODULES}
    assert result["post"] == {name: False for name in HEAVY_MODULES}


def test_lazy_service_proxy_initializes_once_and_forwards_attributes() -> None:
    calls = 0

    class DemoService:
        def __init__(self) -> None:
            nonlocal calls
            calls += 1
            self.value = 42

        async def ping(self) -> str:
            return "pong"

    lazy = LazyBffService(DemoService)
    assert not lazy.is_resolved
    assert calls == 0
    assert lazy.value == 42
    assert calls == 1
    assert lazy.is_resolved
    assert lazy.value == 42
    assert calls == 1
    assert lazy.resolve() is lazy.resolve()


async def test_application_session_path_does_not_resolve_optional_services() -> None:
    store = InMemoryBffCosmosStore()
    app = create_bff_application({}, store=store)
    unauthenticated = await app.handlers.session_handler(
        BffHttpRequest("GET", "http://localhost/api/session")
    )
    assert unauthenticated.status_code == 401
    assert not app.prompt.is_resolved
    assert not app.prompt_chat.is_resolved
    assert not app.upload.is_resolved
    assert not app.media.is_resolved
    assert not app.invite_claims.is_resolved
    assert not app.memory_writer.is_resolved
    assert not app.event_publisher.is_resolved

    principal = AuthenticatedPrincipal("user-1", "User", "aad")
    await store.upsert_async(
        "contributors",
        {
            "id": "contrib-1",
            "householdId": "h1",
            "userId": "user-1",
            "role": "Owner",
            "identityProvider": "aad",
        },
    )
    session_response = await app.handlers.session_handler(
        BffHttpRequest(
            "GET",
            "http://localhost/api/session",
            {
                "x-ms-client-principal": __import__("base64")
                .b64encode(
                    json.dumps(
                        {
                            "identityProvider": "aad",
                            "userId": principal.user_id,
                            "userDetails": principal.user_details,
                        }
                    ).encode()
                )
                .decode()
            },
        )
    )
    assert json.loads(session_response.text)["status"] == "ready"
    assert not app.prompt.is_resolved
    assert not app.memory_writer.is_resolved


async def test_injected_optional_services_are_used_by_lazy_proxies() -> None:
    store = InMemoryBffCosmosStore()
    publisher = RecordingEventPublisher()
    app = create_bff_application({}, store=store, event_publisher=publisher)
    assert app.event_publisher.resolve() is publisher
    assert app.invite_claims.resolve() is app.invite_claims.resolve()
    assert app.media.resolve() is app.media.resolve()
    assert app.upload.resolve() is app.upload.resolve()
    assert app.prompt.resolve() is app.prompt.resolve()
    assert app.prompt_chat.resolve() is app.prompt_chat.resolve()


def test_function_app_lazy_resolver_creates_once_and_preserves_patches(monkeypatch) -> None:
    import function_app
    from memorywell_bff import application as application_module

    calls = 0

    class FakeHandlers:
        health = object()

    class FakeApplication:
        handlers = FakeHandlers()

    def create_fake_application():
        nonlocal calls
        calls += 1
        return FakeApplication()

    monkeypatch.setattr(function_app, "application", None)
    monkeypatch.setattr(function_app, "handlers", function_app._LazyHandlers())
    monkeypatch.setattr(application_module, "create_bff_application", create_fake_application)

    assert function_app.handlers.health is FakeApplication.handlers.health
    assert calls == 1
    assert function_app._resolve_handlers() is FakeApplication.handlers
    assert calls == 1

    patched = object()
    monkeypatch.setattr(function_app, "handlers", patched)
    assert function_app._resolve_handlers() is patched


def test_default_event_publisher_and_store_paths_resolve_lazily() -> None:
    app = create_bff_application({}, store=InMemoryBffCosmosStore())
    assert app.event_publisher.resolve() is not None
    default_app = create_bff_application({"BFF_USE_IN_MEMORY_STORE": "1"})
    assert default_app.store is not None


@pytest.mark.parametrize("module_name", ["memorywell_bff.application", "function_app"])
def test_worker_entry_modules_import_without_cycles(module_name: str) -> None:
    completed = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
