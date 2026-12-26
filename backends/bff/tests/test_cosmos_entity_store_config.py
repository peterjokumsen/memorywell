import ast
from pathlib import Path

from memorywell_bff.store import CosmosEntityStore
from memorywell_core.persistence import CosmosConfiguration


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
