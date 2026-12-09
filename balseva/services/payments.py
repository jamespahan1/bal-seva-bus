"""Payments: receipt numbers, recording, allocation, reversal, driver submissions."""
from __future__ import annotations

from ..i18n import N_, _, lmonth
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import (AcademicSession, JournalEntry, Payment, PaymentReversal,
                      PaymentSubmission, ReceiptCounter, Student, utcnow)
from ..money import D, ZERO
from . import audit
from .fees import (_charge_order, _charges_for, add_adjustment, apply_credit, current_month, current_session,
                   opening_label, session_for_date, student_balance, sync_student, today)


class PaymentError(ValueError):
    pass


class DuplicateWarning(PaymentError):
    """A payment with the same signature exists; the caller must confirm explicitly."""

    def __init__(self, existing: Payment):
        super().__init__(f"Possible duplicate of receipt {existing.receipt_no} "
                         f"({existing.paid_on:%d %b %Y}, {existing.amount})")
        self.existing = existing


# ---------------------------------------------------------------- receipt numbers

def receipt_series(session: AcademicSession, legacy=False) -> str:
    return f"{'BSL' if legacy else 'BS'}/{session.short}"


def next_receipt_number(series: str) -> int:
    """Atomically take the next number in a series.

    The counter row is created if missing (INSERT .. ON CONFLICT DO NOTHING), then
    incremented with a single UPDATE .. RETURNING. On PostgreSQL the UPDATE takes a
    row lock held until commit (equivalent to SELECT .. FOR UPDATE + UPDATE), so two
    concurrent transactions can never get the same number; on SQLite the UPDATE takes
    the database write lock (transactions begin IMMEDIATE, see app factory)."""
    dialect = db.session.get_bind().dialect.name
    ins = (pg_insert if dialect == "postgresql" else sqlite_insert)(ReceiptCounter)
    db.session.execute(ins.values(series=series, last_no=0).on_conflict_do_nothing(index_elements=["series"]))
    return db.session.execute(
        update(ReceiptCounter).where(ReceiptCounter.series == series)
        .values(last_no=ReceiptCounter.last_no + 1).returning(ReceiptCounter.last_no)
    ).scalar_one()


def format_receipt(series: str, number: int, width=5) -> str:
    return f"{series}/{number:0{width}d}"


def new_receipt_no(session: AcademicSession, legacy=False) -> str:
    series = receipt_series(session, legacy)
    return format_receipt(series, next_receipt_number(series), 4 if legacy else 5)


# ---------------------------------------------------------------- recording

def _writable(session: AcademicSession | None):
    """A closed session takes no new payments or corrections unless the owner allowed changes."""
    from .sessions import SessionLocked, ensure_writable
    try:
        ensure_writable(session)
    except SessionLocked as exc:
        raise PaymentError(str(exc)) from exc


def payment_signature(student_id, amount, discount, mode, reference, paid_on) -> str:
    return "|".join([str(student_id), str(D(amount)), str(D(discount)), mode or "",
                     (reference or "").strip().lower(), paid_on.isoformat()])


def _lock_student(student: Student):
    """Serialise allocation work per student (row lock on PostgreSQL)."""
    if db.session.get_bind().dialect.name == "postgresql":
        db.session.execute(select(Student.id).where(Student.id == student.id).with_for_update())


@dataclass
class Recorded:
    payment: Payment
    replayed: bool = False  # True when the idempotency key matched an existing payment


def record_payment(student: Student, amount, mode: str, paid_on: date | None = None, discount=0,
                   reference: str | None = None, actor=None, source="counter", idempotency_key=None,
                   confirm_duplicate=False, notes=None, collected_by_name=None, received_by=None) -> Recorded:
    if idempotency_key:
        existing = db.session.scalar(select(Payment).where(Payment.idempotency_key == idempotency_key))
        if existing is not None:
            return Recorded(existing, replayed=True)
    amount, discount = D(amount), D(discount)
    paid_on = paid_on or today()
    from . import ledger
    m = ledger.mode(mode)
    if m is None or not m.selectable:
        raise PaymentError(_("Choose a payment mode: %(modes)s", modes=", ".join(lab for _c, lab in ledger.selectable_modes())))
    if amount < 0 or discount < 0:
        raise PaymentError(_('Amount and discount cannot be negative'))
    if amount + discount <= 0:
        raise PaymentError(_('Enter an amount'))
    if m.needs_reference and not (reference or "").strip():
        raise PaymentError(_('A cheque number / bank reference is required for this mode'))
    if paid_on > today():
        raise PaymentError(_('Payment date cannot be in the future'))
    session = session_for_date(paid_on) or current_session()
    if session is None:
        raise PaymentError(_('Create an academic session first'))
    _writable(session)

    _lock_student(student)
    sync_student(student)
    signature = payment_signature(student.id, amount, discount, mode, reference, paid_on)
    if not confirm_duplicate:
        dup = db.session.scalar(select(Payment).where(Payment.signature == signature, Payment.status == "active"))
        if dup is not None:
            raise DuplicateWarning(dup)
    before = student_balance(student)
    if discount > before.due:
        raise PaymentError(_('Discount cannot exceed the amount due (%(due)s)', due=before.due))

    payment = Payment(receipt_no=new_receipt_no(session), session_id=session.id, student_id=student.id,
                      amount=amount, discount=discount, mode=mode, reference=(reference or "").strip() or None,
                      paid_on=paid_on, source=source, idempotency_key=idempotency_key, signature=signature,
                      notes=notes, received_by_user_id=(received_by or actor).id if (received_by or actor) else None,
                      collected_by_name=collected_by_name or (actor.name if actor else None),
                      created_by_id=actor.id if actor else None,
                      balance_before=before.due - before.credit)
    db.session.add(payment)
    db.session.flush()

    charges = _charges_for(student.id)
    if discount > 0:  # one-off discount settles the oldest due charges first
        remaining = discount
        for charge in sorted([c for c in charges if not c.void and c.outstanding > 0
                              and c.period <= current_month()], key=_charge_order):
            take = min(remaining, charge.outstanding)
            add_adjustment(charge, "discount", take, reason="Discount with receipt " + payment.receipt_no,
                           payment=payment, actor=actor)
            remaining -= take
            if remaining <= 0:
                break
    apply_credit(student, charges)
    after = student_balance(student, charges=charges)
    payment.balance_after = after.due - after.credit
    from . import ledger
    ledger.post_payment(payment)
    audit.record("create", payment, f"Payment {payment.receipt_no} {amount} {mode} for student #{student.id}",
                 actor=actor)
    if source not in ("driver", "legacy"):  # an approved driver collection is announced as "approved"
        from . import notifications
        notifications.emit("payment_recorded", payment_params(payment), f"/payments/{payment.id}", actor=actor,
                           bus_id=student.bus_id, session_id=payment.session_id, entity=payment)
    return Recorded(payment)


def payment_params(payment: Payment) -> dict:
    """What a fee notification says about a payment (services/notifications.py renders it per language)."""
    return {"student": payment.student.name, "amount": str(payment.amount), "mode": payment.mode,
            "receipt": payment.receipt_no, "collected_by": payment.collected_by_name}


def record_payment_safely(*args, **kwargs) -> Recorded:
    """record_payment + commit, turning an idempotency-key race into a replay."""
    try:
        result = record_payment(*args, **kwargs)
        db.session.commit()
        return result
    except IntegrityError:
        db.session.rollback()
        key = kwargs.get("idempotency_key")
        existing = key and db.session.scalar(select(Payment).where(Payment.idempotency_key == key))
        if existing:
            return Recorded(existing, replayed=True)
        raise


def reverse_payment(payment: Payment, reason: str, actor=None, legacy=False, reversed_by_name=None,
                    reversed_at=None) -> PaymentReversal:
    """Cancel an approved payment. Nothing is deleted: allocations are released, one-off
    discounts reversed, and a reversal record keeps who/when/why."""
    if payment.status != "active":
        raise PaymentError(_('This payment is already reversed'))
    if not (reason or "").strip():
        raise PaymentError(_('A reason is required to reverse a payment'))
    if not legacy:
        _writable(payment.session)
    before = audit.snapshot(payment, ["status", "amount"])
    now = utcnow()
    for alloc in payment.allocations:
        if alloc.released_at is None:
            alloc.released_at = now
            alloc.release_reason = "payment reversed"
    for adj in payment.adjustments:
        if adj.reversed_at is None:
            adj.reversed_at = now
    payment.status = "reversed"
    rev = PaymentReversal(payment=payment, reason=reason.strip(), reversed_by_id=actor.id if actor else None,
                          reversed_by_name=reversed_by_name or (actor.name if actor else None),
                          reversed_at=reversed_at or now, legacy=legacy)
    db.session.add(rev)
    db.session.flush()
    if not legacy:
        apply_credit(payment.student)
        from . import ledger
        ledger.post_payment_reversal(payment)
    audit.record("reverse", payment, f"Payment {payment.receipt_no} reversed: {reason}"[:255], before=before,
                 after=audit.snapshot(payment, ["status", "amount"]), actor=actor)
    if not legacy:
        from . import notifications
        notifications.emit("payment_reversed", {**payment_params(payment), "reason": reason.strip()[:200],
                                                "by": rev.reversed_by_name},
                           f"/payments/{payment.id}", actor=actor, bus_id=payment.student.bus_id,
                           session_id=payment.session_id, entity=payment)
    return rev


def release_held_credit(payment: Payment, actor=None):
    payment.credit_hold = False
    audit.record("update", payment, f"Held credit on {payment.receipt_no} released for auto-apply",
                 after={"credit_hold": False}, actor=actor)
    apply_credit(payment.student)


# ---------------------------------------------------------------- driver submissions

def submit_collection(driver_user, student: Student, amount, mode, paid_on=None, reference=None, notes=None,
                      discount=0, idempotency_key=None) -> PaymentSubmission:
    from .scope import driver_can_see_student
    if not driver_can_see_student(driver_user, student):
        raise PaymentError(_('This student is not on your bus'))
    if idempotency_key:
        existing = db.session.scalar(select(PaymentSubmission).where(
            PaymentSubmission.idempotency_key == idempotency_key))
        if existing is not None:
            return existing
    amount, discount = D(amount), D(discount)
    if amount <= 0:
        raise PaymentError(_('Enter the amount collected'))
    from . import ledger
    m = ledger.mode(mode)
    if m is None or not m.selectable:
        raise PaymentError(_('Choose a payment mode'))
    paid_on = paid_on or today()
    if paid_on > today():
        raise PaymentError(_('Date cannot be in the future'))
    sub = PaymentSubmission(driver_user_id=driver_user.id, student_id=student.id, amount=amount, discount=discount,
                            mode=mode, reference=(reference or "").strip() or None, paid_on=paid_on, notes=notes,
                            idempotency_key=idempotency_key)
    db.session.add(sub)
    db.session.flush()
    audit.record("create", sub, f"Driver submission #{sub.id}: {amount} {mode} for student #{student.id}",
                 actor=driver_user)
    from . import notifications
    notifications.emit("collection_submitted", {"driver": driver_user.name, "student": student.name,
                                                "amount": str(amount), "mode": mode},
                       "/approvals/", actor=driver_user, bus_id=student.bus_id, entity=sub, waiting=True)
    return sub


def approve_submission(sub: PaymentSubmission, actor, amount=None, discount=None, mode=None, reference=None,
                       confirm_duplicate=False) -> Payment:
    if sub.status != "pending":
        raise PaymentError(_('This submission has already been resolved'))
    amount = D(sub.amount if amount in (None, "") else amount)
    discount = D(sub.discount if discount in (None, "") else discount)
    result = record_payment(sub.student, amount, mode or sub.mode, paid_on=sub.paid_on, discount=discount,
                            reference=reference if reference is not None else sub.reference, actor=actor,
                            source="driver", idempotency_key=f"submission-{sub.id}",
                            confirm_duplicate=confirm_duplicate,
                            notes=f"Collected by driver (submission #{sub.id})" + (f": {sub.notes}" if sub.notes else ""),
                            collected_by_name=sub.driver_user.name, received_by=sub.driver_user)
    before = audit.snapshot(sub, ["status", "amount", "discount"])
    sub.status = "approved"
    sub.approved_amount = amount
    sub.approved_discount = discount
    sub.resolved_by_id = actor.id
    sub.resolved_at = utcnow()
    sub.payment_id = result.payment.id
    from . import push
    push.notify_users([sub.driver_user], N_("Collection approved"),
                      f"{sub.student.name}: Rs {amount}, receipt {result.payment.receipt_no}", "/driver/submissions")
    from . import notifications
    notifications.emit("collection_approved", {**payment_params(result.payment), "driver": sub.driver_user.name,
                                               "by": actor.name},
                       f"/payments/{result.payment.id}", actor=actor, bus_id=sub.student.bus_id,
                       session_id=result.payment.session_id, entity=result.payment)
    audit.record("approve", sub, f"Submission #{sub.id} approved as {result.payment.receipt_no}"
                 + (" (amount corrected)" if amount != sub.amount or discount != sub.discount else ""),
                 before=before, actor=actor)
    return result.payment


def reject_submission(sub: PaymentSubmission, actor, reason: str):
    if sub.status != "pending":
        raise PaymentError(_('This submission has already been resolved'))
    if not (reason or "").strip():
        raise PaymentError(_('A reason is required to reject'))
    sub.status = "rejected"
    sub.reject_reason = reason.strip()
    sub.resolved_by_id = actor.id
    sub.resolved_at = utcnow()
    audit.record("reject", sub, f"Submission #{sub.id} rejected: {reason}"[:255], actor=actor)
    from . import notifications
    notifications.emit("collection_rejected", {"driver": sub.driver_user.name, "student": sub.student.name,
                                               "amount": str(sub.amount), "by": actor.name,
                                               "reason": reason.strip()[:200]},
                       "/approvals/?status=rejected", actor=actor, bus_id=sub.student.bus_id, entity=sub)
    from . import push
    push.notify_users([sub.driver_user], N_("Collection rejected"), f"{sub.student.name}: {reason}"[:120],
                      "/driver/submissions")


def change_mode(payment: Payment, new_mode: str, reason: str, actor, reference: str | None = None):
    """Correct a payment's mode (admin). The receipt number stays; the journal moves the money from
    the old mode's account to the new one; the change is audited."""
    from . import ledger
    if payment.status != "active":
        raise PaymentError(_('Only an active payment can be corrected'))
    _writable(payment.session)
    m = ledger.mode(new_mode)
    if m is None or (not m.selectable and new_mode != "other"):
        raise PaymentError(_('Choose a valid payment mode'))
    if new_mode == payment.mode:
        raise PaymentError(_('That is already the payment mode'))
    if not (reason or "").strip():
        raise PaymentError(_('A reason is required'))
    if m.needs_reference and not ((reference or "").strip() or payment.reference):
        raise PaymentError(_('A reference is required for %(m)s', m=m.label))
    before = audit.snapshot(payment, ["mode", "reference"])
    ledger.post_payment(payment)  # make sure the original posting exists
    old_acc = ledger.payment_asset_account(payment)
    new_acc = ledger.account(m.account_code)
    n = db.session.scalar(select(db.func.count(JournalEntry.id)).where(
        JournalEntry.source.like(f"mode-change:{payment.id}:%"))) + 1
    if old_acc.id != new_acc.id:
        ledger.post_mode_change(payment, old_acc, new_acc, today(), n)
    payment.mode = new_mode
    if (reference or "").strip():
        payment.reference = reference.strip()
    payment.signature = payment_signature(payment.student_id, payment.amount, payment.discount, payment.mode,
                                          payment.reference, payment.paid_on)
    audit.record("update", payment, f"Payment mode of {payment.receipt_no} changed to {m.label}: {reason}"[:255],
                 before=before, after=audit.snapshot(payment, ["mode", "reference"]), actor=actor)


def payment_months(payment: Payment) -> list[str]:
    labels = []
    for alloc in sorted([a for a in payment.allocations if a.released_at is None],
                        key=lambda a: _charge_order(a.charge)):
        c = alloc.charge
        labels.append(opening_label(c.session) if c.kind == "opening" else lmonth(c.period, short=True))
    return labels


def payment_breakdown(payment: Payment) -> dict:
    allocated = sum((a.amount for a in payment.allocations if a.released_at is None), ZERO)
    return {"months": payment_months(payment), "allocated": allocated,
            "advance": payment.amount - allocated if payment.status == "active" else Decimal("0")}
