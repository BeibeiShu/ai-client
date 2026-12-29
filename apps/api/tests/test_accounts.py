from decimal import Decimal
from secrets import token_urlsafe
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import ContextTokenPrices, Settings, TokenPrice
from app.db.models import AIModel, Conversation, Provider, UsageLog, User
from app.services.auth import hash_password


def test_account_access_password_changes_and_deletion(client, migrated_database):
    from app.main import app

    settings = app.state.settings
    admin_cookie = client.cookies.get(settings.auth_cookie_name)
    admin = client.get("/api/v1/auth/me").json()
    assert admin["role"] == "admin"
    assert client.delete(f"/api/v1/admin/users/{admin['id']}").status_code == 409
    users = client.get("/api/v1/admin/users").json()["users"]
    assert {user["email"] for user in users if user["role"] == "user"} == {
        "user1@example.com", "user2@example.com", "user3@example.com", "user4@example.com", "user5@example.com",
    }

    password = token_urlsafe(18)
    details = {"username": "researcher", "email": "researcher@example.test", "display_name": "Researcher"}
    created = client.post("/api/v1/admin/users", json=details | {"password": password})
    assert created.status_code == 201
    user_id = created.json()["id"]
    with Session(migrated_database) as session:
        password_hash = session.get(User, UUID(user_id)).password_hash
        assert password_hash and password_hash != password
    assert client.post("/api/v1/admin/users", json=details | {"password": password}).status_code == 409

    client.cookies.clear()
    login = "/api/v1/auth/login"
    me = "/api/v1/auth/me"
    assert client.post(login, json={"username": details["username"], "password": password}).status_code == 200
    assert client.get("/api/v1/admin/users").status_code == 403
    assert client.delete(f"/api/v1/admin/users/{admin['id']}").status_code == 403
    original_session = client.cookies.get(settings.auth_cookie_name)
    new_password = token_urlsafe(18)
    update = details | {"username": "renamed", "password": new_password}
    assert client.put(me, json=update).status_code == 422
    assert client.put(me, json=update | {"current_password": password}).status_code == 200
    assert client.get(me).json()["username"] == "renamed"

    new_session = client.cookies.get(settings.auth_cookie_name)
    client.cookies.clear()
    client.cookies.set(settings.auth_cookie_name, original_session)
    assert client.get(me).status_code == 401
    assert client.post(login, json={"username": "renamed", "password": password}).status_code == 401
    assert client.post(login, json={"username": "renamed", "password": new_password}).status_code == 200
    client.cookies.clear()
    client.cookies.set(settings.auth_cookie_name, admin_cookie)
    assert client.delete(f"/api/v1/admin/users/{user_id}").status_code == 204
    client.cookies.clear()
    client.cookies.set(settings.auth_cookie_name, new_session)
    assert client.get(me).status_code == 401
    assert client.post(login, json={"username": "renamed", "password": new_password}).status_code == 401


def test_usage_pricing_and_model_access_for_multiple_accounts(client, migrated_database, monkeypatch):
    from app.main import app

    settings = app.state.settings
    price = TokenPrice(input=2, cached_input=1, output=6)
    monkeypatch.setattr(settings, "azure_token_prices_usd_per_million", {
        "priced-model": ContextTokenPrices(short=price, long=price),
    })
    monkeypatch.setattr(settings, "usd_to_nok", Decimal(10))
    admin_id = UUID(client.get("/api/v1/auth/me").json()["id"])
    password = token_urlsafe(18)
    with Session(migrated_database) as session:
        member = session.scalar(select(User).where(User.username == "user2@example.com"))
        other = session.scalar(select(User).where(User.username == "user3@example.com"))
        member.password_hash = hash_password(password)
        user_id = member.id
        shared = Provider(user_id=admin_id, type="azure_foundry", name="Shared", base_url="", credential_ref="")
        private = Provider(user_id=other.id, type="azure_foundry", name="Private", base_url="", credential_ref="")
        session.add_all([shared, private])
        session.flush()
        model = AIModel(provider_id=shared.id, display_name="Shared", deployment_name="priced-model")
        other_model = AIModel(provider_id=private.id, display_name="Private", deployment_name="unpriced-model")
        session.add_all([model, other_model])
        session.flush()
        model_id = str(model.id)
        session.add_all([
            UsageLog(
                user_id=user_id, model_id=model.id, input_tokens=100, output_tokens=20,
                cached_tokens=25, reasoning_tokens=12,
            ),
            UsageLog(user_id=admin_id, model_id=other_model.id, input_tokens=30),
        ])
        session.commit()

    site = client.get("/api/v1/admin/users").json()
    assert (site["total_tokens"], site["unpriced_tokens"], Decimal(site["estimated_nok"])) == (150, 30, Decimal("0.00295"))
    users = {user["id"]: user for user in site["users"]}
    assert users[str(user_id)]["total_tokens"] == 120
    assert client.get("/api/v1/auth/me/usage").json()["total_tokens"] == 30

    client.cookies.clear()
    assert client.post("/api/v1/auth/login", json={"username": "user2@example.com", "password": password}).status_code == 200
    assert [model["id"] for model in client.get("/api/v1/models").json()] == [model_id]
    created = client.post("/api/v1/conversations", json={"default_model_id": model_id})
    assert created.status_code == 201
    with Session(migrated_database) as session:
        assert session.get(Conversation, UUID(created.json()["id"])).user_id == user_id
    personal = client.get("/api/v1/auth/me/usage").json()
    assert (personal["total_tokens"], personal["unpriced_tokens"], Decimal(personal["estimated_nok"])) == (
        120, 0, Decimal("0.00295"),
    )


def test_azure_standard_prices_apply_by_model_and_request_context(client, migrated_database, monkeypatch):
    from app.main import app

    owner = UUID(client.get("/api/v1/auth/me").json()["id"])
    with Session(migrated_database) as session:
        provider = Provider(user_id=owner, type="azure_foundry", name="Azure", base_url="", credential_ref="")
        session.add(provider)
        session.flush()
        for name in ("sol", "astra"):
            model = AIModel(provider_id=provider.id, display_name=name, deployment_name=f"gpt-6.2-{name}-main")
            session.add(model)
            session.flush()
            for tokens in (272_000, 272_001):
                session.add(UsageLog(
                    user_id=owner, model_id=model.id, input_tokens=tokens, cached_tokens=1000, output_tokens=100,
                ))
        session.commit()

    settings = app.state.settings
    defaults = Settings(database_url="", _env_file=None)
    assert defaults.azure_token_billing_scope == "global"
    assert defaults.usd_to_nok == Decimal("9.84")
    for scope, expected in ((defaults.azure_token_billing_scope, "80.1371568"), ("data_zone", "96.16458816")):
        monkeypatch.setattr(settings, "azure_token_billing_scope", scope)
        result = client.get("/api/v1/auth/me/usage")
        assert result.status_code == 200
        usage = result.json()
        assert (usage["total_tokens"], usage["unpriced_tokens"]) == (1_088_402, 0)
        assert Decimal(usage["estimated_nok"]) == Decimal(expected)


@pytest.mark.parametrize(("scope", "expected_cost"), [
    ("global", Decimal("0.592")),
    ("data_zone", Decimal("0.7104")),
])
def test_gpt_63_dated_deployment_is_priced_in_account_reports(
    client, migrated_database, monkeypatch, scope, expected_cost,
):
    from app.main import app

    settings = app.state.settings
    monkeypatch.setattr(settings, "azure_token_prices_usd_per_million", {})
    monkeypatch.setattr(settings, "azure_token_billing_scope", scope)
    monkeypatch.setattr(settings, "usd_to_nok", Decimal(1))
    owner = UUID(client.get("/api/v1/auth/me").json()["id"])
    with Session(migrated_database) as session:
        provider = Provider(user_id=owner, type="azure_foundry", name="Azure", base_url="", credential_ref="")
        session.add(provider)
        session.flush()
        model = AIModel(
            provider_id=provider.id, display_name="GPT-6.3 Astra", deployment_name="gpt-6.3-astra-2026-12-29",
        )
        session.add(model)
        session.flush()
        session.add(UsageLog(
            user_id=owner, model_id=model.id, input_tokens=100_000, output_tokens=10_000, cached_tokens=80_000,
        ))
        session.commit()

    usage = client.get("/api/v1/auth/me/usage").json()
    assert (usage["total_tokens"], usage["unpriced_tokens"]) == (110_000, 0)
    assert Decimal(usage["estimated_nok"]) == expected_cost


@pytest.mark.parametrize(("deployment", "input_nok", "output_nok"), [
    ("gpt-6.1-terra", "1.7343", "4.92"),
    ("gpt-6-luna", "0.17466", "0.492"),
    ("gpt-6.2-luna", "0.17466", "0.492"),
])
def test_terra_and_luna_usage_prices(client, migrated_database, monkeypatch, deployment, input_nok, output_nok):
    from app.main import app

    settings = app.state.settings
    monkeypatch.setattr(settings, "azure_token_prices_usd_per_million", {})
    monkeypatch.setattr(settings, "usd_to_nok", Decimal("9.84"))
    owner = UUID(client.get("/api/v1/auth/me").json()["id"])
    with Session(migrated_database) as session:
        provider = Provider(user_id=owner, type="azure_foundry", name="Azure", base_url="", credential_ref="")
        session.add(provider)
        session.flush()
        model = AIModel(provider_id=provider.id, display_name=deployment, deployment_name=deployment)
        session.add(model)
        session.flush()
        model_id = model.id
        session.add(UsageLog(user_id=owner, model_id=model_id, input_tokens=200_000, cached_tokens=25_000))
        session.commit()

    result = client.get("/api/v1/auth/me/usage")
    assert result.status_code == 200
    usage = result.json()
    assert (usage["total_tokens"], usage["unpriced_tokens"]) == (200_000, 0)
    assert Decimal(usage["estimated_nok"]) == Decimal(input_nok)

    with Session(migrated_database) as session:
        session.add(UsageLog(user_id=owner, model_id=model_id, output_tokens=100_000))
        session.commit()

    result = client.get("/api/v1/auth/me/usage")
    assert result.status_code == 200
    usage = result.json()
    assert (usage["total_tokens"], usage["unpriced_tokens"]) == (300_000, 0)
    assert Decimal(usage["estimated_nok"]) == Decimal(input_nok) + Decimal(output_nok)


def test_switch_signed_in_accounts_and_sign_out_individually(client):
    auth = "/api/v1/auth"
    me = f"{auth}/me"
    admin = client.get(me).json()
    credentials = {"username": "second-account", "password": token_urlsafe(18)}
    created = client.post("/api/v1/admin/users", json=credentials | {
        "email": "second@example.test", "display_name": "Second Account",
    })
    assert created.status_code == 201
    account_id = created.json()["id"]
    assert client.post(f"{auth}/switch", json={"account_id": account_id}).status_code == 404

    login = client.post(f"{auth}/login", json=credentials)
    assert login.status_code == 200
    saved = [cookie for cookie in login.headers.get_list("set-cookie") if f"_account_{admin['id']}=" in cookie]
    assert len(saved) == 1 and "HttpOnly" in saved[0] and "Path=/api/v1/auth" in saved[0]
    assert client.get(me).json()["id"] == account_id
    assert client.get(f"{auth}/accounts").json() == [{"id": admin["id"], "username": admin["username"]}]
    assert client.get("/api/v1/admin/users").status_code == 403
    stale = client.patch(f"{me}/preferences", json={"theme": "dark"}, headers={"X-Account-ID": admin["id"]})
    assert stale.status_code == 409
    assert client.get(me).json()["theme"] == login.json()["theme"]

    assert client.post(f"{auth}/switch", json={"account_id": admin["id"]}).status_code == 204
    assert client.get(me).json()["id"] == admin["id"]
    assert client.get("/api/v1/admin/users").status_code == 200
    assert client.post(f"{auth}/switch", json={"account_id": account_id}).status_code == 204
    assert client.get(me).json()["id"] == account_id

    assert client.post(f"{auth}/logout").status_code == 204
    assert client.get(me).json()["id"] == admin["id"]
    assert client.get(f"{auth}/accounts").json() == []
    assert client.post(f"{auth}/switch", json={"account_id": account_id}).status_code == 404
    assert client.post(f"{auth}/login", json=credentials).status_code == 200
    assert client.post(f"{auth}/switch", json={"account_id": admin["id"]}).status_code == 204
    assert client.patch(f"/api/v1/admin/users/{account_id}", json={"is_active": False}).status_code == 204
    assert client.get(f"{auth}/accounts").json() == []
    assert client.post(f"{auth}/switch", json={"account_id": account_id}).status_code == 404
    assert client.post(f"{auth}/logout").status_code == 204
    assert client.get(me).status_code == 401


def test_admin_status_and_password_management_revokes_sessions(client):
    from app.main import app

    cookie_name = app.state.settings.auth_cookie_name
    admin_cookie = client.cookies.get(cookie_name)
    login = "/api/v1/auth/login"
    me = "/api/v1/auth/me"
    password = token_urlsafe(18)
    credentials = {"username": "managed-user", "password": password}
    response = client.post("/api/v1/admin/users", json=credentials | {
        "email": "managed@example.test", "display_name": "Managed",
    })
    assert response.status_code == 201
    url = f"/api/v1/admin/users/{response.json()['id']}"
    client.cookies.clear()
    assert client.post(login, json=credentials).status_code == 200
    original_cookie = client.cookies.get(cookie_name)
    assert client.patch(url, json={"is_active": False}).status_code == 403
    client.cookies.set(cookie_name, admin_cookie)
    assert client.patch(url, json={"is_active": False}).status_code == 204
    client.cookies.clear()
    assert client.post(login, json=credentials).status_code == 401
    client.cookies.set(cookie_name, admin_cookie)
    assert client.patch(url, json={"is_active": True}).status_code == 204
    client.cookies.set(cookie_name, original_cookie)
    assert client.get(me).status_code == 401
    client.cookies.set(cookie_name, admin_cookie)
    updated = credentials | {"password": token_urlsafe(18)}
    assert client.patch(url, json={"password": updated["password"]}).status_code == 204
    client.cookies.clear()
    assert client.post(login, json=credentials).status_code == 401
    assert client.post(login, json=updated).status_code == 200
