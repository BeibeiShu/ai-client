from app.services.documents import OFFICE_MIMES, SOURCE_FORMATS, index_document

DOCX_MIME = OFFICE_MIMES["docx"]


def extract_text(data: bytes, mime_type: str) -> tuple[str, str, list[str] | None] | None:
    if mime_type.startswith("image/"):
        return None
    if mime_type in SOURCE_FORMATS:
        content, extractor, pages = index_document(data, mime_type)
        return content, extractor, pages
    return data.decode("utf-8", errors="replace"), "utf-8", None
