"""Fixed fee per stop (the owner's fee list). Versioned by effective-from month.
Changing a stop fee re-prices only students WITHOUT an override; nobody's override is ever
changed automatically - the differs report shows where an override and the stop fee disagree."""
from __future__ import annotations

from datetime import date
from io import BytesIO

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Route, Stop, StopFee, Student
from ..money import D
from ..months import month_start
from . import audit
from .accounts import Table
from .fees import current_month, effective_terms, stop_fee, sync_all


class StopFeeError(ValueError):
    pass


def stops():
    return db.session.scalars(select(Stop).join(Route).where(Stop.active.is_(True), Route.active.is_(True))
                              .options(selectinload(Stop.fees), selectinload(Stop.route))
                              .order_by(Route.name, Stop.sequence, Stop.name)).all()


def set_fees(changes: dict[int, object], effective_from: date, actor) -> int:
    """changes: stop_id -> new monthly fee. Adds a version only where the fee differs."""
    effective_from = month_start(effective_from)
    count = 0
    for stop_id, raw in changes.items():
        if raw in (None, ""):
            continue
        try:
            fee = D(raw)
        except ValueError:
            raise StopFeeError(f"Not a valid fee: {raw}")
        if fee < 0:
            raise StopFeeError("A fee cannot be negative")
        stop = db.session.get(Stop, int(stop_id))
        if stop is None:
            raise StopFeeError(f"Unknown stop id {stop_id}")
        current = stop_fee(stop, effective_from)
        if current is not None and current[0] == fee:
            continue
        sf = StopFee(stop_id=stop.id, monthly_fee=fee, effective_from=effective_from,
                     created_by_id=actor.id if actor else None)
        db.session.add(sf)
        stop.fees.append(sf)
        db.session.flush()
        audit.record("create", sf, f"Stop fee {stop.route.name} / {stop.name} = {fee} from {effective_from:%b %Y}"
                     + (f" (was {current[0]})" if current else ""), actor=actor)
        count += 1
    if count:
        sync_all()
    return count


def export_xlsx() -> BytesIO:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Protection
    wb = Workbook()
    ws = wb.active
    ws.title = "Stop fees"
    ws.append(["Stop ID", "Route", "Stop", "Current fee", "New fee"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0B1424")
    month = current_month()
    for s in stops():
        cur = stop_fee(s, month)
        ws.append([s.id, s.route.name, s.name, float(cur[0]) if cur else None, None])
    for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
        for c in row:
            c.protection = Protection(locked=False)
    ws.protection.sheet = True
    for col, w in zip("ABCDE", (9, 28, 28, 13, 13)):
        ws.column_dimensions[col].width = w
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def import_xlsx(fileobj, effective_from: date, actor) -> dict:
    """Validate every row first; nothing is saved unless all rows are valid."""
    from openpyxl import load_workbook
    try:
        ws = load_workbook(fileobj, data_only=True).active
    except Exception:
        raise StopFeeError("That file is not a valid .xlsx workbook")
    rows = list(ws.iter_rows(values_only=True))
    if not rows or str(rows[0][0]).strip() != "Stop ID" or "New fee" not in [str(h or "").strip() for h in rows[0]]:
        raise StopFeeError("Use the downloaded stop fee template")
    col = [str(h or "").strip() for h in rows[0]].index("New fee")
    errors, changes = [], {}
    for n, row in enumerate(rows[1:], start=2):
        if not row or all(v in (None, "") for v in row):
            continue
        try:
            sid = int(row[0])
        except (TypeError, ValueError):
            errors.append(f"Row {n}: missing Stop ID")
            continue
        if db.session.get(Stop, sid) is None:
            errors.append(f"Row {n}: unknown stop ID {sid}")
            continue
        raw = row[col] if col < len(row) else None
        if raw in (None, ""):
            continue
        try:
            fee = D(raw)
            if fee < 0:
                raise ValueError
        except ValueError:
            errors.append(f"Row {n}: '{raw}' is not a valid fee")
            continue
        changes[sid] = fee
    if errors:
        return {"ok": False, "errors": errors, "changed": 0}
    return {"ok": True, "errors": [], "changed": set_fees(changes, effective_from, actor)}


def differs_report(month: date | None = None) -> Table:
    """Students whose override differs from their stop fee (decide case by case)."""
    month = month_start(month or current_month())
    t = Table(f"Students whose fee differs from their stop fee ({month:%B %Y})",
              ["Student", "Bus", "Stop", "Stop fee", "Student fee (override)", "Difference", "Override since"],
              numeric={3, 4, 5})
    no_stop_fee = 0
    for s in db.session.scalars(select(Student).where(Student.status == "active").order_by(Student.name)):
        terms = effective_terms(s, month)
        if terms is None or terms.monthly_fee is None:
            continue
        sf = stop_fee(s.pickup_stop, month)
        if sf is None:
            no_stop_fee += 1
            continue
        if terms.monthly_fee != sf[0]:
            t.rows.append([s.name, s.bus.name if s.bus else "-",
                           f"{s.pickup_stop.route.name} / {s.pickup_stop.name}", sf[0], terms.monthly_fee,
                           terms.monthly_fee - sf[0], terms.effective_from.strftime("%b %Y")])
    t.notes.append("Nothing is changed automatically. To move a student to the stop fee, add new fee terms on the "
                   "student page with the override left blank.")
    if no_stop_fee:
        t.notes.append(f"{no_stop_fee} students with an override are on stops that have no fee yet.")
    return t
