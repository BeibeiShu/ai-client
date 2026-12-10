from base64 import b64decode
from io import BytesIO
from uuid import UUID, uuid4

import pymupdf
import pytest
from docx import Document
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import File, FileContent
from app.services.extractor import DOCX_MIME

FILES_URL = "/api/v1/files"
PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jSCI"
    "AAAAASUVORK5CYII="
)


def upload(client, filename, data, mime_type):
    return client.post(FILES_URL, files={"file": (filename, data, mime_type)})


@pytest.mark.parametrize("extension", ["txt", "md", "pdf", "docx", "png"])
def test_upload_and_download(client, migrated_database, file_storage, extension):
    expected = "Attachment text"
    if extension == "pdf":
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((72, 72), expected)
            pdf.new_page().insert_text((72, 72), "Second page")
            data = pdf.tobytes()
        mime_type = "application/pdf"
        expected += "\n\nSecond page"
    elif extension == "docx":
        document = Document()
        document.add_paragraph(expected)
        document.add_table(rows=1, cols=1).cell(0, 0).text = "Table text"
        output = BytesIO()
        document.save(output)
        data = output.getvalue()
        mime_type = DOCX_MIME
        expected += "\nTable text"
    elif extension == "png":
        data, mime_type, expected = PNG, "image/png", None
    else:
        data = expected.encode()
        mime_type = "text/markdown" if extension == "md" else "text/plain"

    filename = f"upload.{extension}"
    response = upload(client, filename, data, mime_type)
    assert response.status_code == 201
    metadata = response.json()
    file_id = UUID(metadata["id"])
    assert metadata == {
        "id": str(file_id),
        "filename": filename,
        "mime_type": mime_type,
        "size_bytes": len(data),
        "kind": "image" if expected is None else "document",
        "created_at": metadata["created_at"],
        "rag_status": "skipped",
        "rag_chunk_count": 0,
    }
    with Session(migrated_database) as session:
        row = session.get(File, file_id)
        assert (file_storage.root / row.storage_key).read_bytes() == data
        content = session.scalar(select(FileContent).where(FileContent.file_id == file_id))
        if expected is None:
            assert content is None
        else:
            assert content.text_content.strip() == expected

    download = client.get(f"{FILES_URL}/{file_id}/content")
    assert download.status_code == 200
    assert download.headers["content-type"].split(";")[0] == mime_type
    assert download.content == data


def test_invalid_uploads_and_missing_download(client, file_storage):
    for response, code in [
        (upload(client, "binary.exe", b"data", "application/octet-stream"), "unsupported_file_type"),
        (upload(client, "picture.png", b"x" * (10 * 1024**2 + 1), "image/png"), "file_too_large"),
        (upload(client, "broken.pdf", b"not a pdf", "application/pdf"), "extraction_failed"),
    ]:
        assert response.status_code == 422
        assert response.json()["error"]["code"] == code
    assert client.get(f"{FILES_URL}/{uuid4()}/content").status_code == 404
    assert list(file_storage.root.iterdir()) == []
