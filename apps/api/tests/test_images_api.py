import asyncio
import base64
import json

import httpx
import pytest

from app.providers import azure_image
from app.schemas.conversations import ConversationDetail

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aL1sAAAAASUVORK5CYII="
)
ENDPOINT = "https://images.example.test/openai/v1/images/generations"


@pytest.fixture
def mock_provider(client, monkeypatch):
    settings = client.app.state.settings
    monkeypatch.setattr(settings, "azure_image_endpoint", ENDPOINT)
    monkeypatch.setattr(settings, "azure_image_api_key", "test-image-key")
    monkeypatch.setattr(settings, "azure_image_deployment", "gpt-image-2")
    original_client = httpx.AsyncClient

    def install(handler):
        def make_client(*, timeout):
            assert timeout == 120.0
            return original_client(timeout=timeout, transport=httpx.MockTransport(handler))

        monkeypatch.setattr(azure_image.httpx, "AsyncClient", make_client)

    return install


@pytest.mark.parametrize(
    ("output_format", "extension", "image_bytes"),
    [("png", "png", PNG), ("jpeg", "jpg", b"\xff\xd8\xff\xe0test-jpeg")],
)
def test_image_generation_persists_and_downloads_original_format(
    client, file_storage, mock_provider, output_format, extension, image_bytes,
):
    project = client.post("/api/v1/projects", json={"name": "Illustrations"}).json()

    def provider(request):
        assert str(request.url) == ENDPOINT
        assert request.method == "POST"
        assert request.headers["api-key"] == "test-image-key"
        assert json.loads(request.content) == {
            "model": "gpt-image-2", "prompt": "A blue square", "size": "1536x1024", "quality": "high",
            "output_format": output_format,
        } | ({"output_compression": 85} if output_format == "jpeg" else {})
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(image_bytes).decode()}]})

    mock_provider(provider)
    response = client.post("/api/v1/images/generate", json={
        "project_id": project["id"], "prompt": "A blue square", "size": "1536x1024", "quality": "high",
        "output_format": output_format,
    })
    assert response.status_code == 201, response.json()
    detail = response.json()
    assert detail["project_id"] == project["id"]
    assert detail["title"] == "A blue square"
    path = f"/api/v1/conversations/{detail['id']}"
    assert ConversationDetail.model_validate(client.get(path).json()) == ConversationDetail.model_validate(detail)
    prompt, assistant = detail["messages"]
    assert prompt["role"] == "user"
    assert prompt["parts"][0]["text_content"] == "A blue square"
    assert assistant["role"] == "assistant"
    assert assistant["parent_id"] == prompt["id"]
    assert detail["active_leaf_message_id"] == assistant["id"]
    part, = assistant["parts"]
    assert part["type"] == "image"
    assert part["data"]["filename"] == f"generated-image.{extension}"
    assert part["data"]["generated"] is True
    image_path = f"/api/v1/files/{part['file_id']}/content"
    image = client.get(image_path)
    assert image.status_code == 200
    assert image.headers["content-type"] == f"image/{output_format}"
    assert "content-disposition" not in image.headers
    assert image.content == image_bytes
    assert client.get(image_path, params={"download": True}).headers["content-disposition"] == (
        f"attachment; filename*=UTF-8''generated-image.{extension}"
    )
    assert next(file_storage.root.rglob(f"*.{extension}")).read_bytes() == image_bytes

    appended = client.post("/api/v1/images/generate", json={
        "conversation_id": detail["id"], "prompt": "A blue square", "size": "1536x1024", "quality": "high",
        "output_format": output_format,
    })
    assert appended.status_code == 201
    assert appended.json()["messages"][2]["parent_id"] == assistant["id"]
    assert len(client.get(path).json()["messages"]) == 4


def test_image_generation_reports_missing_configuration(client, monkeypatch):
    monkeypatch.setattr(client.app.state.settings, "azure_image_endpoint", None)
    response = client.post("/api/v1/images/generate", json={"prompt": "A blue square"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "image_generation_unconfigured"
    assert "AZURE_IMAGE_ENDPOINT" in response.json()["error"]["message"]
    assert client.get("/api/v1/conversations").json()["items"] == []


def test_image_generation_returns_upstream_rate_limit(client, file_storage, mock_provider):
    def provider(request):
        payload = json.loads(request.content)
        assert payload["size"] == "1024x1024"
        assert payload["quality"] == "low"
        assert payload["output_format"] == "jpeg"
        return httpx.Response(429)

    mock_provider(provider)
    response = client.post("/api/v1/images/generate", json={"prompt": "A blue square"})
    assert response.status_code == 429
    assert response.json()["error"] == {
        "code": "image_rate_limited",
        "message": "当前 gpt-image-2 每分钟最多生成 2 张图片，请稍候重试。",
    }
    assert client.get("/api/v1/conversations").json()["items"] == []
    assert not list(file_storage.root.rglob("*.png"))


def test_manual_image_disconnect_cancels_upstream(client, mock_provider):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def provider(request):
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    mock_provider(provider)
    request = client.build_request("POST", "/api/v1/images/generate", json={"prompt": "A blue square"})
    scope = {
        "type": "http", "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": request.url.path, "headers": [(name.lower(), value) for name, value in request.headers.raw], "query_string": b"",
    }
    received_body = False
    response = []

    async def receive():
        nonlocal received_body
        if not received_body:
            received_body = True
            return {"type": "http.request", "body": request.content}
        await asyncio.wait_for(started.wait(), timeout=5)
        return {"type": "http.disconnect"}

    async def send(message):
        response.append(message)

    client.portal.call(client.app, scope, receive, send)
    assert response[0]["status"] == 499
    assert cancelled.is_set()
    assert client.get("/api/v1/conversations").json()["items"] == []
