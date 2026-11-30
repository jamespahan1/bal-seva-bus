"""Owner decisions: stop-based fees (slabs off by default) and held-credit review."""
from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook

from balseva.models import (AppSetting, AuditLog, CreditSettlement, JournalEntry, Payment, Stop, StopFee,
                            StudentFeeRate)
from balseva.money import D
from balseva.services import heldcredit, ledger, stopfees
from balseva.services.fees import rate_for, slabs_enabled, student_balance, sync_student
from balseva.services.payments import PaymentError, record_payment

from .conftest import login, make_student

NOV = date(2026, 11, 10)


def gate(world):
    return world["route"].stops[0]


def test_stop_fee_is_the_default_and_override_wins(world, db):
    sess, stop = world["session"], gate(world)
    s = make_student("Stop Kid", world["bus1"], sess)
    s.pickup_stop = stop
    s.distance_km = D(9)  # would be a slab fee if slabs were on
    db.session.flush()
    assert not slabs_enabled() and rate_for(s, date(2026, 6, 1)) is None  # slabs off, no stop fee yet
    stopfees.set_fees({stop.id: 1100}, date(2026, 6, 1), world["users"]["admin"])
    stopfees.set_fees({stop.id: 1250}, date(2026, 10, 1), world["users"]["admin"])
    assert rate_for(s, date(2026, 9, 1)).base == D(1100) and rate_for(s, date(2026, 10, 1)).base == D(1250)
    assert rate_for(s, date(2026, 10, 1)).source.startswith("stop:")
    sync_student(s)
    assert student_balance(s).due == D(4 * 1100 + 2 * 1250)
    # An override always wins; changing the stop fee never touches it.
    a = world["a"]  # override 1200 from June
    a.pickup_stop = stop
    db.session.flush()
    stopfees.set_fees({stop.id: 1300}, date(2026, 11, 1), world["users"]["admin"])
    assert rate_for(a, date(2026, 11, 1)).base == D(1200)
    assert db.session.scalar(db.select(db.func.count(StudentFeeRate.id)).where(StudentFeeRate.student_id == a.id)) == 1
    # Slabs only apply when switched on.
    db.session.add(AppSetting(key="fee_slabs_enabled", value="1"))
    s2 = make_student("Slab Kid", world["bus1"], sess, distance=7)
    assert rate_for(s2, date(2026, 6, 1)).source.startswith("slab:")


def test_unchanged_fee_adds_no_version_and_audit(world, db):
    stop = gate(world)
    assert stopfees.set_fees({stop.id: 900}, date(2026, 6, 1), world["users"]["admin"]) == 1
    assert stopfees.set_fees({stop.id: 900}, date(2026, 7, 1), world["users"]["admin"]) == 0
    assert db.session.scalar(db.select(db.func.count(StopFee.id))) == 1
    assert db.session.scalar(db.select(AuditLog).where(AuditLog.entity_type == "stop_fees"))
    with pytest.raises(stopfees.StopFeeError):
        stopfees.set_fees({stop.id: -5}, date(2026, 6, 1), world["users"]["admin"])


def test_stop_fee_grid_and_excel_import(world, db, client):
    stop = gate(world)
    login(client, "office")
    r = client.post("/fees/stops", data={"effective_from": "2026-06", f"fee_{stop.id}": "950"})
    assert r.status_code == 302
    assert db.session.scalar(db.select(StopFee.monthly_fee)) == D(950)
    wb = load_workbook(BytesIO(client.get("/fees/stops.xlsx").data))
    ws = wb.active
    ws.protection.sheet = False
    assert ws["A2"].value == stop.id and ws["D2"].value == 950
    ws["E2"] = "abc"
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = client.post("/fees/stops/import", data={"effective_from": "2026-12", "file": (buf, "fees.xlsx")},
                    content_type="multipart/form-data")
    assert r.status_code == 422
    assert db.session.scalar(db.select(db.func.count(StopFee.id))) == 1  # nothing saved
    ws["E2"] = 1000
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = client.post("/fees/stops/import", data={"effective_from": "2026-12", "file": (buf, "fees.xlsx")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    v = db.session.scalars(db.select(StopFee).order_by(StopFee.id)).all()
    assert [(x.monthly_fee, x.effective_from) for x in v] == [(D(950), date(2026, 6, 1)), (D(1000), date(2026, 12, 1))]
    login(client, "accounts")
    assert client.post("/fees/stops", data={"effective_from": "2026-06", f"fee_{stop.id}": "1"}).status_code == 403


def test_differs_report_lists_overrides_without_changing_them(world, db, client):
    stop = gate(world)
    world["a"].pickup_stop = stop  # override 1200
    db.session.flush()
    stopfees.set_fees({stop.id: 1000}, date(2026, 6, 1), world["users"]["admin"])
    t = stopfees.differs_report()
    assert len(t.rows) == 1 and t.rows[0][0] == "Asha Synthetic" and t.rows[0][3:6] == [D(1000), D(1200), D(200)]
    assert rate_for(world["a"], date(2026, 11, 1)).base == D(1200)
    db.session.commit()
    login(client, "accounts")
    assert "Asha Synthetic" in client.get("/fees/differs").get_data(as_text=True)
    assert client.get("/fees/differs.xlsx").data[:2] == b"PK"


def test_slab_menu_hidden_by_default(world, db, client):
    login(client, "office")
    page = client.get("/dashboard").get_data(as_text=True)
    assert "Stop fees" in page and "Fee slabs" not in page
    client.post("/fees/slabs-setting", data={"enabled": "on"})
    assert "Fee slabs" in client.get("/dashboard").get_data(as_text=True)


# ---------------------------------------------------------------- held credit

def held_payment(world, db, amount=1200, extra=300):
    p = record_payment(world["a"], amount * 6 + extra, "cash", paid_on=NOV).payment
    p.credit_hold = True
    db.session.flush()
    assert p.unallocated == D(extra)
    return p


def test_held_cases_and_apply(world, db, app):
    p = held_payment(world, db)
    cases = heldcredit.cases()
    assert len(cases) == 1 and cases[0].held == D(300)
    app.config["FIXED_TODAY"] = "2026-12-02"
    from balseva.services.fees import sync_all
    sync_all()
    assert student_balance(world["a"]).due == D(1200)  # held credit is NOT used
    heldcredit.apply_case(heldcredit.cases()[0], world["users"]["admin"], "parent agreed")
    assert student_balance(world["a"]).due == D(900) and heldcredit.cases() == []


def test_case_groups_payments_and_flags_duplicates(world, db):
    # Two held payments for the same student/session form one case; a wholly-held payment with the
    # same amount as another for the same month is flagged as a likely duplicate.
    p1 = record_payment(world["a"], 1200 * 6, "cash", paid_on=NOV).payment
    p2 = record_payment(world["a"], 1200, "cash", paid_on=date(2026, 11, 11)).payment
    p3 = record_payment(world["a"], 1200, "cash", paid_on=date(2026, 11, 12)).payment
    for p in (p2, p3):
        p.notes = "Legacy charge month: November"
        p.credit_hold = True
    p1.notes = "Legacy charge month: November"
    db.session.flush()
    cs = heldcredit.cases()
    assert len(cs) == 1 and cs[0].held == D(2400) and len(cs[0].held_payments) == 2
    assert set(cs[0].likely_duplicates) == {p2, p3}
    heldcredit.write_off_case(cs[0], world["users"]["admin"], 1500, "partly")
    assert (p2.unallocated, p3.unallocated) == (D(0), D(900))  # spread oldest first


def test_refund_posts_money_out_and_reduces_income(world, db):
    p = held_payment(world, db)
    cash_before = ledger.balance(ledger.account("cash"), world["session"], date(2026, 11, 30))
    with pytest.raises(PaymentError):
        heldcredit.refund_case(heldcredit.cases()[0], world["users"]["admin"], 500, "cash", "", "too much")
    heldcredit.refund_case(heldcredit.cases()[0], world["users"]["admin"], 300, "bank", "UTR-R1", "parent paid twice", NOV)
    assert p.unallocated == 0 and heldcredit.cases() == []
    assert ledger.balance(ledger.account("bank"), world["session"], date(2026, 11, 30)) == D(-300)
    assert ledger.balance(ledger.account("cash"), world["session"], date(2026, 11, 30)) == cash_before
    je = db.session.scalar(db.select(JournalEntry).where(JournalEntry.kind == "fee_refund"))
    assert je and ledger.journal_is_balanced()
    from balseva.services.accounts import summary
    assert summary(date(2026, 6, 1), date(2026, 11, 30))["income"] == D(1200 * 6)


def test_write_off_and_reverse_duplicate(world, db, client):
    p = held_payment(world, db)
    heldcredit.write_off_case(heldcredit.cases()[0], world["users"]["admin"], 300, "fee was 1250 that year")
    s = db.session.scalar(db.select(CreditSettlement))
    assert s.kind == "write_off" and p.unallocated == 0
    # A whole duplicate payment can be reversed (record kept, with reason).
    dup = record_payment(world["b"], 1500 * 6, "upi", reference="X", paid_on=NOV).payment
    twin = record_payment(world["b"], 1500, "upi", reference="X2", paid_on=NOV).payment  # all credit
    twin.credit_hold = True
    db.session.flush()
    with pytest.raises(PaymentError):
        heldcredit.reverse_duplicate(dup, world["users"]["admin"], "dup")
    db.session.commit()
    case = next(c for c in heldcredit.cases() if c.student.id == world["b"].id)
    assert case.held == D(1500)
    login(client, "office")
    r = client.post(f"/fees/held-credit/payment/{twin.id}/reverse", data={"reason": "entered twice"})
    assert r.status_code == 302
    db.session.expire_all()
    twin = db.session.get(Payment, twin.id)
    assert twin.status == "reversed" and "Duplicate entry: entered twice" in twin.reversal.reason
    assert db.session.scalar(db.select(AuditLog).where(AuditLog.action == "reverse"))
    page = client.get("/fees/held-credit").get_data(as_text=True)
    assert "No held credit to review" in page
    login(client, "accounts")
    assert client.get("/fees/held-credit").status_code == 200
    assert client.post(f"/fees/held-credit/case/{world['a'].id}/{world['session'].id}",
                       data={"action": "apply"}).status_code == 403
