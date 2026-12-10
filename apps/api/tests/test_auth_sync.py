import asyncio
import json
from datetime import datetime
from uuid import UUID, uuid4

from app.main import app


def test_cookie_authentication_and_route_protection(client):
    settings = app.state.settings
    identity = client.get("/api/v1/auth/me").json()
    assert identity["username"] == settings.admin_username
    assert identity["theme"] == "system"
    assert client.post("/api/v1/auth/logout").status_code == 204
    for path in ("/auth/me", "/conversations", "/models", "/sync/stream"):
        assert client.get(f"/api/v1{path}").status_code == 401
    assert client.get("/health").status_code == 200
    assert client.post("/api/v1/auth/login", json={
        "username": settings.admin_username, "password": settings.admin_password + "invalid",
    }).status_code == 401

    response = client.post("/api/v1/auth/login", json={
        "username": settings.admin_username, "password": settings.admin_password,
    })
    assert response.status_code == 200
    assert response.json() == identity
    cookie = response.headers["set-cookie"]
    assert all(attribute in cookie for attribute in ("HttpOnly", "SameSite=lax", "Path=/", "Max-Age=2592000"))
    client.cookies.set(settings.auth_cookie_name, "invalid")
    assert client.get("/api/v1/auth/me").status_code == 401


async def open_stream(stream):
    assert await anext(stream) == ": connected\n\n"


async def read_event(stream):
    frame = await asyncio.wait_for(anext(stream), timeout=2)
    assert frame.startswith("data: ") and frame.endswith("\n\n")
    return json.loads(frame.removeprefix("data: "))


def test_committed_conversation_changes_reach_two_subscribers(client):
    user_id = UUID(client.get("/api/v1/auth/me").json()["id"])
    streams = [app.state.sync_broadcaster.stream(user_id) for _ in range(2)]
    try:
        for stream in streams:
            client.portal.call(open_stream, stream)
        created = client.post("/api/v1/conversations", json={"title": "First title"})
        assert created.status_code == 201
        conversation_id = created.json()["id"]
        path = f"/api/v1/conversations/{conversation_id}"
        assert client.patch(path, json={"title": "Second title"}).status_code == 200
        assert client.patch(path, json={"system_prompt": "Be brief"}).status_code == 200
        assert client.delete(path).status_code == 204
        for kind in (
            "conversation_created", "conversation_renamed", "conversation_updated",
            "conversation_updated", "conversation_deleted",
        ):
            events = [client.portal.call(read_event, stream) for stream in streams]
            assert events[0] == events[1]
            assert events[0]["type"] == kind
            assert events[0]["conversation_id"] == conversation_id
            assert datetime.fromisoformat(events[0]["timestamp"]).utcoffset().total_seconds() == 0
    finally:
        for stream in streams:
            client.portal.call(stream.aclose)

def test_theme_preferences_are_persisted_and_synced_only_to_the_account(client):
    profile = "/api/v1/auth/me"
    preferences = f"{profile}/preferences"
    initial = client.get(profile).json()
    user_id = UUID(initial["id"])
    broadcaster = app.state.sync_broadcaster
    devices = [broadcaster.stream(user_id) for _ in range(2)]
    other_account = broadcaster.stream(uuid4())
    streams = [*devices, other_account]
    try:
        for stream in streams:
            client.portal.call(open_stream, stream)

        assert client.patch(preferences, json={"default_system_prompt": "Be brief"}).status_code == 200
        for theme in ("dark", "light", "system"):
            response = client.patch(preferences, json={"theme": theme})
            assert response.status_code == 200
            assert response.json()["theme"] == theme
            assert client.get(profile).json() == {
                **initial, "theme": theme, "default_system_prompt": "Be brief",
            }
            for device in devices:
                event = client.portal.call(read_event, device)
                assert (event["type"], event["theme"]) == ("theme_changed", theme)

        for invalid in (None, "sepia"):
            assert client.patch(preferences, json={"theme": invalid}).status_code == 422

        assert client.patch(preferences, json={"theme": "dark"}).status_code == 200
        assert client.patch(preferences, json={"default_system_prompt": None}).json()["theme"] == "dark"
        assert client.post("/api/v1/conversations", json={"title": "Sync check"}).status_code == 201
        # other_account must NOT receive conversation events (scoped to owner only)
        try:
            client.portal.call(read_event, other_account)
            raise AssertionError("other_account should not have received an event")
        except TimeoutError:
            pass
    finally:
        for stream in streams:
            client.portal.call(stream.aclose)
