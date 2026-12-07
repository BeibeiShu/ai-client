import base64
import binascii
import json
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import or_, select, tuple_

from app.api.deps import CurrentUser, DBSession
from app.api.errors import APIError
from app.db.models import AIModel, Conversation, Message, MessagePart, Provider
from app.schemas.conversations import (
    ConversationCreate,
    ConversationPage,
    ConversationRead,
    ConversationUpdate,
)

router = APIRouter()


def _encode_cursor(conversation: Conversation) -> str:
    payload = json.dumps([
        conversation.is_pinned, conversation.updated_at.isoformat(), str(conversation.id)
    ])
    return base64.urlsafe_b64encode(payload.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[bool, datetime, UUID]:
    try:
        pinned, updated_at, identifier = json.loads(
            base64.b64decode(cursor, altchars=b"-_", validate=True)
        )
        if not isinstance(pinned, bool) or not isinstance(updated_at, str) or not isinstance(identifier, str):
            raise TypeError
        timestamp = datetime.fromisoformat(updated_at)
        if timestamp.tzinfo is None:
            raise ValueError
        return pinned, timestamp, UUID(identifier)
    except (ValueError, TypeError, binascii.Error):
        raise APIError(422, "invalid_cursor", "The conversation cursor is invalid.") from None


async def get_conversation_row(
    session: DBSession, user: CurrentUser, conversation_id: UUID, *, lock: bool = False
) -> Conversation:
    query = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user.id,
        Conversation.deleted_at.is_(None),
    )
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise APIError(404, "not_found", "Conversation not found.")
    return row


async def _validate_model(session: DBSession, user: CurrentUser, model_id: UUID | None) -> None:
    if model_id is None:
        return
    existing = await session.scalar(
        select(AIModel.id).join(Provider).where(
            AIModel.id == model_id, AIModel.is_enabled, Provider.is_enabled,
            Provider.user_id == user.id,
        )
    )
    if existing is None:
        raise APIError(422, "invalid_model", "The default model is unavailable.")


@router.post("/conversations", response_model=ConversationRead, status_code=201)
async def create_conversation(
    body: ConversationCreate, session: DBSession, user: CurrentUser
) -> Conversation:
    await _validate_model(session, user, body.default_model_id)
    row = Conversation(
        user_id=user.id,
        title=body.title if body.title is not None else "New conversation",
        title_source="manual" if body.title is not None else "auto",
        default_model_id=body.default_model_id,
        system_prompt=body.system_prompt,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


@router.get("/conversations", response_model=ConversationPage)
async def list_conversations(
    session: DBSession,
    user: CurrentUser,
    archived: bool = False,
    q: Annotated[str | None, Query(max_length=1000)] = None,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    ordering = (Conversation.is_pinned, Conversation.updated_at, Conversation.id)
    query = select(Conversation).where(
        Conversation.user_id == user.id,
        Conversation.deleted_at.is_(None),
        Conversation.is_archived == archived,
    )
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        matching_message = (
            select(MessagePart.id)
            .join(Message)
            .where(
                Message.conversation_id == Conversation.id,
                Message.deleted_at.is_(None),
                MessagePart.text_content.ilike(pattern, escape="\\"),
            )
            .exists()
        )
        query = query.where(or_(Conversation.title.ilike(pattern, escape="\\"), matching_message))
    if cursor is not None:
        query = query.where(tuple_(*ordering) < tuple_(*_decode_cursor(cursor)))
    rows = list(await session.scalars(query.order_by(*(column.desc() for column in ordering)).limit(limit + 1)))
    return {
        "items": rows[:limit],
        "next_cursor": _encode_cursor(rows[limit - 1]) if len(rows) > limit else None,
    }


@router.get("/conversations/{conversation_id}", response_model=ConversationRead)
async def get_conversation(conversation_id: UUID, session: DBSession, user: CurrentUser) -> Conversation:
    return await get_conversation_row(session, user, conversation_id)


@router.patch("/conversations/{conversation_id}", response_model=ConversationRead)
async def update_conversation(
    conversation_id: UUID, body: ConversationUpdate, session: DBSession, user: CurrentUser
) -> Conversation:
    row = await get_conversation_row(session, user, conversation_id, lock=True)
    changes = body.model_dump(exclude_unset=True)
    if "default_model_id" in changes:
        await _validate_model(session, user, body.default_model_id)
    if "title" in changes:
        row.title_source = "manual"
    for field, value in changes.items():
        setattr(row, field, value)
    await session.commit()
    await session.refresh(row)
    return row


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: UUID, session: DBSession, user: CurrentUser) -> None:
    row = await get_conversation_row(session, user, conversation_id, lock=True)
    row.deleted_at = datetime.now(UTC)
    await session.commit()
