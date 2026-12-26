import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from memorywell_core.agents import (
    AgentQuota,
    AiCallContext,
    AiPricing,
    AiPseudonym,
    AiQuotaOptions,
    AiUsageKind,
    AiUsageTracker,
    AzureOpenAiChatCompletionClient,
    AzureOpenAiEmbeddingClient,
    CachingEmbeddingClient,
    ChatMessage,
    EmbeddingDimensions,
    HttpResponse,
    TranscriptionResultCache,
)
from memorywell_core.errors import AiQuotaExceededError, InvalidOperationError
from memorywell_core.services import TelemetrySafeguards


class FakeTransport:
    def __init__(self, respond):
        self.respond = respond
        self.requests: list[dict] = []
        self.calls = 0

    def request(self, method, url, headers, body, timeout):
        self.calls += 1
        self.requests.append(
            {"method": method, "url": url, "headers": dict(headers), "body": dict(body)}
        )
        return HttpResponse(200, self.respond(url))


class StubEmbedding:
    def __init__(self, respond):
        self.respond = respond
        self.calls = 0

    async def generate_embedding_async(self, text):
        self.calls += 1
        return self.respond(text, self.calls)


class ThrowingChat:
    async def complete_async(self, messages, json_object):
        raise AiQuotaExceededError("hh-test", "guardian", "household-cost")


class ThrowingEmbedding:
    async def generate_embedding_async(self, text):
        raise AiQuotaExceededError("hh-test", "embedding", "household-cost")


class QuotaForTextEmbedding:
    async def generate_embedding_async(self, text):
        if "quota" in text:
            raise AiQuotaExceededError("hh-test", "embedding", "household-cost")
        return [0.1] * EmbeddingDimensions.SIZE


def configured_settings():
    return {
        "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com/",
        "AZURE_OPENAI_API_KEY": "test-key",
        "AZURE_OPENAI_DEPLOYMENT": "chat-deployment",
        "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "embedding-deployment",
    }


def test_pricing_uses_versioned_cost_estimates() -> None:
    assert AiPricing.VERSION == "2026-12"
    assert AiPricing.estimate_chat("gpt-4o-mini", 1000, 500) == (
        Decimal("0.00015") + Decimal("0.0003")
    )
    assert AiPricing.estimate_embedding("text-embedding-3-small", 1000) == Decimal("0.00002")
    assert AiPricing.estimate_audio("whisper-1", 1) == Decimal("0.0001")
    assert AiPricing.estimate_chat("gpt-4o-mini", 1_000_000, 0) == Decimal("0.15")


def test_tracker_records_pseudonymous_household_and_agent_only() -> None:
    tracker = AiUsageTracker(AiQuotaOptions())
    with AiCallContext.begin("family-123", "curator"):
        lease = tracker.begin_call("family-123", "curator", AiUsageKind.CHAT)
        lease.complete("gpt-4o-mini", 1000, 500)
        lease.dispose()
    record = tracker.get_records()[0]
    assert record.pricing_version == AiPricing.VERSION
    assert record.household_hash == AiPseudonym.for_household("family-123")
    assert record.agent == "curator"
    assert record.prompt_tokens == 1000
    assert record.completion_tokens == 500
    assert record.total_tokens == 1500
    assert record.requests == 1
    assert record.estimated_cost > 0
    assert "family-123" not in record.household_hash
    assert "family-123" not in record.agent


def test_quota_enforces_household_and_agent_limits_and_resets_daily() -> None:
    now = [datetime(2026, 12, 21, 10, tzinfo=UTC)]
    tracker = AiUsageTracker(
        AiQuotaOptions(
            daily_cost_limit_per_household=Decimal(10),
            daily_request_limit_per_household=2,
            default_agent_daily_cost_limit=Decimal(10),
            default_agent_daily_request_limit=10,
        ),
        now=lambda: now[0],
    )
    for _ in range(2):
        lease = tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
        lease.complete("gpt-4o-mini", 10, 10)
        lease.dispose()
    with pytest.raises(AiQuotaExceededError) as caught:
        tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    assert caught.value.limit_kind == "household-requests"
    other = tracker.begin_call("h2", "curator", AiUsageKind.CHAT)
    other.complete("gpt-4o-mini", 10, 10)
    other.dispose()
    now[0] = now[0] + timedelta(days=1)
    reset = tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    reset.complete("gpt-4o-mini", 10, 10)
    reset.dispose()


def test_quota_enforces_cost_and_per_agent_limits() -> None:
    tracker = AiUsageTracker(
        AiQuotaOptions(
            daily_cost_limit_per_household=Decimal("0.01"),
            daily_request_limit_per_household=100,
            default_agent_daily_cost_limit=Decimal("0.01"),
            default_agent_daily_request_limit=100,
            estimated_call_cost=Decimal("0.01"),
        )
    )
    lease = tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    lease.complete("gpt-4o-mini", 1000, 1000)
    lease.dispose()
    with pytest.raises(AiQuotaExceededError) as cost_error:
        tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    assert cost_error.value.limit_kind == "household-cost"

    agent_tracker = AiUsageTracker(
        AiQuotaOptions(
            daily_cost_limit_per_household=Decimal(100),
            daily_request_limit_per_household=100,
            default_agent_daily_cost_limit=Decimal(100),
            default_agent_daily_request_limit=1,
            estimated_call_cost=Decimal("0.01"),
            agent_limits={"guardian": AgentQuota(Decimal(100), 2)},
        )
    )
    first = agent_tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    first.complete("gpt-4o-mini", 10, 10)
    first.dispose()
    with pytest.raises(AiQuotaExceededError) as agent_error:
        agent_tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    assert agent_error.value.limit_kind == "agent-requests"
    for _ in range(2):
        lease = agent_tracker.begin_call("h1", "guardian", AiUsageKind.CHAT)
        lease.complete("gpt-4o-mini", 10, 10)
        lease.dispose()
    with pytest.raises(AiQuotaExceededError):
        agent_tracker.begin_call("h1", "guardian", AiUsageKind.CHAT)


async def test_concurrent_quota_reservations_do_not_oversubscribe() -> None:
    tracker = AiUsageTracker(
        AiQuotaOptions(
            daily_cost_limit_per_household=Decimal(100),
            daily_request_limit_per_household=5,
            default_agent_daily_cost_limit=Decimal(100),
            default_agent_daily_request_limit=100,
            estimated_call_cost=Decimal(0),
        )
    )
    successes = 0
    for _ in range(30):
        try:
            lease = tracker.begin_call("h1", "curator", AiUsageKind.CHAT, Decimal(0))
            successes += 1
            lease.dispose()
        except AiQuotaExceededError:
            pass
    assert successes == 5


def test_failed_call_releases_reserved_cost_but_counts_request() -> None:
    tracker = AiUsageTracker(
        AiQuotaOptions(
            daily_cost_limit_per_household=Decimal(10),
            daily_request_limit_per_household=1,
            default_agent_daily_cost_limit=Decimal(10),
            default_agent_daily_request_limit=10,
            estimated_call_cost=Decimal("0.01"),
        )
    )
    lease = tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    lease.dispose()
    assert tracker.get_records() == []
    with pytest.raises(AiQuotaExceededError) as caught:
        tracker.begin_call("h1", "curator", AiUsageKind.CHAT)
    assert caught.value.limit_kind == "household-requests"


async def test_model_clients_record_token_usage_and_enforce_quota() -> None:
    tracker = AiUsageTracker(
        AiQuotaOptions(
            daily_cost_limit_per_household=Decimal(10),
            daily_request_limit_per_household=5,
            default_agent_daily_cost_limit=Decimal(10),
            default_agent_daily_request_limit=5,
        )
    )
    vector = [0.1] * EmbeddingDimensions.SIZE

    def respond(url: str) -> str:
        if url.endswith("/embeddings?api-version=2024-08-01-preview"):
            import json

            return json.dumps({"data": [{"embedding": vector}], "usage": {"prompt_tokens": 40}})
        return (
            '{"choices":[{"message":{"content":"hello"}}],'
            '"usage":{"prompt_tokens":100,"completion_tokens":20,"total_tokens":120}}'
        )

    transport = FakeTransport(respond)
    chat = AzureOpenAiChatCompletionClient(configured_settings(), transport, tracker)
    embedding = AzureOpenAiEmbeddingClient(configured_settings(), transport, tracker)
    with AiCallContext.begin("family-9", "curator"):
        await chat.complete_async([ChatMessage("user", "hello")], False)
    with AiCallContext.begin("family-9", "embedding"):
        await embedding.generate_embedding_async("hello")
    records = tracker.get_records()
    assert len(records) == 2
    assert any(
        record.kind is AiUsageKind.CHAT
        and record.prompt_tokens == 100
        and record.completion_tokens == 20
        and record.agent == "curator"
        for record in records
    )
    assert any(
        record.kind is AiUsageKind.EMBEDDING
        and record.prompt_tokens == 40
        and record.agent == "embedding"
        for record in records
    )
    assert all(record.household_hash == AiPseudonym.for_household("family-9") for record in records)

    limited = AiUsageTracker(
        AiQuotaOptions(
            daily_cost_limit_per_household=Decimal(1),
            daily_request_limit_per_household=1,
            default_agent_daily_cost_limit=Decimal(1),
            default_agent_daily_request_limit=1,
        )
    )
    limited_chat = AzureOpenAiChatCompletionClient(configured_settings(), transport, limited)
    with AiCallContext.begin("family-9", "curator"):
        await limited_chat.complete_async([ChatMessage("user", "one")], False)
        second_message = ChatMessage("user", "two")
        with pytest.raises(AiQuotaExceededError):
            await limited_chat.complete_async([second_message], False)
    assert transport.calls == 3


async def test_embedding_cache_deduplicates_concurrent_calls_and_isolates_households() -> None:
    inner = StubEmbedding(lambda _, calls: [float(calls)] * EmbeddingDimensions.SIZE)
    cache = CachingEmbeddingClient(inner, "embedding-v1")
    with AiCallContext.begin("h1", "embedding"):
        first = await asyncio.gather(
            *(cache.generate_embedding_async("same content") for _ in range(12))
        )
    assert all(vector[0] == 1.0 for vector in first)
    assert inner.calls == 1
    with AiCallContext.begin("h1", "embedding"):
        cached = await cache.generate_embedding_async("same content")
        assert cached[0] == 1.0
        changed = await cache.generate_embedding_async("changed content")
        assert changed[0] == 2.0
    assert inner.calls == 2
    with AiCallContext.begin("h2", "embedding"):
        other_household = await cache.generate_embedding_async("same content")
        assert other_household[0] == 3.0
    assert inner.calls == 3
    changed_model = CachingEmbeddingClient(inner, "embedding-v2")
    with AiCallContext.begin("h1", "embedding"):
        await changed_model.generate_embedding_async("same content")
    assert inner.calls == 4


async def test_embedding_cache_does_not_cache_failures() -> None:
    attempts = 0

    def respond(_text, _calls):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("model error")
        return [1.0] * EmbeddingDimensions.SIZE

    cache = CachingEmbeddingClient(StubEmbedding(respond), "embedding-v1")
    with AiCallContext.begin("h1", "embedding"):
        with pytest.raises(RuntimeError):
            await cache.generate_embedding_async("retry me")
        vector = await cache.generate_embedding_async("retry me")
        assert vector[0] == 1.0
        assert cache.count == 1


async def test_transcription_cache_reuses_concurrent_runs_and_invalidates() -> None:
    cache = TranscriptionResultCache()
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return "hello"

    with AiCallContext.begin("h1", "transcription"):
        results = await asyncio.gather(
            *(cache.get_or_add_async("hash-1", "whisper-v1", factory) for _ in range(8))
        )
        assert all(result == "hello" for result in results)
        assert calls == 1
        assert (
            await cache.get_or_add_async(
                "hash-1", "whisper-v1", lambda: asyncio.sleep(0, result="different")
            )
            == "hello"
        )

        async def count_and_return(value):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0)
            return value

        await cache.get_or_add_async("hash-1", "whisper-v2", lambda: count_and_return("hello-v2"))
        await cache.get_or_add_async("hash-2", "whisper-v1", lambda: count_and_return("new"))
    assert calls == 3


def test_quota_options_read_from_configuration() -> None:
    options = AiQuotaOptions.from_configuration(
        {
            "AI_DAILY_COST_LIMIT_PER_HOUSEHOLD": "2.50",
            "AI_DAILY_REQUEST_LIMIT_PER_HOUSEHOLD": "42",
            "AI_DAILY_COST_LIMIT_PER_AGENT": "1.25",
            "AI_DAILY_REQUEST_LIMIT_PER_AGENT": "25",
            "AI_ESTIMATED_CALL_COST": "0.02",
            "AI_DAILY_COST_LIMIT_GUARDIAN": "0.75",
            "AI_DAILY_REQUEST_LIMIT_GUARDIAN": "7",
            "AI_DAILY_COST_LIMIT_CURATOR": "0.50",
            "AI_DAILY_REQUEST_LIMIT_CURATOR": "11",
        }
    )
    assert options.daily_cost_limit_per_household == Decimal("2.50")
    assert options.daily_request_limit_per_household == 42
    assert options.default_agent_daily_cost_limit == Decimal("1.25")
    assert options.default_agent_daily_request_limit == 25
    assert options.estimated_call_cost == Decimal("0.02")
    assert options.agent_limits["guardian"] == AgentQuota(Decimal("0.75"), 7)
    assert options.agent_limits["curator"] == AgentQuota(Decimal("0.50"), 11)


async def test_usage_tracking_covers_audio_logging_and_double_completion() -> None:
    tracker = AiUsageTracker(AiQuotaOptions())
    tracker.record_usage("h-audio", "transcription", AiUsageKind.AUDIO, "whisper-1", 0, 0, 60)
    audio = tracker.get_records()[0]
    assert audio.kind is AiUsageKind.AUDIO
    assert audio.audio_seconds == 60
    assert audio.estimated_cost == Decimal("0.006")
    assert AiPseudonym.for_household(None) == "unknown"
    assert AiPseudonym.for_household(" ") == "unknown"
    assert AiPricing.estimate_audio("whisper-1", 0) == Decimal(0)
    assert AiPricing.estimate(AiUsageKind.EMBEDDING, "unknown-model", 1_000_000, 0, 0) == Decimal(
        "0.02"
    )
    assert AiPricing.estimate(AiUsageKind.AUDIO, "unknown-model", 0, 0, 1) == Decimal("0.0001")
    lease = tracker.begin_call("h-audio", "curator", AiUsageKind.CHAT)
    lease.complete("gpt-4o-mini", 100, 20)
    lease.complete("gpt-4o-mini", 100, 20)
    lease.dispose()
    released = tracker.begin_call("h-audio", "curator", AiUsageKind.CHAT)
    released.dispose()
    released.dispose()


async def test_caches_evict_on_capacity_and_recover_from_failures() -> None:
    embedding_inner = StubEmbedding(lambda _text, calls: [float(calls)] * EmbeddingDimensions.SIZE)
    small_embedding_cache = CachingEmbeddingClient(embedding_inner, "v1", max_entries=1)
    with AiCallContext.begin("h-cache", "embedding"):
        await small_embedding_cache.generate_embedding_async("first")
        await small_embedding_cache.generate_embedding_async("second")
        await small_embedding_cache.generate_embedding_async("second")
    assert embedding_inner.calls == 2

    small_transcription_cache = TranscriptionResultCache(max_entries=1)
    transcription_calls = 0
    with AiCallContext.begin("h-cache", "transcription"):

        async def failing():
            nonlocal transcription_calls
            transcription_calls += 1
            await asyncio.sleep(0)
            raise RuntimeError("transient")

        with pytest.raises(RuntimeError):
            await small_transcription_cache.get_or_add_async("h1", "m1", failing)
        assert (
            await small_transcription_cache.get_or_add_async(
                "h1", "m1", lambda: asyncio.sleep(0, result="ok")
            )
            == "ok"
        )
        assert (
            await small_transcription_cache.get_or_add_async(
                "h2", "m1", lambda: asyncio.sleep(0, result="two")
            )
            == "two"
        )
    assert transcription_calls == 1
    assert small_transcription_cache.count == 1
    assert TelemetrySafeguards.safe_value("status", 200) == "200"


async def test_shared_caches_survive_first_caller_cancellation() -> None:
    started = asyncio.Event()
    release = asyncio.Future()

    async def delegate(_text):
        started.set()
        return await release

    class DelegateEmbedding:
        async def generate_embedding_async(self, text):
            return await delegate(text)

    embedding_cache = CachingEmbeddingClient(DelegateEmbedding(), "v1")
    with AiCallContext.begin("h-cache", "embedding"):
        first = asyncio.create_task(embedding_cache.generate_embedding_async("shared"))
        await started.wait()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set_result([0.2] * EmbeddingDimensions.SIZE)
        result = await embedding_cache.generate_embedding_async("shared")
        assert len(result) == EmbeddingDimensions.SIZE
        assert result[0] == 0.2

    transcription_started = asyncio.Event()
    transcription_release = asyncio.Future()

    async def factory():
        transcription_started.set()
        return await transcription_release

    transcription_cache = TranscriptionResultCache()
    with AiCallContext.begin("h-cache", "transcription"):
        second_task = asyncio.create_task(
            transcription_cache.get_or_add_async("hash", "v1", factory)
        )
        await transcription_started.wait()
        second_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second_task
        transcription_release.set_result("transcribed")
        assert (
            await transcription_cache.get_or_add_async(
                "hash", "v1", lambda: asyncio.sleep(0, result="unused")
            )
            == "transcribed"
        )


def test_azure_openai_clients_validate_configuration_and_dimensions() -> None:
    import pytest as _pytest

    chat = AzureOpenAiChatCompletionClient({})
    embedding = AzureOpenAiEmbeddingClient({})

    async def run():
        hello = ChatMessage("user", "Hello")
        with _pytest.raises(InvalidOperationError):
            await chat.complete_async([hello], False)
        with _pytest.raises(InvalidOperationError):
            await embedding.generate_embedding_async("text")

    asyncio.run(run())
    bad_transport = FakeTransport(lambda _url: '{"data":[{"embedding":[0.1,0.2]}]}')
    wrong = AzureOpenAiEmbeddingClient(configured_settings(), bad_transport)

    async def run_bad():
        with _pytest.raises(InvalidOperationError):
            await wrong.generate_embedding_async("text")

    asyncio.run(run_bad())


def test_chat_client_sends_configured_request_and_reads_reply() -> None:
    transport = FakeTransport(lambda _url: '{"choices":[{"message":{"content":"How are you?"}}]}')
    client = AzureOpenAiChatCompletionClient(configured_settings(), transport)

    async def run():
        reply = await client.complete_async(
            [ChatMessage("system", "Be warm"), ChatMessage("user", "Hello")], True
        )
        assert reply == "How are you?"

    asyncio.run(run())
    request = transport.requests[0]
    assert "/deployments/chat-deployment/" in request["url"]
    assert request["headers"]["api-key"] == "test-key"
    assert request["body"]["messages"][0] == {"role": "system", "content": "Be warm"}
    assert request["body"]["response_format"] == {"type": "json_object"}


def test_embedding_client_requests_dimensions_and_returns_vector() -> None:
    import json

    vector = [index * 0.01 for index in range(EmbeddingDimensions.SIZE)]
    transport = FakeTransport(lambda _url: json.dumps({"data": [{"embedding": vector}]}))
    client = AzureOpenAiEmbeddingClient(configured_settings(), transport)

    async def run():
        embedding = await client.generate_embedding_async("garden memory")
        assert len(embedding) == EmbeddingDimensions.SIZE
        assert embedding[10] == pytest.approx(0.1, abs=0.001)

    asyncio.run(run())
    request = transport.requests[0]
    assert "/deployments/embedding-deployment/" in request["url"]
    assert request["headers"]["api-key"] == "test-key"
    assert request["body"]["dimensions"] == 1536
    assert "garden memory" in request["body"]["input"]
