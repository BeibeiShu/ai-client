import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.services import chat


@pytest.mark.parametrize(("prompt", "expected"), [
    ("Explain MQTT QoS 0, 1, and 2", set()),
    ("How do I generate an image with Python?", set()),
    ("Create an image generator in Python", set()),
    ("Explain the PDF file format", set()),
    ("Generate a downloadable PDF", {"document_file"}),
    ("Could you create a spreadsheet with these figures?", {"document_file"}),
    ("Draw a cabin under the aurora", {"generate_image"}),
    ("Generate an image", {"generate_image"}),
    ("Create a PPTX from these notes", {"document_file"}),
])
@pytest.mark.parametrize("deployment", ["gpt-6.2-sol", "gpt-6.2-luna"])
def test_chat_request_offers_tools_for_artifact_intent(monkeypatch, prompt, expected, deployment):
    message_id = uuid4()
    part = SimpleNamespace(message_id=message_id, type="text", text_content=prompt, data={})
    branch = [SimpleNamespace(id=message_id, status="complete", role="user")]
    session = MagicMock()
    session.__aenter__.return_value = session
    session.execute = AsyncMock(return_value=SimpleNamespace(all=lambda: [(part, None, None)]))
    monkeypatch.setattr(chat, "walk_branch", AsyncMock(return_value=branch))
    monkeypatch.setattr(chat, "image_configured", lambda settings: True)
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
    is_presentation = prompt.startswith("Create a PPTX")
    assert request.web_search is not is_presentation
    assert request.required_tool == ("document_file" if is_presentation else None)
