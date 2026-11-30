"""Uploaded files are only served through here (staff) or /driver/files (the uploader)."""
from flask import Blueprint, Response, abort

from ..extensions import db
from ..models import StoredFile
from ..permissions import require
from ..services.uploads import read_file

bp = Blueprint("files", __name__, url_prefix="/files")


def send_stored(sf: StoredFile, download=False):
    resp = Response(read_file(sf), mimetype=sf.content_type)
    resp.headers["Cache-Control"] = "private, max-age=300"
    resp.headers["Content-Disposition"] = ("attachment" if download else "inline") + f'; filename="file-{sf.id}.{"pdf" if sf.content_type == "application/pdf" else "jpg"}"'
    resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
    return resp


@bp.route("/<int:file_id>")
@require("files.view")
def view(file_id):
    sf = db.session.get(StoredFile, file_id) or abort(404)
    return send_stored(sf)
