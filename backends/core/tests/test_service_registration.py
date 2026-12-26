from memorywell_core.agents import (
    AzureOpenAiChatCompletionClient,
    CachingEmbeddingClient,
)
from memorywell_core.services import create_core_services, setup_telemetry


def test_service_registration_resolves_telemetry_and_clients() -> None:
    settings = {
        "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com/",
        "AZURE_OPENAI_API_KEY": "test-key",
        "AZURE_OPENAI_DEPLOYMENT": "chat-deployment",
        "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "embedding-deployment",
    }
    services = create_core_services(settings)
    assert services.quota_options is not None
    assert services.usage_tracker is not None
    assert isinstance(services.chat_client, AzureOpenAiChatCompletionClient)
    assert isinstance(services.embedding_client, CachingEmbeddingClient)
    assert services.transcription_cache is not None
    telemetry = setup_telemetry(settings, "fallback-service")
    assert telemetry.tracer_provider is not None
    assert telemetry.meter_provider is not None
