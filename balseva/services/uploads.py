"""Upload validation: type sniffing (not the browser's claim), size limit, image downscaling
(EXIF orientation applied, metadata stripped), PDF only where allowed."""
from __future__ import annotations

from ..i18n import _
import hashlib
import io
import uuid
from datetime import datetime

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

from ..extensions import db
from ..models import StoredFile
from .storage import area_for, get_storage

MAX_BYTES = 10 * 1024 * 1024
MAX_SIDE = 2000
IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard


class UploadError(ValueError):
    pass


def store_upload(fileobj, kind: str, allow_pdf: bool = False, user=None, filename: str | None = None) -> StoredFile:
    data = fileobj.read(MAX_BYTES + 1) if hasattr(fileobj, "read") else fileobj
    if not data:
        raise UploadError(_('The file is empty'))
    if len(data) > current_app.config.get("MAX_UPLOAD_BYTES", MAX_BYTES):
        raise UploadError(_('The file is larger than 10 MB'))
    digest = hashlib.sha256(data).hexdigest()
    width = height = None
    if data[:5] == b"%PDF-":
        if not allow_pdf:
            raise UploadError(_('Please upload a photo (JPEG/PNG), not a PDF'))
        content_type, ext, stored = "application/pdf", "pdf", data
    else:
        try:
            img = Image.open(io.BytesIO(data))
            fmt = img.format
            img.load()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
            raise UploadError(_("That file is not a supported image (JPEG, PNG or WebP) or PDF") if allow_pdf
                              else _("That file is not a supported image (JPEG, PNG or WebP)"))
        if fmt not in IMAGE_FORMATS:
            raise UploadError(_('Unsupported image type %(fmt)s', fmt=fmt))
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85, optimize=True)  # re-encoding drops EXIF/GPS metadata
        stored, content_type, ext = out.getvalue(), "image/jpeg", "jpg"
        width, height = img.size
    key = f"{kind}/{datetime.now():%Y/%m}/{uuid.uuid4().hex}.{ext}"
    get_storage(area_for(kind)).save(key, stored)
    sf = StoredFile(storage_key=key, original_name=(filename or getattr(fileobj, "filename", None) or "")[:255] or None,
                    content_type=content_type, size=len(stored), sha256=digest, kind=kind, width=width,
                    height=height, uploaded_by_id=user.id if user else None)
    db.session.add(sf)
    db.session.flush()
    return sf


def read_file(sf: StoredFile) -> bytes:
    return get_storage(area_for(sf.kind)).read(sf.storage_key)
