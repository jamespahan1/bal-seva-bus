"""Bulk entry of parent/class details: per-bus editable grid + Excel round trip with validation."""
from __future__ import annotations

from io import BytesIO

from sqlalchemy import func, select

from ..blueprints._forms import FormError, normalise_phone
from ..extensions import db
from ..models import Student
from . import audit

BULK_FIELDS = [("parent_name", "Parent name"), ("parent_phone", "Parent phone"), ("class_name", "Class"),
               ("division", "Division"), ("admission_no", "Admission no")]
LIMITS = {"parent_name": 120, "parent_phone": 20, "class_name": 20, "division": 10, "admission_no": 40}


def clean(field: str, raw) -> str | None:
    value = "" if raw is None else str(raw).strip()
    if isinstance(raw, float) and raw.is_integer():
        value = str(int(raw))
    if value == "":
        return None
    if field == "parent_phone":
        return normalise_phone(value, "Parent phone")
    if field in ("class_name", "division", "admission_no"):
        value = value.upper() if field == "division" else value
    if len(value) > LIMITS[field]:
        raise FormError(f"{field.replace('_', ' ').title()} is too long")
    return value


def apply_update(student: Student, values: dict, actor=None) -> bool:
    """Validate and apply one row. Raises FormError. Returns True if anything changed."""
    cleaned = {f: clean(f, values.get(f)) for f, _ in BULK_FIELDS if f in values}
    adm = cleaned.get("admission_no")
    if adm:
        clash = db.session.scalar(select(Student.id).where(func.lower(Student.admission_no) == adm.lower(),
                                                           Student.id != student.id))
        if clash:
            raise FormError(f"Admission no {adm} is already used by another student")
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
    ws.title = "Students"
    head = ["Student ID", "Student name", "Bus", "Route"] + [label for _, label in BULK_FIELDS]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0B1424")
    for s in students:
        ws.append([s.id, s.name, s.bus.name if s.bus else "", s.route.name if s.route else ""]
                  + [getattr(s, f) or "" for f, _ in BULK_FIELDS])
    # Only the editable columns are unlocked; the sheet is protected (no password) to avoid accidental edits.
    for row in ws.iter_rows(min_row=2, min_col=5, max_col=4 + len(BULK_FIELDS)):
        for cell in row:
            cell.protection = Protection(locked=False)
            cell.number_format = "@"
    ws.protection.sheet = True
    dv = DataValidation(type="textLength", operator="between", formula1="10", formula2="13", allow_blank=True,
                        showErrorMessage=True, error="Enter a 10-digit mobile number")
    ws.add_data_validation(dv)
    dv.add(f"F2:F{max(2, ws.max_row)}")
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
        raise FormError("That file is not a valid .xlsx workbook")
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows or str(rows[0][0]).strip() != "Student ID":
        raise FormError("Use the downloaded template (first column must be 'Student ID')")
    header = [str(h or "").strip() for h in rows[0]]
    index = {f: header.index(label) for f, label in BULK_FIELDS if label in header}
    errors, plan = [], []
    seen_adm = {}
    for n, row in enumerate(rows[1:], start=2):
        if row is None or all(v in (None, "") for v in row):
            continue
        try:
            sid = int(row[0])
        except (TypeError, ValueError):
            errors.append(f"Row {n}: missing Student ID")
            continue
        student = db.session.get(Student, sid)
        if student is None or (allowed_ids is not None and sid not in allowed_ids):
            errors.append(f"Row {n}: unknown student ID {sid}")
            continue
        values = {f: row[i] if i < len(row) else None for f, i in index.items()}
        try:
            cleaned = {f: clean(f, v) for f, v in values.items()}
            adm = cleaned.get("admission_no")
            if adm:
                if adm.lower() in seen_adm:
                    raise FormError(f"admission no {adm} repeats row {seen_adm[adm.lower()]}")
                seen_adm[adm.lower()] = n
            plan.append((n, student, values))
        except FormError as exc:
            errors.append(f"Row {n}: {exc}")
    if errors:
        return {"ok": False, "errors": errors, "updated": 0}
    updated = 0
    for n, student, values in plan:
        try:
            updated += apply_update(student, values, actor)
        except FormError as exc:
            errors.append(f"Row {n}: {exc}")
    if errors:
        db.session.rollback()
        return {"ok": False, "errors": errors, "updated": 0}
    return {"ok": True, "errors": [], "updated": updated, "rows": len(plan)}
