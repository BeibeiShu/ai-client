import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.providers import (
    ChatRequest,
    EnvCredentialResolver,
    ErrorEvent,
    FinishReason,
    ImagePart,
    MessageEnd,
    MessageStart,
    NeutralMessage,
    ProviderConfig,
    ProviderError,
    ProviderErrorCode,
    ProviderRegistry,
    ReasoningSummaryDelta,
    TextDelta,
    TextPart,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallPart,
    ToolCallStart,
    ToolDefinition,
    ToolResultPart,
    Usage,
    UsageEvent,
)
from app.providers.azure_foundry import AzureFoundryAdapter
from app.providers.registry import register_builtin_adapters
from app.providers.types import CitationsEvent

_KEY = "private-test-key"
_FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def build_adapter(monkeypatch):
    monkeypatch.setenv("TEST_FOUNDRY_KEY", _KEY)

    def build(handler, **extra_config):
        return AzureFoundryAdapter(
            ProviderConfig(
                id="azure",
                type="azure_foundry",
                name="Foundry",
                base_url="https://foundry.example.invalid/openai/v1",
                credential_ref="TEST_FOUNDRY_KEY",
                extra_config=extra_config,
            ),
            EnvCredentialResolver(),
            transport=httpx.MockTransport(handler),
        )

    return build


def _request(**kwargs):
    return ChatRequest(
        model=kwargs.pop("model", "gpt-6.2-astra-deployment"),
        messages=kwargs.pop(
            "messages", [NeutralMessage(role="user", content=[TextPart(text="Hello")])]
        ),
        **kwargs,
    )


def _stream(adapter, request=None):
    async def collect():
        return [event async for event in adapter.stream_chat(request or _request())]

    return asyncio.run(collect())


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        (
            "text",
            [
                MessageStart(),
                TextDelta(delta="Hello"),
                UsageEvent(
                    usage=Usage(
                        input_tokens=12,
                        output_tokens=8,
                        cached_tokens=3,
                        reasoning_tokens=2,
                    )
                ),
                MessageEnd(finish_reason=FinishReason.STOP),
            ],
        ),
        (
            "reasoning",
            [
                MessageStart(),
                ReasoningSummaryDelta(delta="Checked "),
                ReasoningSummaryDelta(delta="the request."),
                TextDelta(delta="Done"),
                UsageEvent(usage=Usage()),
                MessageEnd(finish_reason=FinishReason.STOP),
            ],
        ),
        (
            "tool",
            [
                MessageStart(),
                ToolCallStart(call_id="call_123", name="lookup"),
                ToolCallArgumentsDelta(call_id="call_123", delta='{"id":'),
                ToolCallArgumentsDelta(call_id="call_123", delta="7}"),
                ToolCallEnd(call_id="call_123"),
                UsageEvent(usage=Usage()),
                MessageEnd(finish_reason=FinishReason.TOOL_CALLS),
            ],
        ),
    ],
)
def test_sse_mapping(build_adapter, fixture, expected):
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/openai/v1/responses"
        assert request.headers["api-key"] == _KEY
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(_FIXTURES / f"azure_{fixture}.sse").read_bytes(),
        )

    assert _stream(build_adapter(handler)) == expected


def test_sse_url_citation_extraction_and_deduplication(build_adapter):
    result = {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": "Found sources",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "url": "https://example.org/article",
                                "title": "Article",
                            },
                            {
                                "type": "url_citation",
                                "url": "https://example.org/article",
                                "title": "Duplicate title",
                            },
                            {
                                "type": "url_citation",
                                "url": "ftp://example.org/file",
                                "title": "Unsupported scheme",
                            },
                        ],
                    }
                ],
            }
        ],
    }

    def handler(request):
        events = [
            ("response.output_text.annotation.added", {
                "annotation": {"type": "url_citation", "url": "https://example.net/no-title"},
            }),
            ("response.completed", {"response": result}),
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="".join(
                f"event: {event}\ndata: {json.dumps(data)}\n\n"
                for event, data in events
            ),
        )

    events = _stream(build_adapter(handler))
    assert [event for event in events if isinstance(event, CitationsEvent)] == [
        CitationsEvent(
            citations=[
                {"title": "Article", "url": "https://example.org/article"},
                {"title": "example.net", "url": "https://example.net/no-title"},
            ]
        )
    ]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("override", [None, "high"])
def test_search_context_retries_once_without_unsupported_parameter(build_adapter, stream, override):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body["tools"])
        if len(requests) == 1:
            return httpx.Response(400, json={"error": {
                "code": "unsupported_parameter", "param": "tools[0].search_context_size",
            }})
        result = {"status": "completed", "output": [{"type": "web_search_call", "action": {
            "query": "Ada Example university publications",
        }}, {"type": "web_search_call", "action": {"query": "Bearer " + _KEY}}]}
        if stream:
            return httpx.Response(
                200, text=f"event: response.completed\ndata: {json.dumps({'response': result})}\n\n",
            )
        return httpx.Response(200, json=result)

    options = {"search_context_size": override} if override else {}
    adapter = build_adapter(debug_search_queries=True, handler=handler, **options)
    adapter.config.base_url = "HTTPS://UIT-OPENAI.services.ai.azure.com/OpenAI/V1///"
    request = _request(model="gpt-6.2-astra", web_search=True)
    if stream:
        assert any(isinstance(event, MessageEnd) for event in _stream(adapter, request))
    else:
        asyncio.run(adapter.chat(request))
    assert requests == [
        [{"type": "web_search_preview", "search_context_size": override or "medium"}],
        [{"type": "web_search_preview"}],
    ]
    assert adapter.search_queries == ["Ada Example university publications"]


@pytest.mark.parametrize(
    ("fixture", "code"),
    [
        ("failed", ProviderErrorCode.SERVER),
        ("incomplete", ProviderErrorCode.UNKNOWN),
    ],
)
def test_terminal_error_events(build_adapter, fixture, code):
    content = (_FIXTURES / f"azure_{fixture}.sse").read_bytes()
    events = _stream(
        build_adapter(lambda request: httpx.Response(200, content=content))
    )
    assert isinstance(events[-1], ErrorEvent)
    assert events[-1].error.code == code
    assert _KEY not in events[-1].model_dump_json()
    assert not any(isinstance(event, MessageEnd) for event in events)


def test_non_streaming_request_and_tool_round_trip(build_adapter):
    call = ToolCallPart(call_id="call_1", name="lookup", arguments={"id": 7})
    request = _request(
        system_prompt="Be concise",
        temperature=0.5,
        top_p=0.9,
        max_output_tokens=200,
        reasoning_effort="medium",
        required_tool="lookup",
        tools=[
            ToolDefinition(
                name="lookup",
                description="Find an item",
                parameters={
                    "type": "object",
                    "properties": {"id": {"type": "integer"}},
                },
            )
        ],
        messages=[
            NeutralMessage(
                role="user",
                content=[
                    TextPart(text="Look this up"),
                    ImagePart(url="https://example.invalid/image"),
                ],
            ),
            NeutralMessage(role="assistant", content=[TextPart(text="Checking"), call]),
            NeutralMessage(
                role="tool", content=[ToolResultPart(call_id="call_1", content="yes")]
            ),
        ],
    )

    def handler(http_request):
        body = json.loads(http_request.content)
        assert http_request.headers["api-key"] == _KEY
        assert http_request.url.path == "/openai/v1/responses"
        assert body == {
            "model": request.model,
            "store": False,
            "stream": False,
            "instructions": "Be concise",
            "max_output_tokens": 200,
            "reasoning": {"effort": "medium", "summary": "auto"},
            "tools": [{"type": "function", **request.tools[0].model_dump(exclude_none=True)}],
            "tool_choice": {"type": "function", "name": "lookup"},
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "Look this up"},
                        {
                            "type": "input_image",
                            "detail": "auto",
                            "image_url": "https://example.invalid/image",
                        },
                    ],
                },
                {
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Checking"}],
                },
                {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "lookup",
                    "arguments": '{"id": 7}',
                },
                {"type": "function_call_output", "call_id": "call_1", "output": "yes"},
            ],
        }
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "Next"}],
                    },
                    body["input"][2],
                ],
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 6,
                    "output_tokens_details": {"reasoning_tokens": 4},
                },
            },
        )

    response = asyncio.run(build_adapter(handler).chat(request))
    assert response.message.content == [TextPart(text="Next"), call]
    assert response.finish_reason == FinishReason.TOOL_CALLS
    assert response.usage == Usage(input_tokens=10, output_tokens=6, reasoning_tokens=4)


@pytest.mark.parametrize(
    ("reason", "finish"),
    [
        ("max_output_tokens", FinishReason.LENGTH),
        ("content_filter", FinishReason.CONTENT_FILTER),
    ],
)
def test_non_streaming_incomplete(build_adapter, reason, finish):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "status": "incomplete",
                "incomplete_details": {"reason": reason},
            },
        )

    assert asyncio.run(build_adapter(handler).chat(_request())).finish_reason == finish


def test_text_model_drops_unsupported_fields(build_adapter):
    def handler(request):
        assert json.loads(request.content) == {
            "model": "unknown-deployment",
            "store": False,
            "stream": False,
            "input": [
                {"role": "user", "content": [{"type": "input_text", "text": "Hi"}]}
            ],
            "temperature": 0.2,
            "top_p": 0.8,
        }
        return httpx.Response(200, json={"status": "completed", "output": []})

    request = _request(
        model="unknown-deployment",
        temperature=0.2,
        top_p=0.8,
        reasoning_effort="low",
        tools=[
            ToolDefinition(name="lookup", description="Find an item", parameters={})
        ],
        required_tool="lookup",
        messages=[
            NeutralMessage(
                role="user",
                content=[
                    TextPart(text="Hi"),
                    ImagePart(file_id="image-1"),
                ],
            )
        ],
    )
    assert (
        asyncio.run(build_adapter(handler).chat(request)).finish_reason
        == FinishReason.STOP
    )


@pytest.mark.parametrize(
    ("status", "wording", "code", "retryable"),
    [
        (401, "", ProviderErrorCode.AUTH, False),
        (403, "", ProviderErrorCode.AUTH, False),
        (429, "", ProviderErrorCode.RATE_LIMIT, True),
        (
            400,
            "maximum context length exceeded",
            ProviderErrorCode.CONTEXT_LENGTH,
            False,
        ),
        (400, "blocked by content filter", ProviderErrorCode.CONTENT_FILTER, False),
        (404, "", ProviderErrorCode.INVALID_REQUEST, False),
        (500, "", ProviderErrorCode.SERVER, True),
    ],
)
def test_http_error_mapping(build_adapter, status, wording, code, retryable):
    def handler(request):
        return httpx.Response(
            status,
            headers={"retry-after": "2"},
            json={"error": {"message": f"{wording} {_KEY}", "api-key": _KEY}},
        )

    adapter = build_adapter(handler)
    with pytest.raises(ProviderError) as raised:
        asyncio.run(adapter.chat(_request()))
    error = raised.value
    assert error.code == code
    assert error.retryable is retryable
    assert error.retry_after_seconds == (2 if status == 429 else None)
    assert error.raw == {"status_code": status}
    assert _KEY not in str(error)
    assert _KEY not in repr(error)
    assert error.__context__ is None
    events = _stream(adapter)
    assert events == [ErrorEvent(error=error)]
    assert _KEY not in events[0].model_dump_json()


@pytest.mark.parametrize(
    ("exception_type", "code"),
    [
        (httpx.ReadTimeout, ProviderErrorCode.TIMEOUT),
        (httpx.ConnectError, ProviderErrorCode.NETWORK),
    ],
)
def test_transport_errors_hide_credentials(build_adapter, exception_type, code):
    def handler(request):
        assert request.extensions["timeout"]["connect"] == 10
        assert request.extensions["timeout"]["read"] == 75
        raise exception_type(_KEY, request=request)

    adapter = build_adapter(handler, read_timeout=75)
    with pytest.raises(ProviderError) as raised:
        asyncio.run(adapter.chat(_request()))
    error = raised.value
    assert error.code == code
    assert error.retryable
    assert error.__context__ is None
    assert _KEY not in repr(error)
    assert _KEY not in repr(adapter)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(("model", "deployment"), [
    ("gpt-6.2-luna", "gpt-6-luna"),
    ("gpt-6-luna", "gpt-6-luna"),
    ("gpt-6.1-terra", "gpt-6.1-terra"),
    ("gpt-6.2-sol", "gpt-6.2-sol"),
    ("gpt-6.2-astra", "gpt-6.2-astra"),
])
def test_responses_deployment_mapping_preserves_reasoning_and_search(build_adapter, stream, model, deployment):
    adapter = build_adapter(lambda _: pytest.fail("Building a request must remain offline"))
    adapter.config.base_url = "https://uit-openai.services.ai.azure.com/openai/v1"
    body = adapter._request_body(_request(model=model, reasoning_effort="high", web_search=True), stream=stream)

    assert body["model"] == deployment
    assert body["reasoning"] == {"summary": "auto", "effort": "high"}
    assert body["tools"] == [{"type": "web_search_preview", "search_context_size": "medium"}]


@pytest.mark.parametrize("family", ["astra", "sol", "luna"])
def test_list_models_is_offline(build_adapter, family):
    def forbid_request(request):
        pytest.fail("Listing deployments must not make a request")

    adapter = build_adapter(
        forbid_request,
        deployments=[
            f"gpt-6.2-{family}-main",
            {"name": "another-deployment", "display_name": "Another"},
        ],
    )
    first, second = asyncio.run(adapter.list_models())
    assert first.id == first.display_name == f"gpt-6.2-{family}-main"
    assert first.capabilities.model_dump() == {
        "vision": True,
        "tools": True,
        "reasoning": True,
        "reasoning_efforts": ["low", "medium", "high"],
        "structured_output": True,
        "streaming": True,
        "context_window": 1050000,
        "max_output_tokens": 128000,
    }
    assert second.id == "another-deployment"
    assert second.display_name == "Another"
    assert not second.capabilities.tools


def test_builtin_registration():
    registry = ProviderRegistry()
    register_builtin_adapters(registry)
    adapter = registry.create(
        ProviderConfig(id="azure", type="azure_foundry", name="Foundry"),
        EnvCredentialResolver(),
    )
    assert isinstance(adapter, AzureFoundryAdapter)


def test_inline_image_is_serialized_as_input_image(build_adapter):
    def unexpected_request(request):
        pytest.fail("Payload serialization must stay offline.")

    adapter = build_adapter(unexpected_request)
    url = "data:image/png;base64,aW1hZ2U="
    request = _request(messages=[NeutralMessage(role="user", content=[ImagePart(url=url)])])
    body = adapter._request_body(request, stream=True)
    assert body["input"][0]["content"] == [
        {"type": "input_image", "detail": "auto", "image_url": url},
    ]


@pytest.mark.parametrize("effort", [None, "medium"])
def test_stream_retries_without_summary_and_emits_web_search_progress(build_adapter, effort):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(400, json={"error": {
                "code": "unsupported_parameter", "param": "reasoning.summary",
            }})
        events = [
            ("response.web_search_call.in_progress", {}),
            ("response.web_search_call.searching", {}),
            ("response.web_search_call.completed", {}),
            ("response.reasoning_summary_text.delta", {"delta": "Checked public sources."}),
            ("response.output_text.delta", {"delta": "Answer"}),
            ("response.completed", {"response": {"status": "completed", "output": []}}),
        ]
        return httpx.Response(200, text="".join(
            f"event: {name}\ndata: {json.dumps(payload)}\n\n" for name, payload in events
        ))

    adapter = build_adapter(handler=handler)
    request = _request(model="gpt-6.2-astra", reasoning_effort=effort)
    events = _stream(adapter, request)

    assert requests[0]["reasoning"]["summary"] == "auto"
    assert requests[1].get("reasoning") == ({"effort": effort} if effort else None)
    assert [event.stage for event in events if event.type == "status_delta"] == [
        "searching", "searching", "search_completed",
    ]
    assert [event.delta for event in events if event.type == "reasoning_summary_delta"] == ["Checked public sources."]
    assert events[-1].type == "message_end"



def test_web_search_timing_pairs_calls_and_ignores_whitespace(build_adapter, monkeypatch):
    from app.providers import azure_foundry

    timings = []
    monkeypatch.setattr(azure_foundry, "monotonic", iter([0, 1, 2, 3, 5, 7]).__next__)
    monkeypatch.setattr(azure_foundry, "log_timing", lambda *args, **kwargs: timings.append((args, kwargs)))
    events = [
        ("web_search_call.in_progress", {"item_id": "first"}),
        ("web_search_call.searching", {"item_id": "first"}),
        ("web_search_call.searching", {"item_id": "second"}),
        ("web_search_call.completed", {"item_id": "second"}),
        ("output_text.delta", {"delta": " "}),
        ("web_search_call.completed", {"item_id": "first"}),
        ("web_search_call.completed", {"item_id": "unknown"}),
        ("output_text.delta", {"delta": "Answer"}),
        ("output_text.delta", {"delta": "."}),
        ("completed", {"response": {"status": "completed", "output": []}}),
    ]
    adapter = build_adapter(handler=lambda _: httpx.Response(200, text="".join(
        f"event: response.{name}\ndata: {json.dumps(payload)}\n\n" for name, payload in events
    )))

    assert _stream(adapter)[-1].type == "message_end"
    assert timings == [
        (("first_upstream_event_ms", 0), {"model": "gpt-6.2-astra-deployment", "profile": None}),
        (("web_search", 3), {"call_id": "second", "ended": 5}),
        (("web_search", 1), {"call_id": "first", "ended": 7}),
        (("search_to_first_text", 7), {"call_id": "first"}),
    ]


@pytest.mark.parametrize(
    ("failure", "fields"),
    [
        ("http", ("stage=upstream_http", "status_code=429", "error_code=rate_limit")),
        ("sse", ("stage=upstream_sse", "error_type=response.failed", "error_code=server")),
        ("exception", ("stage=upstream_stream", "exception_class=ReadTimeout", "error_code=timeout")),
    ],
)
def test_stream_failure_diagnostics_are_redacted(build_adapter, caplog, failure, fields):
    from app.core.chat_timing import correlation_id

    sentinel = "private-diagnostic-sentinel"

    def handler(request):
        if failure == "http":
            return httpx.Response(429, json={"error": {"message": sentinel}})
        if failure == "exception":
            raise httpx.ReadTimeout(sentinel, request=request)
        payload = {"response": {"error": {"code": "server_error", "message": sentinel}}}
        return httpx.Response(200, text=f"event: response.failed\ndata: {json.dumps(payload)}\n\n")

    caplog.set_level("INFO", logger="uvicorn.error")
    token = correlation_id.set("diagnostic-test")
    try:
        events = _stream(
            build_adapter(handler), _request(model=f"gpt-6.2-astra-{sentinel}", reasoning_effort="low"),
        )
    finally:
        correlation_id.reset(token)

    assert events[-1].type == "error"
    assert all(field in caplog.text for field in fields)
    assert "model=gpt-6.2-astra profile=low" in caplog.text
    assert ("stage=first_upstream_event_ms" in caplog.text) == (failure == "sse")
    assert sentinel not in caplog.text


def test_astra_63_reasoning_choices():
    from app.providers.capabilities import get_builtin_capabilities

    capabilities = get_builtin_capabilities("gpt-6.3-astra")
    assert capabilities.reasoning
    assert capabilities.reasoning_efforts == ["low", "medium", "high"]
