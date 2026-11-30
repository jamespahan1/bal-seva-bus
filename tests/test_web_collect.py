from balseva.models import AuditLog, Payment

from .conftest import login


def test_counter_collection_flow(world, db, client):
    a = world["a"]
    login(client, "accounts")  # accountant may record counter collections
    page = client.get(f"/payments/collect?student_id={a.id}").get_data(as_text=True)
    assert "Payment details" in page and "idempotency_key" in page
    form = {"student_id": a.id, "amount": "2400", "mode": "upi", "reference": "UTR-77", "paid_on": "2026-11-12",
            "idempotency_key": "form-token-1"}
    r = client.post("/payments/collect", data=form)
    assert r.status_code == 302
    r2 = client.post("/payments/collect", data=form)  # double click / refresh
    assert r2.status_code == 302 and r2.headers["Location"] == r.headers["Location"]
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == 1
    # Same details with a fresh form token -> duplicate warning, nothing saved.
    r3 = client.post("/payments/collect", data={**form, "idempotency_key": "form-token-2"})
    assert r3.status_code == 409 and "Possible duplicate" in r3.get_data(as_text=True)
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == 1
    r4 = client.post("/payments/collect", data={**form, "idempotency_key": "form-token-2", "confirm_duplicate": "1"})
    assert r4.status_code == 302
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == 2
    view = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "BS/2026-27/00001" in view and "Jun 2026, Jul 2026" in view


def test_reversal_via_web_requires_admin_and_reason(world, db, client):
    login(client, "office")
    client.post("/payments/collect", data={"student_id": world["a"].id, "amount": "1200", "mode": "cash",
                                           "paid_on": "2026-11-12", "idempotency_key": "t1"})
    p = db.session.scalar(db.select(Payment))
    r = client.post(f"/payments/{p.id}/reverse", data={"reason": ""})
    db.session.expire_all()
    assert db.session.get(Payment, p.id).status == "active"
    client.post(f"/payments/{p.id}/reverse", data={"reason": "Cheque bounced"})
    db.session.expire_all()
    p = db.session.get(Payment, p.id)
    assert p.status == "reversed" and p.reversal.reason == "Cheque bounced"
    assert p.reversal.reversed_by_id == world["users"]["admin"].id
    actions = {a for (a,) in db.session.execute(db.select(AuditLog.action))}
    assert {"create", "reverse"} <= actions


def test_master_edit_is_audited_and_never_deleted(world, db, client):
    login(client, "office")
    bus = world["bus1"]
    r = client.post(f"/masters/buses/{bus.id}/edit", data={"name": "Bus A", "registration_no": "MH14AA0001",
                                                          "capacity": "40", "driver_id": str(world["d1"].id)})
    assert r.status_code == 302
    log = db.session.scalar(db.select(AuditLog).where(AuditLog.entity_type == "buses", AuditLog.action == "update"))
    assert log and '"capacity": 40' in log.after and log.actor_user_id == world["users"]["admin"].id
    client.post(f"/masters/buses/{bus.id}/toggle")
    db.session.expire_all()
    from balseva.models import Bus
    assert db.session.get(Bus, bus.id).active is False  # deactivated, still there
