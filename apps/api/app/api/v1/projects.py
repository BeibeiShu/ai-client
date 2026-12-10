from hashlib import sha256
from logging import getLogger
from uuid import UUID
from zipfile import BadZipFile

import pymupdf
from docx.opc.exceptions import PackageNotFoundError
from fastapi import APIRouter, Request, UploadFile
from lxml.etree import XMLSyntaxError
from pydantic import BaseModel
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DBSession
from app.api.errors import APIError
from app.api.v1.files import upload_type
from app.db.models import Conversation, DocumentChunk, File, FileContent, Project
from app.providers.errors import ProviderError
from app.schemas.conversations import ConversationRead
from app.schemas.projects import (
    ProjectCreate,
    ProjectListItem,
    ProjectPage,
    ProjectRead,
    ProjectUpdate,
)
from app.services.documents import DocumentError
from app.services.extractor import extract_text
from app.services.rag import embed_texts, split_document
from app.services.storage import get_storage

logger = getLogger(__name__)
router = APIRouter(prefix="/projects")


class ProjectDetailResponse(ProjectRead):
    files: list["ProjectFileItem"]
    conversations: list[ConversationRead]


class ProjectFileItem(BaseModel):
    id: UUID
    filename: str
    mime_type: str
    size_bytes: int
    rag_status: str
    rag_chunk_count: int
    created_at: str

    model_config = {"from_attributes": True}


class ProjectFileUploadResponse(BaseModel):
    id: UUID
    filename: str
    mime_type: str
    size_bytes: int
    rag_status: str
    rag_chunk_count: int

    model_config = {"from_attributes": True}


async def _get_project_row(session: DBSession, user_id: UUID, project_id: UUID) -> Project:
    row = await session.scalar(
        select(Project).where(Project.id == project_id, Project.user_id == user_id)
    )
    if row is None:
        raise APIError(404, "not_found", "Project not found.")
    return row


@router.get("", response_model=ProjectPage)
async def list_projects(session: DBSession, user: CurrentUser) -> dict:
    conversation_counts = (
        select(
            Conversation.project_id,
            func.count(Conversation.id).label("cnt"),
        )
        .where(
            Conversation.user_id == user.id,
            Conversation.deleted_at.is_(None),
            Conversation.project_id.isnot(None),
        )
        .group_by(Conversation.project_id)
        .subquery()
    )
    file_counts = (
        select(
            File.project_id,
            func.count(File.id).label("cnt"),
        )
        .where(
            File.user_id == user.id,
            File.deleted_at.is_(None),
            File.project_id.isnot(None),
        )
        .group_by(File.project_id)
        .subquery()
    )

    rows = await session.execute(
        select(
            Project,
            func.coalesce(conversation_counts.c.cnt, 0).label("conversation_count"),
            func.coalesce(file_counts.c.cnt, 0).label("file_count"),
        )
        .outerjoin(conversation_counts, conversation_counts.c.project_id == Project.id)
        .outerjoin(file_counts, file_counts.c.project_id == Project.id)
        .where(Project.user_id == user.id)
        .order_by(Project.updated_at.desc())
    )
    items = [
        ProjectListItem(
            id=row.Project.id,
            user_id=row.Project.user_id,
            name=row.Project.name,
            description=row.Project.description,
            custom_instructions=row.Project.custom_instructions,
            created_at=row.Project.created_at,
            updated_at=row.Project.updated_at,
            conversation_count=row.conversation_count,
            file_count=row.file_count,
        )
        for row in rows
    ]
    return {"items": items}


@router.post("", response_model=ProjectRead, status_code=201)
async def create_project(
    body: ProjectCreate, request: Request, session: DBSession, user: CurrentUser,
) -> Project:
    row = Project(
        user_id=user.id,
        name=body.name,
        description=body.description,
        custom_instructions=body.custom_instructions,
    )
    session.add(row)
    await session.commit()
    request.app.state.sync_broadcaster.publish_project(user.id)
    await session.refresh(row)
    return row


@router.get("/{project_id}", response_model=ProjectDetailResponse)
async def get_project(
    project_id: UUID, session: DBSession, user: CurrentUser,
) -> dict:
    project = await _get_project_row(session, user.id, project_id)

    files = await session.scalars(
        select(File).where(
            File.project_id == project_id,
            File.user_id == user.id,
            File.deleted_at.is_(None),
        ).order_by(File.created_at.desc())
    )
    file_items = [
        ProjectFileItem(
            id=f.id,
            filename=f.original_name,
            mime_type=f.mime_type,
            size_bytes=f.size_bytes,
            rag_status=f.rag_status,
            rag_chunk_count=f.rag_chunk_count,
            created_at=f.created_at.isoformat(),
        )
        for f in files
    ]

    conversations = await session.scalars(
        select(Conversation).where(
            Conversation.project_id == project_id,
            Conversation.user_id == user.id,
            Conversation.deleted_at.is_(None),
        ).order_by(Conversation.updated_at.desc())
    )
    conversation_items = [ConversationRead.model_validate(c) for c in conversations]

    return {
        **ProjectRead.model_validate(project).model_dump(),
        "files": file_items,
        "conversations": conversation_items,
    }


@router.patch("/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: UUID, body: ProjectUpdate, request: Request,
    session: DBSession, user: CurrentUser,
) -> Project:
    row = await _get_project_row(session, user.id, project_id)
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(row, field, value)
    await session.commit()
    request.app.state.sync_broadcaster.publish_project(user.id)
    await session.refresh(row)
    return row


@router.delete("/{project_id}", status_code=204)
async def delete_project(
    project_id: UUID, request: Request, session: DBSession, user: CurrentUser,
) -> None:
    row = await _get_project_row(session, user.id, project_id)
    files = (await session.scalars(
        select(File).where(File.project_id == project_id, File.user_id == user.id)
    )).all()

    for f in files:
        await session.execute(
            sa_delete(FileContent).where(FileContent.file_id == f.id)
        )
    await session.delete(row)
    await session.commit()

    storage = get_storage()
    for f in files:
        try:
            await run_in_threadpool(storage.delete, f.storage_key)
        except Exception:  # noqa: BLE001
            logger.warning("Failed to delete physical file: %s", f.storage_key)

    request.app.state.sync_broadcaster.publish_project(user.id)


# --- Project file management ---

@router.post("/{project_id}/files", status_code=201)
async def upload_project_file(
    project_id: UUID,
    file: UploadFile,
    request: Request,
    session: DBSession,
    user: CurrentUser,
) -> ProjectFileUploadResponse:
    await _get_project_row(session, user.id, project_id)

    filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].replace("\x00", "")
    mime_type, limit = upload_type(
        filename, (file.content_type or "").split(";", 1)[0].strip().lower(),
    )
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise APIError(422, "file_too_large", "The file exceeds the upload size limit.")

    try:
        extracted = await run_in_threadpool(extract_text, data, mime_type)
    except (DocumentError, pymupdf.FileDataError, BadZipFile, PackageNotFoundError, XMLSyntaxError, KeyError, ValueError):
        raise APIError(422, "extraction_failed", "The document could not be read.") from None

    storage = get_storage()
    key = await run_in_threadpool(storage.save, data, filename)
    try:
        row = File(
            user_id=user.id,
            original_name=filename,
            mime_type=mime_type,
            size_bytes=len(data),
            sha256=sha256(data).hexdigest(),
            storage_key=key,
            project_id=project_id,
            extracted_text_status="complete" if extracted is not None else "skipped",
        )
        session.add(row)
        await session.flush()
        if extracted is not None:
            content_text, extractor_name, pages = extracted
            content_text = content_text.replace("\x00", "\ufffd")
            session.add(FileContent(
                file_id=row.id, text_content=content_text, extractor=extractor_name,
                char_count=len(content_text),
            ))
            settings = request.app.state.settings
            if (
                settings.azure_foundry_embedding_deployment
                and len(content_text) >= settings.rag_chunk_threshold_chars
            ):
                chunks = list(split_document(content_text, pages))
                if chunks:
                    try:
                        vectors = await embed_texts(settings, [chunk for _, chunk in chunks])
                    except ProviderError:
                        logger.warning("Document embedding failed for project file %s", row.id)
                        row.rag_status = "failed"
                    else:
                        session.add_all(
                            DocumentChunk(
                                attachment_id=row.id, user_id=user.id, chunk_index=index,
                                page_number=page, content=chunk, embedding=vector,
                            )
                            for index, ((page, chunk), vector) in enumerate(
                                zip(chunks, vectors, strict=True),
                            )
                        )
                        row.rag_status = "ready"
                        row.rag_chunk_count = len(chunks)
        await session.commit()
    except Exception:
        await run_in_threadpool(storage.delete, key)
        raise

    request.app.state.sync_broadcaster.publish_project(user.id)
    return ProjectFileUploadResponse(
        id=row.id,
        filename=filename,
        mime_type=mime_type,
        size_bytes=len(data),
        rag_status=row.rag_status,
        rag_chunk_count=row.rag_chunk_count,
    )


@router.delete("/{project_id}/files/{file_id}", status_code=204)
async def delete_project_file(
    project_id: UUID, file_id: UUID, request: Request,
    session: DBSession, user: CurrentUser,
) -> None:
    await _get_project_row(session, user.id, project_id)
    file_row = await session.scalar(
        select(File).where(
            File.id == file_id, File.project_id == project_id,
            File.user_id == user.id, File.deleted_at.is_(None),
        )
    )
    if file_row is None:
        raise APIError(404, "not_found", "Project file not found.")

    await session.execute(
        sa_delete(FileContent).where(FileContent.file_id == file_row.id)
    )
    await session.delete(file_row)
    await session.commit()

    storage = get_storage()
    try:
        await run_in_threadpool(storage.delete, file_row.storage_key)
    except Exception:  # noqa: BLE001
        logger.warning("Failed to delete physical file: %s", file_row.storage_key)

    request.app.state.sync_broadcaster.publish_project(user.id)
