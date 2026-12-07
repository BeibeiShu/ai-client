from typing import Annotated

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import APIError
from app.core.config import Settings
from app.db.models import User
from app.db.session import get_session

DBSession = Annotated[AsyncSession, Depends(get_session)]


def get_default_user_email() -> str:
    return Settings().default_user_email


async def get_current_user(
    session: DBSession, email: Annotated[str, Depends(get_default_user_email)]
) -> User:
    user = await session.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
    if user is None:
        raise APIError(500, "default_user_missing", "Run python -m scripts.seed_dev to set up the default user.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
