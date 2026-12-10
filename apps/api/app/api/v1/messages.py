from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DBSession
from app.api.errors import APIError
from app.api.v1.conversations import get_conversation_row
from app.core.config import Settings
from app.db.models import (
    AIModel,
    Conversation,
    Message,
    MessagePart,
    Provider,
    UsageLog,
)
from app.providers.azure_pricing import estimate_azure_chat_cost
from app.schemas.messages import MessagePartRead, MessageRead

router = APIRouter()


async def walk_branch(
    session: AsyncSession, conversation_id: UUID, leaf: UUID | None
) -> list[Message]:
    if leaf is None:
        return []

    ancestors = (
        select(Message.id, Message.parent_id)
        .where(Message.id == leaf, Message.conversation_id == conversation_id)
        .cte(recursive=True)
    )
    # UNION deduplicates revisited rows, so a cycle cannot loop in PostgreSQL.
    ancestors = ancestors.union(
        select(Message.id, Message.parent_id)
        .join(ancestors, Message.id == ancestors.c.parent_id)
        .where(Message.conversation_id == conversation_id)
    )
    rows = await session.scalars(select(Message).join(ancestors, Message.id == ancestors.c.id))
    by_id = {row.id: row for row in rows}
    branch = []
    while leaf in by_id:
        row = by_id.pop(leaf)
        if row.deleted_at is None:
            branch.append(row)
        leaf = row.parent_id
    return branch[::-1]


@router.get("/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: UUID, request: Request, session: DBSession, user: CurrentUser
) -> list[MessageRead]:
    conversation = await get_conversation_row(session, user.id, conversation_id)
    return await read_branch_messages(session, conversation, request.app.state.settings)


async def read_branch_messages(
    session: AsyncSession, conversation: Conversation, settings: Settings,
) -> list[MessageRead]:
    messages = list(await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.deleted_at.is_(None))
        .order_by(Message.created_at, Message.id)
    ))
    branch = messages
    if conversation.active_leaf_message_id is not None:
        branch = await walk_branch(session, conversation.id, conversation.active_leaf_message_id)
    if not branch:
        return []

    siblings = defaultdict(list)
    sibling_indexes = {}
    for message in messages:
        group = siblings[message.parent_id]
        group.append(message.id)
        sibling_indexes[message.id] = len(group)

    parts_by_message = defaultdict(list)
    parts = await session.scalars(
        select(MessagePart)
        .where(MessagePart.message_id.in_([row.id for row in branch]))
        .order_by(MessagePart.position, MessagePart.id)
    )
    for part in parts:
        parts_by_message[part.message_id].append(MessagePartRead.model_validate(part))
    usage_rows = await session.execute(
        select(UsageLog, AIModel.deployment_name, Provider.type)
        .outerjoin(AIModel, AIModel.id == UsageLog.model_id)
        .outerjoin(Provider, Provider.id == AIModel.provider_id)
        .where(UsageLog.message_id.in_([row.id for row in branch]), UsageLog.user_id == conversation.user_id)
    )
    tokens: defaultdict[UUID, int] = defaultdict(int)
    costs: defaultdict[UUID, Decimal] = defaultdict(Decimal)
    input_tokens: defaultdict[UUID, int] = defaultdict(int)
    cached_tokens: defaultdict[UUID, int] = defaultdict(int)
    input_costs: defaultdict[UUID, Decimal] = defaultdict(Decimal)
    user_messages = {message.id for message in branch if message.role == "user"}
    prompt_by_response = {
        message.id: message.parent_id for message in branch
        if message.role == "assistant" and message.parent_id in user_messages
    }
    for usage, deployment, provider_type in usage_rows:
        tokens[usage.message_id] += usage.input_tokens + usage.output_tokens
        cost = usage.cost_estimate
        if cost is None and provider_type == "azure_foundry":
            cost = estimate_azure_chat_cost(
                settings, deployment, usage.input_tokens, usage.output_tokens, usage.cached_tokens,
            )
        if cost is not None:
            costs[usage.message_id] += cost
        prompt = prompt_by_response.get(usage.message_id)
        if prompt is not None:
            input_tokens[prompt] += usage.input_tokens
            cached_tokens[prompt] += min(usage.input_tokens, usage.cached_tokens)
            input_cost = usage.input_cost_estimate
            if input_cost is None and provider_type == "azure_foundry":
                input_cost = estimate_azure_chat_cost(settings, deployment, usage.input_tokens, 0, usage.cached_tokens)
            if input_cost is not None:
                input_costs[prompt] += input_cost
    return [
        MessageRead(
            id=row.id,
            conversation_id=row.conversation_id,
            parent_id=row.parent_id,
            sibling_ids=siblings[row.parent_id],
            sibling_index=sibling_indexes[row.id],
            sibling_count=len(siblings[row.parent_id]),
            role=row.role,
            status=row.status,
            model_id=row.model_id,
            model_name=row.model_name,
            reasoning_effort=row.reasoning_effort,
            finish_reason=row.finish_reason,
            total_tokens=tokens.get(row.id) or None,
            estimated_nok=costs.get(row.id),
            input_tokens=input_tokens.get(row.id),
            cached_input_tokens=cached_tokens.get(row.id),
            estimated_input_nok=input_costs.get(row.id),
            citations=row.citations,
            created_at=row.created_at,
            updated_at=row.updated_at,
            parts=parts_by_message[row.id],
        )
        for row in branch
    ]


@router.delete("/messages/{message_id}", status_code=204)
async def delete_message(message_id: UUID, session: DBSession, user: CurrentUser) -> None:
    conversation_id = await session.scalar(
        select(Message.conversation_id)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(
            Message.id == message_id,
            Message.deleted_at.is_(None),
            Conversation.deleted_at.is_(None),
            Conversation.user_id == user.id,
        )
    )
    if conversation_id is None:
        raise APIError(404, "not_found", "Message not found.")
    conversation = await get_conversation_row(session, user.id, conversation_id, lock=True)
    message = await session.scalar(select(Message).where(
        Message.id == message_id, Message.deleted_at.is_(None)
    ))
    if message is None:
        raise APIError(404, "not_found", "Message not found.")
    branch = await walk_branch(session, conversation.id, conversation.active_leaf_message_id)
    if message in branch:
        conversation.active_leaf_message_id = message.parent_id
    message.deleted_at = datetime.now(UTC)
    await session.commit()
