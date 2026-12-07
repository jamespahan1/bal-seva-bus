"""Double-entry journal. Balances are always derived from postings, never typed in.

Every approved payment, payment reversal, approved expense, expense reversal and transfer
posts one balanced JournalEntry whose `source` is unique, so posting is idempotent
(`post_all_missing` can be re-run safely, e.g. after a legacy import)."""
from __future__ import annotations

from ..i18n import N_, _
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from ..extensions import db
from ..models import (AcademicSession, Account, Expense, JournalEntry, JournalLine, OpeningBalance,
                      Payment, StudentEnrolment, Transfer)
from ..money import D, ZERO

DEFAULT_ACCOUNTS = [
    ("cash", N_("Cash"), "asset"),
    ("bank", N_("Bank"), "asset"),
    ("upi", N_("UPI"), "asset"),
    ("director", N_("Director account"), "asset"),
    ("unclassified", N_("Unclassified receipts"), "asset"),
    ("fee_income", N_("Transport fee income"), "income"),
    ("expenses", N_("Operating expenses"), "expense"),
    ("owner", N_("Owner drawings"), "equity"),
]
ASSET_CODES = ("cash", "bank", "upi", "director", "unclassified")
# Built-in payment modes: (code, label, account, needs reference, selectable, order)
DEFAULT_MODES = [("cash", "Cash", "cash", False, True, 1), ("upi", "UPI", "director", False, True, 2),
                 ("bank_transfer", N_("Bank Transfer"), "bank", True, True, 3), ("cheque", N_("Cheque"), "bank", True, True, 4),
                 ("other", N_("Other (unclassified)"), "unclassified", False, False, 9)]


class LedgerError(ValueError):
    pass


def account(code: str) -> Account:
    acc = db.session.scalar(select(Account).where(Account.code == code))
    if acc is None:
        spec = next((a for a in DEFAULT_ACCOUNTS if a[0] == code), None)
        if spec is None:
            raise LedgerError(_('Unknown account %(code)s', code=code))
        acc = Account(code=spec[0], name=spec[1], kind=spec[2])
        db.session.add(acc)
        db.session.flush()
    return acc


def ensure_accounts():
    for code, _n, _k in DEFAULT_ACCOUNTS:
        account(code)


def asset_accounts() -> list[Account]:
    ensure_accounts()
    order = {c: i for i, c in enumerate(ASSET_CODES)}
    accs = db.session.scalars(select(Account).where(Account.kind == "asset", Account.active.is_(True))).all()
    return sorted(accs, key=lambda a: order.get(a.code, 99))


def ensure_modes():
    from ..models import PaymentMode
    have = {m.code for m in db.session.scalars(select(PaymentMode))}
    for code, label, acc, ref, sel, order in DEFAULT_MODES:
        if code not in have:
            db.session.add(PaymentMode(code=code, label=label, account_code=acc, needs_reference=ref, selectable=sel,
                                       builtin=True, sort_order=order))
    db.session.flush()


def modes(selectable_only=False):
    from ..models import PaymentMode
    ensure_modes()
    q = select(PaymentMode).order_by(PaymentMode.sort_order, PaymentMode.label)
    if selectable_only:
        q = q.where(PaymentMode.selectable.is_(True))
    return db.session.scalars(q).all()


def selectable_modes() -> list[tuple[str, str]]:
    return [(m.code, m.label) for m in modes(selectable_only=True)]


def mode(code):
    from ..models import PaymentMode
    ensure_modes()
    return db.session.scalar(select(PaymentMode).where(PaymentMode.code == code))


def account_for_mode(code: str) -> Account:
    m = mode(code)
    return account(m.account_code if m else "unclassified")


def payment_asset_account(payment: Payment) -> Account:
    """The account currently holding this payment's money (after any mode corrections)."""
    entries = db.session.scalars(select(JournalEntry).where(JournalEntry.payment_id == payment.id,
                                                            JournalEntry.kind.in_(("fee", "fee_mode_change")))
                                 .order_by(JournalEntry.id)).all()
    holder = None
    for e in entries:
        for l in e.lines:
            if l.debit > 0 and l.account.kind == "asset":
                holder = l.account
    return holder or account_for_mode(payment.mode)


def _post(source, entry_date, kind, description, lines, **refs) -> JournalEntry:
    existing = db.session.scalar(select(JournalEntry).where(JournalEntry.source == source))
    if existing is not None:
        return existing
    debit = sum((D(l[1]) for l in lines), ZERO)
    credit = sum((D(l[2]) for l in lines), ZERO)
    if debit != credit or debit <= 0:
        raise LedgerError(_('Unbalanced journal entry %(source)s: %(debit)s != %(credit)s', source=source, debit=debit, credit=credit))
    entry = JournalEntry(source=source, entry_date=entry_date, kind=kind, description=(description or "")[:255], **refs)
    for acc, dr, cr, *rest in lines:
        entry.lines.append(JournalLine(account_id=acc.id, debit=D(dr), credit=D(cr),
                                       category_id=rest[0] if rest else None))
    db.session.add(entry)
    db.session.flush()
    return entry


def payment_bus_id(payment: Payment):
    enr = db.session.scalar(select(StudentEnrolment).where(StudentEnrolment.student_id == payment.student_id,
                                                           StudentEnrolment.session_id == payment.session_id))
    return (enr.bus_id if enr and enr.bus_id else None) or payment.student.bus_id


def post_payment(payment: Payment):
    if payment.amount <= 0:
        return None
    asset = account_for_mode(payment.mode)
    return _post(f"payment:{payment.id}", payment.paid_on, "fee", f"Fee receipt {payment.receipt_no}",
                 [(asset, payment.amount, 0), (account("fee_income"), 0, payment.amount)],
                 payment_id=payment.id, bus_id=payment_bus_id(payment))


def post_payment_reversal(payment: Payment):
    if payment.amount <= 0 or payment.reversal is None:
        return None
    post_payment(payment)  # make sure the original exists first
    asset = payment_asset_account(payment)
    when = payment.reversal.reversed_at.date() if payment.reversal.reversed_at else payment.paid_on
    return _post(f"payment-reversal:{payment.id}", when, "fee_reversal", f"Receipt {payment.receipt_no} cancelled",
                 [(account("fee_income"), payment.amount, 0), (asset, 0, payment.amount)],
                 payment_id=payment.id, bus_id=payment_bus_id(payment))


def post_expense(expense: Expense):
    if expense.paid_from_account_id is None:
        raise LedgerError(_('Choose the account the expense was paid from'))
    return _post(f"expense:{expense.id}", expense.expense_date, "expense",
                 f"{expense.category.name}: {expense.description or expense.vendor or ''}",
                 [(account("expenses"), expense.amount, 0, expense.category_id),
                  (expense.paid_from, 0, expense.amount)], expense_id=expense.id, bus_id=expense.bus_id)


def post_expense_reversal(expense: Expense):
    post_expense(expense)
    when = expense.reversed_at.date() if expense.reversed_at else expense.expense_date
    return _post(f"expense-reversal:{expense.id}", when, "expense_reversal",
                 f"Expense #{expense.id} reversed: {expense.reversal_reason or ''}",
                 [(expense.paid_from, expense.amount, 0), (account("expenses"), 0, expense.amount, expense.category_id)],
                 expense_id=expense.id, bus_id=expense.bus_id)


def post_transfer(t: Transfer):
    return _post(f"transfer:{t.id}", t.transfer_date, "transfer",
                 f"{t.from_account.name} -> {t.to_account.name}" + (f" ({t.reference})" if t.reference else ""),
                 [(t.to_account, t.amount, 0), (t.from_account, 0, t.amount)], transfer_id=t.id, bus_id=t.bus_id)


def post_transfer_reversal(t: Transfer):
    return _post(f"transfer-reversal:{t.id}", date.today(), "transfer_reversal",
                 f"Transfer #{t.id} reversed: {t.reversal_reason or ''}",
                 [(t.from_account, t.amount, 0), (t.to_account, 0, t.amount)], transfer_id=t.id, bus_id=t.bus_id)


def post_mode_change(payment: Payment, old: Account, new: Account, when: date, n: int):
    """Move a payment's money from the account of its old mode to the new one."""
    return _post(f"mode-change:{payment.id}:{n}", when, "fee_mode_change",
                 f"Receipt {payment.receipt_no}: mode corrected, {old.name} -> {new.name}",
                 [(new, payment.amount, 0), (old, 0, payment.amount)], payment_id=payment.id,
                 bus_id=payment_bus_id(payment))


def post_refund(settlement):
    """Held credit refunded to the parent: fee income is reduced and money leaves the account."""
    p = settlement.payment
    return _post(f"refund:{settlement.id}", settlement.settled_on, "fee_refund",
                 f"Refund of credit on {p.receipt_no}" + (f" ({settlement.reference})" if settlement.reference else ""),
                 [(account("fee_income"), settlement.amount, 0), (settlement.account, 0, settlement.amount)],
                 payment_id=p.id, bus_id=payment_bus_id(p))


def post_all_missing() -> int:
    """Idempotently post every financial event that has no journal entry yet."""
    ensure_accounts()
    before = db.session.scalar(select(func.count(JournalEntry.id)))
    for p in db.session.scalars(select(Payment)):
        post_payment(p)
        if p.status == "reversed":
            post_payment_reversal(p)
    for e in db.session.scalars(select(Expense).where(Expense.status.in_(("approved", "reversed")))):
        post_expense(e)
        if e.status == "reversed":
            post_expense_reversal(e)
    from ..models import CreditSettlement
    for cs in db.session.scalars(select(CreditSettlement).where(CreditSettlement.kind == "refund")):
        post_refund(cs)
    for t in db.session.scalars(select(Transfer)):
        post_transfer(t)
        if t.status == "reversed":
            post_transfer_reversal(t)
    return db.session.scalar(select(func.count(JournalEntry.id))) - before


# ---------------------------------------------------------------- balances

def session_range(sess: AcademicSession) -> tuple[date, date]:
    return date(sess.start_year, 6, 1), date(sess.start_year + 1, 5, 31)


def opening_balance(acc: Account, sess: AcademicSession) -> tuple[Decimal, bool]:
    """(amount, entered?) - 0 until the owner enters the real figure."""
    ob = db.session.scalar(select(OpeningBalance).where(OpeningBalance.account_id == acc.id,
                                                        OpeningBalance.session_id == sess.id))
    return (ob.amount, True) if ob else (ZERO, False)


def movement(acc: Account, start: date | None, end: date | None) -> tuple[Decimal, Decimal]:
    """(total debit, total credit) for an account between two dates (inclusive)."""
    q = select(func.coalesce(func.sum(JournalLine.debit), 0), func.coalesce(func.sum(JournalLine.credit), 0)) \
        .join(JournalEntry).where(JournalLine.account_id == acc.id)
    if start:
        q = q.where(JournalEntry.entry_date >= start)
    if end:
        q = q.where(JournalEntry.entry_date <= end)
    dr, cr = db.session.execute(q).one()
    return D(dr), D(cr)


def balance(acc: Account, sess: AcademicSession, as_of: date) -> Decimal:
    start, _end = session_range(sess)
    dr, cr = movement(acc, start, as_of)
    return opening_balance(acc, sess)[0] + dr - cr


@dataclass
class FlowRow:
    account: Account
    opening: Decimal
    received: Decimal
    spent: Decimal
    closing: Decimal
    opening_entered: bool


def cash_flow(sess: AcademicSession, start: date, end: date) -> list[FlowRow]:
    s0, _end = session_range(sess)
    rows = []
    for acc in asset_accounts():
        ob, entered = opening_balance(acc, sess)
        before_dr, before_cr = movement(acc, s0, start - timedelta(days=1)) if start > s0 else (ZERO, ZERO)
        opening = ob + before_dr - before_cr
        dr, cr = movement(acc, start, end)
        rows.append(FlowRow(acc, opening, dr, cr, opening + dr - cr, entered))
    return rows


def journal_is_balanced() -> bool:
    dr, cr = db.session.execute(select(func.coalesce(func.sum(JournalLine.debit), 0),
                                       func.coalesce(func.sum(JournalLine.credit), 0))).one()
    return D(dr) == D(cr)
