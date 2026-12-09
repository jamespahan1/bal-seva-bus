from datetime import date

import pytest

from balseva.models import AuditLog, FeeCharge, Payment, PaymentReversal
from balseva.money import D
from balseva.services.fees import ledger, set_fee_terms, student_balance, sync_all, sync_student
from balseva.services.payments import (DuplicateWarning, PaymentError, payment_months, record_payment,
                                       release_held_credit, reverse_payment)
from balseva.services.sessions import carry_forward

from .conftest import make_student

NOV = date(2026, 11, 10)


def status(student):
    return {r.label: r.status for r in ledger(student)}


def test_partial_payment_settles_oldest_first(world, db):
    s = world["a"]  # 1200 / month, June..Nov due
    p = record_payment(s, 2000, "cash", paid_on=NOV).payment
    st = status(s)
    assert st["June 2026"] == "paid" and st["July 2026"] == "partial" and st["August 2026"] == "due"
    assert payment_months(p) == ["Jun 2026", "Jul 2026"]
    assert student_balance(s).due == D(7200 - 2000)
    assert p.balance_before == D(7200) and p.balance_after == D(5200)
    assert p.receipt_no == "BS/2026-27/00001"


def test_advance_payment_held_as_credit_and_auto_applied(world, db, app):
    s = world["a"]
    record_payment(s, 7200 + 2400, "upi", paid_on=NOV)  # everything due + two months ahead
    bal = student_balance(s)
    assert bal.due == 0 and bal.credit == D(2400)
    assert student_balance(s).upcoming == D(6000)  # upcoming is not reduced until it is charged
    # December arrives: the December charge is created and the credit pays it automatically.
    app.config["FIXED_TODAY"] = "2026-12-02"
    sync_all()
    bal = student_balance(s)
    assert bal.due == 0 and bal.credit == D(1200)
    assert status(s)["December 2026"] == "paid"
    app.config["FIXED_TODAY"] = "2027-01-05"
    sync_all()
    bal = student_balance(s)
    assert bal.due == 0 and bal.credit == 0
    app.config["FIXED_TODAY"] = "2027-02-05"
    sync_all()
    assert student_balance(s).due == D(1200)


def test_discount_is_capped_and_applied_oldest_first(world, db):
    s = world["a"]
    with pytest.raises(PaymentError):
        record_payment(s, 0, "cash", discount=99999, paid_on=NOV)
    p = record_payment(s, 1000, "cash", discount=200, paid_on=NOV).payment
    june = next(r for r in ledger(s) if r.label == "June 2026")
    assert june.discount == D(200) and june.paid == D(1000) and june.status == "paid"
    assert p.discount == D(200)


def test_validation_rules(world, db):
    s = world["a"]
    with pytest.raises(PaymentError):
        record_payment(s, 500, "cheque", paid_on=NOV)  # cheque needs a number
    with pytest.raises(PaymentError):
        record_payment(s, 500, "cash", paid_on=date(2026, 12, 1))  # future
    with pytest.raises(PaymentError):
        record_payment(s, 0, "cash", paid_on=NOV)
    with pytest.raises(PaymentError):
        record_payment(s, 500, "other", paid_on=NOV)  # 'other' is legacy-only
    assert record_payment(s, 500, "cheque", reference="000123", paid_on=NOV).payment.reference == "000123"


def test_idempotency_key_and_duplicate_signature(world, db):
    s = world["a"]
    first = record_payment(s, 1200, "upi", paid_on=NOV, reference="UTR1", idempotency_key="k1")
    again = record_payment(s, 1200, "upi", paid_on=NOV, reference="UTR1", idempotency_key="k1")
    assert again.replayed and again.payment.id == first.payment.id
    with pytest.raises(DuplicateWarning) as exc:
        record_payment(s, 1200, "upi", paid_on=NOV, reference="UTR1", idempotency_key="k2")
    assert exc.value.existing.id == first.payment.id
    second = record_payment(s, 1200, "upi", paid_on=NOV, reference="UTR1", idempotency_key="k2",
                            confirm_duplicate=True)
    assert second.payment.id != first.payment.id
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == 2


def test_reversal_keeps_payment_and_reopens_months(world, db):
    s = world["a"]
    admin = world["users"]["admin"]
    p = record_payment(s, 2400, "cash", paid_on=NOV, actor=admin).payment
    assert student_balance(s).due == D(4800)
    with pytest.raises(PaymentError):
        reverse_payment(p, "", admin)
    rev = reverse_payment(p, "Wrong student", admin)
    db.session.commit()
    assert db.session.get(Payment, p.id).status == "reversed"  # never deleted
    assert rev.reason == "Wrong student" and rev.reversed_by_id == admin.id and rev.reversed_at
    assert student_balance(s).due == D(7200)
    assert all(a.released_at for a in p.allocations)
    with pytest.raises(PaymentError):
        reverse_payment(p, "again", admin)
    log = db.session.scalar(db.select(AuditLog).where(AuditLog.action == "reverse"))
    assert log.actor_user_id == admin.id and '"reversed"' in log.after and '"active"' in log.before


def test_reversing_one_payment_lets_later_credit_fill_the_gap(world, db):
    s = world["a"]
    p1 = record_payment(s, 1200, "cash", paid_on=date(2026, 11, 1)).payment
    record_payment(s, 7200, "upi", paid_on=NOV, reference="U2")  # leaves 1200 credit
    assert student_balance(s).credit == D(1200)
    reverse_payment(p1, "bounced")
    bal = student_balance(s)
    assert bal.due == 0 and bal.credit == 0


def test_fee_reduction_releases_excess_to_credit(world, db):
    s = world["a"]
    record_payment(s, 7200, "cash", paid_on=NOV)
    set_fee_terms(s, date(2026, 6, 1), 1000, 0, "fee corrected")
    bal = student_balance(s)
    assert bal.due == 0 and bal.credit == D(1200)  # 6 x 200 back to credit


def test_carry_forward_moves_outstanding_once(world, db, app):
    sess = world["session"]
    s = world["a"]  # 1200 x 11 months for the session
    left = make_student("Left owing", world["bus1"], sess, fee=1000, status="left", left=date(2026, 7, 1))
    paid_up = make_student("Paid up leaver", world["bus2"], sess, fee=1000, status="left", left=date(2026, 6, 1))
    sync_all()
    record_payment(paid_up, 1000, "cash", paid_on=NOV)
    record_payment(s, 5000, "cash", paid_on=NOV)
    app.config["FIXED_TODAY"] = "2027-05-10"
    new, stats = carry_forward(sess)
    db.session.commit()
    assert new.label == "2027-2028" and new.is_current and sess.is_closed
    opening = {c.student_id: c.amount for c in db.session.scalars(
        db.select(FeeCharge).where(FeeCharge.session_id == new.id, FeeCharge.kind == "opening"))}
    assert opening[s.id] == D(11 * 1200 - 5000)
    assert opening[left.id] == D(2000)  # June + July kept for the left student and carried
    assert paid_up.id not in opening
    assert stats["left_carried"] == 1
    # Old-session charges are closed, so nothing is counted twice.
    bal = student_balance(s)
    assert bal.due == D(11 * 1200 - 5000) and bal.previous_balance == bal.due
    # The left student is carried as left, only for the old dues.
    enr = next(e for e in left.enrolments if e.session_id == new.id)
    assert enr.status == "left"
    # 2026-27 is closed (read-only): a payment dated in it is refused; paid in June it goes to 2027-28.
    import pytest
    from balseva.services.payments import PaymentError
    with pytest.raises(PaymentError):
        record_payment(left, 2000, "cash", paid_on=date(2027, 5, 10))
    app.config["FIXED_TODAY"] = "2027-06-02"
    p = record_payment(left, 2000, "cash", paid_on=date(2027, 6, 2)).payment
    assert p.receipt_no == "BS/2027-28/00001"
    assert student_balance(left).due == 0


def test_credit_carries_into_the_next_session(world, db, app):
    sess = world["session"]
    s = world["a"]
    record_payment(s, 11 * 1200 + 500, "cash", paid_on=NOV)  # whole session + 500 extra
    app.config["FIXED_TODAY"] = "2027-05-10"
    new, _ = carry_forward(sess)
    app.config["FIXED_TODAY"] = "2027-06-03"
    sync_all()
    bal = student_balance(s)
    assert bal.due == D(1200 - 500) and bal.credit == 0


def test_held_credit_is_not_auto_applied_until_released(world, db):
    s = world["a"]
    p = record_payment(s, 7200 + 300, "cash", paid_on=NOV).payment
    p.credit_hold = True
    db.session.flush()
    from balseva.services.fees import available_credit
    _, free, held = available_credit(s.id)
    assert free == 0 and held == D(300)
    release_held_credit(p)
    _, free, held = available_credit(s.id)
    assert free == D(300) and held == 0
