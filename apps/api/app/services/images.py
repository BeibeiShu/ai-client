import asyncio
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, StringConstraints, model_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from app.db.models import File, MessagePart
from app.providers.azure_image import (
    ImageGenerationTimedOut,
    ImageRateLimited,
    generate_image,
)
from app.providers.types import ToolDefinition
from app.services.storage import StorageBackend
from app.services.sync import SyncBroadcaster


class ImageOptions(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    size: Literal["1024x1024", "1536x1024", "1024x1536"] = "1024x1024"
    quality: Literal["low", "medium", "high"] = "low"
    output_format: Literal["jpeg", "png"] = "jpeg"
    background: Literal["auto", "transparent"] = "auto"

    @model_validator(mode="after")
    def require_png_for_transparency(self) -> "ImageOptions":
        if self.background == "transparent":
            self.output_format = "png"
        return self

    def metadata(self) -> dict:
        extension = "jpg" if self.output_format == "jpeg" else "png"
        return self.model_dump(exclude={"prompt"}) | {
            "filename": f"generated-image.{extension}",
            "mime_type": f"image/{self.output_format}",
            "generated": True,
        }


IMAGE_TOOL = ToolDefinition(
    name="generate_image",
    description=(
        "Call this tool when the user asks to create an image. Write the prompt as an optimized "
        "English visual description. Default to low quality and JPEG. Use medium or high only "
        "when explicitly asked for high quality or detail. Use PNG for explicit PNG, lossless, "
        "or transparent background requests. For transparency, set background to transparent and describe it "
        "in the prompt. Image generation continues in the background after the turn."
    ),
    parameters=ImageOptions.model_json_schema(),
    strict=False,
)
RATE_LIMIT_MESSAGE = "当前 gpt-image-2 每分钟最多生成 2 张图片，请稍候重试。"
image_tasks: set[asyncio.Task[None]] = set()
image_requests: dict[UUID, asyncio.Task[bytes]] = {}


def image_configured(settings: Settings) -> bool:
    return bool(settings.azure_image_endpoint and settings.azure_image_api_key and settings.azure_image_deployment)


async def store_image(
    storage: StorageBackend, options: ImageOptions, user_id: UUID, data: bytes,
) -> File:
    metadata = options.metadata()
    key = await run_in_threadpool(storage.save, data, metadata["filename"])
    return File(
        user_id=user_id, original_name=metadata["filename"], mime_type=metadata["mime_type"],
        size_bytes=len(data), sha256=sha256(data).hexdigest(), storage_key=key,
        extracted_text_status="skipped",
    )


async def complete_image(
    sessions: async_sessionmaker[AsyncSession], settings: Settings,
    storage: StorageBackend, broadcaster: SyncBroadcaster,
    user_id: UUID, conversation_id: UUID, part_id: UUID, options: ImageOptions,
) -> None:
    upstream = asyncio.create_task(generate_image(settings, **options.model_dump()))
    image_requests[part_id] = upstream
    upstream.add_done_callback(lambda _: image_requests.pop(part_id, None))
    file = None
    failure = None
    try:
        async with asyncio.timeout(125):
            data = await upstream
        file = await store_image(storage, options, user_id, data)
        async with sessions.begin() as session:
            part = await session.get(MessagePart, part_id, with_for_update=True)
            saved = part is not None and part.data.get("status") == "generating"
            if saved:
                session.add(file)
                await session.flush()
                part.file_id = file.id
                part.data = part.data | {"status": "completed", "size_bytes": file.size_bytes}
        if not saved:
            await run_in_threadpool(storage.delete, file.storage_key)
            return
    except asyncio.CancelledError:
        return
    except ImageRateLimited:
        failure = "image_rate_limited"
    except (ImageGenerationTimedOut, TimeoutError):
        failure = "image_timed_out"
    except Exception:  # noqa: BLE001 -- Keep upstream and storage details out of message data.
        failure = "image_generation_failed"
    if failure:
        async with sessions.begin() as session:
            part = await session.get(MessagePart, part_id, with_for_update=True)
            if part is not None and part.data.get("status") == "generating":
                part.data = part.data | {"status": "failed", "error_code": failure}
        if file is not None:
            await run_in_threadpool(storage.delete, file.storage_key)
    broadcaster.publish("message_completed", conversation_id, user_id)
