from uuid import uuid4

import pytest
import sqlalchemy as sa

from alembic import command


def test_initial_migration(clean_database):
    engine, config = clean_database
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert set(sa.inspect(connection).get_table_names()) == {
            "alembic_version",
            "users",
            "providers",
            "models",
            "conversations",
            "messages",
            "message_parts",
            "files",
            "file_contents",
            "document_chunks",
            "usage_logs",
            "user_settings",
            "projects",
        }
        assert connection.scalar(sa.text(
            "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')"
        ))
        indexes = dict(connection.execute(sa.text(
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
        )).all())
        assert "USING gin (title gin_trgm_ops)" in indexes["ix_conversations_title_trgm"]
        assert "USING gin (text_content gin_trgm_ops)" in indexes[
            "ix_message_parts_text_content_trgm"
        ]
        assert "USING hnsw (embedding vector_cosine_ops)" in indexes["ix_document_chunks_embedding"]

def test_user_theme_migration_defaults_existing_users_and_checks_values(clean_database):
    engine, config = clean_database
    command.upgrade(config, "0006")
    with engine.begin() as connection:
        connection.execute(
            sa.text("INSERT INTO users (id, email, display_name) VALUES (:id, 'test@example.com', 'Test')"),
            {"id": uuid4()},
        )

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT theme FROM users")) == "system"
        with pytest.raises(sa.exc.IntegrityError, match="ck_users_theme"):
            connection.execute(sa.text("UPDATE users SET theme = 'sepia'"))


def test_multi_user_migration_preserves_existing_account_ownership(clean_database):
    engine, config = clean_database
    command.upgrade(config, "0008")
    owner, conversation, project = uuid4(), uuid4(), uuid4()
    with engine.begin() as connection:
        connection.execute(sa.text(
            "INSERT INTO users (id, username, email, display_name) VALUES (:id, 'beibei', 'old@example.test', 'Beibei')"
        ), {"id": owner})
        connection.execute(sa.text("INSERT INTO projects (id, user_id, name) VALUES (:id, :owner, 'Existing')"),
                           {"id": project, "owner": owner})
        connection.execute(sa.text(
            "INSERT INTO conversations (id, user_id, project_id, title) VALUES (:id, :owner, :project, 'Existing')"
        ), {"id": conversation, "owner": owner, "project": project})

    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT role FROM users WHERE id = :id"), {"id": owner}) == "admin"
        assert connection.execute(sa.text(
            "SELECT user_id, project_id FROM conversations WHERE id = :id"
        ), {"id": conversation}).one() == (owner, project)
        assert connection.scalar(sa.text("SELECT user_id FROM projects WHERE id = :id"), {"id": project}) == owner
        assert connection.scalar(sa.text(
            "SELECT count(DISTINCT password_hash) FROM users WHERE role = 'user' AND username = email"
        )) == 5
