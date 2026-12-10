from fastapi.testclient import TestClient

from app.main import create_app


def test_openapi_schema_respects_api_docs_setting(monkeypatch, api_sessions):
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    with TestClient(create_app()) as client:
        response = client.get("/openapi.json")
        assert response.status_code == 200
        assert "/api/v1/models" in response.json()["paths"]

    monkeypatch.setenv("ENABLE_API_DOCS", "false")
    with TestClient(create_app()) as client:
        assert client.get("/openapi.json").status_code == 404
