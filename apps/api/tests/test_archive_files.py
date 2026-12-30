import stat
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
from test_files_api import FILES_URL, upload

from app.core.config import Settings


def make_archive(entries):
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for path, contents in entries:
            info = ZipInfo(path)
            info.compress_type = ZIP_DEFLATED
            if isinstance(contents, tuple):
                data, mode = contents
                info.external_attr = mode << 16
            else:
                data = contents
            archive.writestr(info, data)
    return output.getvalue()


def test_zip_limits_have_bounded_defaults():
    settings = Settings(database_url="sqlite+aiosqlite:///unused.db")
    assert settings.zip_max_upload_bytes == 50 * 1024**2
    assert settings.zip_max_uncompressed_bytes == 200 * 1024**2
    assert settings.zip_max_entries == 2000
    assert settings.zip_max_member_bytes == 2 * 1024**2


def test_archive_upload_preview_selection_and_member_text(
    client, migrated_database, file_storage,
):
    source = b"def answer():\n    return 'archive text'\n"
    guide = b"# Guide\nSelected documentation."
    data = make_archive([
        ("src/core.py", source),
        ("docs/guide.md", guide),
        ("node_modules/dependency/index.js", b"generated dependency"),
        (".git/config", b"[remote]"),
        (".env.production", b"SECRET=hidden"),
        ("id_rsa", b"private key"),
        ("assets/image.png", b"\x89PNG\r\n"),
    ])
    response = upload(client, "project.zip", data, "application/zip")

    assert response.status_code == 201
    metadata = response.json()
    assert metadata["kind"] == "archive"
    assert metadata["filename"] == "project.zip"
    assert metadata["size_bytes"] == len(data)
    stored_files = [path for path in file_storage.root.rglob("*") if path.is_file()]
    assert len(stored_files) == 1 and stored_files[0].read_bytes() == data

    file_url = f"{FILES_URL}/{metadata['id']}"
    preview = client.get(f"{file_url}/preview")
    assert preview.status_code == 200
    manifest = preview.json()
    assert manifest["kind"] == "archive"
    assert set(manifest["selected_paths"]) == {"src/core.py", "docs/guide.md"}
    assert manifest["ignored_count"] == 5
    assert {
        entry["path"]: (entry["size_bytes"], entry["selected"])
        for entry in manifest["entries"]
    } == {"src/core.py": (len(source), True), "docs/guide.md": (len(guide), True)}

    member = client.get(f"{file_url}/preview", params={"path": "src/core.py"})
    assert member.status_code == 200
    assert member.json() == {
        "kind": "text", "path": "src/core.py",
        "text": "def answer():\n    return 'archive text'\n", "truncated": False,
    }

    selection = client.put(f"{file_url}/selection", json={"paths": ["docs/guide.md"]})
    assert selection.status_code == 200
    assert selection.json()["kind"] == "archive"
    assert selection.json()["ignored_count"] == 5
    assert selection.json()["selected_paths"] == ["docs/guide.md"]
    assert {
        entry["path"]: (entry["size_bytes"], entry["selected"])
        for entry in selection.json()["entries"]
    } == {"src/core.py": (len(source), False), "docs/guide.md": (len(guide), True)}
    empty = client.put(f"{file_url}/selection", json={"paths": []})
    assert empty.status_code == 200
    assert empty.json()["selected_paths"] == []
    assert all(not entry["selected"] for entry in empty.json()["entries"])


def test_archive_member_preview_is_bounded(client, file_storage):
    contents = b"a" * (250_001)
    response = upload(client, "large-member.zip", make_archive([("notes.txt", contents)]), "application/zip")
    assert response.status_code == 201
    preview = client.get(f"{FILES_URL}/{response.json()['id']}/preview", params={"path": "notes.txt"})
    assert preview.status_code == 200
    assert preview.json() == {
        "kind": "text", "path": "notes.txt", "text": "a" * 250_000, "truncated": True,
    }


@pytest.mark.parametrize("path", ["../escape.txt", "/absolute.txt", "nested/../../escape.txt"])
def test_archive_rejects_unsafe_member_paths(client, file_storage, path):
    response = upload(client, "unsafe.zip", make_archive([(path, b"bad")]), "application/zip")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsafe_archive"
    assert list(file_storage.root.iterdir()) == []


def test_archive_rejects_symlink_duplicate_and_malformed_zip(client, file_storage):
    symlink = make_archive([("link.txt", (b"target.txt", stat.S_IFLNK | 0o777))])
    with pytest.warns(UserWarning, match="Duplicate name"):
        duplicate = make_archive([("same.txt", b"one"), ("same.txt", b"two")])
    for data, code in [
        (symlink, "unsafe_archive"),
        (duplicate, "unsafe_archive"),
        (b"not a ZIP archive", "invalid_archive"),
    ]:
        response = upload(client, "invalid.zip", data, "application/zip")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == code
    assert list(file_storage.root.iterdir()) == []


def test_archive_resource_limits(client, file_storage, monkeypatch):
    from app.main import app

    settings = app.state.settings
    compressed = upload(client, "ratio.zip", make_archive([("notes.txt", b"x" * 1_000_000)]), "application/zip")
    assert compressed.status_code == 422
    assert compressed.json()["error"]["code"] == "unsafe_archive"
    cases = [
        ("zip_max_entries", 1, [("one.txt", b"1"), ("two.txt", b"2")]),
        ("zip_max_uncompressed_bytes", 3, [("one.txt", b"1234")]),
        ("zip_max_member_bytes", 3, [("one.txt", b"1234")]),
    ]
    for setting, limit, entries in cases:
        monkeypatch.setattr(settings, setting, limit)
        response = upload(client, "limited.zip", make_archive(entries), "application/zip")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "unsafe_archive"
    monkeypatch.setattr(settings, "zip_max_upload_bytes", 10)
    response = upload(client, "large.zip", make_archive([("one.txt", b"1234567890")]), "application/zip")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "file_too_large"
    assert list(file_storage.root.iterdir()) == []


def test_archive_preview_and_selection_are_owner_scoped(client, migrated_database, file_storage):
    from secrets import token_urlsafe

    password = token_urlsafe(18)
    created = client.post("/api/v1/admin/users", json={
        "username": "archive-reader", "email": "archive-reader@example.test",
        "display_name": "Archive Reader", "password": password,
    })
    assert created.status_code == 201

    uploaded = upload(client, "owned.zip", make_archive([("notes.txt", b"private")]), "application/zip")
    assert uploaded.status_code == 201
    file_url = f"{FILES_URL}/{uploaded.json()['id']}"

    client.cookies.clear()
    login = client.post("/api/v1/auth/login", json={"username": "archive-reader", "password": password})
    assert login.status_code == 200
    assert client.get(f"{file_url}/preview").status_code == 404
    assert client.put(f"{file_url}/selection", json={"paths": []}).status_code == 404
