import csv
import json
from base64 import b64encode
from datetime import datetime
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
from io import StringIO
from itertools import islice
from logging import getLogger
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID
from zipfile import BadZipFile

import pymupdf
from docx.opc.exceptions import PackageNotFoundError
from fastapi import APIRouter, Depends, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from lxml.etree import XMLSyntaxError
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import false, insert, select, update
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DBSession
from app.api.errors import APIError
from app.core.config import Settings
from app.db.models import ArchiveEntry, DocumentChunk, File, FileContent
from app.providers.errors import ProviderError
from app.services.archives import (
    MAX_PATH_LENGTH,
    ZIP_MIME,
    ZIP_MIMES,
    UnsafeArchive,
    iter_members,
)
from app.services.document_worker import HTML_STYLE, html_stylesheet
from app.services.documents import (
    OFFICE_MIMES,
    TEXT_FORMATS,
    DocumentError,
    OfficePreviewUnavailable,
    available_file,
    office_preview,
    run_document,
)
from app.services.extractor import extract_text
from app.services.rag import embed_texts, split_document
from app.services.storage import StorageBackend, get_storage

logger = getLogger(__name__)
router = APIRouter(prefix="/files")
FileStorage = Annotated[StorageBackend, Depends(get_storage)]
IMAGE_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif",
}
TEXT_EXTENSIONS = {"." + name for name in TEXT_FORMATS}
PRIVATE_RESPONSE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
MAX_ENTRY_PREVIEW_CHARS = 250_000


class FileMetadata(BaseModel):
    id: UUID
    filename: str
    mime_type: str
    size_bytes: int
    kind: Literal["image", "document", "archive"]
    created_at: datetime
    rag_status: str
    rag_chunk_count: int


def upload_type(filename: str, mime_type: str) -> tuple[str, int]:
    extension = PurePosixPath(filename).suffix.lower()
    expected = IMAGE_TYPES.get(extension)
    if expected and mime_type == expected:
        return expected, 10 * 1024**2
    expected = OFFICE_MIMES.get(extension[1:])
    if expected and mime_type == expected:
        return expected, 20 * 1024**2
    if extension in TEXT_EXTENSIONS and (
        mime_type.startswith("text/") or mime_type in {
            "application/json", "application/javascript", "application/xml",
            "application/typescript", "application/yaml", "application/x-yaml",
            "application/x-sh",
        }
    ):
        return mime_type, 20 * 1024**2
    raise APIError(422, "unsupported_file_type", "The file type is unsupported.")


@router.post("", status_code=201)
async def upload_file(
    file: UploadFile, request: Request, session: DBSession, user: CurrentUser, storage: FileStorage,
) -> FileMetadata:
    filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].replace("\x00", "")
    supplied_mime = (file.content_type or "").split(";", 1)[0].strip().lower()
    settings = request.app.state.settings
    if PurePosixPath(filename).suffix.lower() == ".zip" and supplied_mime in ZIP_MIMES:
        mime_type, limit = ZIP_MIME, settings.zip_max_upload_bytes
    else:
        mime_type, limit = upload_type(filename, supplied_mime)
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise APIError(422, "file_too_large", "The file exceeds the upload size limit.")
    if mime_type == ZIP_MIME:
        try:
            return await upload_archive(data, filename, settings, session, user, storage)
        except UnsafeArchive as error:
            raise APIError(422, "unsafe_archive", str(error)) from None
        except (BadZipFile, UnicodeError):
            raise APIError(422, "invalid_archive", "The ZIP archive could not be read.") from None
    try:
        extracted = await run_in_threadpool(extract_text, data, mime_type)
    except (DocumentError, pymupdf.FileDataError, BadZipFile, PackageNotFoundError, XMLSyntaxError, KeyError, ValueError):
        raise APIError(422, "extraction_failed", "The document could not be read.") from None

    key = await run_in_threadpool(storage.save, data, filename)
    try:
        row = File(
            user_id=user.id, original_name=filename, mime_type=mime_type,
            size_bytes=len(data), sha256=sha256(data).hexdigest(), storage_key=key,
            extracted_text_status="complete" if extracted is not None else "skipped",
        )
        session.add(row)
        await session.flush()
        if extracted is not None:
            content, extractor, pages = extracted
            content = content.replace("\x00", "\ufffd")
            session.add(FileContent(
                file_id=row.id, text_content=content, extractor=extractor, char_count=len(content),
            ))
            if (
                settings.azure_foundry_embedding_deployment
                and len(content) >= settings.rag_chunk_threshold_chars
            ):
                chunks = list(split_document(content, pages))
                if chunks:
                    try:
                        vectors = await embed_texts(settings, [chunk for _, chunk in chunks])
                    except ProviderError:
                        logger.warning("Document embedding failed for attachment %s", row.id)
                        row.rag_status = "failed"
                    else:
                        session.add_all(
                            DocumentChunk(
                                attachment_id=row.id, user_id=user.id, chunk_index=index,
                                page_number=page, content=chunk, embedding=vector,
                            )
                            for index, ((page, chunk), vector) in enumerate(zip(chunks, vectors, strict=True))
                        )
                        row.rag_status = "ready"
                        row.rag_chunk_count = len(chunks)
        metadata = FileMetadata(
            id=row.id, filename=filename, mime_type=mime_type, size_bytes=len(data),
            kind="image" if mime_type.startswith("image/") else "document", created_at=row.created_at,
            rag_status=row.rag_status, rag_chunk_count=row.rag_chunk_count,
        )
        await session.commit()
    except Exception:
        await run_in_threadpool(storage.delete, key)
        raise
    return metadata


async def upload_archive(
    data: bytes, filename: str, settings: Settings, session: DBSession, user: CurrentUser, storage: FileStorage,
) -> FileMetadata:
    members = iter_members(data, settings)
    key = None
    try:
        batch = await run_in_threadpool(lambda: list(islice(members, 8)))
        key = await run_in_threadpool(storage.save, data, filename)
        row = File(
            user_id=user.id, original_name=filename, mime_type=ZIP_MIME,
            size_bytes=len(data), sha256=sha256(data).hexdigest(), storage_key=key,
            extracted_text_status="complete", archive_ignored_count=0,
        )
        session.add(row)
        await session.flush()
        while batch:
            accepted = [
                {"file_id": row.id, "path": member.path, "size_bytes": member.size_bytes, "text_content": member.text}
                for member in batch if member is not None
            ]
            row.archive_ignored_count += len(batch) - len(accepted)
            if accepted:
                await session.execute(insert(ArchiveEntry), accepted)
            batch = await run_in_threadpool(lambda: list(islice(members, 8)))
        await session.commit()
    except Exception:
        if key is not None:
            await run_in_threadpool(storage.delete, key)
        raise
    finally:
        members.close()
    return FileMetadata(
        id=row.id, filename=filename, mime_type=ZIP_MIME, size_bytes=len(data), kind="archive",
        created_at=row.created_at, rag_status=row.rag_status, rag_chunk_count=row.rag_chunk_count,
    )


@router.get("/{file_id}/content")
async def file_content(
    file_id: UUID, session: DBSession, user: CurrentUser, storage: FileStorage, download: bool = False,
) -> Response:
    row = await session.scalar(select(File).where(
        File.id == file_id, File.user_id == user.id, File.deleted_at.is_(None), available_file(),
    ))
    if row is not None:
        try:
            data = await run_in_threadpool(storage.read_bytes, row.storage_key)
        except FileNotFoundError:
            pass
        else:
            headers = PRIVATE_RESPONSE_HEADERS.copy()
            if download:
                filename = quote(row.original_name, safe="")
                headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{filename}"
            elif row.mime_type not in IMAGE_TYPES.values():
                headers["Content-Disposition"] = "attachment"
            return Response(data, media_type=row.mime_type, headers=headers)
    raise APIError(404, "not_found", "File not found.")


class SafeHTML(HTMLParser):
    allowed = frozenset(
        ["p", "h1", "h2", "h3", "h4", "h5", "h6", "div", "span", "table", "caption", "thead", "tbody", "tfoot", "tr", "th", "td", "ul", "ol", "li", "section", "article", "header", "footer", "main", "nav", "aside", "figure", "figcaption", "pre", "code", "em", "strong", "b", "i", "u", "small", "blockquote", "br", "hr", "details", "summary", "dl", "dt", "dd"],
    )
    suppressed = frozenset({"script", "style", "iframe", "object", "svg", "math", "template"})

    def __init__(self):
        super().__init__()
        self.output = []
        self.hidden = []
        self.css = []

    def handle_starttag(self, tag, attrs):
        if tag in self.suppressed:
            if tag == "style" and not self.hidden:
                self.css.append("\n")
            self.hidden.append(tag)
        elif not self.hidden and tag in self.allowed:
            attributes = "".join(
                f' {name}="{escape(value, quote=True)}"'
                for name, value in attrs if name in {"class", "id", "style"} and value is not None
            )
            self.output.append(f"<{tag}{attributes}>")

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        elif not self.hidden and tag in self.allowed and tag not in {"br", "hr"}:
            self.output.append(f"</{tag}>")

    def handle_data(self, data):
        if self.hidden == ["style"]:
            self.css.append(data)
        elif not self.hidden:
            self.output.append(escape(data))


def preview_table(text: str, delimiter: str, truncated: bool) -> dict:
    rows = []
    reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        rows.extend(islice(reader, 51))
        if truncated and len(rows) <= 50 and not text.endswith(("\n", "\r")):
            rows = rows[:-1]
    except csv.Error:
        if not truncated or not rows:
            raise
    truncated |= len(rows) > 50 or any(len(row) > 20 or any(len(cell) > 500 for cell in row) for row in rows)
    return {
        "kind": "table",
        "rows": [[cell if len(cell) <= 500 else cell[:499] + "…" for cell in row[:20]] for row in rows[:50]],
        "truncated": truncated,
    }


def preview_json(text: str) -> str:
    output = StringIO()
    try:
        for chunk in json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(json.loads(text)):
            if output.tell() + len(chunk) > 250_000:
                return text
            output.write(chunk)
    except (ValueError, RecursionError):
        return text
    return output.getvalue()


def preview_html(text: str) -> str:
    parser = SafeHTML()
    parser.feed(text)
    parser.close()
    csp = "default-src 'none'; form-action 'none'; base-uri 'none'"
    style = ""
    css = "".join(parser.css).strip()
    if not css and (match := HTML_STYLE.match(text)):
        css = html_stylesheet(*match.groups())
    if css:
        # Keep stylesheet data from forming HTML markup within the raw-text element.
        css = css.replace("\r\n", "\n").replace("\r", "\n").replace("<", r"\3c ").replace("\x00", "\ufffd")
        digest = b64encode(sha256(css.encode()).digest()).decode("ascii")
        csp += f"; style-src 'sha256-{digest}'"
        style = f"<style>{css}</style>"
    csp += "; style-src-attr 'unsafe-inline'"
    return f'<!doctype html><meta http-equiv="Content-Security-Policy" content="{csp}">{style}' + "".join(parser.output)


ArchivePath = Annotated[str, StringConstraints(min_length=1, max_length=MAX_PATH_LENGTH, pattern=r"^[^\x00]+$")]


class ArchiveSelection(BaseModel):
    paths: list[ArchivePath] = Field(max_length=2000)


async def archive_manifest(row: File, session: DBSession) -> JSONResponse:
    entries = (await session.execute(
        select(ArchiveEntry.path, ArchiveEntry.size_bytes, ArchiveEntry.selected)
        .where(ArchiveEntry.file_id == row.id).order_by(ArchiveEntry.path)
    )).mappings().all()
    return JSONResponse({
        "kind": "archive",
        "entries": [dict(entry) for entry in entries],
        "ignored_count": row.archive_ignored_count,
        "selected_paths": [entry.path for entry in entries if entry.selected],
    }, headers=PRIVATE_RESPONSE_HEADERS)


@router.put("/{file_id}/selection")
async def select_archive_entries(
    file_id: UUID, selection: ArchiveSelection, session: DBSession, user: CurrentUser,
) -> JSONResponse:
    row = await session.scalar(select(File).where(
        File.id == file_id, File.user_id == user.id, File.deleted_at.is_(None), available_file(),
        File.archive_ignored_count.is_not(None),
    ).with_for_update())
    if row is None:
        raise APIError(404, "not_found", "Archive not found.")
    paths = set(selection.paths)
    if paths:
        available_paths = set(await session.scalars(select(ArchiveEntry.path).where(
            ArchiveEntry.file_id == file_id, ArchiveEntry.path.in_(paths),
        )))
        if paths != available_paths:
            raise APIError(422, "invalid_archive_selection", "Select only paths listed in this archive.")
    selected = ArchiveEntry.path.in_(paths) if paths else false()
    await session.execute(update(ArchiveEntry).where(
        ArchiveEntry.file_id == file_id, ArchiveEntry.selected.is_distinct_from(selected),
    ).values(selected=selected))
    response = await archive_manifest(row, session)
    await session.commit()
    return response


@router.get("/{file_id}/preview")
async def preview_file(
    file_id: UUID, session: DBSession, user: CurrentUser, storage: FileStorage,
    page: Annotated[int, Query(ge=1, le=500)] = 1,
    path: Annotated[str | None, Query(min_length=1, max_length=MAX_PATH_LENGTH)] = None,
) -> Response:
    row = await session.scalar(select(File).where(
        File.id == file_id, File.user_id == user.id, File.deleted_at.is_(None), available_file(),
    ))
    if row is None:
        raise APIError(404, "not_found", "File not found.")
    if row.archive_ignored_count is not None:
        if path is None:
            return await archive_manifest(row, session)
        if "\x00" in path:
            raise APIError(404, "not_found", "Archive entry not found.")
        text = await session.scalar(select(ArchiveEntry.text_content).where(
            ArchiveEntry.file_id == row.id, ArchiveEntry.path == path,
        ))
        if text is None:
            raise APIError(404, "not_found", "Archive entry not found.")
        return JSONResponse({
            "kind": "text", "path": path, "text": text[:MAX_ENTRY_PREVIEW_CHARS],
            "truncated": len(text) > MAX_ENTRY_PREVIEW_CHARS,
        }, headers=PRIVATE_RESPONSE_HEADERS)
    extension = PurePosixPath(row.original_name).suffix.lower()[1:]
    if extension not in TEXT_FORMATS | OFFICE_MIMES.keys() | {"svg"}:
        raise APIError(422, "preview_unavailable", "This format does not have an inline preview.")
    try:
        if extension in OFFICE_MIMES and extension != "pdf":
            preview = await run_in_threadpool(office_preview, storage, row, extension, page)
        elif extension == "pdf":
            data = await run_in_threadpool(storage.read_bytes, row.storage_key)
            body = await run_in_threadpool(
                run_document, {"format": "png", "operation": "preview", "page": page - 1}, [(extension, data)],
            )
            preview = {"kind": "pdf", **json.loads(body)}
        else:
            data = await run_in_threadpool(storage.read_bytes, row.storage_key)
            text = data[:250_000].decode("utf-8", errors="replace")
            kind = {"md": "markdown", "html": "html", "mermaid": "mermaid", "mmd": "mermaid", "svg": "svg"}.get(
                extension, "text",
            )
            if kind == "html":
                preview = {
                    "kind": "html", "text": preview_html(text), "source": text, "truncated": len(data) > 250_000,
                }
            elif extension in {"csv", "tsv"}:
                try:
                    preview = preview_table(text.removeprefix("\ufeff"), "," if extension == "csv" else "\t",
                                            len(data) > 250_000)
                except csv.Error:
                    preview = {"kind": "text", "text": text}
            else:
                if extension == "json" and len(data) <= 250_000:
                    text = preview_json(text.removeprefix("\ufeff"))
                preview = {"kind": kind, "text": text}
    except FileNotFoundError:
        raise APIError(404, "not_found", "File not found.") from None
    except OfficePreviewUnavailable as error:
        raise APIError(422, "office_preview_unavailable", str(error)) from None
    except DocumentError:
        raise APIError(422, "preview_unavailable", "This page could not be previewed.") from None
    return Response(
        json.dumps(preview), media_type="application/json",
        headers=PRIVATE_RESPONSE_HEADERS,
    )
