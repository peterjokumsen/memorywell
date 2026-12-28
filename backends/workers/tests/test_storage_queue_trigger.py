import json
import sys
from pathlib import Path
from typing import get_type_hints

import azure.functions as func
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import function_app  # noqa: E402

_FUNCTIONS = None


def _functions():
    global _FUNCTIONS
    if _FUNCTIONS is None:
        _FUNCTIONS = {item.get_function_name(): item for item in function_app.app.get_functions()}
    return _FUNCTIONS


def test_every_logical_queue_has_isolated_storage_queue_trigger() -> None:
    functions = _functions()
    expected = {
        "queue_cadence": "cadence",
        "queue_transcription": "transcription",
        "queue_memory_writer": "memory-writer",
        "queue_memory_digest": "memory-digest",
        "queue_guardian_review": "guardian-review",
        "queue_owner_review": "owner-review",
        "queue_alias_requested": "alias-requested",
        "queue_alias_updated": "alias-updated",
    }
    assert len(functions) == 10
    queue_functions = {
        name: item
        for name, item in functions.items()
        if item.get_bindings()[0].__class__.__name__ == "QueueTrigger"
    }
    assert len(queue_functions) == 8
    for name, queue_name in expected.items():
        trigger = queue_functions[name].get_bindings()[0]
        assert trigger.queue_name == queue_name
        assert trigger.connection == "AzureWebJobsStorage"
    assert "event_grid_dispatch" not in functions


def test_timer_and_cosmos_change_feed_bindings_are_indexed_and_preserved() -> None:
    functions = _functions()
    timer = functions["timer_cadence"]
    timer_json = json.loads(timer.get_function_json())
    binding = timer_json["bindings"][0]
    assert binding["type"] == "timerTrigger"
    assert binding["schedule"] == "0 0 8 * * *"
    assert binding["runOnStartup"] is False
    change_feed = functions["cosmos_changefeed"]
    feed_binding = json.loads(change_feed.get_function_json())["bindings"][0]
    assert feed_binding["type"] == "cosmosDBTrigger"
    assert feed_binding["databaseName"] == "memorywell"
    assert feed_binding["containerName"] == "memories"
    assert feed_binding["leaseContainerName"] == "leases"
    assert feed_binding["leaseDatabaseName"] == "memorywell"
    assert feed_binding["connection"] == "CosmosDBConnection"
    assert feed_binding["createLeaseContainerIfNotExists"] is False
    assert feed_binding["startFromBeginning"] is False
    for legacy_property in (
        "connectionStringSetting",
        "collectionName",
        "leaseCollectionName",
        "leaseConnectionStringSetting",
        "createLeaseCollectionIfNotExists",
    ):
        assert legacy_property not in feed_binding
    host = json.loads((ROOT / "host.json").read_text(encoding="utf-8"))
    assert host["extensionBundle"]["id"] == "Microsoft.Azure.Functions.ExtensionBundle"
    assert host["extensions"]["queues"]["batchSize"] == 1
    assert host["extensions"]["queues"]["maxDequeueCount"] == 5
    assert host["extensions"]["queues"]["messageEncoding"] == "none"
    assert "serviceBus" not in json.dumps(host)


def test_cosmos_trigger_uses_extension_bundle_v4_binding_properties() -> None:
    change_feed = _functions()["cosmos_changefeed"]
    binding = json.loads(change_feed.get_function_json())["bindings"][0]
    host = json.loads((ROOT / "host.json").read_text(encoding="utf-8"))
    assert host["extensionBundle"]["version"].startswith("[4.")
    assert binding["containerName"] == "memories"
    assert binding["connection"] == "CosmosDBConnection"
    assert binding["leaseContainerName"] == "leases"
    assert "collectionName" not in binding
    assert "connectionStringSetting" not in binding


def test_cosmos_trigger_uses_supported_document_list_annotation() -> None:
    handler = function_app.cosmos_changefeed._function._func
    assert get_type_hints(handler)["documents"] is func.DocumentList


@pytest.mark.asyncio
async def test_cosmos_trigger_adapts_document_list_for_shared_processor(monkeypatch) -> None:
    captured: list[list[dict]] = []

    async def fake_run_async(documents: list[dict]) -> int:
        captured.append(documents)
        return len(documents)

    monkeypatch.setattr(
        function_app.worker.cosmos_changefeed,
        "run_async",
        fake_run_async,
    )
    documents = func.DocumentList([func.Document.from_dict({"id": "memory-1"})])
    await function_app.cosmos_changefeed(documents)
    assert captured == [[{"id": "memory-1"}]]


def test_no_service_bus_triggers_and_metadata_has_single_instance() -> None:
    bindings = []
    functions = _functions()
    for item in functions.values():
        for binding in item.get_bindings():
            bindings.append(type(binding).__name__)
    assert not any("ServiceBus" in name for name in bindings)
    names = list(functions)
    assert len(names) == len(set(names))
