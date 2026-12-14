from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DBSession
from app.api.errors import APIError
from app.db.models import User
from app.services.auth import (
    SESSION_SECONDS,
    hash_password,
    session_user_id,
    sign_session,
    verify_password,
    verify_session,
)

router = APIRouter(prefix="/auth")
public_router = APIRouter(prefix="/auth")

Theme = Literal["light", "dark", "system"]
Role = Literal["admin", "user"]
NewPassword = Annotated[str, StringConstraints(min_length=8, max_length=1024)]


class LoginBody(BaseModel):
    username: str
    password: Annotated[str, StringConstraints(max_length=1024)]


class UserInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    email: str
    display_name: str
    role: Role
    default_system_prompt: str | None
    theme: Theme


class SignedInAccount(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str


class AccountSwitch(BaseModel):
    account_id: UUID


class UserPreferences(BaseModel):
    default_system_prompt: str | None = None
    theme: Theme = "system"


class AccountDetails(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^\S+$")]
    email: Annotated[str, StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$",
    )]
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class AccountUpdate(AccountDetails):
    password: NewPassword | None = None
    current_password: Annotated[str, StringConstraints(max_length=1024)] | None = None


_ACCOUNT_COOKIE_PATH = "/api/v1/auth"


def set_session_cookie(request: Request, response: Response, token: str, account_id: UUID | None = None) -> None:
    settings = request.app.state.settings
    name = settings.auth_cookie_name
    response.set_cookie(
        name if account_id is None else f"{name}_account_{account_id}", token, max_age=SESSION_SECONDS,
        httponly=True, samesite="lax", path="/" if account_id is None else _ACCOUNT_COOKIE_PATH,
        secure=settings.cookie_secure,
    )


def forget_session_cookie(request: Request, response: Response, account_id: UUID | None = None) -> None:
    settings = request.app.state.settings
    name = settings.auth_cookie_name
    response.delete_cookie(
        name if account_id is None else f"{name}_account_{account_id}",
        path="/" if account_id is None else _ACCOUNT_COOKIE_PATH, httponly=True, secure=settings.cookie_secure,
    )


def set_session(request: Request, response: Response, user: User) -> None:
    token = sign_session(user, request.app.state.settings)
    set_session_cookie(request, response, token)
    set_session_cookie(request, response, token, user.id)


async def saved_accounts(request: Request, session: DBSession) -> list[tuple[User, str]]:
    settings = request.app.state.settings
    prefix = f"{settings.auth_cookie_name}_account_"
    tokens = {}
    for name, token in request.cookies.items():
        if name.startswith(prefix):
            account_id = session_user_id(token)
            if account_id is not None and name == f"{prefix}{account_id}":
                tokens[account_id] = token
    if not tokens:
        return []
    users = await session.scalars(select(User).where(User.id.in_(tokens), User.is_active.is_(True)).order_by(User.username))
    return [(user, tokens[user.id]) for user in users if user.password_hash and verify_session(tokens[user.id], settings, user)]


async def commit_account(session: DBSession) -> None:
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise APIError(409, "account_conflict", "The username or email is already in use.") from None


@public_router.post("/login")
async def login(body: LoginBody, request: Request, response: Response, session: DBSession) -> UserInfo:
    user = await session.scalar(select(User).where(
        User.username == body.username,
        User.is_active.is_(True),
    ))
    if user is None or not await run_in_threadpool(verify_password, body.password, user.password_hash):
        raise APIError(401, "invalid_credentials", "Invalid username or password.")
    settings = request.app.state.settings
    previous_token = request.cookies.get(settings.auth_cookie_name, "")
    previous_id = session_user_id(previous_token)
    if previous_id is not None and previous_id != user.id:
        previous = await session.get(User, previous_id)
        if previous and previous.is_active and previous.password_hash and verify_session(previous_token, settings, previous):
            set_session_cookie(request, response, previous_token, previous_id)
    set_session(request, response, user)
    return UserInfo.model_validate(user)


@router.get("/accounts")
async def list_signed_in_accounts(
    request: Request, response: Response, session: DBSession, user: CurrentUser,
) -> list[SignedInAccount]:
    response.headers["Cache-Control"] = "no-store"
    return [
        SignedInAccount.model_validate(account)
        for account, _ in await saved_accounts(request, session)
        if account.id != user.id
    ]


@router.post("/switch", status_code=204)
async def switch_account(body: AccountSwitch, request: Request, response: Response, session: DBSession, user: CurrentUser) -> None:
    if body.account_id == user.id:
        return
    for account, token in await saved_accounts(request, session):
        if account.id == body.account_id:
            set_session_cookie(request, response, token)
            return
    raise APIError(404, "account_session_unavailable", "This account is no longer signed in.")


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, session: DBSession, user: CurrentUser) -> None:
    forget_session_cookie(request, response, user.id)
    for account, token in await saved_accounts(request, session):
        if account.id != user.id:
            set_session_cookie(request, response, token)
            return
    forget_session_cookie(request, response)


@router.get("/me")
async def me(user: CurrentUser) -> UserInfo:
    return UserInfo.model_validate(user)


@router.put("/me")
async def update_account(
    body: AccountUpdate, request: Request, response: Response, user: CurrentUser, session: DBSession,
) -> UserInfo:
    user = await session.get(User, user.id, with_for_update=True, populate_existing=True)
    settings = request.app.state.settings
    token = request.cookies.get(settings.auth_cookie_name, "")
    if not user.is_active or not verify_session(token, settings, user):
        raise APIError(401, "unauthorized", "Authentication required.")
    if body.password is not None:
        if not await run_in_threadpool(verify_password, body.current_password or "", user.password_hash):
            raise APIError(422, "invalid_current_password", "The current password is incorrect.")
        user.password_hash = await run_in_threadpool(hash_password, body.password)
    user.username = body.username
    user.email = body.email
    user.display_name = body.display_name
    await commit_account(session)
    set_session(request, response, user)
    return UserInfo.model_validate(user)


@router.patch("/me/preferences")
async def update_preferences(
    body: UserPreferences, request: Request, user: CurrentUser, session: DBSession,
) -> UserInfo:
    if "default_system_prompt" in body.model_fields_set:
        prompt = body.default_system_prompt
        user.default_system_prompt = prompt if prompt and prompt.strip() else None
    update_theme = "theme" in body.model_fields_set
    if update_theme:
        user.theme = body.theme
        # Persist explicit writes even if the value matches the authentication snapshot.
        flag_modified(user, "theme")
    await session.commit()
    if update_theme:
        request.app.state.sync_broadcaster.publish_theme(user.id, body.theme)
    return UserInfo.model_validate(user)
