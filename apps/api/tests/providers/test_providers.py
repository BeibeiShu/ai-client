import asyncio

import pytest
from pydantic import TypeAdapter

from app.providers import (
    ChatRequest,
    ChatResponse,
    ContentPart,
    EnvCredentialResolver,
    ErrorEvent,
    FilePart,
    FinishReason,
    ImagePart,
    MessageEnd,
    MessageStart,
    ModelCapabilities,
    NeutralMessage,
    ProviderConfig,
    ProviderError,
    ProviderErrorCode,
    ProviderRegistry,
    ReasoningSummaryDelta,
    StreamEvent,
    TextDelta,
    TextPart,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallPart,
    ToolCallStart,
    ToolResultPart,
    Usage,
    UsageEvent,
    get_builtin_capabilities,
    merge_capabilities,
)

from .fake_adapter import FakeAdapter


@pytest.mark.parametrize(
    "part",
    [
        TextPart(text="hello"),
        ImagePart(file_id="image-1"),
        ImagePart(url="https://example.invalid/image"),
        FilePart(file_id="file-1"),
        ToolCallPart(call_id="call-1", name="lookup", arguments={"id": 1}),
        ToolResultPart(call_id="call-1", content="Missing", is_error=True),
    ],
)
def test_content_round_trip(part):
    adapter = TypeAdapter(ContentPart)
    result = adapter.validate_json(adapter.dump_json(part))
    assert type(result) is type(part)
    assert result == part


@pytest.mark.parametrize(
    "event",
    [
        MessageStart(),
        TextDelta(delta="hello"),
        ReasoningSummaryDelta(delta="Checked inputs"),
        ToolCallStart(call_id="call-1", name="lookup"),
        ToolCallArgumentsDelta(call_id="call-1", delta='{"id":1}'),
        ToolCallEnd(call_id="call-1"),
        UsageEvent(usage=Usage(output_tokens=1)),
        MessageEnd(finish_reason=FinishReason.STOP),
        ErrorEvent(error=ProviderError(ProviderErrorCode.SERVER, "Provider unavailable")),
    ],
)
def test_stream_event_round_trip(event):
    adapter = TypeAdapter(StreamEvent)
    payload = adapter.dump_json(event)
    result = adapter.validate_json(payload)
    assert type(result) is type(event)
    assert adapter.dump_json(result) == payload


def test_provider_error_is_safe():
    secret = "private-test-token"
    with pytest.raises(ProviderError) as raised:
        raise ProviderError(
            ProviderErrorCode.RATE_LIMIT,
            "Provider rate limit reached",
            retryable=True,
            retry_after_seconds=1.5,
            raw={"status_code": 429, "message": f"Bearer {secret}", "api_key": secret},
        )
    error = raised.value
    adapter = TypeAdapter(ProviderError)
    payload = adapter.dump_json(error)
    assert secret not in repr(error)
    assert secret not in str(error)
    assert secret.encode() not in payload
    assert adapter.validate_json(payload) == error
    assert error.raw == {"status_code": 429}


def test_env_credential_resolver(monkeypatch):
    resolver = EnvCredentialResolver()
    monkeypatch.setenv("FAKE_API_KEY", "private-test-token")
    assert resolver.resolve("FAKE_API_KEY") == "private-test-token"
    assert "private-test-token" not in repr(resolver)
    monkeypatch.delenv("FAKE_API_KEY")
    with pytest.raises(ProviderError, match="Provider credential is missing") as raised:
        resolver.resolve("FAKE_API_KEY")
    assert raised.value.code == ProviderErrorCode.AUTH
    assert "FAKE_API_KEY" not in repr(raised.value)


def test_capability_overrides():
    builtin = ModelCapabilities(vision=True, tools=True)
    merged = merge_capabilities(builtin, {"vision": False, "context_window": 100})
    assert merged == ModelCapabilities(tools=True, context_window=100)
    assert builtin.vision


def test_unknown_model_capabilities():
    assert get_builtin_capabilities("unlisted-model") == ModelCapabilities(
        streaming=True, vision=False, tools=False
    )


def test_registry():
    registry = ProviderRegistry()
    resolver = EnvCredentialResolver()
    config = ProviderConfig(id="fake", type="fake", name="Fake")
    with pytest.raises(ValueError, match="Unknown provider type: 'fake'"):
        registry.create(config, resolver)
    registry.register("fake", FakeAdapter)
    adapter = registry.create(config, resolver)
    assert isinstance(adapter, FakeAdapter)
    assert adapter.config is config
    assert adapter.credential_resolver is resolver


def test_fake_adapter():
    adapter = FakeAdapter(
        ProviderConfig(id="fake", type="fake", name="Fake"), EnvCredentialResolver()
    )
    request = ChatRequest(
        model="fake-model",
        messages=[NeutralMessage(role="user", content=[TextPart(text="Hi")])],
    )

    async def verify():
        assert [model.id for model in await adapter.list_models()] == ["fake-model"]
        assert [event async for event in adapter.stream_chat(request)] == [
            MessageStart(),
            TextDelta(delta="Hello"),
            UsageEvent(usage=Usage(output_tokens=1)),
            MessageEnd(finish_reason=FinishReason.STOP),
        ]
        assert await adapter.chat(request) == ChatResponse(
            message=NeutralMessage(role="assistant", content=[TextPart(text="Hello")]),
            usage=Usage(output_tokens=1),
            finish_reason=FinishReason.STOP,
        )

    asyncio.run(verify())
