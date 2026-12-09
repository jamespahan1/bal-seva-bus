"""Session-wise data (item 16): the session switcher scopes every page, 11 fee months (June to April), closed
sessions are read-only unless the owner allows changes, starting a new session brings balances forward once,
and a past session's export can be imported without counting its arrears twice. Synthetic data only."""
from datetime import date

import pytest

from balseva.extensions import db as _db
from balseva.models import AcademicSession, AuditLog, Expense, FeeCharge, Payment, Student, StudentEnrolment
from balseva.money import D
from balseva.months import session_months
from balseva.services import sessions as svc
from balseva.services.fees import balances_for, student_balance, sync_all
from balseva.services.payments import PaymentError, record_payment

from .conftest import login, make_student


@pytest.fixture
def two(world, db):
    """2025-26 (closed, its arrears already brought into 2026-27) + the world's 2026-27 (current)."""
    old = svc.create_session(2025)
    old.is_closed = True
    pastonly = make_student("Pari Pastonly", world["bus1"], old, fee=700)
    pastonly.status = "left"
    for e in pastonly.enrolments:
        e.status, e.left_month = "left", date(2026, 4, 1)
    db.session.flush()
    from balseva.models import FeeCharge as FC
    for m in old.months:
        db.session.add(FC(student_id=pastonly.id, session_id=old.id, enrolment_id=pastonly.enrolments[0].id,
                          kind="monthly", period=m, base_amount=D(700), amount=D(700)))
    db.session.flush()
    p = Payment(receipt_no="BSL/2025-26/0001", session_id=old.id, student_id=pastonly.id, amount=D(7700),
                mode="cash", paid_on=date(2025, 7, 1), source="legacy")
    db.session.add(p)
    db.session.flush()
    from balseva.services.fees import apply_credit
    apply_credit(pastonly)
    db.session.commit()
    return {**world, "old": old, "pastonly": pastonly, "old_payment": p}


def _view(client, sess):
    return client.post("/masters/sessions/view", data={"session_id": sess.id, "next": "/dashboard"})


# ---------------------------------------------------------------- 11 fee months

def test_a_session_bills_eleven_months_june_to_april_and_never_may(world, db, app):
    months = session_months(2026)
    assert len(months) == 11 and months[0] == date(2026, 6, 1) and months[-1] == date(2027, 4, 1)
    assert date(2027, 5, 1) not in months
    app.config["FIXED_TODAY"] = "2027-05-20"
    sync_all()
    a = world["a"]
    periods = sorted(c.period for c in db.session.scalars(db.select(FeeCharge).where(FeeCharge.student_id == a.id)))
    assert periods == months  # May 2027 is never billed
    assert student_balance(a).due == D(11 * 1200) and student_balance(a).upcoming == 0
    # Reports open on April in May (May has no fee); the daily summary counts the same 11 months.
    assert svc.default_month(world["session"]) == date(2027, 4, 1)
    from balseva.services import daily_summary
    s = daily_summary.build(date(2027, 5, 20))
    assert s.outstanding == D(11 * 1200 + 11 * 1500)


def test_upcoming_session_bills_nothing_and_adds_no_upcoming(world, db, app):
    app.config["FIXED_TODAY"] = "2027-05-10"
    nxt, stats = svc.create_next(world["session"], {world["a"].id}, promote=False)
    db.session.commit()
    assert nxt.is_upcoming and not nxt.is_current and stats["enrolled"] == 1
    sync_all()
    assert not db.session.scalar(db.select(FeeCharge.id).where(FeeCharge.session_id == nxt.id))
    bal = student_balance(world["a"])
    assert bal.upcoming == 0  # the 2027-28 months are not "upcoming" dues of today
    assert student_balance(world["a"], session=nxt).due == 0


# ---------------------------------------------------------------- switcher scopes pages

def test_switching_sessions_scopes_every_page(two, client, db):
    login(client, "office")
    html = client.get("/students/?status=all").get_data(as_text=True)
    assert "Asha Synthetic" in html and "Pari Pastonly" not in html
    assert "session-banner" not in html
    assert _view(client, two["old"]).status_code == 302
    pages = {}
    for url in ("/dashboard", "/students/?status=all", "/payments/", "/reports/collection", "/accounts/",
                "/expenses/", "/fuel/?status=approved", "/accounts/reports/income"):
        r = client.get(url)
        assert r.status_code == 200, url
        pages[url] = r.get_data(as_text=True)
        assert "You are viewing 2025-2026, a past session. Read-only." in pages[url], url
    assert "Pari Pastonly" in pages["/students/?status=all"] and "Asha Synthetic" not in pages["/students/?status=all"]
    assert "BSL/2025-26/0001" in pages["/payments/"]
    assert "2025-2026" in pages["/reports/collection"]
    assert "Brought forward" in pages["/students/?status=all"]
    # Student page of the old session: its rows only, no collect button.
    page = client.get(f"/students/{two['pastonly'].id}").get_data(as_text=True)
    assert "Billed in 2025-26" in page and "payments/collect?student_id" not in page
    # Switch back: the banner goes and the current students are listed.
    _view(client, two["session"])
    html = client.get("/students/?status=all").get_data(as_text=True)
    assert "session-banner" not in html and "Asha Synthetic" in html


def test_switcher_lists_every_session_and_drivers_do_not_get_it(two, client):
    login(client, "office")
    html = client.get("/dashboard").get_data(as_text=True)
    assert "session-switch" in html and "View session" in html and "2025–26" in html
    login(client, "driver1")
    assert "session-switch" not in client.get("/driver/").get_data(as_text=True)
    assert client.post("/masters/sessions/view", data={"session_id": two["old"].id}).status_code == 403


def test_assistant_answers_for_the_viewed_session(two, app, client):
    from balseva.services import ai
    with app.test_request_context():
        from flask import session as cookie
        cookie[svc.VIEW_KEY] = two["old"].id
        out = ai.t_unpaid_students(None)
        assert out["summary"]["session"] == "2025-2026"
        assert "past, closed session" in ai._session_note(two["users"]["admin"])
        assert ai._session_start() == date(2025, 6, 1)


# ---------------------------------------------------------------- read-only past sessions

def test_closed_session_is_read_only(two, client, db):
    login(client, "office")
    _view(client, two["old"])
    r = client.post("/payments/collect", data={"student_id": two["a"].id, "amount": "500", "mode": "cash"})
    assert r.status_code == 302
    assert db.session.scalar(db.select(db.func.count(Payment.id)).where(Payment.amount == D(500))) == 0
    # By date too, whatever session is viewed.
    with pytest.raises(PaymentError):
        record_payment(two["pastonly"], 100, "cash", paid_on=date(2026, 3, 1))
    from balseva.services import expenses
    with pytest.raises(expenses.ExpenseError):
        expenses.create_by_admin(two["users"]["admin"], {"expense_date": "2026-03-03", "amount": "100",
                                                         "category_id": str(expenses.categories()[0].id),
                                                         "paid_from": "cash"})
    with pytest.raises(PaymentError):
        from balseva.services.payments import reverse_payment
        reverse_payment(two["old_payment"], "wrong", two["users"]["admin"])


def test_only_the_owner_can_allow_changes_and_it_is_audited(two, client, db):
    old = two["old"]
    login(client, "office")  # admin, not the owner
    assert client.post(f"/masters/sessions/{old.id}/allow-changes", data={"allow": "1", "reason": "x"}).status_code == 403
    login(client, "root")
    assert client.post(f"/masters/sessions/{old.id}/allow-changes", data={"allow": "1"}).status_code == 302
    db.session.refresh(old)
    assert not old.allow_changes  # a reason is required
    client.post(f"/masters/sessions/{old.id}/allow-changes", data={"allow": "1", "reason": "late receipt"})
    db.session.refresh(old)
    assert old.allow_changes and not old.read_only
    log = db.session.scalar(db.select(AuditLog).where(AuditLog.entity_type == "academic_sessions")
                            .order_by(AuditLog.id.desc()))
    assert "changes allowed" in log.summary and "late receipt" in log.summary
    p = record_payment(two["pastonly"], 100, "cash", paid_on=date(2026, 3, 1)).payment
    assert p.session_id == old.id and p.receipt_no == "BS/2025-26/00001"
    _view(client, old)
    assert "Changes are allowed by the owner" in client.get("/dashboard").get_data(as_text=True)
    client.post(f"/masters/sessions/{old.id}/allow-changes", data={"allow": "0"})
    db.session.refresh(old)
    assert old.read_only


# ---------------------------------------------------------------- start a new session

def test_new_session_preview_and_start_bring_balances_forward_once(world, client, db, app):
    sess, a, b = world["session"], world["a"], world["b"]
    a.class_name, b.class_name = "5", "UKG"
    record_payment(a, 5000, "cash", paid_on=date(2026, 11, 10))
    db.session.commit()
    app.config["FIXED_TODAY"] = "2027-06-02"
    login(client, "office")
    assert client.get("/masters/sessions/new").status_code == 403  # owner only
    login(client, "root")
    html = client.get("/masters/sessions/new").get_data(as_text=True)
    assert "Asha Synthetic" in html and "Bilal Synthetic" in html and "BS/2027-28/00001" in html
    assert 'value="6"' in html  # class 5 promoted to 6
    # Untick Bilal (leaving); start at once (it is June).
    r = client.post("/masters/sessions/new", data={"keep": [str(a.id)], "promote": "1", "confirm": "1",
                                                   f"class_{a.id}": "6", f"class_{b.id}": "1"})
    assert r.status_code == 302
    new = svc.by_year(2027)
    db.session.refresh(sess)
    assert new.is_current and not new.is_upcoming and sess.is_closed and sess.read_only
    openings = {c.student_id: c for c in db.session.scalars(db.select(FeeCharge).where(
        FeeCharge.session_id == new.id, FeeCharge.kind == "opening"))}
    assert openings[a.id].amount == D(11 * 1200 - 5000)
    assert openings[b.id].amount == D(11 * 1500)  # leaving, still owes: old dues only
    enr_b = next(e for e in b.enrolments if e.session_id == new.id)
    assert enr_b.status == "left" and b.status == "left"
    assert a.class_name == "6" and next(e for e in a.enrolments if e.session_id == sess.id).class_name == "5"
    # Never double counted: today's due is the brought-forward balance plus June.
    sync_all()
    assert student_balance(a).due == D(11 * 1200 - 5000 + 1200)
    assert student_balance(a, session=sess).due == 0 and student_balance(a, session=sess).carried == D(11 * 1200 - 5000)
    assert student_balance(b).due == D(11 * 1500)
    p = record_payment(a, 1000, "cash", paid_on=date(2027, 6, 2)).payment
    assert p.receipt_no == "BS/2027-28/00001"
    # The ledger names the opening balance.
    from balseva.services.fees import ledger
    assert any(r.label == "Brought forward from 2026-27" for r in ledger(a))
    # The next one (2028-29) can now only be prepared as upcoming; nothing is started twice.
    client.post("/masters/sessions/new", data={"keep": [str(a.id)], "confirm": "1"})
    later = svc.by_year(2028)
    assert later.is_upcoming and new.is_current
    assert db.session.scalar(db.select(db.func.count(FeeCharge.id)).where(FeeCharge.session_id == later.id)) == 0


def test_created_early_as_upcoming_then_started_by_the_owner_from_june(world, client, db, app):
    sess, a = world["session"], world["a"]
    app.config["FIXED_TODAY"] = "2027-05-15"
    login(client, "root")
    assert "June is here" not in client.get("/dashboard").get_data(as_text=True)
    client.post("/masters/sessions/new", data={"keep": [str(a.id)], "confirm": "1"})
    new = svc.by_year(2027)
    assert new.is_upcoming and sess.is_current and not sess.is_closed
    assert not db.session.scalar(db.select(FeeCharge.id).where(FeeCharge.session_id == new.id))
    # May payments still go to 2026-27.
    assert record_payment(a, 100, "cash", paid_on=date(2027, 5, 15)).payment.session_id == sess.id
    db.session.commit()
    assert client.post(f"/masters/sessions/{new.id}/start").status_code == 302
    db.session.refresh(new)
    assert new.is_upcoming  # refused before 1 June
    app.config["FIXED_TODAY"] = "2027-06-01"
    html = client.get("/dashboard").get_data(as_text=True)
    assert "June is here: session 2027-2028 has not been started." in html  # reminder, never automatic
    db.session.refresh(new)
    assert new.is_upcoming
    client.post(f"/masters/sessions/{new.id}/start")
    db.session.refresh(new)
    db.session.refresh(sess)
    assert new.is_current and sess.is_closed
    assert "June is here" not in client.get("/dashboard").get_data(as_text=True)
    total = sum((b.due for b in balances_for([a]).values()), D(0))
    assert total == D(11 * 1200 - 100)  # brought forward once (June not billed until the month is synced)


def test_class_promotion():
    assert svc.promote_class("5") == "6" and svc.promote_class("Class 9") == "Class 10"
    assert svc.promote_class("LKG") == "UKG" and svc.promote_class("UKG") == "1"
    assert svc.promote_class("IV") == "V" and svc.promote_class("") == ""


# ---------------------------------------------------------------- import of a past session

def test_past_session_file_imported_after_the_current_one_does_not_double_count(app, db, tmp_path):
    from balseva.legacy.importer import import_legacy, verify
    from .test_importer import S25, S26, build_rows, write_csv
    rows = build_rows()
    # The old app exports every session in one file; the "2025-26" export only names 2025-26 as selected.
    file25 = write_csv(tmp_path / "bal_seva_transfer_2025-2026.csv",
                       [dict(r, CurrentSession=S25) if r["RecordType"] == "CURRENT_SESSION" else r for r in rows])
    file26 = write_csv(tmp_path / "bal_seva_transfer_2026-2027.csv", rows)
    # Production held only 2026-27 first:
    run, rep = import_legacy(str(file26), only_session=S26)
    assert rep.ok, rep.failures
    due_26_only = sum((b.due for b in balances_for(db.session.scalars(db.select(Student)).all()).values()), D(0))
    # Then the 2025-26 rows of the 2025-26 export: loaded closed, linked to the 2026-27 opening balances.
    run, rep = import_legacy(str(file25), only_session=S25)
    assert rep.ok, rep.failures
    text = rep.text()
    assert "No double counting" in text and "[FAIL]" not in text
    s25 = db.session.scalar(db.select(AcademicSession).where(AcademicSession.label == S25))
    s26 = db.session.scalar(db.select(AcademicSession).where(AcademicSession.label == S26))
    assert s25.is_closed and not s25.is_current and s26.is_current and not s26.is_closed
    after = sum((b.due for b in balances_for(db.session.scalars(db.select(Student)).all()).values()), D(0))
    # Only Om (not carried by the old app, owner decision: old dues only) adds to today's dues.
    assert after == due_26_only + D(2700)
    unpaid_25 = sum((c.outstanding for c in db.session.scalars(db.select(FeeCharge).where(
        FeeCharge.session_id == s25.id, FeeCharge.void.is_(False)))), D(0))
    assert unpaid_25 == 0
    # Same end state as importing the whole file in one go: compare with a fresh import elsewhere.
    n_enr = db.session.scalar(db.select(db.func.count(StudentEnrolment.id)))
    run2, rep2 = import_legacy(str(file25))  # the whole 2025-26 export again: nothing new, nothing flipped
    assert rep2.ok, rep2.failures and not run2.created
    db.session.refresh(s25)
    db.session.refresh(s26)
    assert s26.is_current and s25.is_closed
    assert db.session.scalar(db.select(db.func.count(StudentEnrolment.id))) == n_enr
    assert verify(str(file26)).ok
    # The placeholder made for a deleted 2026-27 payment of a 2025-26-only student is merged into the student.
    assert not db.session.scalar(db.select(Student).where(Student.legacy_id.like("orphan-%"),
                                                          Student.name == "Pia Fake"))


def test_whole_file_with_an_older_current_session_never_reopens_it(app, db, tmp_path):
    from balseva.legacy.importer import import_legacy
    from .test_importer import S25, S26, build_rows, write_csv
    rows = build_rows()
    import_legacy(str(write_csv(tmp_path / "a.csv", rows)))
    total = db.session.scalar(db.select(db.func.count(Payment.id)))
    run, rep = import_legacy(str(write_csv(tmp_path / "b.csv", [
        dict(r, CurrentSession=S25) if r["RecordType"] == "CURRENT_SESSION" else r for r in rows])))
    assert rep.ok and not run.created
    s25 = db.session.scalar(db.select(AcademicSession).where(AcademicSession.label == S25))
    assert s25.is_closed and not s25.is_current
    assert db.session.scalar(db.select(db.func.count(Payment.id))) == total
