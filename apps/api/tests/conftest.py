import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command


@pytest.fixture
def clean_database():
    database_url = os.environ.get("TEST_DATABASE_URL")
    assert database_url, "Export TEST_DATABASE_URL before running database tests"
    url = sa.make_url(database_url)
    assert url.database == "aiclient_test", "TEST_DATABASE_URL must target aiclient_test"

    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    config.attributes["database_url"] = database_url
    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            assert not sa.inspect(connection).get_table_names(), "Test database must be empty"
        try:
            yield engine, config
        finally:
            command.downgrade(config, "base")
            with engine.begin() as connection:
                connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    finally:
        engine.dispose()


@pytest.fixture
def migrated_database(clean_database):
    engine, config = clean_database
    command.upgrade(config, "head")
    return engine
