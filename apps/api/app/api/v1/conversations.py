import base64
import binascii
import json
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DBSession
from app.api.errors import APIError
from app.api.v1.models import available_provider
from app.core.config import Settings
from app.db.models import AIModel, Conversation, Message, MessagePart, Project, Provider
from app.schemas.conversations import (
    BranchSelection,
    ConversationCreate,
    ConversationDetail,
    ConversationPage,
    ConversationRead,
    ConversationSearchItem,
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
    session: AsyncSession, user_id: UUID, conversation_id: UUID, *, lock: bool = False
) -> Conversation:
    query = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user_id,
        Conversation.deleted_at.is_(None),
    )
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise APIError(404, "not_found", "Conversation not found.")
    return row



async def _validate_project(session: DBSession, user: CurrentUser, project_id: UUID | None) -> None:
    if project_id is None:
        return
    existing = await session.scalar(
        select(Project.id).where(Project.id == project_id, Project.user_id == user.id)
    )
    if existing is None:
        raise APIError(422, "invalid_project", "The project is unavailable.")


async def _validate_model(session: DBSession, user: CurrentUser, model_id: UUID | None) -> None:
    if model_id is None:
        return
    existing = await session.scalar(
        select(AIModel.id).join(Provider).where(
            AIModel.id == model_id, AIModel.is_enabled, Provider.is_enabled,
            available_provider(user.id),
        )
    )
    if existing is None:
        raise APIError(422, "invalid_model", "The default model is unavailable.")


@router.post("/conversations", response_model=ConversationRead, status_code=201)
async def create_conversation(
    body: ConversationCreate, request: Request, session: DBSession, user: CurrentUser
) -> Conversation:
    await _validate_model(session, user, body.default_model_id)
    await _validate_project(session, user, body.project_id)
    row = Conversation(
        user_id=user.id,
        title=body.title if body.title is not None else "New conversation",
        title_source="manual" if body.title is not None else "auto",
        default_model_id=body.default_model_id,
        system_prompt=body.system_prompt,
        project_id=body.project_id,
    )
    session.add(row)
    await session.commit()
    request.app.state.sync_broadcaster.publish("conversation_created", row.id, user.id)
    if row.project_id is not None:
        request.app.state.sync_broadcaster.publish_project(user.id)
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


@router.get("/conversations/search")
async def search_conversations(
    session: DBSession,
    user: CurrentUser,
    q: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[ConversationSearchItem]:
    q = q.strip()
    if not q:
        raise APIError(422, "invalid_query", "Search text is required.")

    pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    owned = (
        select(Conversation.id, Conversation.title, Conversation.updated_at)
        .where(Conversation.user_id == user.id, Conversation.deleted_at.is_(None))
        .subquery()
    )
    matches = (
        select(
            Message.conversation_id,
            Message.id,
            Message.role,
            Message.updated_at,
            MessagePart.text_content,
        )
        .join(MessagePart, MessagePart.message_id == Message.id)
        .join(owned, owned.c.id == Message.conversation_id)
        .where(Message.deleted_at.is_(None), MessagePart.text_content.ilike(pattern, escape="\\"))
        .distinct(Message.conversation_id)
        .order_by(
            Message.conversation_id, Message.updated_at.desc(), Message.id.desc(),
            MessagePart.position, MessagePart.id,
        )
        .cte()
    )
    candidates = select(owned.c.id).where(
        owned.c.title.ilike(pattern, escape="\\")
    ).union(select(matches.c.conversation_id)).subquery()
    updated_at = func.greatest(owned.c.updated_at, matches.c.updated_at)
    content = func.coalesce(matches.c.text_content, owned.c.title)
    width = max(80, len(q))
    position = func.strpos(func.lower(content), func.lower(q))
    start = func.greatest(
        1,
        func.least(
            position - (width - len(q)) // 2,
            func.char_length(content) - width + 1,
        ),
    )
    rows = await session.execute(
        select(
            owned.c.id.label("conversation_id"),
            owned.c.title,
            matches.c.id.label("matched_message_id"),
            matches.c.role.label("matched_role"),
            func.substr(content, start, width).label("snippet"),
            updated_at.label("updated_at"),
        )
        .join(candidates, candidates.c.id == owned.c.id)
        .outerjoin(matches, matches.c.conversation_id == owned.c.id)
        .order_by(updated_at.desc(), owned.c.id.desc())
        .limit(limit)
    )
    return [ConversationSearchItem.model_validate(row) for row in rows.mappings()]


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: UUID, request: Request, session: DBSession, user: CurrentUser
) -> ConversationDetail:
    row = await get_conversation_row(session, user.id, conversation_id)
    return await _conversation_detail(session, row, request.app.state.settings)


async def _conversation_detail(session: AsyncSession, row: Conversation, settings: Settings) -> ConversationDetail:
    from app.api.v1.messages import read_branch_messages

    return ConversationDetail(
        **ConversationRead.model_validate(row).model_dump(),
        messages=await read_branch_messages(session, row, settings),
    )


@router.post("/conversations/{conversation_id}/select-branch")
async def select_branch(
    conversation_id: UUID, body: BranchSelection, request: Request,
    session: DBSession, user: CurrentUser,
) -> ConversationDetail:
    row = await get_conversation_row(session, user.id, conversation_id, lock=True)
    messages = await session.execute(
        select(Message.id, Message.parent_id)
        .where(Message.conversation_id == row.id, Message.deleted_at.is_(None))
        .order_by(Message.created_at, Message.id)
    )
    message_ids = set()
    latest_children = {}
    for message_id, parent_id in messages:
        message_ids.add(message_id)
        latest_children[parent_id] = message_id

    leaf = body.message_id
    if leaf not in message_ids:
        raise APIError(404, "not_found", "Message not found.")
    visited = set()
    while leaf in latest_children:
        if leaf in visited:
            raise APIError(409, "invalid_branch", "Message ancestry contains a cycle.")
        visited.add(leaf)
        leaf = latest_children[leaf]

    row.active_leaf_message_id = leaf
    await session.commit()
    request.app.state.sync_broadcaster.publish("conversation_updated", conversation_id, user.id)
    await session.refresh(row)
    return await _conversation_detail(session, row, request.app.state.settings)


@router.patch("/conversations/{conversation_id}", response_model=ConversationRead)
async def update_conversation(
    conversation_id: UUID, body: ConversationUpdate, request: Request,
    session: DBSession, user: CurrentUser
) -> Conversation:
    row = await get_conversation_row(session, user.id, conversation_id, lock=True)
    changes = body.model_dump(exclude_unset=True)
    if "default_model_id" in changes:
        await _validate_model(session, user, body.default_model_id)
    project_changed = "project_id" in changes and changes["project_id"] != row.project_id
    if "project_id" in changes:
        await _validate_project(session, user, body.project_id)
    prompt_changed = "system_prompt" in changes and changes["system_prompt"] != row.system_prompt
    renamed = "title" in changes and changes["title"] != row.title
    if "title" in changes:
        row.title_source = "manual"
    for field, value in changes.items():
        setattr(row, field, value)
    await session.commit()
    if renamed:
        request.app.state.sync_broadcaster.publish("conversation_renamed", conversation_id, user.id)
    if renamed or prompt_changed or project_changed:
        request.app.state.sync_broadcaster.publish("conversation_updated", conversation_id, user.id)
    if project_changed:
        request.app.state.sync_broadcaster.publish_project(user.id)
    await session.refresh(row)
    return row


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: UUID, request: Request, session: DBSession, user: CurrentUser,
) -> None:
    row = await get_conversation_row(session, user.id, conversation_id, lock=True)
    project_id = row.project_id
    row.deleted_at = datetime.now(UTC)
    await session.commit()
    request.app.state.sync_broadcaster.publish("conversation_deleted", conversation_id, user.id)
    if project_id is not None:
        request.app.state.sync_broadcaster.publish_project(user.id)
