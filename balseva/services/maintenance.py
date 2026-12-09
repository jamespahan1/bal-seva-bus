"""Service & maintenance log (item 18): each service or repair of a bus, with its bills and the next service due.

Expense sync: an entry with an amount has exactly one approved Expense (category "Maintenance", source "service",
Expense.service_entry_id -> the entry), posted to the ledger like any other expense, so it shows once in the
Expenses tab, the accounts and the reports. Expenses are never deleted (the app's rule), so:
* editing the amount, date, bus or paid-from account reverses the old expense and posts a new one (corrects_expense_id
  links them); editing only the garage or the work done updates the expense text in place;
* removing the amount or deleting the entry reverses its expense.
An expense that already exists (a driver's approved maintenance bill, or one entered in Expenses) can be turned into
a service entry: it is linked, not copied. A linked expense can only be changed from its service entry.

Next service due: by date and/or by km. The bus's km now is its latest odometer reading (drivers' start/end
readings, or an approved fuel fill's odometer). A bus is listed when the service is due within 7 days or 500 km,
or overdue.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..i18n import _
from ..models import (SERVICE_TYPE_LABELS, SERVICE_TYPES, Bus, Expense, ExpenseCategory, FuelEntry, OdometerReading,
                      ServiceEntry, ServiceEntryFile, utcnow)
from ..money import D
from . import audit, ledger
from . import expenses as exp
from .fees import today
from .uploads import UploadError, store_upload

CATEGORY = "Maintenance"  # the existing maintenance expense category (services/expenses.DEFAULT_CATEGORIES)
DUE_DAYS = 7
DUE_KM = Decimal(500)
MAX_FILES = 10
MONEY_FIELDS = ("amount", "service_date", "bus_id", "paid_from_account_id")


class ServiceError(ValueError):
    pass


def _writable(d):
    """Entries dated in a closed session are refused, like their expenses (services/sessions.py)."""
    from .sessions import SessionLocked, ensure_date_writable
    try:
        ensure_date_writable(d)
    except SessionLocked as exc:
        raise ServiceError(str(exc)) from exc


def _money(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except exp.ExpenseError as exc:
        raise ServiceError(str(exc)) from exc


def category() -> ExpenseCategory:
    exp.ensure_categories()
    cat = db.session.scalar(select(ExpenseCategory).where(ExpenseCategory.name == CATEGORY))
    if cat is None:  # renamed or removed by the office: recreate it
        cat = ExpenseCategory(name=CATEGORY, sort_order=1)
        db.session.add(cat)
        db.session.flush()
    return cat


def entries(bus_id=None, start=None, end=None, service_type=None):
    q = (select(ServiceEntry).where(ServiceEntry.deleted_at.is_(None))
         .options(selectinload(ServiceEntry.bus), selectinload(ServiceEntry.files), selectinload(ServiceEntry.paid_from))
         .order_by(ServiceEntry.service_date.desc(), ServiceEntry.id.desc()))
    if bus_id:
        q = q.where(ServiceEntry.bus_id == bus_id)
    if start:
        q = q.where(ServiceEntry.service_date >= start)
    if end:
        q = q.where(ServiceEntry.service_date <= end)
    if service_type:
        q = q.where(ServiceEntry.service_type == service_type)
    return db.session.scalars(q).all()


def expense_of(entry: ServiceEntry) -> Expense | None:
    """The entry's live (approved) expense."""
    return db.session.scalars(select(Expense).where(Expense.service_entry_id == entry.id, Expense.status == "approved")
                              .order_by(Expense.id.desc())).first()


def expenses_by_entry(entry_ids) -> dict[int, Expense]:
    out = {}
    for e in db.session.scalars(select(Expense).where(Expense.service_entry_id.in_(list(entry_ids) or [-1]),
                                                      Expense.status == "approved")):
        out[e.service_entry_id] = e
    return out


def linkable_expense(expense_id) -> Expense:
    """An approved, non-fuel expense with a bus that is not linked to a service entry yet."""
    e = db.session.get(Expense, int(expense_id)) if str(expense_id or "").isdigit() else None
    if e is None:
        raise ServiceError(_("Expense not found"))
    if e.status != "approved":
        raise ServiceError(_("Only an approved expense can become a service entry"))
    if e.service_entry_id:
        raise ServiceError(_("This expense is already linked to service entry #%(id)s", id=e.service_entry_id))
    if e.fuel_entry_id or (e.category and e.category.is_fuel):
        raise ServiceError(_("A fuel expense cannot become a service entry"))
    if not e.bus_id:
        raise ServiceError(_("Set the bus on the expense first (Correct), then make the service entry"))
    return e


# ---------------------------------------------------------------- form

def _date(v, msg):
    v = (v or "").strip()
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise ServiceError(msg)


def _num(v, msg):
    v = (v or "").strip().replace(",", "")
    if not v:
        return None
    try:
        n = Decimal(v)
    except InvalidOperation:
        raise ServiceError(msg)
    if not n.is_finite() or n < 0:
        raise ServiceError(msg)
    return n


def _fill(entry: ServiceEntry, form, linked: Expense | None = None):
    bus_id = form.get("bus_id")
    entry.bus_id = int(bus_id) if str(bus_id or "").isdigit() else None
    if entry.bus_id is None or db.session.get(Bus, entry.bus_id) is None:
        raise ServiceError(_("Choose the bus"))
    entry.service_date = _date(form.get("service_date"), _("Check the date"))
    if entry.service_date is None:
        raise ServiceError(_("Enter the date"))
    if entry.service_date > today():
        raise ServiceError(_("The date cannot be in the future"))
    _writable(entry.service_date)
    st = (form.get("service_type") or "").strip()
    if st not in SERVICE_TYPES:
        raise ServiceError(_("Choose the type of work"))
    entry.service_type = st
    entry.garage = (form.get("garage") or "").strip()[:120] or None
    entry.work_done = (form.get("work_done") or "").strip() or None
    entry.odometer_km = _num(form.get("odometer_km"), _("Check the odometer reading"))
    if linked is not None:
        entry.amount, entry.paid_from_account_id = linked.amount, linked.paid_from_account_id
    else:
        amount = _num(form.get("amount"), _("Check the amount"))
        entry.amount = D(amount) if amount else None
        code = (form.get("paid_from") or "").strip()
        entry.paid_from_account_id = ledger.account(code).id if code in ledger.ASSET_CODES else None
        if entry.amount and entry.paid_from_account_id is None:
            raise ServiceError(_("Choose the account it was paid from (cash / bank / UPI)"))
    entry.next_due_date = _date(form.get("next_due_date"), _("Check the next service date"))
    entry.next_due_km = _num(form.get("next_due_km"), _("Check the next service km"))
    if entry.next_due_date and entry.next_due_date <= entry.service_date:
        raise ServiceError(_("The next service date must be after the service date"))
    if entry.next_due_km is not None and entry.odometer_km is not None and entry.next_due_km <= entry.odometer_km:
        raise ServiceError(_("The next service km must be more than the odometer reading"))


def _add_files(entry: ServiceEntry, uploads, actor):
    uploads = [u for u in (uploads or []) if u and getattr(u, "filename", None)]
    if len(entry.files) + len(uploads) > MAX_FILES:
        raise ServiceError(_("At most %(num)s bills per entry", num=MAX_FILES))
    pos = max((f.position for f in entry.files), default=0)
    for up in uploads:
        try:
            sf = store_upload(up, "service_bill", allow_pdf=True, user=actor)
        except UploadError as exc:
            raise ServiceError(f"{up.filename}: {exc}")
        pos += 1
        entry.files.append(ServiceEntryFile(file_id=sf.id, position=pos))


def _description(entry: ServiceEntry) -> str:
    label = str(SERVICE_TYPE_LABELS[entry.service_type])
    return f"{label}: {entry.work_done}"[:500] if entry.work_done else label


def _snap(entry):
    out = audit.snapshot(entry, ["bus_id", "service_date", "service_type", "garage", "odometer_km", "work_done", "amount",
                                 "paid_from_account_id", "next_due_date", "next_due_km"])
    out["files"] = [f.file_id for f in entry.files]
    return out


# ---------------------------------------------------------------- expense sync

def _post_expense(entry: ServiceEntry, actor, corrects: Expense | None = None) -> Expense:
    e = Expense(expense_date=entry.service_date, bus_id=entry.bus_id, driver_id=entry.bus.driver_id if entry.bus else None,
                category_id=category().id, amount=entry.amount, status="pending", source="service",
                service_entry_id=entry.id, paid_from_account_id=entry.paid_from_account_id,
                bill_file_id=entry.files[0].file_id if entry.files else None, submitted_by_id=actor.id,
                vendor=entry.garage, description=_description(entry),
                corrects_expense_id=corrects.id if corrects else None)
    db.session.add(e)
    db.session.flush()
    audit.record("create", e, f"Expense #{e.id} from service entry #{entry.id}", actor=actor)
    exp.approve(e, actor)
    return e


def _sync(entry: ServiceEntry, actor, before: dict | None, reason: str) -> Expense | None:
    """Make the entry's expense match it: create, re-post (reverse + new), update text, or reverse."""
    cur = expense_of(entry)
    if not entry.amount:
        if cur is not None:
            exp.reverse(cur, actor, reason, from_service=True)
        return None
    if cur is None:
        return _post_expense(entry, actor)
    money_changed = (cur.amount != entry.amount or cur.expense_date != entry.service_date or cur.bus_id != entry.bus_id
                     or cur.paid_from_account_id != entry.paid_from_account_id)
    if money_changed:
        exp.reverse(cur, actor, reason, from_service=True)
        return _post_expense(entry, actor, corrects=cur)
    first_bill = entry.files[0].file_id if entry.files else None
    text_before = (cur.vendor, cur.description, cur.bill_file_id)
    cur.vendor, cur.description = entry.garage, _description(entry)
    if first_bill and not cur.bill_file_id:
        cur.bill_file_id = first_bill
    if text_before != (cur.vendor, cur.description, cur.bill_file_id):
        audit.record("update", cur, f"Expense #{cur.id} text updated from service entry #{entry.id}",
                     before=dict(zip(("vendor", "description", "bill_file_id"), text_before)),
                     after={"vendor": cur.vendor, "description": cur.description, "bill_file_id": cur.bill_file_id},
                     actor=actor)
    return cur


# ---------------------------------------------------------------- changes

def create(form, uploads, actor, link_expense_id=None) -> ServiceEntry:
    linked = linkable_expense(link_expense_id) if link_expense_id else None
    entry = ServiceEntry(created_by_id=actor.id, updated_by_id=actor.id)
    _fill(entry, form, linked)
    db.session.add(entry)
    _add_files(entry, uploads, actor)
    db.session.flush()
    if linked is not None:
        if linked.bus_id and linked.bus_id != entry.bus_id:
            raise ServiceError(_("The expense is for another bus"))
        if linked.expense_date != entry.service_date:
            entry.service_date = linked.expense_date  # the money was spent that day; keep the ledger date
        linked.service_entry_id = entry.id
        if not entry.files and linked.bill_file_id:
            entry.files.append(ServiceEntryFile(file_id=linked.bill_file_id, position=1))
        db.session.flush()
        audit.record("create", entry, f"Service entry #{entry.id} for bus {entry.bus.name} from expense #{linked.id}",
                     actor=actor)
        audit.record("update", linked, f"Expense #{linked.id} linked to service entry #{entry.id}",
                     before={"service_entry_id": None}, after={"service_entry_id": entry.id}, actor=actor)
        return entry
    audit.record("create", entry, f"Service entry #{entry.id} for bus {entry.bus.name}: {entry.service_type} "
                 f"{entry.amount or ''}", actor=actor)
    _money(_sync, entry, actor, None, f"Service entry #{entry.id}")
    return entry


def update(entry: ServiceEntry, form, uploads, actor, remove_file_ids=()) -> ServiceEntry:
    if entry.deleted_at is not None:
        raise ServiceError(_("This entry was deleted"))
    _writable(entry.service_date)
    before = _snap(entry)
    _fill(entry, form)
    remove = {int(i) for i in remove_file_ids if str(i).isdigit()}
    entry.files = [f for f in entry.files if f.id not in remove]
    _add_files(entry, uploads, actor)
    entry.updated_by_id = actor.id
    db.session.flush()
    audit.record("update", entry, f"Service entry #{entry.id} edited", before=before, after=_snap(entry), actor=actor)
    _money(_sync, entry, actor, before, f"Service entry #{entry.id} edited")
    return entry


def delete(entry: ServiceEntry, actor) -> None:
    if entry.deleted_at is not None:
        raise ServiceError(_("This entry was deleted"))
    _writable(entry.service_date)
    cur = expense_of(entry)
    if cur is not None:
        _money(exp.reverse, cur, actor, f"Service entry #{entry.id} deleted", from_service=True)
    entry.deleted_at = utcnow()
    entry.updated_by_id = actor.id
    db.session.flush()
    audit.record("delete", entry, f"Service entry #{entry.id} deleted" + (f", expense #{cur.id} reversed" if cur else ""),
                 before=_snap(entry), actor=actor)


# ---------------------------------------------------------------- next service due

def current_km(bus_id: int) -> tuple[Decimal | None, date | None]:
    """The bus's latest odometer: a driver's reading or an approved fuel fill, whichever is later (then higher)."""
    best = None
    for r in db.session.scalars(select(OdometerReading).where(OdometerReading.bus_id == bus_id)
                                .order_by(OdometerReading.day.desc()).limit(2)):
        cand = (r.day, r.km)
        best = cand if best is None or cand > best else best
    f = db.session.scalars(select(FuelEntry).where(FuelEntry.bus_id == bus_id, FuelEntry.status == "approved",
                                                   FuelEntry.odometer_km.is_not(None), FuelEntry.fill_date.is_not(None))
                           .order_by(FuelEntry.fill_date.desc(), FuelEntry.odometer_km.desc()).limit(1)).first()
    if f is not None:
        cand = (f.fill_date, f.odometer_km)
        best = cand if best is None or cand > best else best
    return (best[1], best[0]) if best else (None, None)


@dataclass
class Due:
    entry: ServiceEntry
    km_now: Decimal | None
    km_on: date | None
    days_left: int | None
    km_left: Decimal | None

    @property
    def state(self) -> str:
        """overdue | soon | later"""
        if (self.days_left is not None and self.days_left < 0) or (self.km_left is not None and self.km_left < 0):
            return "overdue"
        if (self.days_left is not None and self.days_left <= DUE_DAYS) or (self.km_left is not None and self.km_left <= DUE_KM):
            return "soon"
        return "later"


def next_due(bus_id: int) -> Due | None:
    """The bus's latest entry that sets a next service (a later tyre change without one does not cancel it)."""
    entry = db.session.scalars(select(ServiceEntry).where(
        ServiceEntry.bus_id == bus_id, ServiceEntry.deleted_at.is_(None),
        (ServiceEntry.next_due_date.is_not(None)) | (ServiceEntry.next_due_km.is_not(None)))
        .order_by(ServiceEntry.service_date.desc(), ServiceEntry.id.desc())).first()
    if entry is None:
        return None
    km_now, km_on = current_km(bus_id)
    days_left = (entry.next_due_date - today()).days if entry.next_due_date else None
    km_left = (entry.next_due_km - km_now) if (entry.next_due_km is not None and km_now is not None) else None
    return Due(entry, km_now, km_on, days_left, km_left)


def due_list(include_later=False) -> list[Due]:
    out = []
    for bus in db.session.scalars(select(Bus).where(Bus.active.is_(True)).order_by(Bus.name)):
        d = next_due(bus.id)
        if d is not None and (include_later or d.state != "later"):
            out.append(d)
    rank = {"overdue": 0, "soon": 1, "later": 2}
    return sorted(out, key=lambda d: (rank[d.state], d.days_left if d.days_left is not None else 9999,
                                      d.km_left if d.km_left is not None else Decimal(10 ** 9)))


def _qty(v: Decimal) -> str:
    v = v.normalize()
    return f"{v:f}" if v == v.to_integral() else f"{v.quantize(Decimal('0.1')):f}"


def summary_lines() -> list[str]:
    """Short English lines for the owner's daily summary notification."""
    out = []
    for d in due_list():
        bits = []
        if d.days_left is not None:
            bits.append(f"{-d.days_left} days overdue" if d.days_left < 0 else
                        ("today" if d.days_left == 0 else f"in {d.days_left} days"))
        if d.km_left is not None:
            bits.append(f"{_qty(-d.km_left)} km overdue" if d.km_left < 0 else f"in {_qty(d.km_left)} km")
        out.append(f"{d.entry.bus.name} service due " + (", ".join(bits) or "(no km reading)"))
    return out


def km_window_hint() -> str:
    return _("Listed when due within %(days)s days or %(km)s km, or overdue", days=DUE_DAYS, km=int(DUE_KM))


