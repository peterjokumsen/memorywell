import ast
from pathlib import Path

from memorywell_bff.instance_owner import BffInstanceOwnerService
from memorywell_bff.store import CosmosEntityStore
from memorywell_core.persistence import CosmosConfiguration
from memorywell_core.security import AuthenticatedPrincipal


def test_reads_normalized_connection_and_local_endpoint_settings() -> None:
    normalized = {
        "CosmosDBConnection__accountEndpoint": "https://example.documents.azure.com/",
        "CosmosDBConnection__databaseName": "family",
        "CosmosDBConnection__clientId": "client-id",
    }
    assert CosmosConfiguration.endpoint(normalized) == "https://example.documents.azure.com/"
    assert CosmosConfiguration.database_name(normalized) == "family"
    assert CosmosConfiguration.client_id(normalized) == "client-id"
    assert CosmosConfiguration.endpoint({"COSMOS_ENDPOINT": "https://local:8081"})
    assert not CosmosEntityStore({}).is_configured


def test_loopback_uses_gateway_and_cloud_does_not_inject_insecure_handlers() -> None:
    local = CosmosConfiguration.create_client_options({"COSMOS_ENDPOINT": "https://localhost:8081"})
    assert "connection_mode" in local
    cloud = CosmosConfiguration.create_client_options(
        {"COSMOS_ENDPOINT": "https://example.documents.azure.com/"}
    )
    assert cloud == {}
    source = (Path(__file__).resolve().parents[1] / "memorywell_bff" / "store.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    text = ast.unparse(tree).lower()
    for forbidden in (
        "disable_tls",
        "verify_ssl = false",
        "ssl_verify",
        "certificate_verification",
    ):
        assert forbidden not in text


async def test_cosmos_entity_store_handles_instance_entity_for_owner_cas() -> None:
    class FakeContainer:
        def __init__(self) -> None:
            self.document = {
                "id": "owner",
                "identityProvider": "aad",
                "userId": "user-1",
                "status": "pending",
                "_etag": "v1",
            }
            self.upserted: list[dict] = []

        def read_item(self, item, partition_key):
            assert item == "owner" and partition_key == "owner"
            return dict(self.document)

        def upsert_item(self, body):
            assert body.get("id") == "owner"
            self.document = {**dict(body), "_etag": "v2"}
            self.upserted.append(dict(body))
            return dict(self.document)

        def replace_item(self, item, body, etag, match_condition):
            assert item == "owner"
            assert etag == self.document["_etag"]
            assert match_condition is not None
            self.document = {**dict(body), "_etag": "v3"}
            return dict(self.document)

    class FakeStore(CosmosEntityStore):
        def __init__(self) -> None:
            self.container = FakeContainer()
            self._client = object()
            self._database_name = "memorywell"

        async def _container(self, entity: str):
            assert entity == "instance"
            return self.container

    store = FakeStore()
    await store.upsert_async("instance", FakeContainer().document)
    assert store.container.upserted
    versioned = await store.find_versioned_async("instance", "owner", "owner")
    assert versioned is not None and versioned.version == "v2"
    replaced = await store.replace_if_version_async(
        "instance",
        {"id": "owner", "identityProvider": "aad", "userId": "user-1", "status": "initializing"},
        versioned.version,
    )
    assert replaced is not None and replaced.version == "v3"
    owner_service = BffInstanceOwnerService(store)
    assert (await owner_service.find_async())["status"] == "initializing"
    assert AuthenticatedPrincipal("user-1", "Owner", "aad").user_id == "user-1"
