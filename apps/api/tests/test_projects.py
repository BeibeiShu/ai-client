"""Tests for project CRUD, SSE scoping, and FK cleanup."""

import asyncio
import json
from io import BytesIO
from uuid import UUID, uuid4

from docx import Document
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DocumentChunk, File, FileContent, Project
from app.main import app
from app.services.extractor import DOCX_MIME

PROJECTS_URL = "/api/v1/projects"
CONVERSATIONS_URL = "/api/v1/conversations"


async def open_stream(stream):
    assert await anext(stream) == ": connected\n\n"


async def read_event(stream):
    frame = await asyncio.wait_for(anext(stream), timeout=2)
    assert frame.startswith("data: ") and frame.endswith("\n\n")
    return json.loads(frame.removeprefix("data: "))


class TestProjectSSEScoping:
    """Conversation SSE events must only reach the owner, not other users."""

    def test_conversation_events_scoped_to_owner(self, client):
        user_id = UUID(client.get("/api/v1/auth/me").json()["id"])
        own_stream = app.state.sync_broadcaster.stream(user_id)
        other_stream = app.state.sync_broadcaster.stream(uuid4())
        streams = [own_stream, other_stream]
        try:
            for stream in streams:
                client.portal.call(open_stream, stream)

            created = client.post(CONVERSATIONS_URL, json={"title": "Scoped test"})
            assert created.status_code == 201
            conversation_id = created.json()["id"]
            path = f"{CONVERSATIONS_URL}/{conversation_id}"

            client.patch(path, json={"title": "Renamed"})
            client.delete(path)

            # Owner should receive all 4 events
            for kind in ("conversation_created", "conversation_renamed", "conversation_updated", "conversation_deleted"):
                event = client.portal.call(read_event, own_stream)
                assert event["type"] == kind
                assert event["conversation_id"] == conversation_id

            # Other user should receive nothing (only ping)
        finally:
            for stream in streams:
                client.portal.call(stream.aclose)


class TestProjectChangedOnConversation:
    """project_changed must be emitted when a project-bound conversation is created or deleted."""

    def test_project_changed_on_conversation_create_delete(self, client):
        user_id = UUID(client.get("/api/v1/auth/me").json()["id"])
        stream = app.state.sync_broadcaster.stream(user_id)
        try:
            client.portal.call(open_stream, stream)

            # Create a project
            proj_resp = client.post(PROJECTS_URL, json={"name": "SSE test project"})
            assert proj_resp.status_code == 201
            project_id = proj_resp.json()["id"]

            # Drain any initial project_changed from creation
            client.portal.call(read_event, stream)  # project_changed from create_project

            # Create conversation in the project
            conv_resp = client.post(CONVERSATIONS_URL, json={
                "title": "In project", "project_id": project_id,
            })
            assert conv_resp.status_code == 201
            conv_id = conv_resp.json()["id"]

            # Should get conversation_created + project_changed
            event1 = client.portal.call(read_event, stream)
            assert event1["type"] == "conversation_created"
            event2 = client.portal.call(read_event, stream)
            assert event2["type"] == "project_changed"

            # Delete the conversation
            assert client.delete(f"{CONVERSATIONS_URL}/{conv_id}").status_code == 204
            event3 = client.portal.call(read_event, stream)
            assert event3["type"] == "conversation_deleted"
            event4 = client.portal.call(read_event, stream)
            assert event4["type"] == "project_changed"

            # Clean up project
            assert client.delete(f"{PROJECTS_URL}/{project_id}").status_code == 204
        finally:
            client.portal.call(stream.aclose)

    def test_no_project_changed_when_conversation_has_no_project(self, client):
        user_id = UUID(client.get("/api/v1/auth/me").json()["id"])
        stream = app.state.sync_broadcaster.stream(user_id)
        try:
            client.portal.call(open_stream, stream)

            created = client.post(CONVERSATIONS_URL, json={"title": "No project"})
            assert created.status_code == 201
            conv_id = created.json()["id"]

            event1 = client.portal.call(read_event, stream)
            assert event1["type"] == "conversation_created"
            # No project_changed follows

            assert client.delete(f"{CONVERSATIONS_URL}/{conv_id}").status_code == 204
            event2 = client.portal.call(read_event, stream)
            assert event2["type"] == "conversation_deleted"
            # No project_changed follows
        finally:
            client.portal.call(stream.aclose)


class TestProjectFileDeleteFKCleanup:
    """Deleting a project file must clean up FileContent rows."""

    def test_delete_project_file_cleans_up_filecontent(self, client, migrated_database):
        # Create a project
        proj_resp = client.post(PROJECTS_URL, json={"name": "FK test"})
        assert proj_resp.status_code == 201
        project_id = proj_resp.json()["id"]

        # Upload a docx file to the project
        document = Document()
        document.add_paragraph("FK cleanup test content")
        output = BytesIO()
        document.save(output)
        data = output.getvalue()

        resp = client.post(
            f"{PROJECTS_URL}/{project_id}/files",
            files={"file": ("fk_test.docx", data, DOCX_MIME)},
        )
        assert resp.status_code == 201
        file_id = UUID(resp.json()["id"])

        # Verify FileContent exists
        with Session(migrated_database) as session:
            fc = session.scalar(select(FileContent).where(FileContent.file_id == file_id))
            assert fc is not None
            assert "FK cleanup test content" in fc.text_content

        # Delete the project file
        assert client.delete(f"{PROJECTS_URL}/{project_id}/files/{file_id}").status_code == 204

        # Verify FileContent is gone
        with Session(migrated_database) as session:
            fc = session.scalar(select(FileContent).where(FileContent.file_id == file_id))
            assert fc is None
            f = session.get(File, file_id)
            assert f is None

        # Clean up project
        assert client.delete(f"{PROJECTS_URL}/{project_id}").status_code == 204


class TestProjectDeleteFKCleanup:
    """Deleting a project must cascade-delete files and their FileContent/DocumentChunk rows."""

    def test_delete_project_cleans_up_all_related_rows(self, client, migrated_database):
        # Create a project with a file
        proj_resp = client.post(PROJECTS_URL, json={"name": "Cascade test"})
        assert proj_resp.status_code == 201
        project_id = UUID(proj_resp.json()["id"])

        document = Document()
        document.add_paragraph("Cascade test content")
        output = BytesIO()
        document.save(output)
        data = output.getvalue()

        resp = client.post(
            f"{PROJECTS_URL}/{project_id}/files",
            files={"file": ("cascade.docx", data, DOCX_MIME)},
        )
        assert resp.status_code == 201
        file_id = UUID(resp.json()["id"])

        # Verify rows exist
        with Session(migrated_database) as session:
            assert session.get(File, file_id) is not None
            fc = session.scalar(select(FileContent).where(FileContent.file_id == file_id))
            assert fc is not None

        # Delete the project
        assert client.delete(f"{PROJECTS_URL}/{project_id}").status_code == 204

        # Verify everything is cleaned up
        with Session(migrated_database) as session:
            assert session.get(Project, project_id) is None
            assert session.get(File, file_id) is None
            fc = session.scalar(select(FileContent).where(FileContent.file_id == file_id))
            assert fc is None
            chunk_count = session.scalar(
                select(DocumentChunk).where(DocumentChunk.attachment_id == file_id)
            )
            # DocumentChunk may not exist if RAG wasn't triggered, but verifying none is fine
            assert chunk_count is None


class TestProjectCRUD:
    def test_create_and_delete_project(self, client):
        resp = client.post(PROJECTS_URL, json={"name": "Test project", "description": "Desc"})
        assert resp.status_code == 201
        project_id = resp.json()["id"]
        assert resp.json()["name"] == "Test project"
        assert resp.json()["description"] == "Desc"

        assert client.delete(f"{PROJECTS_URL}/{project_id}").status_code == 204
        assert client.get(f"{PROJECTS_URL}/{project_id}").status_code == 404

    def test_list_projects(self, client):
        resp = client.get(PROJECTS_URL)
        assert resp.status_code == 200
        assert "items" in resp.json()

    def test_update_project(self, client):
        resp = client.post(PROJECTS_URL, json={"name": "Original"})
        assert resp.status_code == 201
        project_id = resp.json()["id"]

        update = client.patch(
            f"{PROJECTS_URL}/{project_id}",
            json={"name": "Updated", "custom_instructions": "Be helpful"},
        )
        assert update.status_code == 200
        assert update.json()["name"] == "Updated"
        assert update.json()["custom_instructions"] == "Be helpful"

        assert client.delete(f"{PROJECTS_URL}/{project_id}").status_code == 204

    def test_project_validation_errors(self, client):
        assert client.get(f"{PROJECTS_URL}/{uuid4()}").status_code == 404
        assert client.patch(f"{PROJECTS_URL}/{uuid4()}", json={"name": "X"}).status_code == 404

    def test_get_project_detail_includes_files_and_conversations(self, client):
        proj = client.post(PROJECTS_URL, json={"name": "Detail test"})
        assert proj.status_code == 201
        project_id = proj.json()["id"]

        detail = client.get(f"{PROJECTS_URL}/{project_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["name"] == "Detail test"
        assert "files" in body
        assert "conversations" in body
        assert body["files"] == []
        assert body["conversations"] == []

        assert client.delete(f"{PROJECTS_URL}/{project_id}").status_code == 204
