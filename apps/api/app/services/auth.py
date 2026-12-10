import hashlib
import hmac
from secrets import token_hex
from time import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from app.db.models import User, uuid7

SESSION_SECONDS = 30 * 24 * 60 * 60


def _password_digest(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    salt, separator, digest = password_hash.partition(":")
    try:
        return bool(separator) and hmac.compare_digest(_password_digest(password, salt), digest)
    except (TypeError, ValueError):
        return False


def hash_password(password: str) -> str:
    salt = token_hex(16)
    return f"{salt}:{_password_digest(password, salt)}"


async def seed_admin(sessions, settings: Settings) -> None:
    async with sessions.begin() as session:
        if await session.scalar(select(User.id).where(User.role == "admin").limit(1)):
            return
        email = settings.default_user_email
        await session.execute(insert(User).values(
            id=uuid7(), email=email, display_name=settings.admin_username,
        ).on_conflict_do_nothing(index_elements=[User.email]))
        user = await session.scalar(select(User).where(User.email == email).with_for_update())
        user.username = settings.admin_username
        user.is_active = True
        user.role = "admin"
        if user.password_hash is None:
            user.password_hash = await run_in_threadpool(hash_password, settings.admin_password)


def _signature(payload: str, settings: Settings, user: User) -> str:
    key = settings.auth_secret_key.encode()
    data = f"{payload}:{user.username}:{user.password_hash}".encode()
    if user.session_version:
        data += f":{user.session_version}".encode()
    return hmac.digest(key, data, "sha256").hex()


def sign_session(user: User, settings: Settings) -> str:
    payload = f"{user.id}.{int(time()) + SESSION_SECONDS}"
    return f"{payload}.{_signature(payload, settings, user)}"


def session_user_id(token: str) -> UUID | None:
    try:
        identity, expires, signature = token.split(".")
        if len(signature) == 64 and signature.isascii() and int(expires) > time():
            return UUID(identity)
    except ValueError:
        pass
    return None


def verify_session(token: str, settings: Settings, user: User) -> bool:
    payload, signature = token.rsplit(".", 1)
    return hmac.compare_digest(signature, _signature(payload, settings, user))
