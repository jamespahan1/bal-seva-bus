"""Collect from the Students list (item 26): the Collect button beside each due, shown by role, due and session
state, and the dialog flow that goes through the one counter-collection path. Synthetic data only."""
import re

import pytest

from balseva import permissions
from balseva.models import AuditLog, FeeCharge, Payment
from balseva.money import D
from balseva.services import sessions as svc
from balseva.services.fees import student_balance

from .conftest import login, make_student

HX = {"HX-Request": "true"}


def _row(html, student):
    m = re.search(r'<tr id="stu-%d".*?</tr>' % student.id, html, re.S)
    assert m, f"no row for {student.name}"
    return m.group(0)


def _has_collect(row):
    return 'class="btn btn-ghost btn-sm collect-btn"' in row


def _payments(db):
    return db.session.scalar(db.select(db.func.count(Payment.id)))


# ---------------------------------------------------------------- who sees the button

@pytest.mark.parametrize("username", ["root", "office", "accounts"])
def test_collect_button_for_roles_that_record_payments(world, db, client, username):
    login(client, username)
    html = client.get("/students/").get_data(as_text=True)
    row = _row(html, world["a"])
    assert _has_collect(row) and f"/payments/collect?student_id={world['a'].id}" in row and "embed=1" in row
    assert 'aria-label="Collect fee from Asha Synthetic"' in row and 'aria-haspopup="dialog"' in row
    assert 'id="collectDlg"' in html and "js/collect.js" in html


def test_no_collect_button_without_the_permission(world, db, client, monkeypatch):
    monkeypatch.setitem(permissions.PERMISSIONS, "accountant",
                        permissions.PERMISSIONS["accountant"] - {"payments.collect"})
    login(client, "accounts")
    html = client.get("/students/").get_data(as_text=True)
    assert not _has_collect(_row(html, world["a"])) and "collect-paid" not in html
    assert 'id="collectDlg"' not in html and "js/collect.js" not in html
    assert client.get(f"/payments/collect?student_id={world['a'].id}&embed=1").status_code == 403


def test_drivers_never_reach_the_list_or_the_dialog(world, client):
    login(client, "driver1")
    assert client.get("/students/").status_code == 403
    assert client.get(f"/payments/collect?student_id={world['a'].id}&embed=1").status_code == 403


def test_nothing_due_shows_a_quiet_paid_state(world, db, client):
    a = world["a"]
    due = student_balance(a).net_due
    assert due > 0
    login(client, "office")
    client.post("/payments/collect", data={"student_id": a.id, "amount": str(due), "mode": "cash",
                                           "idempotency_key": "k-paid"})
    row = _row(client.get("/students/").get_data(as_text=True), a)
    assert not _has_collect(row) and 'class="collect-paid"' in row
    assert _has_collect(_row(client.get("/students/").get_data(as_text=True), world["b"]))


# ---------------------------------------------------------------- the dialog flow

def test_dialog_form_is_prefilled_with_the_due(world, db, client):
    a = world["a"]
    login(client, "accounts")
    r = client.get(f"/payments/collect?student_id={a.id}&embed=1&back=/students/%3Fbus%3D1", headers=HX)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "<html" not in html and 'data-collect-view="form"' in html
    due = student_balance(a).net_due
    assert f'value="{due}"' in html and 'name="embed" value="1"' in html and 'name="back" value="/students/?bus=1"' in html
    assert "Jun 2026" in html or "June 2026" in html  # open months are listed
    assert 'id="collectDlgTitle"' in html


def test_collecting_from_the_list_records_one_payment_and_updates_the_row(world, db, client):
    a, b = world["a"], world["b"]
    login(client, "office")
    due = student_balance(a).net_due
    form = {"student_id": a.id, "amount": "2400", "mode": "upi", "reference": "UTR-9", "paid_on": "2026-11-12",
            "idempotency_key": "list-1", "embed": "1", "back": "/students/?q=Asha"}
    r = client.post("/payments/collect", data=form, headers=HX)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'data-collect-view="done"' in html
    pays = db.session.scalars(db.select(Payment)).all()
    assert len(pays) == 1 and pays[0].student_id == a.id and pays[0].amount == D(2400) and pays[0].mode == "upi"
    assert pays[0].receipt_no in html and f"/payments/{pays[0].id}/receipt.pdf" in html  # print / download
    assert "Payment saved. Receipt" in html  # the toast text
    # The list row comes back with the new due, and the Collect link keeps the list's filters.
    tpl = re.search(r"<template data-collect-row>(.*?)</template>", html, re.S).group(1)
    assert f'id="stu-{a.id}"' in tpl and (due - D(2400)).__format__(",f").split(".")[0] in tpl.replace("₹", "")
    assert "back=/students/?q%3DAsha" in tpl or "back=%2Fstudents%2F%3Fq%3DAsha" in tpl
    db.session.expire_all()
    assert student_balance(a).net_due == due - D(2400)
    assert student_balance(b).net_due > 0 and not db.session.scalars(db.select(Payment).where(Payment.student_id == b.id)).all()
    # Same audit and receipt trail as the Collect fee page.
    assert db.session.scalar(db.select(AuditLog).where(AuditLog.entity_type == "payments", AuditLog.action == "create"))
    # A double submit is a replay, not a second payment.
    r2 = client.post("/payments/collect", data=form, headers=HX)
    assert r2.status_code == 200 and "already saved" in r2.get_data(as_text=True)
    assert _payments(db) == 1


def test_dialog_errors_and_duplicates_stay_in_the_dialog(world, db, client):
    a = world["a"]
    login(client, "office")
    base = {"student_id": a.id, "amount": "1200", "mode": "cash", "paid_on": "2026-11-12", "embed": "1"}
    r = client.post("/payments/collect", data={**base, "mode": "", "idempotency_key": "e1"}, headers=HX)
    assert r.status_code == 400 and 'data-collect-view="form"' in r.get_data(as_text=True) and _payments(db) == 0
    assert client.post("/payments/collect", data={**base, "idempotency_key": "e2"}, headers=HX).status_code == 200
    r = client.post("/payments/collect", data={**base, "idempotency_key": "e3"}, headers=HX)
    html = r.get_data(as_text=True)
    assert r.status_code == 409 and "Possible duplicate" in html and 'name="confirm_duplicate"' in html
    assert _payments(db) == 1


def test_the_collect_page_fallback_links_back_to_the_list(world, db, client):
    a = world["a"]
    login(client, "office")
    page = client.get(f"/payments/collect?student_id={a.id}&back=/students/%3Fbus%3D1").get_data(as_text=True)
    assert 'href="/students/?bus=1"' in page and "Back to Students" in page
    r = client.post("/payments/collect", data={"student_id": a.id, "amount": "100", "mode": "cash",
                                               "idempotency_key": "fb1", "back": "/students/?bus=1"})
    assert r.status_code == 302 and "back=" in r.headers["Location"]
    assert 'href="/students/?bus=1"' in client.get(r.headers["Location"]).get_data(as_text=True)
    # Only a local Students URL is accepted as the way back.
    page = client.get(f"/payments/collect?student_id={a.id}&back=//evil.example/students").get_data(as_text=True)
    assert "Back to Students" not in page and 'href="//evil.example' not in page


# ---------------------------------------------------------------- past sessions

@pytest.fixture
def past(world, db):
    """2025-26 closed, with an unpaid month for Asha in it (not brought forward), viewed in the top bar."""
    old = svc.create_session(2025)
    old.is_closed = True
    a = world["a"]
    from balseva.models import StudentEnrolment
    enr = StudentEnrolment(student=a, session=old, bus_id=a.bus_id, join_month=old.start_date, status="active")
    db.session.add(enr)
    db.session.flush()
    db.session.add(FeeCharge(student_id=a.id, session_id=old.id, enrolment_id=enr.id, kind="monthly",
                             period=old.start_date, base_amount=D(900), amount=D(900)))
    db.session.commit()
    return old


def _view(client, sess):
    return client.post("/masters/sessions/view", data={"session_id": sess.id, "next": "/students/"})


def test_read_only_past_session_hides_collect_and_refuses_payment(world, db, client, past):
    login(client, "root")
    _view(client, past)
    html = client.get("/students/").get_data(as_text=True)
    row = _row(html, world["a"])
    assert "₹900" in row and not _has_collect(row) and 'id="collectDlg"' not in html
    a = world["a"]
    r = client.get(f"/payments/collect?student_id={a.id}&embed=1", headers=HX)
    assert r.status_code == 409 and 'data-collect-view="locked"' in r.get_data(as_text=True)
    r = client.post("/payments/collect", data={"student_id": a.id, "amount": "900", "mode": "cash", "embed": "1",
                                               "idempotency_key": "past-1"}, headers=HX)
    assert r.status_code == 409 and _payments(db) == 0


def test_unlocked_past_session_shows_collect(world, db, client, past):
    past.allow_changes = True
    db.session.commit()
    login(client, "root")
    _view(client, past)
    html = client.get("/students/").get_data(as_text=True)
    assert _has_collect(_row(html, world["a"])) and 'id="collectDlg"' in html
