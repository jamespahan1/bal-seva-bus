"""Bulk entry of parent/class details: per-bus editable grid + Excel round trip with validation."""
from __future__ import annotations

from ..i18n import _, _l, skip_translated_header, xlsx_header
from io import BytesIO

from sqlalchemy import func, select

from ..blueprints._forms import FormError, normalise_phone
from ..extensions import db
from ..models import Student
from . import audit

BULK_FIELDS = [("parent_name", "Parent name"), ("parent_phone", "Parent phone"), ("class_name", "Class"),
               ("division", "Division"), ("admission_no", "Admission no")]  # (field, English column key)
BULK_LABELS = {"parent_name": _l("Parent name"), "parent_phone": _l("Parent phone"), "class_name": _l("Class"),
               "division": _l("Division"), "admission_no": _l("Admission no")}
LIMITS = {"parent_name": 120, "parent_phone": 20, "class_name": 20, "division": 10, "admission_no": 40}


def clean(field: str, raw) -> str | None:
    value = "" if raw is None else str(raw).strip()
    if isinstance(raw, float) and raw.is_integer():
        value = str(int(raw))
    if value == "":
        return None
    if field == "parent_phone":
        return normalise_phone(value, _("Parent phone"))
    if field in ("class_name", "division", "admission_no"):
        value = value.upper() if field == "division" else value
    if len(value) > LIMITS[field]:
        raise FormError(_('%(field)s is too long', field=BULK_LABELS.get(field, field)))
    return value


def apply_update(student: Student, values: dict, actor=None) -> bool:
    """Validate and apply one row. Raises FormError. Returns True if anything changed."""
    cleaned = {f: clean(f, values.get(f)) for f, _ in BULK_FIELDS if f in values}
    adm = cleaned.get("admission_no")
    if adm:
        clash = db.session.scalar(select(Student.id).where(func.lower(Student.admission_no) == adm.lower(),
                                                           Student.id != student.id))
        if clash:
            raise FormError(_('Admission no %(adm)s is already used by another student', adm=adm))
    before = {f: getattr(student, f) for f in cleaned}
    if before == cleaned:
        return False
    for f, v in cleaned.items():
        setattr(student, f, v)
    audit.record("update", student, f"Bulk details update for student #{student.id}", before=before,
                 after=cleaned, actor=actor)
    return True


def export_xlsx(students) -> BytesIO:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Protection
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = _("Students")[:31]
    head_rows = xlsx_header(ws, ["Student ID", "Student name", "Bus", "Route"] + [key for _f, key in BULK_FIELDS],
                            [_("Student ID"), _("Student name"), _("Bus"), _("Route")]
                            + [BULK_LABELS[f] for f, _k in BULK_FIELDS])
    for s in students:
        ws.append([s.id, s.name, s.bus.name if s.bus else "", s.route.name if s.route else ""]
                  + [getattr(s, f) or "" for f, _ in BULK_FIELDS])
    # Only the editable columns are unlocked; the sheet is protected (no password) to avoid accidental edits.
    for row in ws.iter_rows(min_row=head_rows + 1, min_col=5, max_col=4 + len(BULK_FIELDS)):
        for cell in row:
            cell.protection = Protection(locked=False)
            cell.number_format = "@"
    ws.protection.sheet = True
    dv = DataValidation(type="textLength", operator="between", formula1="10", formula2="13", allow_blank=True,
                        showErrorMessage=True, error=_("Enter a 10-digit mobile number"))
    ws.add_data_validation(dv)
    dv.add(f"F{head_rows + 1}:F{max(head_rows + 1, ws.max_row)}")
    for col, width in zip("ABCDEFGHI", (10, 30, 12, 22, 26, 15, 8, 9, 14)):
        ws.column_dimensions[col].width = width
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def import_xlsx(fileobj, actor=None, allowed_ids: set[int] | None = None) -> dict:
    """Validate every row first; apply nothing unless all rows are valid."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(fileobj, data_only=True)
    except Exception:
        raise FormError(_('That file is not a valid .xlsx workbook'))
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows or str(rows[0][0]).strip() != "Student ID":
        raise FormError(_("Use the downloaded template (first column must be 'Student ID')"))
    header = [str(h or "").strip() for h in rows[0]]
    index = {f: header.index(label) for f, label in BULK_FIELDS if label in header}
    errors, plan = [], []
    seen_adm = {}
    body = skip_translated_header(rows)
    for n, row in enumerate(body, start=len(rows) - len(body) + 1):
        if row is None or all(v in (None, "") for v in row):
            continue
        try:
            sid = int(row[0])
        except (TypeError, ValueError):
            errors.append(_("Row %(n)s: missing Student ID", n=n))
            continue
        student = db.session.get(Student, sid)
        if student is None or (allowed_ids is not None and sid not in allowed_ids):
            errors.append(_("Row %(n)s: unknown student ID %(id)s", n=n, id=sid))
            continue
        values = {f: row[i] if i < len(row) else None for f, i in index.items()}
        try:
            cleaned = {f: clean(f, v) for f, v in values.items()}
            adm = cleaned.get("admission_no")
            if adm:
                if adm.lower() in seen_adm:
                    raise FormError(_('admission no %(adm)s repeats row %(seen_adm)s', adm=adm, seen_adm=seen_adm[adm.lower()]))
                seen_adm[adm.lower()] = n
            plan.append((n, student, values))
        except FormError as exc:
            errors.append(_("Row %(n)s: %(error)s", n=n, error=exc))
    if errors:
        return {"ok": False, "errors": errors, "updated": 0}
    updated = 0
    for n, student, values in plan:
        try:
            updated += apply_update(student, values, actor)
        except FormError as exc:
            errors.append(_("Row %(n)s: %(error)s", n=n, error=exc))
    if errors:
        db.session.rollback()
        return {"ok": False, "errors": errors, "updated": 0}
    return {"ok": True, "errors": [], "updated": updated, "rows": len(plan)}
