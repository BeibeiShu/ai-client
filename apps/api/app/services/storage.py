import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from app.core.config import Settings


class StorageBackend(Protocol):
    def save(self, data: bytes, filename: str) -> str: ...
    def read_bytes(self, storage_key: str) -> bytes: ...
    def delete(self, storage_key: str) -> None: ...


class LocalFileStorage:
    def __init__(self, root: str | Path = "./data/uploads"):
        self.root = Path(root).resolve()

    def _path(self, storage_key: str) -> Path:
        if not re.fullmatch(r"\d{4}/(?:0[1-9]|1[0-2])/[0-9a-f]{32}(?:\.[a-z0-9]{1,12})?", storage_key):
            raise ValueError("Invalid storage key.")
        path = (self.root / storage_key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Invalid storage key.")
        return path

    def save(self, data: bytes, filename: str) -> str:
        suffix = Path(filename).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix):
            suffix = ""
        month = datetime.now(UTC).strftime("%Y/%m")
        key = f"{month}/{uuid4().hex}{suffix}"
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as upload:
            try:
                upload.write(data)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        return key

    def read_bytes(self, storage_key: str) -> bytes:
        return self._path(storage_key).read_bytes()

    def delete(self, storage_key: str) -> None:
        self._path(storage_key).unlink(missing_ok=True)


def get_storage() -> StorageBackend:
    return LocalFileStorage(Settings(database_url="").storage_dir)
