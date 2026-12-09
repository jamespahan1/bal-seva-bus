"""Expense register: categories, driver submissions, admin entry, approve/reject, reversal
and correction (never deletes), optional bus document expiry update."""
from __future__ import annotations

from ..i18n import N_, _
from datetime import date

from sqlalchemy import select

from ..extensions import db
from ..models import Account, Bus, Expense, ExpenseCategory, FuelEntry, utcnow
from ..money import D
from . import audit, ledger
from .fees import today

DEFAULT_CATEGORIES = [
    (N_("Diesel/Petrol"), None, True), (N_("Maintenance"), None, False), (N_("Servicing"), None, False),
    (N_("Engine repairs"), None, False), (N_("Tyres"), None, False), (N_("Batteries"), None, False),
    (N_("Insurance"), "insurance", False), (N_("Permits"), "permit", False), (N_("Fitness certificates"), "fitness", False),
    (N_("PUC"), "puc", False), (N_("Miscellaneous"), None, False),
]
DOC_FIELDS = {"insurance": ("insurance_no", "insurance_expiry"), "permit": ("permit_no", "permit_expiry"),
              "fitness": ("fitness_no", "fitness_expiry"), "puc": ("puc_no", "puc_expiry")}


class ExpenseError(ValueError):
    pass


def ensure_categories():
    have = {c.name for c in db.session.scalars(select(ExpenseCategory))}
    for i, (name, doc, fuel) in enumerate(DEFAULT_CATEGORIES):
        if name not in have:
            db.session.add(ExpenseCategory(name=name, document_field=doc, is_fuel=fuel, sort_order=i))
    db.session.flush()


def categories(active_only=True):
    ensure_categories()
    q = select(ExpenseCategory).order_by(ExpenseCategory.sort_order, ExpenseCategory.name)
    if active_only:
        q = q.where(ExpenseCategory.active.is_(True))
    return db.session.scalars(q).all()


def fuel_category() -> ExpenseCategory:
    ensure_categories()
    return db.session.scalar(select(ExpenseCategory).where(ExpenseCategory.is_fuel.is_(True))
                             .order_by(ExpenseCategory.sort_order))


def _validate(expense: Expense):
    if expense.amount is None or expense.amount <= 0:
        raise ExpenseError(_('Enter an amount greater than zero'))
    if expense.expense_date is None:
        raise ExpenseError(_('Enter the expense date'))
    if expense.expense_date > today():
        raise ExpenseError(_('The expense date cannot be in the future'))
    if expense.category_id is None:
        raise ExpenseError(_('Choose a category'))
    _writable(expense.expense_date)


def _writable(d):
    """Expenses dated in a closed session are refused unless the owner allowed changes to it."""
    from .sessions import SessionLocked, ensure_date_writable
    try:
        ensure_date_writable(d)
    except SessionLocked as exc:
        raise ExpenseError(str(exc)) from exc


def fill(expense: Expense, form, allow_account=True):
    try:
        expense.expense_date = date.fromisoformat(form.get("expense_date")) if form.get("expense_date") else None
        expense.amount = D(form.get("amount")) if form.get("amount") else None
        expense.document_expiry = date.fromisoformat(form["document_expiry"]) if form.get("document_expiry") else None
    except ValueError:
        raise ExpenseError(_('Check the date and amount'))
    expense.category_id = int(form["category_id"]) if (form.get("category_id") or "").isdigit() else None
    expense.description = (form.get("description") or "").strip() or None
    expense.vendor = (form.get("vendor") or "").strip()[:120] or None
    expense.document_no = (form.get("document_no") or "").strip()[:60] or None
    if allow_account and (form.get("paid_from") or "").strip():
        expense.paid_from_account_id = ledger.account(form["paid_from"]).id if form["paid_from"] in ledger.ASSET_CODES else None
    _validate(expense)


def submit_by_driver(user, bus: Bus, form, bill_file, client_key=None) -> Expense:
    if client_key:
        existing = db.session.scalar(select(Expense).where(Expense.client_key == client_key))
        if existing is not None:
            return existing
    e = Expense(bus_id=bus.id, driver_id=user.driver_id, source="driver", status="pending", submitted_by_id=user.id,
                bill_file_id=bill_file.id if bill_file else None, client_key=client_key)
    fill(e, form, allow_account=False)
    cat = db.session.get(ExpenseCategory, e.category_id)
    if cat is None or cat.is_fuel:
        raise ExpenseError(_("Use 'Fuel fill' for fuel bills"))
    db.session.add(e)
    db.session.flush()
    audit.record("create", e, f"Driver expense #{e.id} submitted: {cat.name} {e.amount}", actor=user)
    from . import push
    push.notify_admins(N_("New bill to approve"), f"{user.name}: {cat.name} Rs {e.amount}", f"/expenses/{e.id}")
    return e


def create_by_admin(actor, form, bill_file=None) -> Expense:
    e = Expense(source="admin", status="pending", submitted_by_id=actor.id,
                bill_file_id=bill_file.id if bill_file else None)
    e.bus_id = int(form["bus_id"]) if (form.get("bus_id") or "").isdigit() else None
    e.driver_id = int(form["driver_id"]) if (form.get("driver_id") or "").isdigit() else None
    fill(e, form)
    db.session.add(e)
    db.session.flush()
    audit.record("create", e, f"Expense #{e.id} entered: {e.category.name} {e.amount}", actor=actor)
    approve(e, actor, form)
    return e


def approve(e: Expense, actor, form=None):
    if e.status != "pending":
        raise ExpenseError(_('Only pending expenses can be approved'))
    _writable(e.expense_date)
    before = audit.snapshot(e, ["amount", "category_id", "expense_date", "paid_from_account_id", "bus_id"])
    if form is not None and form.get("amount"):
        fill(e, form)  # admin correction while approving
        if "bus_id" in form:
            e.bus_id = int(form["bus_id"]) if (form.get("bus_id") or "").isdigit() else None
        if "driver_id" in form:
            e.driver_id = int(form["driver_id"]) if (form.get("driver_id") or "").isdigit() else None
        db.session.flush()
        db.session.refresh(e, ["bus", "category", "paid_from"])
    if e.paid_from_account_id is None:
        raise ExpenseError(_('Choose the account it was paid from (cash / bank / UPI)'))
    e.status = "approved"
    e.approved_by_id = actor.id
    e.approved_at = utcnow()
    db.session.flush()
    ledger.post_expense(e)
    _update_bus_document(e, actor)
    if e.source == "driver" and e.submitted_by is not None:
        from . import push
        push.notify_users([e.submitted_by], N_("Bill approved"), f"{e.category.name}: Rs {e.amount}", "/driver/expenses")
    after = audit.snapshot(e, list(before))
    audit.record("approve", e, f"Expense #{e.id} approved: {e.category.name} {e.amount}"
                 + (" (corrected)" if before != after else ""), before=before, after=after, actor=actor)


def _update_bus_document(e: Expense, actor):
    field = e.category.document_field if e.category else None
    if not field or not e.bus or not e.document_expiry:
        return
    no_attr, exp_attr = DOC_FIELDS[field]
    before = {no_attr: getattr(e.bus, no_attr), exp_attr: getattr(e.bus, exp_attr)}
    setattr(e.bus, exp_attr, e.document_expiry)
    if e.document_no:
        setattr(e.bus, no_attr, e.document_no)
    audit.record("update", e.bus, f"Bus {e.bus.name} {field} updated from expense #{e.id}", before=before,
                 after={no_attr: getattr(e.bus, no_attr), exp_attr: getattr(e.bus, exp_attr)}, actor=actor)


def reject(e: Expense, actor, reason: str):
    if e.status != "pending":
        raise ExpenseError(_('Only pending expenses can be rejected'))
    if not (reason or "").strip():
        raise ExpenseError(_('A reason is required to reject'))
    e.status = "rejected"
    e.reject_reason = reason.strip()[:255]
    audit.record("reject", e, f"Expense #{e.id} rejected: {reason}"[:255], actor=actor)
    if e.source == "driver" and e.submitted_by is not None:
        from . import push
        push.notify_users([e.submitted_by], N_("Bill rejected"), reason[:120], "/driver/expenses")


def reverse(e: Expense, actor, reason: str):
    """Cancel an approved expense. It stays in the register; a reversal posting undoes it."""
    if e.status != "approved":
        raise ExpenseError(_('Only approved expenses can be reversed'))
    _writable(e.expense_date)
    if not (reason or "").strip():
        raise ExpenseError(_('A reason is required'))
    if e.fuel_entry_id and e.source == "fuel":
        pass  # the fuel entry keeps its history; its expense is cancelled
    e.status = "reversed"
    e.reversal_reason = reason.strip()[:255]
    e.reversed_by_id = actor.id
    e.reversed_at = utcnow()
    db.session.flush()
    ledger.post_expense_reversal(e)
    audit.record("reverse", e, f"Expense #{e.id} reversed: {reason}"[:255], actor=actor,
                 before={"status": "approved"}, after={"status": "reversed"})


def correct(e: Expense, actor, form, reason: str) -> Expense:
    """Correction of an approved expense = reversal + a new approved expense linked to it."""
    reverse(e, actor, f"Corrected: {reason}")
    new = Expense(bus_id=e.bus_id, driver_id=e.driver_id, category_id=e.category_id, source=e.source,
                  status="pending", submitted_by_id=actor.id, bill_file_id=e.bill_file_id,
                  paid_from_account_id=e.paid_from_account_id, corrects_expense_id=e.id,
                  expense_date=e.expense_date, amount=e.amount, description=e.description, vendor=e.vendor)
    if (form.get("bus_id") or "").isdigit():
        new.bus_id = int(form["bus_id"])
    fill(new, {**{"expense_date": e.expense_date.isoformat(), "amount": str(e.amount),
                  "category_id": str(e.category_id), "description": e.description or "", "vendor": e.vendor or ""},
               **{k: v for k, v in form.items() if v not in (None, "")}})
    db.session.add(new)
    db.session.flush()
    audit.record("create", new, f"Expense #{new.id} corrects #{e.id}", actor=actor)
    approve(new, actor)
    return new


def create_fuel_expense(entry: FuelEntry, actor, paid_from: Account | None) -> Expense:
    e = Expense(expense_date=entry.fill_date, bus_id=entry.bus_id, driver_id=entry.driver_id,
                category_id=fuel_category().id, amount=entry.amount, status="pending", source="fuel",
                fuel_entry_id=entry.id, bill_file_id=entry.bill_file_id, submitted_by_id=entry.submitted_by_id,
                vendor=entry.pump_name, paid_from_account_id=(paid_from or ledger.account("cash")).id,
                description=f"{entry.fuel_type or 'Fuel'} {entry.litres} L" + (f", bill {entry.bill_no}" if entry.bill_no else ""))
    db.session.add(e)
    db.session.flush()
    approve(e, actor)
    return e
