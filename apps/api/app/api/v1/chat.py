from time import monotonic
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api.deps import CurrentUser
from app.db.session import session_factory
from app.services.chat import ChatBody, ChatStreamResponse
from app.services.storage import StorageBackend, get_storage

router = APIRouter()


@router.post("/conversations/{conversation_id}/chat", response_class=ChatStreamResponse, status_code=200)
async def chat(
    conversation_id: UUID, body: ChatBody, request: Request,
    storage: Annotated[StorageBackend, Depends(get_storage)],
    user: CurrentUser,
) -> ChatStreamResponse:
    started = monotonic()
    return ChatStreamResponse(
        session_factory(), request.app.state.provider_registry, user.id, conversation_id, body,
        request.app.state.sync_broadcaster, storage, request.app.state.settings, started=started,
    )


class ChatStreamBody(ChatBody):
    conversation_id: UUID


@router.post("/chat/stream", response_class=ChatStreamResponse, status_code=200)
async def chat_stream(
    body: ChatStreamBody, request: Request,
    storage: Annotated[StorageBackend, Depends(get_storage)],
    user: CurrentUser,
) -> ChatStreamResponse:
    return await chat(body.conversation_id, body, request, storage, user)
