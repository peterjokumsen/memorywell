import json

import pytest

from memorywell_core.agents import (
    AiCallContext,
    AiQuotaOptions,
    AiUsageKind,
    AiUsageTracker,
    AzureOpenAiTranscriptionClient,
)
from memorywell_core.errors import AiQuotaExceededError, InvalidOperationError


class FakeUrlResponse:
    def __init__(self, payload: str) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload.encode()


class FakeUrlContext:
    def __init__(self, payload: str) -> None:
        self._response = FakeUrlResponse(payload)

    def __enter__(self):
        return self._response

    def __exit__(self, *_args):
        return False


def test_transcription_client_requires_configuration() -> None:
    client = AzureOpenAiTranscriptionClient({})
    assert client.model_version == "whisper-1"
    with pytest.raises(InvalidOperationError, match="not configured"):
        import asyncio

        asyncio.run(client.transcribe_async(b"ID3", "note.mp3", "audio/mpeg"))


async def test_transcription_client_records_audio_usage_and_duration() -> None:
    tracker = AiUsageTracker(AiQuotaOptions())
    client = AzureOpenAiTranscriptionClient(
        {
            "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com/",
            "AZURE_OPENAI_API_KEY": "secret",
            "AZURE_OPENAI_TRANSCRIPTION_DEPLOYMENT": "whisper-deploy",
        },
        usage_tracker=tracker,
    )
    calls = []

    def post(url, key, audio, filename, content_type):
        calls.append((url, key, audio, filename, content_type))
        return json.dumps({"text": "Hello", "duration": 6.5})

    client._post_audio = post  # type: ignore[method-assign]
    with AiCallContext.begin("h1", "transcription"):
        result = await client.transcribe_async(b"ID3", "note.mp3", "audio/mpeg", 99.0)
    assert result.text == "Hello"
    assert result.duration_seconds == 6.5
    assert result.model == "whisper-deploy"
    assert calls[0][0].startswith(
        "https://example.openai.azure.com/openai/deployments/whisper-deploy"
    )
    records = tracker.get_records()
    assert len(records) == 1
    assert records[0].kind is AiUsageKind.AUDIO
    assert records[0].audio_seconds == 6.5

    client._post_audio = lambda *args: json.dumps({"text": "Fallback"})  # type: ignore[method-assign]
    with AiCallContext.begin("h1", "transcription"):
        fallback = await client.transcribe_async(b"ID3", "note.mp3", "audio/mpeg", 3.25)
    assert fallback.duration_seconds == 3.25


def test_transcription_client_parses_and_validates_responses() -> None:
    client = AzureOpenAiTranscriptionClient(
        {"AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com", "AZURE_OPENAI_API_KEY": "k"}
    )
    assert client._parse_response('{"text":"ok"}', None).duration_seconds == 0.0
    with pytest.raises(InvalidOperationError, match="invalid JSON"):
        client._parse_response("{bad", None)
    with pytest.raises(InvalidOperationError, match="object"):
        client._parse_response("[]", None)
    with pytest.raises(InvalidOperationError, match="missing text"):
        client._parse_response('{"duration": 2}', None)
    body, content_type = client._multipart_body(b"abc", "a.mp3", "audio/mpeg")
    assert b'name="file"; filename="a.mp3"' in body
    assert b"abc" in body
    assert content_type.startswith("multipart/form-data; boundary=")


def test_transcription_client_transport_errors(monkeypatch) -> None:
    import urllib.request

    client = AzureOpenAiTranscriptionClient(
        {"AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com", "AZURE_OPENAI_API_KEY": "k"}
    )

    class FailingResponse:
        def read(self):
            return b'{"text":"via network"}'

    class Context:
        def __enter__(self):
            return FailingResponse()

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_args, **_kwargs: Context())
    assert "via network" in client._post_audio("https://x", "k", b"abc", "a.mp3", "audio/mpeg")

    def raise_http(*_args, **_kwargs):
        raise urllib.error.HTTPError(
            "https://x", 400, "bad", {"x": "y"}, __import__("io").BytesIO(b"detail")
        )

    monkeypatch.setattr(urllib.request, "urlopen", raise_http)
    with pytest.raises(InvalidOperationError, match="failed with 400"):
        client._post_audio("https://x", "k", b"abc", "a.mp3", "audio/mpeg")

    def raise_url(*_args, **_kwargs):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(urllib.request, "urlopen", raise_url)
    with pytest.raises(InvalidOperationError, match="down"):
        client._post_audio("https://x", "k", b"abc", "a.mp3", "audio/mpeg")


async def test_transcription_client_quota_and_response_error_paths() -> None:
    tracker = AiUsageTracker(
        AiQuotaOptions(daily_cost_limit_per_household=0, daily_request_limit_per_household=1)
    )
    first = AzureOpenAiTranscriptionClient(
        {"AZURE_OPENAI_ENDPOINT": "https://e", "AZURE_OPENAI_API_KEY": "k"},
        usage_tracker=tracker,
    )
    first._post_audio = lambda *args: '{"text":"ok"}'  # type: ignore[method-assign]
    with AiCallContext.begin("h1", "transcription"):
        await first.transcribe_async(b"ID3", "a.mp3", "audio/mpeg")
        with pytest.raises(AiQuotaExceededError):
            await first.transcribe_async(b"ID3", "a.mp3", "audio/mpeg")
    second = AzureOpenAiTranscriptionClient(
        {"AZURE_OPENAI_ENDPOINT": "https://e", "AZURE_OPENAI_API_KEY": "k"}
    )
    second._post_audio = lambda *args: '{"text": 123}'  # type: ignore[method-assign]
    with pytest.raises(InvalidOperationError, match="missing text"):
        await second.transcribe_async(b"ID3", "a.mp3", "audio/mpeg")
