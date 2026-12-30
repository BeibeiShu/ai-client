import asyncio
import json
from base64 import b64encode
from contextlib import suppress
from decimal import Decimal
from io import BytesIO
from threading import Event
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from providers.fake_adapter import FakeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_archive_files import make_archive
from test_files_api import PNG, upload

from app.core.config import ContextTokenPrices, TokenPrice
from app.db.models import (
    AIModel,
    Conversation,
    Message,
    MessagePart,
    Provider,
    UsageLog,
    User,
    UserSettings,
)
from app.main import app
from app.providers.azure_foundry import AzureFoundryAdapter
from app.providers.azure_image import ImageGenerationTimedOut, ImageRateLimited
from app.providers.base import EnvCredentialResolver, ProviderConfig
from app.providers.errors import ProviderError, ProviderErrorCode
from app.providers.types import (
    ChatRequest,
    ErrorEvent,
    FinishReason,
    ImagePart,
    MessageEnd,
    NeutralMessage,
    ReasoningSummaryDelta,
    TextDelta,
    TextPart,
    ToolCallArgumentsDelta,
    ToolCallEnd,
    ToolCallStart,
    Usage,
    UsageEvent,
)
from app.services import chat as chat_service
from app.services import images as image_service
from app.services.chat import PRESENTATION_REQUEST, ChatBody, ChatStreamResponse
from app.services.documents import DOCUMENT_TOOL, NON_PRESENTATION_DOCUMENT_TOOL
from app.services.images import image_requests

CONVERSATIONS = "/api/v1/conversations"


@pytest.mark.parametrize(("prompt", "expected"), [
    ("Create a PPTX from these notes", True),
    ("\u7ed9\u6211\u4e2appt\u683c\u5f0f\u7684 \u673a\u5668\u4eba\u8bfe\u4ef6\u6a21\u7248", True),
    ("\u7ed9\u6211\u4e2appt\u683c\u5f0f\u7684\u8bfe\u4ef6\u751f\u6210\u811a\u672c", False),
    ("\u8bf7\u5e2e\u6211\u751f\u6210\u4e00\u4efd\u300aCodex \u5b89\u88c5\u300b\u6f14\u793a\u6587\u7a3f PPT", True),
    ("\u8bf7\u5e2e\u6211\u5199\u751f\u6210PPT\u7684\u811a\u672c", False),
    ('from pptx import Presentation\nPresentation().save("deck.pptx")', False),
    ("Could you edit the slide deck?", True),
    ("\u8bf7\u5e2e\u6211\u5236\u4f5cPPT", True),
    ("How do I create a PPTX in Python?", False),
    ("Review this presentation architecture", False),
    ("Create a Python script to generate a PPTX", False),
    ("Edit this PPTX generator", False),
    ("Edit this code to fix slide rendering", False),
    ("The background image is missing", False),
    ("```python\ncreate_pptx()\n```", False),
])
def test_explicit_presentation_intent(prompt, expected):
    assert bool(PRESENTATION_REQUEST.match(prompt)) is expected


def test_regular_document_tool_omits_presentation_fields():
    import re

    properties = NON_PRESENTATION_DOCUMENT_TOOL.parameters["properties"]
    assert {"text", "rows", "points"} <= properties.keys()
    assert {"slides", "backgrounds"}.isdisjoint(properties)
    assert {"slides", "backgrounds"} <= DOCUMENT_TOOL.parameters["properties"].keys()
    pattern = properties["filename"]["pattern"]
    assert re.fullmatch(pattern, "notes.docx")
    assert re.fullmatch(pattern, "deck.PpTx") is None


@pytest.mark.parametrize(("host", "search_enabled"), [
    ("uit-openai.services.ai.azure.com", True),
    ("other.services.ai.azure.com", False),
])
def test_azure_native_web_search(
    chat_setup, migrated_database, file_storage, monkeypatch, host, search_enabled,
):
    client, model_id, _ = chat_setup
    base_url = f"https://{host}/openai/v1/"
    annotations = [
        {"type": "url_citation", "url": url, "title": title}
        for url, title in [
            ("https://example.org/a", "Actual title"),
            ("https://example.org/a", "Duplicate"),
            ("ftp://example.org/b", "Bad scheme"),
            ("http:///hostless", "Bad host"),
            ("https://[broken", "Malformed host"),
            ("https://example.org/empty", ""),
            (123, "Invalid URL field"),
        ]
    ]
    citations = [
        {"title": "Actual title", "url": "https://example.org/a"},
        {"title": "example.org", "url": "https://example.org/empty"},
    ]
    result = {"status": "completed", "output": [
        {"type": "web_search_call", "status": "completed"},
        {"type": "message", "content": [
            {"type": "output_text", "text": "Answer", "annotations": annotations},
        ]},
    ]}
    requests = []

    def respond(request):
        assert str(request.url) == f"{base_url}responses"
        assert request.method == "POST"
        body = json.loads(request.content)
        requests.append(body)
        tools = [tool for tool in body.get("tools", []) if tool["type"] != "function"]
        assert tools == ([{"type": "web_search_preview", "search_context_size": "medium"}] if search_enabled else [])
        if not body["stream"]:
            return httpx.Response(200, json=result)
        events = [
            ("response.created", {}),
            ("response.output_text.delta", {"delta": "Answer"}),
            ("response.completed", {"response": result}),
        ]
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"},
            text="".join(f"event: {event}\ndata: {json.dumps(data)}\n\n" for event, data in events),
        )

    class TestAdapter(AzureFoundryAdapter):
        def __init__(self, config, resolver):
            super().__init__(config, resolver, transport=httpx.MockTransport(respond))

    monkeypatch.setitem(app.state.provider_registry._adapters, "azure_foundry", TestAdapter)
    with Session(migrated_database) as session:
        model = session.get(AIModel, model_id)
        model.deployment_name = "gpt-6.2-astra"
        provider = session.get(Provider, model.provider_id)
        provider.type = "azure_foundry"
        provider.base_url = base_url
        config = ProviderConfig.model_validate(provider, from_attributes=True)
        session.commit()

    conversation = create(client)
    uploaded = upload(client, "notes.md", b"Useful notes", "text/markdown")
    assert uploaded.status_code == 201
    events = frames(post_chat(client, conversation, file_ids=[uploaded.json()["id"]]))
    assert events[-1][0] == "done"
    assert [data["citations"] for name, data in events if name == "message_end"] == [citations]
    messages = client.get(f"{CONVERSATIONS}/{conversation}").json()["messages"]
    assert messages[-1]["citations"] == citations
    assert {"type": "input_text", "text": "[Attachment: notes.md]\nUseful notes"} in (
        requests[0]["input"][-1]["content"]
    )
    assert any(tool["type"] == "function" for tool in requests[0]["tools"])

    adapter = TestAdapter(config, EnvCredentialResolver())
    response = client.portal.call(adapter.chat, ChatRequest(
        model="gpt-6.2-astra", web_search=True,
        messages=[NeutralMessage(role="user", content=[TextPart(text="Hello")])],
    ))
    assert response.message.content == [TextPart(text="Answer")]
    assert response.citations == citations
    assert [body["stream"] for body in requests] == [True, False]


@pytest.fixture
def chat_setup(client, migrated_database, monkeypatch):
    requests = []
    original = FakeAdapter.stream_chat

    async def scripted(self, request):
        requests.append(request)
        yield ReasoningSummaryDelta(delta="Plan")
        async for event in original(self, request):
            yield event

    monkeypatch.setattr(FakeAdapter, "stream_chat", scripted)
    registry = app.state.provider_registry
    registry.register("fake", FakeAdapter)
    monkeypatch.setenv("CHAT_TEST_CREDENTIAL", "offline-test-token")
    with Session(migrated_database) as session:
        user = session.scalar(select(User).where(User.role == "admin"))
        provider = Provider(
            user_id=user.id, type="fake", name="Fake",
            base_url="https://offline.invalid", credential_ref="CHAT_TEST_CREDENTIAL",
        )
        session.add(provider)
        session.flush()
        model = AIModel(provider_id=provider.id, deployment_name="fake-model", display_name="Fake")
        session.add(model)
        session.flush()
        session.add(UserSettings(user_id=user.id, default_model_id=model.id))
        model_id = model.id
        session.commit()
    try:
        yield client, model_id, requests
        with Session(migrated_database) as session:
            assert session.scalar(select(Message.id).where(Message.status == "streaming")) is None
    finally:
        monkeypatch.delitem(registry._adapters, "fake")


def create(client, **body):
    response = client.post(CONVERSATIONS, json=body)
    assert response.status_code == 201
    return response.json()["id"]


def post_chat(client, conversation, content="Hello", **body):
    return client.post(f"{CONVERSATIONS}/{conversation}/chat", json={"content": content, **body})


def frames(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    return [
        (lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
        for block in response.text.strip().split("\n\n")
        if not block.startswith(":")
        for lines in [block.splitlines()]
    ]


def test_chat_history_and_branch(chat_setup, migrated_database):
    client, model_id, requests = chat_setup
    conversation = create(client, system_prompt="Be brief")
    content = "First\n" + "x" * 60
    events = frames(client.post("/api/v1/chat/stream", json={
        "conversation_id": conversation, "content": content, "reasoning_effort": "high",
    }))
    assert [event for event, _ in events] == [
        "message_start", "status_delta", "reasoning_summary_delta", "text_delta", "usage", "message_end", "done",
    ]
    start = events[0][1]
    for payload in (start, events[-1][1]):
        assert payload["model_id"] == str(model_id)
        assert payload["model_name"] == "Fake"
        assert payload["reasoning_effort"] == "high"
    detail = client.get(f"{CONVERSATIONS}/{conversation}").json()
    assert detail["system_prompt"] == "Be brief"
    assert detail["reasoning_effort"] == "high"
    assert requests[0].reasoning_effort == "high"
    user_message, assistant_message = detail["messages"]
    assert user_message["model_id"] is None and user_message["model_name"] is None
    assert assistant_message["model_id"] == str(model_id)
    assert assistant_message["model_name"] == "Fake"
    assert assistant_message["reasoning_effort"] == "high"
    assert user_message["total_tokens"] is None and assistant_message["total_tokens"] == 1
    assert (user_message["input_tokens"], user_message["cached_input_tokens"]) == (0, 0)
    user_id = UUID(start["user_message_id"])
    assistant_id = UUID(start["assistant_message_id"])
    with Session(migrated_database) as session:
        user = session.get(Message, user_id)
        assistant = session.get(Message, assistant_id)
        row = session.get(Conversation, UUID(conversation))
        assert user.parent_id is None and user.role == "user" and user.status == "complete"
        assert assistant.parent_id == user.id and assistant.role == "assistant"
        assert assistant.status == "complete" and assistant.finish_reason == "stop"
        assert assistant.model_id == str(model_id)
        assert assistant.model_name == "Fake"
        assert session.scalar(select(Message.id).where(Message.role == "system")) is None
        assert row.current_leaf_message_id == assistant_id
        assert row.title == "First " + "x" * 44
        parts = session.scalars(select(MessagePart).where(
            MessagePart.message_id == assistant_id
        ).order_by(MessagePart.position))
        assert [(part.type, part.text_content) for part in parts] == [
            ("text", "Hello"), ("reasoning_summary", "Plan"),
        ]
        usage = session.scalar(select(UsageLog))
        assert usage.message_id == assistant_id and usage.model_id == model_id
        assert usage.output_tokens == 1 and usage.latency_ms >= 0

    second = frames(post_chat(client, conversation, "Second"))[0][1]
    assert requests[0].messages[0].role == "system"
    system_prompt = requests[0].messages[0].content[0].text
    assert "Prefer short sections and lists" in system_prompt
    assert system_prompt.endswith("\n\nBe brief")
    assert requests[0].reasoning_effort == "high"
    assert [(message.role, message.content[0].text) for message in requests[1].messages] == [
        ("system", system_prompt), ("user", content), ("assistant", "Hello"), ("user", "Second"),
    ]
    branch = frames(post_chat(
        client, conversation, "Branch", parent_message_id=str(assistant_id),
    ))[0][1]
    with Session(migrated_database) as session:
        for start in (second, branch):
            assert session.get(Message, UUID(start["user_message_id"])).parent_id == assistant_id
        assert session.get(Conversation, UUID(conversation)).current_leaf_message_id == UUID(
            branch["assistant_message_id"]
        )
    assert [message.content[0].text for message in requests[2].messages] == [
        system_prompt, content, "Hello", "Branch",
    ]


@pytest.fixture
def priced_chat_setup(chat_setup, migrated_database, monkeypatch):
    _, model_id, _ = chat_setup
    settings = app.state.settings
    price = TokenPrice(input=2, cached_input=1, output=6)
    monkeypatch.setattr(settings, "azure_token_prices_usd_per_million", {
        "fake-model": ContextTokenPrices(short=price, long=price),
    })
    monkeypatch.setattr(settings, "usd_to_nok", Decimal(10))
    monkeypatch.setitem(app.state.provider_registry._adapters, "azure_foundry", FakeAdapter)
    with Session(migrated_database) as session:
        model = session.get(AIModel, model_id)
        session.get(Provider, model.provider_id).type = "azure_foundry"
        session.commit()
    return chat_setup


def test_message_cost_for_new_and_historical_usage(priced_chat_setup, migrated_database):
    client, _, _ = priced_chat_setup
    conversation = create(client)
    frames(post_chat(client, conversation))
    with Session(migrated_database) as session:
        usage = session.scalar(select(UsageLog))
        assert usage.cost_estimate == Decimal("0.00006")
        usage.cost_estimate = None
        usage.input_cost_estimate = None
        usage.input_tokens = 100
        usage.output_tokens = 20
        usage.cached_tokens = 25
        usage.reasoning_tokens = 12
        session.commit()

    thread = f"{CONVERSATIONS}/{conversation}"
    for messages in (client.get(thread).json()["messages"], client.get(f"{thread}/messages").json()):
        assert messages[0]["input_tokens"] == 100
        assert messages[0]["cached_input_tokens"] == 25
        assert messages[0]["estimated_input_nok"] == 0.00175
        assert messages[-1]["total_tokens"] == 120
        assert messages[-1]["estimated_nok"] == 0.00295


def test_existing_conversation_usage_resolves_dated_gpt_63_deployment(chat_setup, migrated_database, monkeypatch):
    client, model_id, _ = chat_setup
    conversation = create(client)
    frames(post_chat(client, conversation))
    settings = app.state.settings
    monkeypatch.setattr(settings, "azure_token_prices_usd_per_million", {})
    with Session(migrated_database) as session:
        model = session.get(AIModel, model_id)
        session.get(Provider, model.provider_id).type = "azure_foundry"
        model.deployment_name = "gpt-6.3-astra-2026-12-29"
        usage = session.scalar(select(UsageLog))
        usage.cost_estimate = None
        usage.input_cost_estimate = None
        session.commit()

    messages = client.get(f"{CONVERSATIONS}/{conversation}").json()["messages"]
    assert messages[-1]["total_tokens"] == 1
    assert messages[-1]["estimated_nok"] == 0.0003936


@pytest.mark.parametrize("failure", ["provider", "exception", "unknown_adapter", "missing_credential"])
def test_chat_errors(chat_setup, migrated_database, monkeypatch, failure):
    client, _, _ = chat_setup
    conversation = create(client)
    secret = "offline-test-token"
    if failure in {"provider", "exception"}:
        async def broken(self, request):
            yield TextDelta(delta="Partial")
            error = ProviderError(ProviderErrorCode.AUTH, f"Authorization: {secret}", True)
            if failure == "exception":
                raise error
            yield ErrorEvent(error=error)

        monkeypatch.setattr(FakeAdapter, "stream_chat", broken)
    elif failure == "unknown_adapter":
        with Session(migrated_database) as session:
            session.scalar(select(Provider)).type = "unknown"
            session.commit()
    else:
        monkeypatch.delenv("CHAT_TEST_CREDENTIAL")
    response = post_chat(client, conversation)
    events = frames(response)
    assert events[0][0] == "message_start" and events[-1][0] == "error"
    assert secret not in response.text and "Authorization" not in response.text
    with Session(migrated_database) as session:
        message = session.get(Message, UUID(events[0][1]["assistant_message_id"]))
        assert message.status == "error"
        assert set(message.error_info) == {"code", "message", "retryable"}
        assert secret not in json.dumps(message.error_info)
        part = session.scalar(select(MessagePart).where(MessagePart.message_id == message.id))
        assert (part.text_content if part else None) == (
            "Partial" if failure in {"provider", "exception"} else None
        )


@pytest.mark.parametrize("disconnect", [False, True])
def test_chat_stops_on_cancellation_or_disconnect(
    priced_chat_setup, api_sessions, migrated_database, monkeypatch, disconnect,
):
    client, _, _ = priced_chat_setup
    conversation = create(client)

    user_id = UUID(client.get("/api/v1/auth/me").json()["id"])

    async def exercise():
        ready = asyncio.Event()
        disconnected = asyncio.Event()
        closed = asyncio.Event()

        async def stalled(self, request):
            try:
                yield UsageEvent(usage=Usage(input_tokens=100, output_tokens=20, cached_tokens=25))
                yield TextDelta(delta="Partial")
                await asyncio.Event().wait()
            finally:
                closed.set()

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if b"event: text_delta" in message.get("body", b""):
                ready.set()

        monkeypatch.setattr(FakeAdapter, "stream_chat", stalled)
        response = ChatStreamResponse(
            api_sessions, app.state.provider_registry, user_id,
            UUID(conversation), ChatBody(content="Start"), app.state.sync_broadcaster,
            settings=app.state.settings,
        )
        task = asyncio.create_task(response(
            {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send,
        ))
        await asyncio.wait_for(ready.wait(), 5)
        if disconnect:
            disconnected.set()
        else:
            task.cancel()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert closed.is_set()

    client.portal.call(exercise)
    with Session(migrated_database) as session:
        message = session.scalar(select(Message).where(Message.role == "assistant"))
        assert message.status == "stopped"
        assert session.scalar(select(MessagePart.text_content).where(
            MessagePart.message_id == message.id
        )) == "Partial"
        usage = session.scalar(select(UsageLog).where(UsageLog.message_id == message.id))
        assert usage.cost_estimate == Decimal("0.00295")


def test_chat_defaults_to_sol_and_allows_explicit_astra(chat_setup, migrated_database):
    client, astra_id, requests = chat_setup
    with Session(migrated_database) as session:
        astra = session.get(AIModel, astra_id)
        astra.deployment_name = "gpt-6.2-astra"
        session.add(AIModel(
            provider_id=astra.provider_id, deployment_name="gpt-6.2-sol", display_name="Sol",
        ))
        session.scalar(select(UserSettings)).default_model_id = None
        session.commit()

    conversation = create(client)
    assert frames(post_chat(client, conversation))[-1][0] == "done"
    assert requests[-1].model == "gpt-6.2-sol"
    assert requests[-1].reasoning_effort == "low"
    assert frames(post_chat(client, conversation, model_id=str(astra_id)))[-1][0] == "done"
    assert requests[-1].model == "gpt-6.2-astra"


def test_pre_stream_errors_are_json(chat_setup, migrated_database):
    client, _, _ = chat_setup
    conversation = create(client)
    other = create(client)
    parent = frames(post_chat(client, other))[0][1]["user_message_id"]
    with Session(migrated_database) as session:
        session.scalar(select(UserSettings)).default_model_id = None
        session.commit()
    for response, status, code in [
        (post_chat(client, uuid4()), 404, "not_found"),
        (post_chat(client, conversation, parent_message_id=parent), 404, "not_found"),
        (post_chat(client, conversation, parent_message_id=str(uuid4())), 404, "not_found"),
        (post_chat(client, conversation), 422, "model_required"),
        (post_chat(client, conversation, ""), 422, "validation_error"),
    ]:
        assert response.status_code == status
        assert response.json()["error"]["code"] == code


def test_startup_recovers_interrupted_messages(api_sessions, migrated_database):
    with Session(migrated_database) as session:
        user = User(email="recovery@example.test", display_name="Recovery Test")
        session.add(user)
        session.flush()
        conversation = Conversation(user_id=user.id, title="")
        session.add(conversation)
        session.flush()
        message = Message(conversation_id=conversation.id, role="assistant")
        session.add(message)
        session.flush()
        message_id = message.id
        session.commit()
    with TestClient(app), Session(migrated_database) as session:
        message = session.get(Message, message_id)
        assert message.status == "error"
        assert message.error_info["code"] == "interrupted"
        assert session.scalar(select(Message.id).where(Message.status == "streaming")) is None


def test_chat_stream_with_only_attachment(chat_setup, file_storage):
    client, _, requests = chat_setup
    conversation = create(client)
    body = {"conversation_id": conversation, "content": ""}
    for content in ("", "  "):
        response = client.post("/api/v1/chat/stream", json={**body, "content": content})
        assert response.status_code == 422
    assert requests == []

    uploaded = upload(client, "notes.md", b"Useful notes", "text/markdown")
    assert uploaded.status_code == 201
    frames(client.post("/api/v1/chat/stream", json={**body, "file_ids": [uploaded.json()["id"]]}))
    assert [part.text for part in requests[-1].messages[-1].content] == [
        "[Attachment: notes.md]\nUseful notes",
    ]


def test_chat_can_serve_a_copied_web_image(chat_setup, file_storage, monkeypatch):
    client, _, requests = chat_setup
    page_url = "https://example.test/article"
    saved_urls = []

    async def link_context(text, limit, save_image, *, options, sources_out=None):
        assert text == page_url
        render_url = await save_image(PNG, "image/png", "png")
        assert render_url is not None
        saved_urls.append(render_url)
        return "Use the fetched image.", json.dumps({"render_url": render_url, "source_url": page_url})

    monkeypatch.setattr(chat_service, "link_context", link_context)
    conversation = create(client)
    for _ in range(2):
        frames(post_chat(client, conversation, page_url))
    assert saved_urls[0] == saved_urls[1]
    assert saved_urls[0] in requests[-1].messages[-1].content[-1].text
    prompt = requests[-1].messages[0].content[0].text
    assert "$...$ for inline formulas and $$...$$ for display formulas" in prompt
    response = client.get(saved_urls[0])
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == PNG


def test_chat_document_file(chat_setup, migrated_database, file_storage):
    client, _, requests = chat_setup
    conversation = create(client)
    uploaded = upload(client, "notes.md", b"Useful notes", "text/markdown")
    assert uploaded.status_code == 201
    file_id = uploaded.json()["id"]

    first_turn = frames(post_chat(client, conversation, file_ids=[file_id]))
    user_message_id = UUID(first_turn[0][1]["user_message_id"])
    expected = ["Hello", "[Attachment: notes.md]\nUseful notes"]
    assert [part.text for part in requests[0].messages[-1].content] == expected
    with Session(migrated_database) as session:
        part = session.scalar(select(MessagePart).where(MessagePart.file_id == UUID(file_id)))
        assert part.message_id == user_message_id
        assert part.type == "file" and part.position == 1

    for invalid_ids in ([file_id], [str(uuid4())], ["invalid"]):
        response = post_chat(client, conversation, file_ids=invalid_ids)
        assert response.status_code == 422
        assert response.headers["content-type"] == "application/json"

    frames(post_chat(client, conversation, "Follow-up"))
    assert [part.text for part in requests[-1].messages[1].content] == expected


@pytest.mark.parametrize("deployment_name", ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.2-custom"])
def test_chat_image_requires_vision(
    chat_setup, migrated_database, file_storage, deployment_name,
):
    client, model_id, requests = chat_setup
    conversation = create(client)
    uploaded = upload(client, "image.png", PNG, "image/png")
    assert uploaded.status_code == 201
    file_id = uploaded.json()["id"]

    response = post_chat(client, conversation, file_ids=[file_id])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "vision_required"
    assert requests == []

    with Session(migrated_database) as session:
        session.get(AIModel, model_id).deployment_name = deployment_name
        session.commit()

    model, = client.get("/api/v1/models").json()
    assert model["capabilities"]["vision"] is True

    frames(post_chat(client, conversation, "", file_ids=[file_id]))
    image = next(part for part in requests[-1].messages[-1].content if isinstance(part, ImagePart))
    assert isinstance(image, ImagePart)
    assert image.url == "data:image/png;base64," + b64encode(PNG).decode("ascii")

    frames(post_chat(client, conversation, "Follow-up"))
    assert next(part for part in requests[-1].messages[1].content if isinstance(part, ImagePart)) == image


def test_chat_stream_system_prompt_preferences(chat_setup):
    client, _, requests = chat_setup
    preferences = "/api/v1/auth/me/preferences"
    profile = "/api/v1/auth/me"
    assert client.patch(preferences, json={"default_system_prompt": "Global"}).status_code == 200
    assert client.get(profile).json()["default_system_prompt"] == "Global"
    conversation = create(client, system_prompt="Conversation")
    path = f"{CONVERSATIONS}/{conversation}"
    assert client.get(CONVERSATIONS).json()["items"][0]["system_prompt"] == "Conversation"

    def send():
        return frames(client.post("/api/v1/chat/stream", json={
            "conversation_id": conversation, "content": "Hello",
        }))

    assert send()[-1][0] == "done"
    assert requests[-1].messages[0].content[0].text.endswith("\n\nConversation")
    assert client.patch(path, json={"system_prompt": "  "}).json()["system_prompt"] is None
    send()
    assert requests[-1].messages[0].role == "system"
    assert requests[-1].messages[0].content[0].text.endswith("\n\nGlobal")
    assert client.patch(preferences, json={"default_system_prompt": "  "}).json()[
        "default_system_prompt"
    ] is None
    send()
    assert requests[-1].messages[0].role == "system"
    assert "keep them compact with few columns" in requests[-1].messages[0].content[0].text
    assert requests[-1].messages[1].role == "user"


def test_edit_regenerate_and_select_branch(chat_setup, monkeypatch):
    client, _, requests = chat_setup
    original_stream = FakeAdapter.stream_chat

    async def with_usage(self, request):
        async for event in original_stream(self, request):
            if isinstance(event, UsageEvent):
                yield UsageEvent(usage=Usage(input_tokens=len(requests) * 10, output_tokens=1))
            else:
                yield event

    monkeypatch.setattr(FakeAdapter, "stream_chat", with_usage)
    conversation = create(client)
    path = f"{CONVERSATIONS}/{conversation}"
    original = frames(post_chat(client, conversation, "Original"))[0][1]
    edited = frames(client.post("/api/v1/chat/stream", json={
        "conversation_id": conversation, "content": "Edited", "parent_message_id": None,
    }))[0][1]
    regenerated = frames(client.post("/api/v1/chat/stream", json={
        "conversation_id": conversation,
        "regenerate_from_user_message_id": original["user_message_id"],
    }))[0][1]

    assert regenerated["user_message_id"] == original["user_message_id"]
    assert [message.content[0].text for message in requests[1].messages[1:]] == ["Edited"]
    assert [message.content[0].text for message in requests[2].messages[1:]] == ["Original"]

    detail = client.get(path).json()
    user_message, assistant = detail["messages"]
    assert detail["active_leaf_message_id"] == regenerated["assistant_message_id"]
    assert user_message["sibling_ids"] == [original["user_message_id"], edited["user_message_id"]]
    assert assistant["sibling_ids"] == [
        original["assistant_message_id"], regenerated["assistant_message_id"],
    ]
    assert (assistant["sibling_index"], assistant["sibling_count"]) == (2, 2)
    assert user_message["input_tokens"] == 30

    published = []
    monkeypatch.setattr(app.state.sync_broadcaster, "publish", lambda *args: published.append(args))
    response = client.post(f"{path}/select-branch", json={"message_id": edited["user_message_id"]})
    assert response.status_code == 200
    assert response.json()["active_leaf_message_id"] == edited["assistant_message_id"]
    assert response.json()["messages"][0]["input_tokens"] == 20
    assert client.get(path).json() == response.json()
    assert published[0][:2] == ("conversation_updated", UUID(conversation))


@pytest.fixture
def embedding_http(monkeypatch):

    from app.providers.azure_foundry import AzureFoundryAdapter

    calls = []
    settings = app.state.settings
    monkeypatch.setattr(settings, "azure_foundry_embedding_deployment", "test-embedding")
    monkeypatch.setattr(settings, "azure_foundry_base_url", "https://offline.invalid/openai/v1")
    monkeypatch.setattr(settings, "rag_chunk_threshold_chars", 1)
    monkeypatch.setenv("AZURE_FOUNDRY_API_KEY", "offline-test-token")
    original = AzureFoundryAdapter._client

    def handler(request):
        assert request.url.path == "/openai/v1/embeddings"
        body = json.loads(request.content)
        assert body["model"] == "test-embedding"
        calls.append(body["input"])
        if body["input"] == ["Fail embedding"]:
            return httpx.Response(503)
        return httpx.Response(200, json={"data": [
            {"index": index, "embedding": [1.0, 0.0] + [0.0] * 1534}
            for index in reversed(range(len(body["input"])))
        ]})

    def make_client(adapter):
        adapter._transport = httpx.MockTransport(handler)
        return original(adapter)

    monkeypatch.setattr(AzureFoundryAdapter, "_client", make_client)
    return calls


def test_rag_chunks_and_citations_follow_branch(chat_setup, file_storage, embedding_http):
    import pymupdf

    client, _, requests = chat_setup
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "First page")
        pdf.new_page()
        pdf.new_page().insert_text((72, 72), "Third page")
        response = upload(client, "source.pdf", pdf.tobytes(), "application/pdf")
    assert response.status_code == 201
    file = response.json()
    assert (file["rag_status"], file["rag_chunk_count"]) == ("ready", 2)
    assert embedding_http == [["First page", "Third page"]]

    conversation = create(client)
    first = frames(client.post("/api/v1/chat/stream", json={
        "conversation_id": conversation, "content": "What is in the PDF?", "file_ids": [file["id"]],
    }))
    second = frames(post_chat(client, conversation, "What pages have text?"))
    for events in (first, second):
        event, done = events[-1]
        assert event == "done"
        citations = done["citations"]
        assert [(item["attachment_id"], item["page_number"], item["chunk_index"]) for item in citations] == [
            (file["id"], 1, 0), (file["id"], 3, 1),
        ]
        assert citations[1]["snippet"] == "Third page"
        assert citations[1]["score"] == pytest.approx(1)
    assert embedding_http[1:] == [["What is in the PDF?"], ["What pages have text?"]]
    assert "[Source: source.pdf, Page 3, Chunk 1]" in requests[-1].messages[0].content[0].text
    assert all(
        "First page" not in part.text
        for message in requests[-1].messages if message.role == "user" for part in message.content
    )
    detail = client.get(f"{CONVERSATIONS}/{conversation}").json()
    assert detail["messages"][-1]["citations"] == citations

    fork = frames(post_chat(client, conversation, "Start over", parent_message_id=None))
    assert fork[-1][1]["citations"] is None
    assert len(embedding_http) == 3


def test_archive_chat_prioritizes_selected_paths_and_cites_paths(chat_setup, file_storage):
    client, _, requests = chat_setup
    archive = make_archive([
        ("src/core.py", b"def answer():\n    return 'core implementation'\n"),
        ("docs/guide.md", b"Unrelated guide-only material."),
    ])
    uploaded = upload(client, "repository.zip", archive, "application/zip")
    assert uploaded.status_code == 201
    file_id = uploaded.json()["id"]

    conversation = create(client)
    events = frames(post_chat(
        client, conversation, "Explain `src/core.py`", file_ids=[file_id],
    ))
    done = events[-1][1]
    assert events[-1][0] == "done"
    assert [citation["path"] for citation in done["citations"]] == ["src/core.py"]
    prompt = requests[-1].messages[0].content[0].text
    assert "repository.zip / src/core.py" in prompt
    assert "core implementation" in prompt
    assert "guide-only material" not in prompt

    selection = client.put(f"/api/v1/files/{file_id}/selection", json={"paths": ["docs/guide.md"]})
    assert selection.status_code == 200
    events = frames(post_chat(client, conversation, "Explain `src/core.py`"))
    assert events[-1][0] == "done"
    assert not events[-1][1]["citations"]
    prompt = requests[-1].messages[0].content[0].text
    assert "repository.zip / src/core.py" not in prompt
    assert "core implementation" not in prompt


def test_archive_chat_bounds_excerpt_count_and_context(chat_setup, file_storage):
    client, _, requests = chat_setup
    archive = make_archive([
        (f"src/module_{index}.py", f"needle-{index} " + "x" * 1_800)
        for index in range(8)
    ])
    uploaded = upload(client, "large-repository.zip", archive, "application/zip")
    assert uploaded.status_code == 201
    conversation = create(client)
    events = frames(post_chat(
        client, conversation, "Summarize the selected repository files containing needle.",
        file_ids=[uploaded.json()["id"]],
    ))
    assert events[-1][0] == "done"
    citations = events[-1][1]["citations"]
    assert 1 <= len(citations) <= 6
    assert all(citation["path"].startswith("src/module_") for citation in citations)
    assert all(len(citation["snippet"]) <= 240 for citation in citations)
    system_prompt = requests[-1].messages[0].content[0].text
    start = system_prompt.find("[Source: large-repository.zip /")
    assert start >= 0
    archive_context = system_prompt[start:]
    assert len(archive_context) <= 8_000
    assert archive_context.count("[Source: large-repository.zip /") == len(citations)


def test_archive_chat_searches_beyond_the_initial_files(chat_setup, file_storage):
    client, _, requests = chat_setup
    entries = [(f"src/module_{index:03}.py", b"placeholder") for index in range(130)]
    entries.append(("src/z.py", b"def sentinelword():\n    return 'relevant contents'\n"))
    uploaded = upload(client, "repository.zip", make_archive(entries), "application/zip")
    assert uploaded.status_code == 201
    events = frames(post_chat(
        client, create(client), "Explain sentinelword", file_ids=[uploaded.json()["id"]],
    ))
    assert events[-1][0] == "done"
    assert events[-1][1]["citations"][0]["path"] == "src/z.py"
    assert "relevant contents" in requests[-1].messages[0].content[0].text


def test_archive_chat_embeds_only_selected_excerpts(chat_setup, file_storage, embedding_http):
    client, _, requests = chat_setup
    body = make_archive([
        ("src/visible.py", "selected archive content"),
        ("src/excluded.py", "excluded archive content"),
        (".env", "ignored archive content"),
    ])
    uploaded = upload(client, "repository.zip", body, "application/zip")
    assert uploaded.status_code == 201
    assert not embedding_http
    file_id = uploaded.json()["id"]
    selection = client.put(f"/api/v1/files/{file_id}/selection", json={"paths": ["src/visible.py"]})
    assert selection.status_code == 200

    query = "Summarize the repository."
    events = frames(post_chat(client, create(client), query, file_ids=[file_id]))
    assert events[-1][0] == "done"
    assert embedding_http == [[query, "selected archive content"]]
    prompt = requests[-1].messages[0].content[0].text
    assert "selected archive content" in prompt
    assert "excluded archive content" not in prompt
    assert "ignored archive content" not in prompt


def test_embedding_failure_keeps_upload_and_direct_context(chat_setup, file_storage, embedding_http):
    client, _, requests = chat_setup
    response = upload(client, "fallback.txt", b"Fail embedding", "text/plain")
    assert response.status_code == 201
    file = response.json()
    assert (file["rag_status"], file["rag_chunk_count"]) == ("failed", 0)
    events = frames(post_chat(client, create(client), file_ids=[file["id"]]))
    assert events[-1][0] == "done"
    assert "[Attachment: fallback.txt]\nFail embedding" == requests[-1].messages[-1].content[-1].text


@pytest.mark.parametrize(
    ("deployment", "failure", "error_code", "transparent"),
    [
        ("gpt-6.2-astra", None, None, False),
        ("gpt-6.2-sol", None, None, True),
        ("gpt-6.2-sol", ImageRateLimited, "image_rate_limited", False),
        ("gpt-6.2-sol", ImageGenerationTimedOut, "image_timed_out", False),
        ("gpt-6.2-sol", asyncio.CancelledError, "cancelled", False),
    ],
)
def test_chat_image_runs_after_stream_finishes(
    chat_setup, migrated_database, monkeypatch, file_storage, deployment, failure, error_code, transparent,
):
    client, model_id, _ = chat_setup
    with Session(migrated_database) as session:
        session.get(AIModel, model_id).deployment_name = deployment
        session.commit()
    settings = client.app.state.settings
    monkeypatch.setattr(settings, "azure_image_endpoint", "https://offline.invalid")
    monkeypatch.setattr(settings, "azure_image_api_key", "offline-image-token")
    monkeypatch.setattr(settings, "azure_image_deployment", "gpt-image-2")

    output_format = "png" if transparent else "jpeg"
    extension = "png" if transparent else "jpg"
    image = PNG if transparent else b"\xff\xd8\xff\xe0test-jpeg"

    async def scripted(self, request):
        if request.messages[-1].content[0].text == "Next message":
            assert not request.tools
            assert request.web_search
            yield TextDelta(delta="Ready")
            yield MessageEnd(finish_reason=FinishReason.STOP)
            return
        tool = next(tool for tool in request.tools if tool.name == "generate_image")
        assert tool.parameters["required"] == ["prompt"]
        assert {tool.name for tool in request.tools} == {"generate_image"}
        yield ToolCallStart(call_id="image-call", name=tool.name)
        yield ToolCallArgumentsDelta(call_id="image-call", delta='{"prompt":')
        yield ToolCallArgumentsDelta(
            call_id="image-call",
            delta=json.dumps("A cabin under the aurora")
            + (', "output_format": "png", "background": "transparent"' if transparent else "") + "}",
        )
        yield ToolCallEnd(call_id="image-call")
        yield MessageEnd(finish_reason=FinishReason.TOOL_CALLS)

    release = Event()
    cancelled = Event()

    async def generate(settings, **options):
        assert options == {
            "prompt": "A cabin under the aurora", "quality": "low",
            "size": "1024x1024", "output_format": output_format,
            "background": "transparent" if transparent else "auto",
        }
        try:
            assert await asyncio.to_thread(release.wait, 5)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        if failure is not None:
            raise failure
        return image

    monkeypatch.setattr(FakeAdapter, "stream_chat", scripted)
    monkeypatch.setattr("app.services.images.generate_image", generate)
    conversation = create(client)

    def image_part():
        detail = client.get(f"{CONVERSATIONS}/{conversation}").json()
        return next(part for part in detail["messages"][1]["parts"] if part["type"] == "image")

    try:
        events = frames(post_chat(client, conversation, "Draw a cabin under the aurora"))
        assert events[-1][0] == "done"
        pending = image_part()
        assert pending["data"]["status"] == "generating"
        assert pending["file_id"] is None
        assert frames(post_chat(client, conversation, "Next message"))[-1][0] == "done"
        if error_code == "cancelled":
            path = f"/api/v1/images/tasks/{pending['id']}/cancel"
            with Session(migrated_database) as session:
                row = session.get(Conversation, UUID(conversation))
                owner_id = row.user_id
                other_user = User(email="other-image-owner@example.test", display_name="Other image owner")
                session.add(other_user)
                session.flush()
                row.user_id = other_user.id
                session.commit()
                assert client.post(path).status_code == 404
                row.user_id = owner_id
                session.commit()
            for _ in range(2):
                response = client.post(path)
                assert response.status_code == 200
                assert response.json() == {"status": "cancelled"}
            assert cancelled.wait(5)
            task_id = UUID(pending["id"])
            deadline = monotonic() + 5
            while client.portal.call(image_requests.__contains__, task_id):
                assert monotonic() < deadline
                sleep(0.02)
    finally:
        release.set()

    deadline = monotonic() + 5
    while (part := image_part())["data"]["status"] == "generating" and monotonic() < deadline:
        sleep(0.02)
    assert part["id"] == pending["id"]
    if error_code == "cancelled":
        assert part["data"]["status"] == "cancelled"
        assert part["file_id"] is None
    elif error_code:
        assert part["data"]["status"] == "failed"
        assert part["data"]["error_code"] == error_code
        assert part["file_id"] is None
    else:
        assert part["data"]["status"] == "completed"
        assert part["data"]["filename"] == f"generated-image.{extension}"
        response = client.get(f"/api/v1/files/{part['file_id']}/content", params={"download": True})
        assert response.headers["content-type"] == f"image/{output_format}"
        assert response.headers["content-disposition"].endswith(f"generated-image.{extension}")
        assert response.content == image


def test_chat_limits_web_citations_to_fetched_sources(chat_setup, monkeypatch):
    client, _, requests = chat_setup
    conversation = create(client)
    fetched = []

    async def fetch(url, save_image, options):
        fetched.append(url.host)
        success = url.host == "success.test"
        return {
            "original_url": str(url), "final_url": str(url), "url": str(url),
            "title": "Article" if success else "", "text": "Fetched excerpt" if success else "",
            "http_status": 200 if success else 403, "method": "httpx",
            "outcome": "success" if success else "failed", "warnings": [] if success else ["HTTP 403"],
        }

    monkeypatch.setattr("app.services.link_sources.retrieve_link", fetch)
    content = "Read https://success.test/article, https://success.test/article and https://failure.test."
    events = frames(post_chat(client, conversation, content))
    assert events[-1][0] == "done"
    assert sorted(fetched) == ["failure.test", "success.test"]
    system, user = requests[-1].messages
    assert "exact final URL" in system.content[0].text
    assert "never claim to have read more of that page" in system.content[0].text
    assert user.content[0].text == content
    sources = json.loads(user.content[1].text.split("\n", 1)[1])
    assert [(source["outcome"], source["text"]) for source in sources] == [
        ("success", "Fetched excerpt"), ("failed", ""),
    ]

    content = "Read https://failure.test and https://other-failure.test."
    assert frames(post_chat(client, conversation, content))[-1][0] == "done"
    user = requests[-1].messages[-1]
    sources = json.loads(user.content[1].text.split("\n", 1)[1])
    assert [source["outcome"] for source in sources] == ["failed", "failed"]


@pytest.mark.parametrize(("filename", "inputs", "expected", "preview"), [
    ("notes.txt", {"text": "Generated content"}, "Generated content", {"kind": "text", "text": "Generated content"}),
    ("report.html", {"text": "<h1>Generated content</h1>", "style": {"accent": "teal", "density": "compact"}},
     None, None),
    ("report.csv", {"rows": [["Name", "Value"], ["Alpha, Beta", "First\nSecond"]]},
     'Name,Value\r\n"Alpha, Beta","First\nSecond"\r\n',
     {"kind": "table", "rows": [["Name", "Value"], ["Alpha, Beta", "First\nSecond"]], "truncated": False}),
    ("report.tsv", {"rows": [["Name", "Value"], ["Alpha\tBeta", 0]]},
     'Name\tValue\r\n"Alpha\tBeta"\t0\r\n',
     {"kind": "table", "rows": [["Name", "Value"], ["Alpha\tBeta", "0"]], "truncated": False}),
    ("report.json", {"text": '{"items":[false,0,null]}'}, '{\n  "items": [\n    false,\n    0,\n    null\n  ]\n}',
     {"kind": "text", "text": '{\n  "items": [\n    false,\n    0,\n    null\n  ]\n}'}),
    ("notes.md", {"text": "# Title\n\n**Body**"}, "# Title\n\n**Body**",
     {"kind": "markdown", "text": "# Title\n\n**Body**"}),
    ("flow.mermaid", {"text": "graph TD\nA --> B"}, "graph TD\nA --> B",
     {"kind": "mermaid", "text": "graph TD\nA --> B"}),
    ("flow.mmd", {"text": "graph TD\nA --> B"}, "graph TD\nA --> B",
     {"kind": "mermaid", "text": "graph TD\nA --> B"}),
    ("example.py", {"text": 'print("Hello")\n'}, 'print("Hello")\n',
     {"kind": "text", "text": 'print("Hello")\n'}),
], ids=["txt", "html-restyle", "csv", "tsv", "json", "md", "mermaid", "mmd", "source"])
def test_document_tool_persists_downloadable_attachment(
    chat_setup, migrated_database, file_storage, monkeypatch, filename, inputs, expected, preview,
):
    client, model_id, _ = chat_setup
    with Session(migrated_database) as session:
        model = session.get(AIModel, model_id)
        model.capabilities = {"tools": True}
        session.commit()

    original_id = None

    async def scripted(self, request):
        assert any(tool.name == "document_file" for tool in request.tools)
        args = {"operation": "create", "filename": filename, **inputs}
        if original_id:
            assert any(
                str(original_id) in getattr(part, "text", "") and "reusable for restyling" in part.text
                for message in request.messages for part in message.content
            )
            args = {"operation": "create", "filename": "revised.html", "source_ids": [original_id],
                    "style": {"accent": "plum"}}
        yield ToolCallStart(call_id="file", name="document_file")
        yield ToolCallArgumentsDelta(call_id="file", delta=json.dumps(args))
        yield ToolCallEnd(call_id="file")
        yield MessageEnd(finish_reason=FinishReason.TOOL_CALLS)

    monkeypatch.setattr(FakeAdapter, "stream_chat", scripted)
    conversation = create(client)

    def generate(prompt, expected_name):
        frames(post_chat(client, conversation, prompt))
        deadline = monotonic() + 5
        while monotonic() < deadline:
            message = client.get(f"{CONVERSATIONS}/{conversation}").json()["messages"][-1]
            part = next(part for part in message["parts"] if part["type"] == "file")
            if part["data"]["status"] != "generating":
                break
            sleep(0.04)
        assert part["data"]["status"] == "completed"
        assert part["data"]["filename"] == expected_name
        assert part["data"]["expires_at"] and "_document_recipe" not in part["data"]
        download = client.get(f"/api/v1/files/{part['file_id']}/content?download=true")
        assert download.status_code == 200
        return part["file_id"], download.text

    file_id, original = generate("Generate a file", filename)
    if filename == "report.html":
        original_id = file_id
        revised_id, revised = generate("Change only the accent to plum", "revised.html")
        assert revised_id != original_id
        assert revised == original.replace(":teal:", ":plum:", 1).replace("#396964", "#715670")
    else:
        assert original == expected
        response = client.get(f"/api/v1/files/{file_id}/preview")
        assert response.status_code == 200
        assert response.json() == preview


def test_chat_edits_pptx_backgrounds_with_generated_and_uploaded_images(
    chat_setup, migrated_database, file_storage, monkeypatch,
):
    client, model_id, _ = chat_setup
    with Session(migrated_database) as session:
        model = session.get(AIModel, model_id)
        model.capabilities = {"tools": True}
        model.deployment_name = "gpt-6.2-sol"
        session.commit()

    settings = client.app.state.settings
    monkeypatch.setattr(settings, "azure_image_endpoint", "https://offline.invalid")
    monkeypatch.setattr(settings, "azure_image_api_key", "offline-image-token")
    monkeypatch.setattr(settings, "azure_image_deployment", "gpt-image-2")

    blue, red = BytesIO(), BytesIO()
    Image.new("RGB", (128, 128), "blue").save(blue, "JPEG")
    Image.new("RGB", (128, 128), "red").save(red, "JPEG")

    async def generate(settings, **options):
        return blue.getvalue()

    monkeypatch.setattr(image_service, "generate_image", generate)
    attached = upload(client, "generated-image (1).jpg", red.getvalue(), "image/jpeg").json()["id"]
    current = upload(client, "generated-image.jpg", red.getvalue(), "image/jpeg").json()["id"]
    unrelated = upload(client, "unrelated.jpg", red.getvalue(), "image/jpeg").json()["id"]
    ids = {}

    async def scripted(self, request):
        prompt = request.messages[-1].content[0].text
        name = "document_file"
        if prompt == "Explain this CSS: body { background: red; }":
            assert request.required_tool is None
            yield TextDelta(delta="Sets the background color.")
            yield MessageEnd(finish_reason=FinishReason.STOP)
            return
        if prompt == "Create a PPTX with the image as a background":
            assert request.required_tool == name
            args = {
                "operation": "create", "filename": "fjord.pptx",
                "slides": [{"title": "Fjord", "body": "Cover"}, {"title": "Narvik", "body": "Content"}],
                "backgrounds": [{"image_id": attached, "pages": [2]}],
            }
        elif prompt == "Generate an image":
            name, args = "generate_image", {"prompt": "A fjord under the aurora"}
        elif prompt == "Revise it":
            assert request.required_tool is None
            yield TextDelta(delta="What would you like to revise?")
            yield MessageEnd(finish_reason=FinishReason.STOP)
            return
        else:
            context = [part.text for message in request.messages for part in message.content if hasattr(part, "text")]
            system_context = "\n".join(
                part.text for part in request.messages[0].content if hasattr(part, "text")
            )
            assert request.required_tool == name
            assert "MUST call document_file" in system_context
            assert "Never answer with a text outline or .txt file" in system_context
            assert any(str(ids["deck"]) in text and "fjord.pptx" in text for text in context)
            for image_id, filename in ((ids["generated"], "generated-image.jpg"), (attached, "generated-image (1).jpg")):
                assert f"[PPTX background image ID: {image_id}; name: {filename}; type: image/jpeg]" in context
            assert all(unrelated not in text for text in context)
            manifest = json.JSONDecoder().raw_decode(system_context.split("Attachment manifest (data): ", 1)[1])[0]
            assert [(item["source_index"], item["file_id"], item["origin"]) for item in manifest][:3] == [
                (0, attached, "historical user"),
                (1, ids["deck"], "historical assistant"),
                (2, ids["generated"], "historical assistant"),
            ]
            if prompt == "Use the uploaded image":
                assert [(item["source_index"], item["file_id"], item["origin"]) for item in manifest][3:] == [
                    (3, current, "current user"),
                ]
            args = {
                "operation": "edit", "filename": "fjord-with-photos.pptx", "source_ids": [ids["deck"]],
                "style": {"density": "compact"},
                "backgrounds": [
                    {"image_id": ids["generated"], "pages": [1], "overlay": "dark"},
                    {"image_id": current if prompt == "Use the uploaded image" else unrelated, "pages": [2]},
                ],
            }
        assert any(tool.name == name for tool in request.tools)
        yield ToolCallStart(call_id="tool", name=name)
        yield ToolCallArgumentsDelta(call_id="tool", delta=json.dumps(args))
        yield ToolCallEnd(call_id="tool")
        yield MessageEnd(finish_reason=FinishReason.TOOL_CALLS)

    monkeypatch.setattr(FakeAdapter, "stream_chat", scripted)
    conversation = create(client)

    def artifact(prompt, part_type, **body):
        frames(post_chat(client, conversation, prompt, **body))
        deadline = monotonic() + 5
        while monotonic() < deadline:
            message = client.get(f"{CONVERSATIONS}/{conversation}").json()["messages"][-1]
            part = next(part for part in message["parts"] if part["type"] == part_type)
            if part["data"]["status"] != "generating":
                return part
            sleep(0.04)
        pytest.fail("The chat artifact did not finish.")

    response = post_chat(client, conversation, "Explain this CSS: body { background: red; }")
    assert "Sets the background color." in response.text

    deck = artifact("Create a PPTX with the image as a background", "file", file_ids=[attached])
    assert deck["data"]["status"] == "completed"
    ids["deck"] = deck["file_id"]
    created = client.get(f"/api/v1/files/{ids['deck']}/content")
    slides = Presentation(BytesIO(created.content)).slides
    assert slides[1]._element.xpath("./p:cSld/p:bg/p:bgPr/a:blipFill/a:blip")
    generated = artifact("Generate an image", "image")
    assert generated["data"]["status"] == "completed"
    ids["generated"] = generated["file_id"]
    edited = artifact("Use the uploaded image", "file", file_ids=[current])
    assert edited["data"]["status"] == "completed" and edited["file_id"] != ids["deck"]
    download = client.get(f"/api/v1/files/{edited['file_id']}/content")
    assert download.status_code == 200
    result = Presentation(BytesIO(download.content))
    assert [slide.shapes.title.text for slide in result.slides] == ["Fjord", "Narvik"]
    background_blobs = []
    for slide in result.slides:
        blip, = slide._element.xpath("./p:cSld/p:bg/p:bgPr/a:blipFill/a:blip")
        background_blobs.append(slide.part.related_part(blip.rEmbed).blob)
    assert background_blobs[0] != background_blobs[1]

    rejected = artifact("Change the background on slide 2", "file")
    assert rejected["data"]["status"] == "failed"
    assert "available attachment" in rejected["data"]["error"]

    response = post_chat(client, conversation, "Revise it")
    assert "What would you like to revise?" in response.text


def test_chat_reports_document_tool_retry(chat_setup, migrated_database, monkeypatch):
    client, model_id, _ = chat_setup
    with Session(migrated_database) as session:
        session.get(AIModel, model_id).capabilities = {"tools": True}
        session.commit()

    attempts = []

    async def scripted(self, request):
        attempts.append(request.required_tool)
        yield MessageEnd(finish_reason=FinishReason.STOP)

    monkeypatch.setattr(FakeAdapter, "stream_chat", scripted)
    events = frames(post_chat(client, create(client), "Create a downloadable report.html file."))

    assert len(attempts) == 2
    assert attempts[-1] == "document_file"
    assert [data["label"] for name, data in events
            if name == "status_delta" and data["stage"] == "retrying_document"] == [
        "The first attempt did not produce a document."
    ]


def test_web_fetch_failed_events_precede_model_text(chat_setup, monkeypatch):
    client, _, _ = chat_setup
    blocked = "https://blocked.test/"
    success = "https://success.test/"
    legacy = "https://legacy.test/"
    sources = {
        blocked: {"url": "https://redirected.test/", "original_url": blocked, "outcome": "failed",
                  "content_retrieved": False, "status_code": 403, "error_type": "blocked",
                  "reason": "Access denied.", "suggested_next_step": "Paste the page text."},
        success: {"url": success, "outcome": "complete", "content_retrieved": True, "http_status": 403},
        legacy: {"url": legacy, "outcome": "failed"},
    }
    fetched = []

    async def retrieve(url, save_image, options):
        fetched.append(str(url))
        return sources[str(url)]

    monkeypatch.setattr("app.services.link_sources.retrieve_link", retrieve)
    events = frames(post_chat(client, create(client), f"{blocked} {success} {legacy} {blocked}"))
    names = [name for name, _ in events]
    assert names[:5] == ["message_start", "status_delta", "web_fetch_failed", "web_fetch_failed", "status_delta"]
    assert [payload["stage"] for name, payload in events if name == "status_delta"] == ["reading_links", "thinking"]
    assert names.index("text_delta") > 4
    assert names[-1] == "done"
    assert fetched == [blocked, success, legacy]
    assert [payload for name, payload in events if name == "web_fetch_failed"] == [
        {"type": "web_fetch_failed", "url": blocked, "status_code": 403, "error_type": "blocked",
         "reason": "Access denied.", "suggested_next_step": "Paste the page text."},
        {"type": "web_fetch_failed", "url": legacy, "status_code": None, "error_type": "server_error",
         "reason": "The page could not be retrieved.",
         "suggested_next_step": "Try another public source. You can also paste the page text or upload a screenshot or PDF."},
    ]


def test_web_fetch_failed_notice_construction_error_preserves_reply(chat_setup, monkeypatch, caplog):
    client, _, _ = chat_setup

    async def retrieve(url, save_image, options):
        return {"url": str(url), "http_status": 403, "outcome": "failed"}

    def fail_notice(status):
        raise ValueError("Simulated notice construction failure")

    monkeypatch.setattr("app.services.link_sources.retrieve_link", retrieve)
    monkeypatch.setattr(chat_service, "classify_retrieval_error", fail_notice)
    events = frames(post_chat(client, create(client), "Read https://blocked.test/"))
    names = [name for name, _ in events]
    assert "web_fetch_failed" not in names
    assert "text_delta" in names
    assert names[-2:] == ["message_end", "done"]
    assert "Could not construct web retrieval notice (ValueError)." in caplog.text


@pytest.mark.parametrize(("capabilities", "requested", "expected"), [
    ({"reasoning": True, "reasoning_efforts": ["low", "high"]}, None, "low"),
    ({"reasoning": True, "reasoning_efforts": ["low", "high"]}, "high", "high"),
    ({"reasoning": True, "reasoning_efforts": ["high"]}, None, None),
    ({}, None, None),
])
def test_chat_defaults_to_low_when_supported(chat_setup, migrated_database, capabilities, requested, expected):
    client, model_id, requests = chat_setup
    with Session(migrated_database) as session:
        session.get(AIModel, model_id).capabilities = capabilities
        session.commit()

    conversation = create(client)
    events = frames(post_chat(client, conversation, reasoning_effort=requested))

    assert requests[0].reasoning_effort == expected
    assert events[0][1]["reasoning_effort"] == expected
    detail = client.get(f"{CONVERSATIONS}/{conversation}").json()
    assert detail["messages"][-1]["reasoning_effort"] == expected
    assert detail["reasoning_effort"] == requested
