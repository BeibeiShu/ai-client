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
            "archive_entries",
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
        assert "USING gin (search_vector)" in indexes["ix_archive_entries_search_vector"]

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


@pytest.mark.parametrize("canonical_exists", [False, True])
def test_azure_model_catalog_preserves_luna_conversation_defaults(clean_database, canonical_exists):
    engine, config = clean_database
    command.upgrade(config, "0010")
    owner, provider, luna, canonical_luna, conversation = (uuid4() for _ in range(5))
    with engine.begin() as connection:
        connection.execute(sa.text("""
            INSERT INTO users (id, email, display_name) VALUES (:owner, 'catalog@example.test', 'Catalog')
        """), {"owner": owner})
        connection.execute(sa.text("""
            INSERT INTO providers (id, user_id, name, type, base_url, credential_ref, extra_config)
            VALUES (:provider, :owner, 'Azure', 'azure_foundry', 'https://example.test', 'TEST_KEY',
                '{"other":"preserved","deployments":["gpt-6.2-sol","gpt-6.2-astra",
                 {"name":"gpt-6.2-luna","display_name":"GPT-6.2 Luna","custom": true}]}')
        """), {"provider": provider, "owner": owner})
        connection.execute(sa.text("""
            INSERT INTO models (id, provider_id, display_name, deployment_name, is_enabled) VALUES
                (gen_random_uuid(), :provider, 'GPT-6.2 Sol', 'gpt-6.2-sol', true),
                (gen_random_uuid(), :provider, 'GPT-6.2 Astra', 'gpt-6.2-astra', true),
                (:luna, :provider, 'GPT-6.2 Luna', 'gpt-6.2-luna', false)
        """), {"provider": provider, "luna": luna})
        if canonical_exists:
            connection.execute(sa.text("""
                INSERT INTO models (id, provider_id, display_name, deployment_name)
                VALUES (:luna, :provider, 'Luna', 'gpt-6-luna')
            """), {"provider": provider, "luna": canonical_luna})
            connection.execute(sa.text("""
                UPDATE providers SET extra_config = jsonb_set(extra_config, '{deployments}',
                    (extra_config->'deployments') || '[{"name":"gpt-6-luna","custom": true}]'::jsonb)
                WHERE id = :provider
            """), {"provider": provider})
        connection.execute(sa.text("""
            INSERT INTO conversations (id, user_id, default_model_id, title)
            VALUES (:conversation, :owner, :luna, 'Existing')
        """), {
            "conversation": conversation, "owner": owner,
            "luna": canonical_luna if canonical_exists else luna,
        })
        connection.execute(sa.text("""
            INSERT INTO messages (id, conversation_id, role, model_id, model_name)
            VALUES (gen_random_uuid(), :conversation, 'assistant', :model_id, 'GPT-6.2 Luna')
        """), {"conversation": conversation, "model_id": str(luna)})

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(sa.text("""
            SELECT deployment_name, display_name, is_enabled FROM models ORDER BY sort_order
        """)).all() == [
            ("gpt-6.2-sol", "GPT-6.2 Sol", True),
            ("gpt-6.2-astra", "GPT-6.2 Astra", True),
            ("gpt-6.1-terra", "GPT-6.1 Terra", True),
            ("gpt-6-luna", "GPT-6 Luna", True),
        ]
        assert connection.scalar(sa.text("""
            SELECT default_model_id FROM conversations WHERE id = :conversation
        """), {"conversation": conversation}) == luna
        assert connection.execute(sa.text("SELECT model_id, model_name FROM messages")).one() == (
            str(luna), "GPT-6 Luna",
        )
        extra_config = connection.scalar(sa.text("SELECT extra_config FROM providers"))
        assert extra_config == {
            "other": "preserved",
            "deployments": [
                "gpt-6.2-sol", "gpt-6.2-astra",
                {"name": "gpt-6-luna", "display_name": "GPT-6 Luna", "custom": True},
                {"name": "gpt-6.1-terra", "display_name": "GPT-6.1 Terra"},
            ],
        }
