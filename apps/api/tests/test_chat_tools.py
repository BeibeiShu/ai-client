import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.services import chat

HTML_PROMPTS = (
    "Build a landing page about MQTT",
    "Generate an HTML web page",
    "\u505a\u4e00\u4e2aHTML\u7f51\u9875",
    "\u6210\u4e00\u4e2a html \u683c\u5f0f\u7684\u6587\u4ef6 \u4ecb\u7ecd \u94fe\u63a5\u91cc\u7684\u5185\u5bb9",
    "\u751f\u6210\u4e00\u4e2a html \u683c\u5f0f\u7684\u6587\u4ef6",
    "\u5206\u6790\u8fd9\u4e2a\u94fe\u63a5 \u7136\u540e \u7ed9\u6211 \u603b\u7ed3 \u8fd8\u9700\u8981\u4f60\u751f\u6210\u4e00\u4e2a html \u683c\u5f0f\u7684\u6587\u4ef6 \u4ecb\u7ecd \u94fe\u63a5\u91cc\u7684\u5185\u5bb9 https://example.com/mqtt",
    "Explain MQTT, then export an HTM file",
)


@pytest.mark.parametrize(("prompt", "expected", "is_presentation"), [
    ("Explain MQTT QoS 0, 1, and 2", set(), False),
    ("How do I generate an image with Python?", set(), False),
    ("Create an image generator in Python", set(), False),
    ("Explain the PDF file format", set(), False),
    ("Write an HTML snippet", set(), False),
    ("Write HTML page source", set(), False),
    ("Explain HTML forms", set(), False),
    ("\u7ed9\u6211\u89e3\u91ca\u4e00\u4e0bPDF\u683c\u5f0f", set(), False),
    ("\u5982\u4f55\u751f\u6210\u4e00\u4e2a HTML \u6587\u4ef6\uff1f", set(), False),
    *((prompt, {"document_file"}, False) for prompt in HTML_PROMPTS),
    ("Generate a downloadable PDF", {"document_file"}, False),
    ("Could you create a spreadsheet with these figures?", {"document_file"}, False),
    ("Draw a cabin under the aurora", {"generate_image"}, False),
    ("Generate an image", {"generate_image"}, False),
    ("Create a PPTX from these notes", {"document_file"}, True),
    ("Give me a deck about MQTT", {"document_file"}, True),
    ("\u5199\u4e2a\u6f14\u793a\u6587\u7a3f\u8bb2\u4e00\u4e0bMQTT", {"document_file"}, True),
    ("\u7ed9\u6211\u4e00\u4e2a ppt \u8bb2\u4e00\u4e0b \u8fd9\u4e2a\u94fe\u63a5\u91cc\u7684\u5185\u5bb9 https://example.com/mqtt", {"document_file"}, True),
    ("\u505a\u4e2aPPT\u4ecb\u7ecdMQTT", {"document_file"}, True),
    ("\u7ed9\u6211\u4e00\u4e2aWord\u6587\u6863", {"document_file"}, False),
    ("\u6574\u7406\u6210Excel\u8868\u683c", {"document_file"}, False),
    ("\u8bf7\u5e2e\u6211\u751f\u6210PDF\u62a5\u544a", {"document_file"}, False),
    ("\u753b\u4e00\u5f20\u6781\u5149\u4e0b\u7684\u5c0f\u6728\u5c4b", {"generate_image"}, False),
    ("\u5e2e\u6211\u505a\u4e2a\u6d77\u62a5", {"generate_image"}, False),
    ("\u751f\u6210\u56fe\u7247", {"generate_image"}, False),
    ("\u89e3\u91ca\u4e00\u4e0bMQTT\u7684QoS", set(), False),
    ("PPT\u548cPDF\u6709\u4ec0\u4e48\u533a\u522b\uff1f", set(), False),
])
@pytest.mark.parametrize("deployment", ["gpt-6.2-sol", "gpt-6.2-luna"])
def test_chat_request_offers_tools_for_artifact_intent(monkeypatch, prompt, expected, is_presentation, deployment):
    message_id = uuid4()
    part = SimpleNamespace(message_id=message_id, type="text", text_content=prompt, data={})
    branch = [SimpleNamespace(id=message_id, status="complete", role="user")]
    session = MagicMock()
    session.__aenter__.return_value = session
    session.execute = AsyncMock(return_value=SimpleNamespace(all=lambda: [(part, None, None)]))
    monkeypatch.setattr(chat, "walk_branch", AsyncMock(return_value=branch))
    monkeypatch.setattr(chat, "image_configured", lambda settings: True)
    has_link = "https://" in prompt
    if has_link:
        monkeypatch.setattr(chat, "link_context", AsyncMock(return_value=(
            "Use public web search for the blocked link.", "Original access returned HTTP 403.",
        )))
    turn = chat.Turn(
        conversation_id=uuid4(), user_id=uuid4(), user_message_id=message_id,
        assistant_message_id=uuid4(), model_id=uuid4(), model_name="Example",
        deployment=deployment, system_prompt=None, project_id=None, provider=None,
        broadcaster=None, supports_tools=True, reasoning_effort="low",
    )
    settings = SimpleNamespace(
        link_max_response_bytes=512 * 1024, link_max_text_chars=6000, link_max_redirects=3,
        link_timeout_seconds=6, link_browser_enabled=False, link_fetch_limit=3,
    )

    request = asyncio.run(chat.build_request(
        lambda: session, turn, chat.ChatBody(content=prompt), None, settings,
    ))

    assert {tool.name for tool in request.tools or ()} == expected
    assert request.reasoning_effort == "low"
    requires_file = (is_presentation or prompt in HTML_PROMPTS) and not has_link
    assert request.web_search is not requires_file
    assert request.required_tool == ("document_file" if requires_file else None)
    if prompt in HTML_PROMPTS:
        instructions = request.messages[0].content[0].text
        assert "Call document_file with operation create, a .html filename" in instructions
        assert "Do not repeat the HTML in a chat code block" in instructions
    if "document_file" in expected:
        assert "MUST call document_file" in request.messages[0].content[0].text
    if has_link:
        chat.link_context.assert_awaited_once()


@pytest.mark.parametrize("document_format", ["html", "pptx"])
def test_document_stream_retries_after_search(monkeypatch, document_format):
    turn = chat.Turn(
        conversation_id=uuid4(), user_id=uuid4(), user_message_id=uuid4(),
        assistant_message_id=uuid4(), model_id=uuid4(), model_name="Example",
        deployment="gpt-6.2-sol", system_prompt=None, project_id=None,
        provider=SimpleNamespace(credential_ref=None), broadcaster=None,
        requested_document_format=document_format,
    )
    settings = SimpleNamespace()
    request = chat.ChatRequest(model=turn.deployment, messages=[], tools=[chat.DOCUMENT_TOOL],
                               web_search=True)
    monkeypatch.setattr(chat, "build_request", AsyncMock(return_value=request))
    finish_turn = AsyncMock()
    monkeypatch.setattr(chat, "finish_turn", finish_turn)
    create_document = AsyncMock()
    monkeypatch.setattr(chat, "create_document", create_document)
    requests = []

    async def stream_chat(request):
        requests.append(request)
        if len(requests) == 1:
            yield chat.TextDelta(delta="MQTT summary.\n\n```html\n<h1>Draft</h1>\n```")
            if document_format == "pptx":
                yield chat.ToolCallStart(call_id="invalid", name="document_file")
                yield chat.ToolCallArgumentsDelta(call_id="invalid", delta='{"filename":"deck.pptx"}')
                yield chat.ToolCallEnd(call_id="invalid")
                yield chat.MessageEnd(finish_reason=chat.FinishReason.TOOL_CALLS)
            else:
                yield chat.MessageEnd(finish_reason=chat.FinishReason.STOP)
            return
        yield chat.TextDelta(delta="```html\n<h1>Draft</h1>\n```")
        yield chat.ToolCallStart(call_id="html", name="document_file")
        yield chat.ToolCallArgumentsDelta(
            call_id="html", delta='{"operation":"create","filename":"page.html","text":"<h1>Draft</h1>"}'
            if document_format == "html" else '{"operation":"create","filename":"page.pptx"}',
        )
        yield chat.ToolCallEnd(call_id="html")
        yield chat.MessageEnd(finish_reason=chat.FinishReason.TOOL_CALLS)

    async def collect():
        registry = SimpleNamespace(create=lambda *_: SimpleNamespace(stream_chat=stream_chat))
        return [frame async for frame in chat.stream_turn(
            None, registry, turn, chat.ChatBody(content="Create an HTML page"), None, settings,
        )]

    frames = asyncio.run(collect())
    assert len(requests) == 2
    assert requests[0].web_search is True and requests[0].required_tool is None
    assert requests[1].web_search is False and requests[1].required_tool == "document_file"
    if document_format == "html":
        assert all("<h1>Draft</h1>" not in frame for frame in frames)
        assert turn.text == ["MQTT summary."]
    assert all("was invalid" not in text for text in turn.text)
    part, = finish_turn.await_args.kwargs["artifact_parts"]
    assert part.data["filename"] == f"page.{document_format}"
    assert frames[-1].startswith("event: done")
    create_document.assert_awaited_once()
