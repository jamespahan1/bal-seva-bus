"""Vehicle document hub (item 17). Owner and office admins only (documents.view / documents.edit): drivers and the
accountant are refused, and document files are served only here, never by a public URL."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..i18n import _
from ..models import DOC_TYPE_LABELS, DOC_TYPES, Bus, VehicleDocument, VehicleDocumentFile
from ..permissions import require
from ..services import documents as docs
from .files import send_stored

bp = Blueprint("documents", __name__, url_prefix="/documents")


def _buses(active_only=True):
    q = select(Bus).order_by(Bus.name)
    if active_only:
        q = q.where(Bus.active.is_(True))
    return db.session.scalars(q).all()


def _ctx(**kw):
    return {"doc_types": [(t, _(DOC_TYPE_LABELS[t])) for t in DOC_TYPES], "status_of": docs.status,
            "days_left": docs.days_left, "icons": docs.ICONS, "no_expiry_types": docs.NO_EXPIRY_TYPES, **kw}


def _doc(doc_id) -> VehicleDocument:
    doc = db.session.get(VehicleDocument, doc_id)
    if doc is None or doc.deleted_at is not None:
        abort(404)
    return doc


@bp.route("/")
@require("documents.view")
def index():
    bus_id = request.args.get("bus", type=int)
    doc_type = request.args.get("type", "")
    state = request.args.get("status", "")
    rows = docs.current([bus_id] if bus_id else None)
    if doc_type in DOC_TYPES:
        rows = [d for d in rows if d.doc_type == doc_type]
    counts = docs.counts(rows)
    if state in docs.STATUSES:
        rows = [d for d in rows if docs.status(d) == state]
    # Standard documents a bus does not have yet (shown under the table so nothing is forgotten).
    have = {(d.bus_id, d.doc_type) for d in docs.current()}
    missing = [(b, t) for b in _buses() if not bus_id or b.id == bus_id for t in docs.STANDARD_TYPES
               if (b.id, t) not in have and (not doc_type or doc_type == t)]
    return render_template("documents/index.html", rows=rows, counts=counts, buses=_buses(), missing=missing,
                           args=request.args, **_ctx())


@bp.route("/bus/<int:bus_id>")
@require("documents.view")
def bus(bus_id):
    b = db.session.get(Bus, bus_id) or abort(404)
    current = docs.current([b.id], active_buses_only=False)
    by_type = {}
    for d in current:
        by_type.setdefault(d.doc_type, []).append(d)
    return render_template("documents/bus.html", bus=b, by_type=by_type, standard=docs.STANDARD_TYPES,
                           history={d.id: docs.history(d) for d in current}, **_ctx())


@bp.route("/new", methods=["GET", "POST"])
@require("documents.edit")
def new():
    bus_id = request.values.get("bus_id", type=int) or request.args.get("bus", type=int)
    if request.method == "POST":
        b = db.session.get(Bus, bus_id) if bus_id else None
        try:
            if b is None:
                raise docs.DocumentError(_("Choose the bus"))
            doc = docs.create(b, request.form, request.files.getlist("files"), current_user)
            db.session.commit()
            flash(_("Document saved."), "success")
            return redirect(url_for("documents.detail", doc_id=doc.id))
        except docs.DocumentError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    values = request.form if request.method == "POST" else {"doc_type": request.args.get("type", ""), "bus_id": bus_id or ""}
    return render_template("documents/form.html", mode="new", doc=None, v=values, buses=_buses(), **_ctx())


@bp.route("/<int:doc_id>")
@require("documents.view")
def detail(doc_id):
    doc = _doc(doc_id)
    return render_template("documents/detail.html", doc=doc, history=docs.history(doc),
                           latest=docs.latest_version(doc) if not doc.is_current else doc, **_ctx())


@bp.route("/<int:doc_id>/edit", methods=["GET", "POST"])
@require("documents.edit")
def edit(doc_id):
    doc = _doc(doc_id)
    if request.method == "POST":
        try:
            docs.edit(doc, request.form, request.files.getlist("files"), current_user,
                      remove_file_ids=request.form.getlist("remove_file"))
            db.session.commit()
            flash(_("Document saved."), "success")
            return redirect(url_for("documents.detail", doc_id=doc.id))
        except docs.DocumentError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            doc = _doc(doc_id)
    v = request.form if request.method == "POST" else {
        "doc_type": doc.doc_type, "custom_name": doc.custom_name or "", "number": doc.number or "",
        "issue_date": doc.issue_date.isoformat() if doc.issue_date else "",
        "expiry_date": doc.expiry_date.isoformat() if doc.expiry_date else "", "notes": doc.notes or ""}
    return render_template("documents/form.html", mode="edit", doc=doc, v=v, buses=_buses(False), **_ctx())


@bp.route("/<int:doc_id>/renew", methods=["GET", "POST"])
@require("documents.edit")
def renew(doc_id):
    doc = _doc(doc_id)
    if not doc.is_current:
        return redirect(url_for("documents.renew", doc_id=docs.latest_version(doc).id))
    if request.method == "POST":
        try:
            new = docs.renew(doc, request.form, request.files.getlist("files"), current_user)
            db.session.commit()
            flash(_("Renewed. The old document is kept as a previous version."), "success")
            return redirect(url_for("documents.detail", doc_id=new.id))
        except docs.DocumentError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    v = request.form if request.method == "POST" else {"number": doc.number or ""}
    return render_template("documents/form.html", mode="renew", doc=doc, v=v, buses=_buses(False), **_ctx())


@bp.route("/<int:doc_id>/delete", methods=["POST"])
@require("documents.edit")
def delete(doc_id):
    doc = _doc(doc_id)
    bus_id = doc.bus_id
    try:
        prev = docs.delete(doc, current_user)
        db.session.commit()
        flash(_("Deleted. The previous version is current again.") if prev else _("Document deleted."), "info")
        if prev:
            return redirect(url_for("documents.detail", doc_id=prev.id))
    except docs.DocumentError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("documents.bus", bus_id=bus_id))


@bp.route("/file/<int:page_id>")
@require("documents.view")
def file(page_id):
    page = db.session.get(VehicleDocumentFile, page_id) or abort(404)
    return send_stored(page.file, download=request.args.get("download") == "1")
