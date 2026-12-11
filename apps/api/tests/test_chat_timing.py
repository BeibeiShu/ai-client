import asyncio

import pytest

from app.core import chat_timing
from app.services import link_sources
from app.services.chat import ChatStreamResponse


@pytest.mark.parametrize("outcome", ["done", "error", "cancelled"])
def test_api_timing_uses_terminal_outcome(monkeypatch, caplog, outcome):
    response = object.__new__(ChatStreamResponse)
    response.started = 10
    sent = []

    async def send(message):
        sent.append(message)

    async def send_turn(receive, send):
        if outcome != "cancelled":
            await send({"type": "http.response.body", "body": f"event: {outcome}\n".encode()})

    monkeypatch.setattr(response, "_send_turn", send_turn)
    monkeypatch.setattr("app.services.chat.monotonic", lambda: 11)
    monkeypatch.setattr(chat_timing, "monotonic", lambda: 11)
    with caplog.at_level("INFO", logger=chat_timing.logger.name):
        asyncio.run(response({}, None, send))

    assert len(sent) == (outcome != "cancelled")
    assert f"stage=api_total elapsed_ms=1000 outcome={outcome}" in caplog.text
    assert chat_timing.correlation_id.get() is None


def test_link_timing_logs_each_fetch_and_batch(monkeypatch, caplog):
    async def retrieve(url, save_image, options):
        return {"url": str(url), "outcome": "failed", "http_status": 403}

    monkeypatch.setattr(link_sources, "retrieve_link", retrieve)
    token = chat_timing.correlation_id.set("test-request")
    try:
        with caplog.at_level("INFO", logger=chat_timing.logger.name):
            asyncio.run(link_sources.link_context("https://first.test https://second.test", 2))
    finally:
        chat_timing.correlation_id.reset(token)

    assert caplog.text.count("request_id=test-request stage=link_fetch") == 2
    assert "stage=link_batch" in caplog.text
    assert "outcome=complete count=2" in caplog.text
    assert "first.test" not in caplog.text


def test_logging_failure_is_ignored(monkeypatch):
    def fail(*args):
        raise RuntimeError("Logging handler failed")

    monkeypatch.setattr(chat_timing.logger, "info", fail)
    token = chat_timing.correlation_id.set("test-request")
    try:
        chat_timing.log_timing("api_total", 0)
    finally:
        chat_timing.correlation_id.reset(token)
