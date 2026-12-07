"""Held-credit review: payments whose money exceeded what they settled (mostly from the old app,
which ignored over-settlement). Each case is resolved by the owner: apply to next dues, refund
from an account, write off (keep as income), or reverse a duplicate entry. Nothing is deleted."""
from __future__ import annotations

from ..i18n import _, ldate
import re
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import CreditSettlement, Payment, Student
from ..money import D, ZERO
from . import audit, ledger
from .fees import apply_credit, today
from .payments import PaymentError, reverse_payment


@dataclass
class Case:
    """One student in one session with held credit on one or more payments."""
    student: Student
    session: object
    held_payments: list = field(default_factory=list)
    rows: list = field(default_factory=list)  # (payment, month label, held amount, likely_duplicate)

    @property
    def held(self):
        return sum((p.unallocated for p in self.held_payments), ZERO)

    @property
    def likely_duplicates(self):
        return [r[0] for r in self.rows if r[3]]

    @property
    def key(self):
        return f"{self.student.id}-{self.session.id}"


def _month_label(p: Payment) -> str:
    m = re.match(r"Legacy charge month: (.+)", p.notes or "")
    if m:
        return m.group(1)
    months = sorted({(a.charge.period, a.charge.kind) for a in p.allocations if a.released_at is None})
    return ", ".join(_("Previous balance") if k == "opening" else ldate(d, "%B") for d, k in months) or "-"


def cases() -> list[Case]:
    held = db.session.scalars(select(Payment).where(Payment.credit_hold.is_(True), Payment.status == "active")
                              .options(selectinload(Payment.allocations), selectinload(Payment.student))
                              .order_by(Payment.paid_on, Payment.id)).all()
    groups: dict = {}
    for p in held:
        if p.unallocated <= 0:
            continue
        case = groups.setdefault((p.student_id, p.session_id), Case(p.student, p.session))
        case.held_payments.append(p)
    for case in groups.values():
        labels = {_month_label(p) for p in case.held_payments}
        siblings = db.session.scalars(select(Payment).where(Payment.student_id == case.student.id,
                                                            Payment.session_id == case.session.id,
                                                            Payment.status == "active")
                                      .order_by(Payment.paid_on, Payment.id)).all()
        held_ids = {p.id for p in case.held_payments}
        for q in siblings:
            label = _month_label(q)
            if label not in labels:
                continue
            held_amt = q.unallocated if q.id in held_ids else ZERO
            # likely duplicate: wholly held and another payment for the same month has the same amount
            dup = q.id in held_ids and held_amt == q.amount and any(
                o.id != q.id and _month_label(o) == label and o.amount == q.amount for o in siblings)
            case.rows.append((q, label, held_amt, dup))
    return sorted(groups.values(), key=lambda c: (c.session.start_year, c.student.name))


def find_case(student_id: int, session_id: int) -> Case | None:
    return next((c for c in cases() if c.student.id == student_id and c.session.id == session_id), None)


def _spread(case: Case, amount):
    """Split an amount over the case's held payments, oldest first."""
    amount = D(amount)
    if amount <= 0 or amount > case.held:
        raise PaymentError(_('Amount must be between 0 and the held credit (%(held)s)', held=case.held))
    out = []
    for p in case.held_payments:
        take = min(amount, p.unallocated)
        if take > 0:
            out.append((p, take))
            amount -= take
        if amount <= 0:
            break
    return out


def apply_case(case: Case, actor, reason=None):
    for p in case.held_payments:
        apply_to_dues(p, actor, reason)


def refund_case(case: Case, actor, amount, account_code, reference, reason, when=None):
    return [refund(p, actor, part, account_code, reference, reason, when) for p, part in _spread(case, amount)]


def write_off_case(case: Case, actor, amount, reason):
    return [write_off(p, actor, part, reason) for p, part in _spread(case, amount)]


def _guard(p: Payment, amount):
    if not p.credit_hold or p.status != "active":
        raise PaymentError(_('This payment has no held credit'))
    if amount <= 0 or amount > p.unallocated:
        raise PaymentError(_('Amount must be between 0 and the held credit (%(unallocated)s)', unallocated=p.unallocated))


def apply_to_dues(p: Payment, actor, reason=None):
    _guard(p, p.unallocated)
    held = p.unallocated
    p.credit_hold = False
    db.session.flush()
    apply_credit(p.student)
    audit.record("update", p, f"Held credit {held} on {p.receipt_no} released to apply to dues"
                 + (f": {reason}" if reason else ""), before={"credit_hold": True}, after={"credit_hold": False},
                 actor=actor)


def refund(p: Payment, actor, amount, account_code, reference, reason, when: date | None = None):
    amount = D(amount)
    _guard(p, amount)
    if account_code not in ledger.ASSET_CODES:
        raise PaymentError(_('Choose the account the refund is paid from'))
    if not (reason or "").strip():
        raise PaymentError(_('A reason is required'))
    s = CreditSettlement(payment=p, kind="refund", amount=amount, account_id=ledger.account(account_code).id,
                         reference=(reference or "").strip() or None, reason=reason.strip()[:255],
                         settled_on=when or today(), created_by_id=actor.id)
    db.session.add(s)
    db.session.flush()
    ledger.post_refund(s)
    audit.record("create", s, f"Refund {amount} of held credit on {p.receipt_no} from {account_code}: {reason}"[:255],
                 actor=actor)
    return s


def write_off(p: Payment, actor, amount, reason):
    amount = D(amount)
    _guard(p, amount)
    if not (reason or "").strip():
        raise PaymentError(_('A reason is required'))
    s = CreditSettlement(payment=p, kind="write_off", amount=amount, reason=reason.strip()[:255],
                         settled_on=today(), created_by_id=actor.id)
    db.session.add(s)
    db.session.flush()
    audit.record("create", s, f"Held credit {amount} on {p.receipt_no} written off (kept as income): {reason}"[:255],
                 actor=actor)
    return s


def reverse_duplicate(p: Payment, actor, reason):
    if p.unallocated != p.amount:
        raise PaymentError(_('Only a payment that is entirely held credit can be reversed as a duplicate; use refund or write-off for part of a payment'))
    return reverse_payment(p, f"Duplicate entry: {reason}" if reason else "", actor)
