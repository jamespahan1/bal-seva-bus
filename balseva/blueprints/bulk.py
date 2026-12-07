"""Fast entry of parent phone / name / class / division / admission no, per bus."""
from ..i18n import _
from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import Bus, Student
from ..permissions import require
from ..services.bulk import BULK_FIELDS, apply_update, export_xlsx, import_xlsx
from ._forms import FormError

bp = Blueprint("bulk", __name__, url_prefix="/bulk")


def _students(bus_id, missing_only=False):
    stmt = select(Student).where(Student.status == "active")
    stmt = stmt.where(Student.bus_id == bus_id) if bus_id else stmt
    students = db.session.scalars(stmt.order_by(Student.name)).all()
    if missing_only:
        students = [s for s in students if not s.parent_phone or not s.class_name]
    return students


@bp.route("/")
@require("bulk.edit")
def index():
    bus_id = request.args.get("bus", type=int)
    missing = request.args.get("missing") == "1"
    buses = db.session.scalars(select(Bus).where(Bus.active.is_(True)).order_by(Bus.name)).all()
    all_students = db.session.scalars(select(Student).where(Student.status == "active")).all()
    no_phone = sum(1 for s in all_students if not s.parent_phone)
    return render_template("bulk/index.html", buses=buses, bus_id=bus_id, students=_students(bus_id, missing),
                           fields=BULK_FIELDS, missing=missing, no_phone=no_phone, total=len(all_students))


@bp.route("/row/<int:student_id>", methods=["POST"])
@require("bulk.edit")
def save_row(student_id):
    student = db.session.get(Student, student_id) or abort(404)
    try:
        changed = apply_update(student, {f: request.form.get(f) for f, _ in BULK_FIELDS}, current_user)
        db.session.commit()
        return render_template("bulk/_row.html", s=student, fields=BULK_FIELDS, saved=changed, error=None)
    except FormError as exc:
        db.session.rollback()
        db.session.refresh(student)
        return render_template("bulk/_row.html", s=student, fields=BULK_FIELDS, saved=False, error=str(exc),
                               posted=request.form), 422


@bp.route("/export.xlsx")
@require("bulk.edit")
def export():
    bus_id = request.args.get("bus", type=int)
    bus = db.session.get(Bus, bus_id) if bus_id else None
    return send_file(export_xlsx(_students(bus_id)), as_attachment=True,
                     download_name=f"student-details-{bus.name if bus else 'all'}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/import", methods=["POST"])
@require("bulk.edit")
def upload():
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".xlsx"):
        flash(_('Choose the filled .xlsx template.'), "danger")
        return redirect(url_for("bulk.index"))
    try:
        result = import_xlsx(file.stream, current_user)
    except FormError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("bulk.index"))
    if not result["ok"]:
        db.session.rollback()
        return render_template("bulk/import_errors.html", errors=result["errors"]), 422
    db.session.commit()
    flash(_('Upload applied: %(changed)s of %(rows)s students changed.', changed=result['updated'], rows=result['rows']), "success")
    return redirect(url_for("bulk.index"))
