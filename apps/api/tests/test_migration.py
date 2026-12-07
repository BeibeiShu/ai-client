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
            "usage_logs",
            "user_settings",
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
