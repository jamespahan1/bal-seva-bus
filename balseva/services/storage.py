"""File storage abstraction. LocalStorage now; an S3-compatible backend can implement the
same three methods later (select it with STORAGE_BACKEND). Keys are opaque; nothing in the
storage area is ever served directly - see blueprints/files.py."""
from __future__ import annotations

from ..i18n import _
import os
from pathlib import Path

from flask import current_app


class Storage:
    def save(self, key: str, data: bytes) -> None:
        raise NotImplementedError

    def read(self, key: str) -> bytes:
        raise NotImplementedError

    def exists(self, key: str) -> bool:
        raise NotImplementedError


class LocalStorage(Storage):
    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError(_('Invalid storage key'))
        return path

    def save(self, key, data):
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        os.chmod(path, 0o600)

    def read(self, key):
        with open(self._path(key), "rb") as fh:
            return fh.read()

    def exists(self, key):
        return self._path(key).exists()


# Vehicle documents (RC, insurance, permit, ...) are kept in their own folder, apart from receipts, fuel and expense
# bills: UPLOAD_DIR/documents/ instead of UPLOAD_DIR/files/. Both are inside UPLOAD_DIR, so backups and the restore
# (services/backup.py) carry them.
AREAS = {"files": "files", "documents": "documents"}
DOCUMENT_KINDS = frozenset({"vehicle_doc"})


def area_for(kind: str | None) -> str:
    return "documents" if kind in DOCUMENT_KINDS else "files"


def get_storage(area: str = "files") -> Storage:
    backend = current_app.config.get("STORAGE_BACKEND", "local")
    if backend == "local":
        return LocalStorage(os.path.join(current_app.config["UPLOAD_DIR"], AREAS[area]))
    raise RuntimeError(f"Unknown STORAGE_BACKEND {backend!r} (S3 backend is a later milestone)")
