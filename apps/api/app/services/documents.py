"""Validate document requests and run them without application credentials."""

import asyncio
import json
import subprocess
import sys
from base64 import b64encode
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from logging import getLogger
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Condition
from typing import Annotated, Literal
from uuid import UUID
from zipfile import ZipFile

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.db.models import File, MessagePart, uuid7
from app.providers.types import ToolDefinition
from app.services.storage import StorageBackend

logger = getLogger(__name__)
document_tasks: set[asyncio.Task[None]] = set()

MAX_FILE_BYTES = 20 * 1024**2
MAX_SOURCE_BYTES = 2 * MAX_FILE_BYTES
MAX_PREVIEW_BYTES = 64 * 1024**2
MAX_PREVIEW_CACHE_BYTES = 128 * 1024**2
preview_ready = Condition()
preview_pending: set[tuple[UUID, str]] = set()
preview_cache: OrderedDict[tuple[UUID, str], tuple[tuple[bytes, ...], int]] = OrderedDict()
worker_slots = BoundedSemaphore(2)
OFFICE_MIMES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
TEXT_FORMATS = {
    "txt", "md", "csv", "tsv", "json", "html", "mermaid", "mmd", "py", "ts", "tsx", "js", "jsx",
    "sql", "sh", "yaml", "yml", "toml", "css", "xml", "java", "go", "rs", "c", "h", "cpp", "cs", "rb", "php",
}
FORMATS = {
    **dict.fromkeys(TEXT_FORMATS, "text/plain"),
    **OFFICE_MIMES,
    "csv": "text/csv", "tsv": "text/tab-separated-values", "json": "application/json",
    "html": "text/html", "md": "text/markdown", "png": "image/png", "svg": "image/svg+xml",
}
SOURCE_FORMATS = {mime: suffix for suffix, mime in OFFICE_MIMES.items()}
BACKGROUND_IMAGE_FORMATS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


class DocumentError(Exception):
    pass


class OCRUnavailable(DocumentError):
    pass


class OfficePreviewUnavailable(DocumentError):
    pass


STYLED_FORMATS = {*OFFICE_MIMES, "html", "png", "svg"}
Text = Annotated[str, StringConstraints(max_length=250_000)]
ShortText = Annotated[str, StringConstraints(max_length=2000)]
CellValue = ShortText | int | float | bool | None
PageNumber = Annotated[int, Field(ge=1, le=500)]


class SlideSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: ShortText
    body: Text


class Slide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: ShortText
    body: Text = ""
    layout: Literal["cover", "content", "two_columns", "cards", "highlight", "summary"] = "content"
    sections: list[SlideSection] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def validate_sections(self):
        if self.layout == "two_columns" and len(self.sections) != 2:
            raise ValueError("The two_columns layout requires two sections.")
        if self.layout == "cards" and len(self.sections) < 2:
            raise ValueError("The cards layout requires two or three sections.")
        if self.sections and self.layout not in {"two_columns", "cards"}:
            raise ValueError("Sections are available with the two_columns and cards layouts.")
        return self


class CellEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    sheet: ShortText = ""
    cell: Annotated[str, StringConstraints(pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")]
    value: CellValue


class DocumentStyle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accent: Literal["slate", "blue", "teal", "plum"] = "blue"
    density: Literal["compact", "comfortable"] = "comfortable"


class SlideBackground(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_id: UUID
    pages: list[int] = Field(
        default_factory=list, max_length=500, description="One-based slide numbers. Empty applies to every slide.",
    )
    overlay: Literal["light", "dark"] = "light"

    @model_validator(mode="before")
    @classmethod
    def normalize_slide_number(cls, value):
        if isinstance(value, dict) and "slide_number" in value and "pages" not in value:
            value = dict(value)
            value["pages"] = [value.pop("slide_number")]
        return value


class DocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    operation: Literal["create", "edit", "merge", "split", "extract", "ocr"]
    filename: Annotated[str, StringConstraints(min_length=3, max_length=160)]
    source_ids: list[UUID] = Field(default_factory=list, max_length=8)
    text: Text = ""
    find: ShortText = ""
    slides: list[Slide] = Field(default_factory=list, max_length=100)
    backgrounds: list[SlideBackground] = Field(default_factory=list, max_length=8)
    rows: list[Annotated[list[CellValue], Field(max_length=100)]] = Field(default_factory=list, max_length=5000)
    cells: list[CellEdit] = Field(default_factory=list, max_length=2000)
    pages: list[PageNumber] = Field(default_factory=list, max_length=500)
    points: list[tuple[ShortText, float]] = Field(default_factory=list, max_length=100)
    chart: Literal["bar", "line"] = "bar"
    style: DocumentStyle | None = None
    language: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_]{1,24}(\+[a-zA-Z0-9_]{1,24}){0,3}$")] = "eng"

    @property
    def format(self) -> str:
        return Path(self.filename).suffix[1:].lower()

    @model_validator(mode="after")
    def validate_operation(self):
        if any(character in self.filename for character in "/\\:") or any(
            ord(character) < 32 or ord(character) == 127 for character in self.filename
        ) or self.filename.startswith(".") or self.format not in FORMATS:
            raise ValueError("Use a plain filename with a supported extension.")
        operation, kind, count = self.operation, self.format, len(self.source_ids)
        if self.backgrounds:
            if (operation, kind, count) not in {("create", "pptx", 0), ("edit", "pptx", 1)}:
                raise ValueError("Slide backgrounds require a new PPTX or a single source PPTX to edit.")
            pages = [page for background in self.backgrounds for page in background.pages]
            if operation == "create" and any(not 1 <= page <= 500 for page in pages):
                raise ValueError("Slide background page numbers must be between 1 and 500.")
            if len(set(pages)) != len(pages) or sum(not item.pages for item in self.backgrounds) > 1:
                raise ValueError("Specify at most one background for each slide and one deck-wide background.")
        restyle = (
            kind in STYLED_FORMATS and count == 1 and self.style is not None
            and not (self.text or self.slides or self.rows or self.points)
        )
        valid = (
            (operation == "create" and (restyle or (not count and (kind not in {"png", "svg"} or bool(self.points)))))
            or (operation == "edit" and count == 1 and (
                (kind in {"docx", "pptx"} and bool(self.find)) or bool(self.backgrounds)
                or (kind == "pptx" and self.style is not None)
                or (kind == "xlsx" and bool(self.cells))
                or (kind == "pdf" and len(self.pages) == 1 and bool(self.text))
            ))
            or (operation == "merge" and kind == "pdf" and count >= 2)
            or (operation == "split" and kind == "pdf" and count == 1 and bool(self.pages))
            or (operation in {"extract", "ocr"} and kind == "txt" and count == 1)
        )
        if not valid:
            raise ValueError("The operation, output format, and inputs do not match.")
        if self.style is not None and not (
            (operation == "create" and kind in STYLED_FORMATS) or (operation, kind) == ("edit", "pptx")
        ):
            raise ValueError("Style is available for styled file creation and PPTX edits.")
        return self


DOCUMENT_TOOL = ToolDefinition(
    name="document_file",
    description=(
        "Create a downloadable file or derive a new file from eligible attachment IDs in this conversation. "
        "Use create with text (plain text, Word, PDF, JSON, Markdown, HTML, Mermaid or code), rows (CSV, TSV, XLSX), "
        "slides (PPTX objects with title, body, and optional layout), or points (PNG/SVG charts as label-value pairs). "
        "For PPTX, plan the deck before writing: start with a cover, develop the story with content slides, "
        "and close with a summary. Use content for a single text block, two_columns for a comparison, cards for "
        "two or three related items, or highlight for a key finding. For two_columns and cards supply sections "
        "with short titles and bodies; any slide-level body becomes an introductory slide. "
        "Give each slide one main point, a short title, and a few concise lines with room for whitespace. "
        "Split dense material across slides. Overflow automatically continues at the same font size. "
        "For Word and PDF, put the title on the first line. For XLSX, put column headings in the first row. "
        "Create PDF, Office, HTML, or charts with optional style.accent and style.density. To restyle a reusable "
        "generated file, call create with its single source ID, a filename of the same format, and only the "
        "style fields to change. The original content and omitted style settings are reused. "
        "Use edit with one source and find/text for Word or PPTX, cells for XLSX, or pages/text for a PDF note. "
        "Use edit with style.density to improve PPTX typography and spacing, optionally with backgrounds. "
        "For PPTX backgrounds, fill backgrounds with the image file IDs from the attachment manifest. "
        "Use create with slides for a new deck or edit with the deck ID in source_ids for an existing deck. Set pages to the target slide numbers or omit "
        "pages for a deck-wide default. Page-specific backgrounds override the default. Use a light overlay "
        "for dark text and a dark overlay for light text. Omit find and text for background-only edits. "
        "Use merge for multiple PDFs, split for PDF page selections, or extract/OCR to a TXT file. "
        "Page numbers start at one. Use the user's requested filename and concise, safe file content."
    ),
    parameters=DocumentRequest.model_json_schema(),
)


non_presentation_parameters = DocumentRequest.model_json_schema()
for field in ("slides", "backgrounds"):
    del non_presentation_parameters["properties"][field]
for definition in ("Slide", "SlideSection", "SlideBackground"):
    del non_presentation_parameters["$defs"][definition]
non_presentation_parameters["properties"]["filename"]["description"] = (
    "A supported filename other than a PowerPoint presentation."
)
non_presentation_extensions = "|".join(
    "".join(f"[{char}{char.upper()}]" if char.isalpha() else char for char in extension)
    for extension in sorted(FORMATS)
    if extension != "pptx"
)
non_presentation_parameters["properties"]["filename"]["pattern"] = (
    rf"^.+\.({non_presentation_extensions})$"
)


NON_PRESENTATION_DOCUMENT_TOOL = ToolDefinition(
    name=DOCUMENT_TOOL.name,
    description=(
        "Create a requested downloadable HTML page, text file, spreadsheet, chart, Word, or PDF, or derive a file "
        "from eligible attachment IDs. Use text for written content, rows for tables, and points for charts. "
        "For a webpage, use a .html filename and put the full HTML in text. "
        "Use edit with one source, merge for PDFs, split for PDF page selections, or extract/OCR to TXT. "
        "Page numbers start at one. For Word and PDF, put the title on the first line."
    ),
    parameters=non_presentation_parameters,
)


def available_file():
    return or_(File.expires_at.is_(None), File.expires_at > func.now())


def office_preview_pages(storage: StorageBackend, file: File, extension: str) -> tuple[bytes, ...]:
    key = (file.id, file.sha256)
    with preview_ready:
        preview_ready.wait_for(lambda: key not in preview_pending)
        if key in preview_cache:
            preview_cache.move_to_end(key)
            return preview_cache[key][0]
        preview_pending.add(key)

    try:
        data = storage.read_bytes(file.storage_key)
        result = run_document({"format": "png", "operation": "preview"}, [(extension, data)], MAX_PREVIEW_BYTES)
        with ZipFile(BytesIO(result)) as archive:
            pages = tuple(archive.read(entry) for entry in archive.infolist())
        size = sum(map(len, pages))
        with preview_ready:
            total_size = size + sum(entry_size for _, entry_size in preview_cache.values())
            while total_size > MAX_PREVIEW_CACHE_BYTES:
                _, (_, removed_size) = preview_cache.popitem(last=False)
                total_size -= removed_size
            preview_cache[key] = (pages, size)
        return pages
    finally:
        with preview_ready:
            preview_pending.remove(key)
            preview_ready.notify_all()


def office_preview(storage: StorageBackend, file: File, extension: str, page: int) -> dict:
    pages = office_preview_pages(storage, file, extension)
    if page > len(pages):
        raise DocumentError("The requested Office preview page is unavailable.")
    return {"kind": "pdf", "pages": len(pages), "image": b64encode(pages[page - 1]).decode()}


def run_document(job: dict, sources: list[tuple[str, bytes]], limit: int = MAX_FILE_BYTES) -> bytes:
    if sum(len(data) for _, data in sources) > MAX_SOURCE_BYTES:
        raise DocumentError("The source files exceed the combined size limit.")
    if not worker_slots.acquire(timeout=22):
        raise DocumentError("Document processing is busy. Please retry.")
    try:
        return run_isolated(job, sources, limit)
    finally:
        worker_slots.release()


def run_isolated(job: dict, sources: list[tuple[str, bytes]], limit: int) -> bytes:
    worker = Path(__file__).with_name("document_worker.py")
    with TemporaryDirectory(prefix="aiclient-document-") as directory:
        work = Path(directory)
        image_extensions = BACKGROUND_IMAGE_FORMATS.values()
        background_indexes = {item["source_index"] for item in job.get("backgrounds", [])}
        filenames = list(job.get("source_filenames") or []) or [f"source-{index:02d}.{extension}" for index, (extension, _) in enumerate(sources)]
        for index, (extension, data) in enumerate(sources):
            supported = extension in (image_extensions if index in background_indexes else OFFICE_MIMES)
            if not supported or len(data) > MAX_FILE_BYTES:
                raise DocumentError("The source format or size is unsupported.")
            filename = Path(filenames[index]).name
            if Path(filename).suffix != f".{extension}":
                filename = f"source-{index:02d}.{extension}"
            filenames[index] = filename
            source_path = work / "inputs" / f"{index:02d}" / filename
            source_path.parent.mkdir(parents=True, exist_ok=True)
            source_path.write_bytes(data)
        job["source_filenames"] = [Path(filename).name for filename in filenames]
        output = work / "result"
        output.touch()
        try:
            result = subprocess.run(
                [
                    "/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
                    "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
                    "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                    "--ro-bind-try", "/etc/fonts", "/etc/fonts",
                    "--ro-bind-try", "/etc/libreoffice", "/etc/libreoffice",
                    "--ro-bind", sys.prefix, "/venv", "--ro-bind", str(worker), "/worker.py",
                    "--ro-bind", str(work), "/work", "--bind", str(output), "/work/result",
                    "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/bin",
                    "--setenv", "OPENBLAS_NUM_THREADS", "1", "--setenv", "MPLCONFIGDIR", "/tmp/matplotlib",
                    "--chdir", "/work", "/venv/bin/python", "-I", "/worker.py", str(limit),
                ],
                input=json.dumps(job, allow_nan=False).encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={}, timeout=22, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise DocumentError("The isolated document process is unavailable or timed out.") from error
        if result.returncode == 3:
            raise OCRUnavailable("OCR requires tesseract-ocr and the requested language data on the server.")
        if result.returncode == 4:
            raise OfficePreviewUnavailable("Office preview is unavailable on this server. You can still download the file.")
        if result.returncode or output.stat().st_size > limit:
            raise DocumentError("The document could not be processed within the format and size limits.")
        return output.read_bytes()


def index_document(data: bytes, mime_type: str):
    result = run_document({"operation": "index", "format": "txt"}, [(SOURCE_FORMATS[mime_type], data)])
    return json.loads(result)


async def create_document(sessions, storage, settings, turn, part_id, request: DocumentRequest):
    status = "failed"
    key = None
    try:
        sources = []
        total_size = 0
        job = request.model_dump(mode="json", exclude={"source_ids", "filename", "backgrounds"})
        job["format"] = request.format
        image_ids = list(dict.fromkeys(background.image_id for background in request.backgrounds))
        image_indexes = {}
        source_filenames = []
        async with sessions() as session:
            for position, file_id in enumerate([*request.source_ids, *image_ids]):
                is_background = position >= len(request.source_ids)
                eligible_ids = turn.document_image_ids if is_background else turn.document_source_ids
                file = await session.scalar(select(File).where(
                    File.id == file_id, File.user_id == turn.user_id, File.deleted_at.is_(None), available_file(),
                ))
                if file is None or file.id not in eligible_ids:
                    raise DocumentError("The source must be an available attachment in this conversation.")
                if request.operation == "create" and not is_background:
                    recipe = await session.scalar(select(MessagePart.data["_document_recipe"]).where(
                        MessagePart.file_id == file.id, MessagePart.data.has_key("_document_recipe"),
                    ).limit(1))
                    if not recipe or recipe["format"] != request.format:
                        raise DocumentError("Restyling requires a reusable generated file of the same format.")
                    job = recipe | {
                        "style": (recipe.get("style") or {}) | request.style.model_dump(exclude_unset=True),
                    }
                    continue
                source_filenames.append(file.original_name)
                total_size += file.size_bytes
                if total_size > MAX_SOURCE_BYTES:
                    raise DocumentError("The source files exceed the combined size limit.")
                if is_background:
                    extension = BACKGROUND_IMAGE_FORMATS.get(file.mime_type)
                    if extension is None or not 0 < file.size_bytes <= MAX_FILE_BYTES:
                        raise DocumentError("The background must be an eligible JPEG, PNG, or WebP image within the size limit.")
                    image_indexes[file_id] = len(sources)
                else:
                    extension = SOURCE_FORMATS.get(file.mime_type)
                    expected = "pdf" if request.operation in {"merge", "split", "ocr"} else request.format
                    if extension is None or (request.operation != "extract" and extension != expected):
                        raise DocumentError("The source format does not match the requested operation.")
                sources.append((extension, await run_in_threadpool(storage.read_bytes, file.storage_key)))

        if request.backgrounds:
            job["backgrounds"] = [
                item.model_dump(exclude={"image_id"}) | {"source_index": image_indexes[item.image_id]}
                for item in request.backgrounds
            ]
        job["source_filenames"] = source_filenames
        result = await run_in_threadpool(run_document, job, sources, settings.generated_file_max_bytes)
        expires_at = datetime.now(UTC) + timedelta(days=settings.generated_file_retention_days)
        key = await run_in_threadpool(storage.save, result, request.filename)
        async with sessions.begin() as session:
            part = await session.get(MessagePart, part_id, with_for_update=True)
            file = File(
                id=uuid7(), user_id=turn.user_id, original_name=request.filename, mime_type=FORMATS[request.format],
                sha256=sha256(result).hexdigest(), size_bytes=len(result), storage_key=key, expires_at=expires_at,
                extracted_text_status="skipped",
            )
            session.add(file)
            part.file_id = file.id
            part.data = part.data | {"status": "completed", "size_bytes": len(result), "expires_at": expires_at.isoformat()}
            if request.operation == "create" and request.format in STYLED_FORMATS and not request.backgrounds:
                part.data = part.data | {"_document_recipe": job}
        status = "completed"
    except (DocumentError, OSError, SQLAlchemyError) as error:
        async with sessions.begin() as session:
            part = await session.get(MessagePart, part_id)
            message = str(error) if isinstance(error, DocumentError) else "The file could not be generated."
            part.data = part.data | {"status": "failed", "error": message}
    finally:
        if status != "completed" and key is not None:
            await run_in_threadpool(storage.delete, key)
        turn.broadcaster.publish("message_completed", turn.conversation_id, turn.user_id)


async def purge_expired_documents(sessions, storage):
    async with sessions.begin() as session:
        files = await session.scalars(select(File).where(
            File.expires_at <= func.now(), File.deleted_at.is_(None),
        ).order_by(File.expires_at).limit(100).with_for_update(skip_locked=True))
        for file in files:
            await run_in_threadpool(storage.delete, file.storage_key)
            await session.execute(update(MessagePart).where(MessagePart.file_id == file.id).values(
                data=MessagePart.data.delete_path(["_document_recipe"]),
            ))
            file.deleted_at = datetime.now(UTC)


async def recover_document_jobs(sessions):
    async with sessions.begin() as session:
        await session.execute(update(MessagePart).where(
            MessagePart.type == "file", MessagePart.data["status"].astext == "generating",
        ).values(data=MessagePart.data.op("||")({"status": "failed", "error": "The server interrupted the file job."})))


async def cleanup_documents(sessions, storage):
    while True:
        try:
            await purge_expired_documents(sessions, storage)
        except (OSError, SQLAlchemyError) as error:
            logger.warning("Expired document cleanup failed: %s.", type(error).__name__)
        await asyncio.sleep(3600)
