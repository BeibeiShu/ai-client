from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import APIError
from app.db.models import User
from app.db.session import get_session
from app.services.auth import session_user_id, verify_session

DBSession = Annotated[AsyncSession, Depends(get_session, scope="function")]


async def get_current_user(request: Request, session: DBSession) -> User:
    settings = request.app.state.settings
    token = request.cookies.get(settings.auth_cookie_name, "")
    user_id = session_user_id(token)
    if user_id is not None:
        user = await session.scalar(select(User).where(
            User.id == user_id,
            User.is_active.is_(True),
        ))
        if user is not None and user.password_hash and verify_session(token, settings, user):
            return user
    raise APIError(401, "unauthorized", "Authentication required.")


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    if user.role != "admin":
        raise APIError(403, "forbidden", "Administrator access required.")
    return user


AdminUser = Annotated[User, Depends(require_admin)]
