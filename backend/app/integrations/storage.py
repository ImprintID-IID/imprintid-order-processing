"""Where original documents live. Azure Blob Storage can replace the local folder behind this interface."""

import os
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from ..core.config import get_settings


class DocumentStore(Protocol):
    def save(self, data: bytes) -> str: ...
    def read(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalDocumentStore:
    """Files get random names, so an uploaded filename never reaches the disk."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, key: str) -> Path:
        return self.root / uuid.UUID(key).hex

    def save(self, data: bytes) -> str:
        key = uuid.uuid4().hex
        path = self._path(key)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        return key

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


@lru_cache
def document_store() -> DocumentStore:
    return LocalDocumentStore(get_settings().storage_path)
