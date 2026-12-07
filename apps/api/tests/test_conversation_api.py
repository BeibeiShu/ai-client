from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.api.deps import get_default_user_email
from app.db.models import AIModel, Conversation, Message, MessagePart, Provider, User
from app.db.session import get_session
from app.main import app

CONVERSATIONS = "/api/v1/conversations"
EMAIL = "api-test@example.test"


@pytest.fixture
def client(migrated_database):
    with Session(migrated_database) as session:
        session.add(User(email=EMAIL, display_name="API Test"))
        session.commit()

    engine = create_async_engine(migrated_database.url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def test_session():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    app.dependency_overrides[get_default_user_email] = lambda: EMAIL
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_session)
        app.dependency_overrides.pop(get_default_user_email)


def create_conversation(client, **body):
    response = client.post(CONVERSATIONS, json=body)
    assert response.status_code == 201
    return response.json()


def list_conversations(client, **params):
    response = client.get(CONVERSATIONS, params=params)
    assert response.status_code == 200
    page = response.json()
    return [item["id"] for item in page["items"]], page["next_cursor"]


def test_conversation_lifecycle(client):
    conversation = create_conversation(client)
    identifier = conversation["id"]
    path = f"{CONVERSATIONS}/{identifier}"
    assert conversation["title"] == "New conversation"
    assert conversation["title_source"] == "auto"
    assert list_conversations(client) == ([identifier], None)

    response = client.get(path)
    assert response.status_code == 200
    assert response.json() == conversation

    response = client.patch(path, json={"title": "Edited", "system_prompt": "Be brief"})
    assert response.status_code == 200
    assert response.json()["title"] == "Edited"
    assert response.json()["title_source"] == "manual"
    assert response.json()["system_prompt"] == "Be brief"
    assert client.get(path).json() == response.json()

    response = client.delete(path)
    assert response.status_code == 204
    assert response.content == b""
    assert list_conversations(client) == ([], None)
    assert list_conversations(client, q="Edited") == ([], None)
    assert client.get(path).status_code == 404
    assert client.get(f"{path}/messages").status_code == 404


def test_pagination_and_archived_filter(client):
    pinned = create_conversation(client, title="Pinned")["id"]
    older = create_conversation(client, title="Older")["id"]
    archived = create_conversation(client, title="Archived")["id"]
    assert client.patch(f"{CONVERSATIONS}/{pinned}", json={"is_pinned": True}).status_code == 200
    assert client.patch(
        f"{CONVERSATIONS}/{archived}", json={"is_archived": True}
    ).status_code == 200
    newer = create_conversation(client, title="Newer")["id"]

    first, cursor = list_conversations(client, limit=1)
    assert first == [pinned]
    assert cursor
    assert list_conversations(client, limit=2, cursor=cursor) == ([newer, older], None)
    assert list_conversations(client, archived="true") == ([archived], None)


def test_current_branch_and_search(client, migrated_database):
    identifier = create_conversation(client, title="Garden plans")["id"]
    create_conversation(client, title="Shopping")
    path = f"{CONVERSATIONS}/{identifier}"
    with Session(migrated_database) as session:
        conversation = session.get(Conversation, UUID(identifier))
        root = Message(conversation_id=conversation.id, role="user")
        session.add(root)
        session.flush()
        leaf = Message(conversation_id=conversation.id, parent_id=root.id, role="assistant")
        sibling = Message(conversation_id=conversation.id, parent_id=root.id, role="assistant")
        session.add_all([leaf, sibling])
        session.flush()
        conversation.current_leaf_message_id = leaf.id
        session.add(MessagePart(
            message_id=leaf.id, position=0, type="text", text_content="Plant lavender"
        ))
        root_id, leaf_id, sibling_id = map(str, (root.id, leaf.id, sibling.id))
        session.commit()

    assert list_conversations(client, q="GARDEN") == ([identifier], None)
    assert list_conversations(client, q="LAVENDER") == ([identifier], None)

    response = client.get(f"{path}/messages")
    assert response.status_code == 200
    messages = response.json()
    assert [message["id"] for message in messages] == [root_id, leaf_id]
    assert messages[1]["parts"][0]["text_content"] == "Plant lavender"

    assert client.delete(f"/api/v1/messages/{leaf_id}").status_code == 204
    assert client.get(path).json()["current_leaf_message_id"] == root_id
    response = client.get(f"{path}/messages")
    assert response.status_code == 200
    assert [message["id"] for message in response.json()] == [root_id]
    assert list_conversations(client, q="lavender") == ([], None)
    assert client.delete(f"/api/v1/messages/{leaf_id}").status_code == 404
    with Session(migrated_database) as session:
        assert session.get(Message, UUID(leaf_id)).deleted_at is not None
        assert session.get(Message, UUID(sibling_id)).deleted_at is None


def test_models_hide_provider_connection_details(client, migrated_database):
    with Session(migrated_database) as session:
        user_id = session.query(User.id).filter_by(email=EMAIL).scalar()
        provider = Provider(
            user_id=user_id, name="Test Provider", type="azure_foundry",
            base_url="https://private.example.test", credential_ref="PRIVATE_CREDENTIAL",
        )
        session.add(provider)
        session.flush()
        model = AIModel(
            provider_id=provider.id, display_name="Test Model", deployment_name="gpt-6.2-astra"
        )
        session.add(model)
        session.flush()
        model_id = str(model.id)
        session.commit()

    response = client.get("/api/v1/models")
    assert response.status_code == 200
    model, = response.json()
    assert model["id"] == model_id
    assert model["provider_name"] == "Test Provider"
    for private in ("credential_ref", "base_url", "PRIVATE_CREDENTIAL", "private.example.test"):
        assert private not in response.text


@pytest.mark.parametrize(("suffix", "status", "code", "message"), [
    (f"/{uuid4()}", 404, "not_found", "Conversation not found."),
    ("/invalid", 422, "validation_error", "Request validation failed."),
    ("?cursor=invalid", 422, "invalid_cursor", "The conversation cursor is invalid."),
])
def test_error_body(client, suffix, status, code, message):
    response = client.get(f"{CONVERSATIONS}{suffix}")
    assert response.status_code == status
    assert response.json() == {"error": {"code": code, "message": message}}
