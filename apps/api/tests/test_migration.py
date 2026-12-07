from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from dotenv import dotenv_values

from alembic import command


@pytest.fixture
def clean_database(monkeypatch):
    env_file = Path(__file__).resolve().parents[1] / ".env"
    database_url = dotenv_values(env_file).get("TEST_DATABASE_URL")
    assert database_url, "Set TEST_DATABASE_URL in apps/api/.env"
    url = sa.make_url(database_url)
    assert url.database == "aiclient_test", "TEST_DATABASE_URL must target aiclient_test"

    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            assert not sa.inspect(connection).get_table_names(), "Test database must be empty"
    finally:
        engine.dispose()

    monkeypatch.setenv("DATABASE_URL", database_url)
    yield url
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    command.downgrade(config, "base")
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    engine.dispose()


def test_initial_migration(clean_database):
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    command.upgrade(config, "head")

    engine = sa.create_engine(clean_database)
    try:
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
    finally:
        engine.dispose()
