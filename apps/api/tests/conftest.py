import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.core.config import Settings
from app.db.session import get_session

# Disable dotenv loading before test modules import the application.
Settings.model_config["env_file"] = None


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

@pytest.fixture
def api_sessions(migrated_database, monkeypatch):
    engine = create_async_engine(migrated_database.url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.main.session_factory", lambda: sessions)
    monkeypatch.setattr("app.api.v1.chat.session_factory", lambda: sessions)
    return sessions


@pytest.fixture
def client(migrated_database, api_sessions, monkeypatch):
    from app.main import app

    async def test_session():
        async with api_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    try:
        with TestClient(app) as client:
            settings = app.state.settings
            response = client.post("/api/v1/auth/login", json={
                "username": settings.admin_username, "password": settings.admin_password,
            })
            assert response.status_code == 200
            yield client
    finally:
        app.dependency_overrides.pop(get_session)



@pytest.fixture
def file_storage(tmp_path, monkeypatch):
    from app.main import app
    from app.services.storage import LocalFileStorage, get_storage

    storage = LocalFileStorage(tmp_path)
    monkeypatch.setitem(app.dependency_overrides, get_storage, lambda: storage)
    return storage
