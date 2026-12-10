import asyncio
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DBSession
from app.api.errors import APIError
from app.api.v1.conversations import (
    _conversation_detail,
    _validate_project,
    get_conversation_row,
)
from app.api.v1.files import FileStorage
from app.db.models import Conversation, Message, MessagePart
from app.providers.azure_image import (
    ImageGenerationFailed,
    ImageRateLimited,
)
from app.providers.azure_image import (
    generate_image as request_image,
)
from app.schemas.conversations import ConversationDetail
from app.services.images import (
    RATE_LIMIT_MESSAGE,
    ImageOptions,
    image_configured,
    image_requests,
    store_image,
)

router = APIRouter(prefix="/images")


class ImageGenerate(ImageOptions):
    conversation_id: UUID | None = None
    project_id: UUID | None = None


@router.post("/tasks/{task_id}/cancel")
async def cancel_image(task_id: UUID, request: Request, session: DBSession, user: CurrentUser) -> dict[str, str]:
    row = (await session.execute(
        select(MessagePart, Conversation.id)
        .join(Message, Message.id == MessagePart.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            MessagePart.id == task_id, MessagePart.type == "image", Conversation.user_id == user.id,
            Message.deleted_at.is_(None), Conversation.deleted_at.is_(None),
        )
        .with_for_update(of=MessagePart)
    )).one_or_none()
    if row is None or not row[0].data or not row[0].data.get("generated"):
        raise APIError(404, "image_task_not_found", "Image task not found.")
    part, conversation_id = row
    status = part.data["status"]
    if status != "generating":
        return {"status": status}
    task = image_requests.get(task_id)
    if task is None or task.done():
        raise APIError(409, "image_task_unavailable", "The image request is no longer in flight.")
    part.data = part.data | {"status": "cancelled"}
    user_id = user.id
    await session.commit()
    task.cancel()
    request.app.state.sync_broadcaster.publish("message_completed", conversation_id, user_id)
    return {"status": "cancelled"}


async def wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


@router.post("/generate", status_code=201)
async def generate_image(
    body: ImageGenerate, request: Request, session: DBSession, user: CurrentUser, storage: FileStorage,
) -> ConversationDetail:
    settings = request.app.state.settings
    if not image_configured(settings):
        raise APIError(
            503, "image_generation_unconfigured",
            "Set AZURE_IMAGE_ENDPOINT, AZURE_IMAGE_API_KEY, and AZURE_IMAGE_DEPLOYMENT to generate images.",
        )
    user_id = user.id
    created = body.conversation_id is None
    if created:
        await _validate_project(session, user, body.project_id)
    else:
        await get_conversation_row(session, user_id, body.conversation_id)
    # Release the read transaction while the upstream request is running.
    await session.rollback()

    options = ImageOptions.model_validate(body.model_dump())
    upstream = asyncio.create_task(request_image(settings, **options.model_dump()))
    disconnect = asyncio.create_task(wait_for_disconnect(request))
    try:
        finished, _ = await asyncio.wait({upstream, disconnect}, return_when=asyncio.FIRST_COMPLETED)
        if disconnect in finished:
            raise APIError(499, "image_cancelled", "Image generation was cancelled.")
        data = upstream.result()
    except ImageRateLimited:
        raise APIError(
            429, "image_rate_limited", RATE_LIMIT_MESSAGE,
        ) from None
    except ImageGenerationFailed:
        raise APIError(502, "image_generation_failed", "The image provider could not generate an image.") from None
    finally:
        upstream.cancel()
        disconnect.cancel()
        await asyncio.gather(upstream, disconnect, return_exceptions=True)

    title = " ".join(body.prompt[:50].splitlines())
    if created:
        conversation = Conversation(user_id=user_id, title=title, project_id=body.project_id)
        session.add(conversation)
        await session.flush()
    else:
        conversation = await get_conversation_row(session, user_id, body.conversation_id, lock=True)
    parent_id = conversation.active_leaf_message_id
    if parent_id is None and not created:
        parent_id = await session.scalar(
            select(Message.id).where(Message.conversation_id == conversation.id, Message.deleted_at.is_(None))
            .order_by(Message.created_at.desc(), Message.id.desc()).limit(1)
        )
    renamed = not created and parent_id is None and conversation.title_source == "auto" and (
        conversation.title in ("", "New conversation")
    )
    if renamed:
        conversation.title = title

    file = await store_image(storage, options, user_id, data)
    try:
        prompt = Message(conversation_id=conversation.id, parent_id=parent_id, role="user", status="complete")
        session.add_all([file, prompt])
        await session.flush()
        assistant = Message(
            conversation_id=conversation.id, parent_id=prompt.id, role="assistant",
            status="complete", model_name=settings.azure_image_deployment,
        )
        session.add(assistant)
        await session.flush()
        session.add_all([
            MessagePart(message_id=prompt.id, position=0, type="text", text_content=body.prompt),
            MessagePart(
                message_id=assistant.id, position=0, type="image", file_id=file.id,
                data=options.metadata() | {"size_bytes": file.size_bytes, "status": "completed"},
            ),
        ])
        conversation.active_leaf_message_id = assistant.id
        conversation.updated_at = datetime.now(UTC)
        await session.flush()
        detail = await _conversation_detail(session, conversation, settings)
        await session.commit()
    except BaseException:
        await run_in_threadpool(storage.delete, file.storage_key)
        raise

    broadcaster = request.app.state.sync_broadcaster
    if created:
        broadcaster.publish("conversation_created", detail.id, user_id)
        if detail.project_id is not None:
            broadcaster.publish_project(user_id)
    if renamed:
        broadcaster.publish("conversation_renamed", detail.id, user_id)
    broadcaster.publish("message_completed", detail.id, user_id)
    return detail
