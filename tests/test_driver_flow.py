from datetime import date

import pytest

from balseva.models import AuditLog, Payment, PaymentSubmission
from balseva.money import D
from balseva.services.dashboard import summary
from balseva.services.fees import student_balance
from balseva.services.payments import PaymentError, approve_submission, reject_submission, submit_collection
from balseva.services.reports import collection_statement

from .conftest import login


def test_driver_submission_is_pending_until_admin_approves(world, db, client):
    a = world["a"]
    login(client, "driver1")
    r = client.post("/driver/collect", data={"student_id": a.id, "amount": "2400", "mode": "cash",
                                             "paid_on": "2026-11-14", "idempotency_key": "drv-1"})
    assert r.status_code == 302
    # A double tap on the phone must not create a second submission.
    client.post("/driver/collect", data={"student_id": a.id, "amount": "2400", "mode": "cash",
                                         "paid_on": "2026-11-14", "idempotency_key": "drv-1"})
    subs = db.session.scalars(db.select(PaymentSubmission)).all()
    assert len(subs) == 1 and subs[0].status == "pending"
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == 0  # nothing official yet
    assert student_balance(a).due == D(7200)
    page = client.get("/driver/submissions").get_data(as_text=True)
    assert "Pending" in page

    before_month = summary()["month_total"]
    login(client, "office")
    r = client.post(f"/approvals/{subs[0].id}/approve", data={"amount": "2000", "discount": "400", "mode": "cash"})
    assert r.status_code == 302
    db.session.expire_all()
    sub = db.session.get(PaymentSubmission, subs[0].id)
    assert sub.status == "approved" and sub.approved_amount == D(2000) and sub.approved_discount == D(400)
    pay = sub.payment
    assert pay.receipt_no == "BS/2026-27/00001" and pay.source == "driver" and pay.amount == D(2000)
    assert pay.received_by_user_id == world["users"]["driver1"].id
    assert student_balance(a).due == D(7200 - 2400)  # ledger updated (2000 paid + 400 discount)
    assert summary()["month_total"] == before_month + D(2000)
    st = collection_statement(world["session"], date(2026, 6, 1), bus_id=world["bus1"].id)
    assert st.collected_in_month == 0 and st.rows[0].status == "paid"
    st_nov = collection_statement(world["session"], date(2026, 11, 1), bus_id=world["bus1"].id)
    assert st_nov.collected_in_month == D(2000)
    assert client.get(f"/payments/{pay.id}/receipt.pdf").status_code == 200
    approve_log = db.session.scalar(db.select(AuditLog).where(AuditLog.action == "approve"))
    assert approve_log.actor_user_id == world["users"]["admin"].id and "corrected" in approve_log.summary

    login(client, "driver1")
    page = client.get("/driver/submissions").get_data(as_text=True)
    assert "BS/2026-27/00001" in page and "corrected" in page


def test_reject_needs_reason_and_is_visible_to_driver(world, db, client):
    drv, admin = world["users"]["driver1"], world["users"]["admin"]
    sub = submit_collection(drv, world["a"], 500, "upi", reference="UTR5")
    with pytest.raises(PaymentError):
        reject_submission(sub, admin, " ")
    reject_submission(sub, admin, "No such UPI credit")
    db.session.commit()
    with pytest.raises(PaymentError):
        approve_submission(sub, admin)  # already resolved
    login(client, "driver1")
    assert "No such UPI credit" in client.get("/driver/submissions").get_data(as_text=True)
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == 0


def test_driver_cannot_submit_for_another_bus(world, db, client):
    with pytest.raises(PaymentError):
        submit_collection(world["users"]["driver1"], world["b"], 100, "cash")
    login(client, "driver1")
    r = client.post("/driver/collect", data={"student_id": world["b"].id, "amount": "100", "mode": "cash"})
    assert r.status_code == 403
    assert db.session.scalar(db.select(db.func.count(PaymentSubmission.id))) == 0


def test_driver_cannot_approve_or_edit_official_records(world, db, client):
    sub = submit_collection(world["users"]["driver1"], world["a"], 500, "cash")
    db.session.commit()
    login(client, "driver1")
    for method, url, data in [
        ("post", f"/approvals/{sub.id}/approve", {"amount": "500"}),
        ("post", f"/approvals/{sub.id}/reject", {"reason": "x"}),
        ("post", "/payments/collect", {"student_id": world["a"].id, "amount": "500", "mode": "cash"}),
        ("post", f"/students/{world['a'].id}/fee-terms", {"effective_from": "2026-06", "monthly_fee": "1"}),
        ("post", f"/students/{world['a'].id}/billing", {"join_month": "2026-06"}),
        ("post", "/masters/buses/new", {"name": "Hack"}),
        ("post", "/bulk/row/%d" % world["a"].id, {"parent_phone": "9000000000"}),
    ]:
        r = getattr(client, method)(url, data=data)
        assert r.status_code == 403, url
    db.session.expire_all()
    assert db.session.get(PaymentSubmission, sub.id).status == "pending"
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == 0


def test_accountant_cannot_approve(world, db, client):
    sub = submit_collection(world["users"]["driver1"], world["a"], 500, "cash")
    db.session.commit()
    login(client, "accounts")
    assert client.get("/approvals/").status_code == 200
    assert client.post(f"/approvals/{sub.id}/approve", data={"amount": "500"}).status_code == 403
