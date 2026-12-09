"""Settings > Data reset: each action deletes exactly what it says and keeps the rest, the app works afterwards,
only the superadmin can use it, a failed backup deletes nothing, and a restore brings back identical row counts.
Synthetic demo data only."""
import json
import os
from datetime import date

import pytest
from sqlalchemy import func, select

from balseva.models import (AcademicSession, Account, AppSetting, AuditLog, Bus, Conductor, Driver, Expense,
                            ExpenseCategory, FeeCharge, FeeSlab, FuelEntry, JournalLine, OdometerReading,
                            OpeningBalance, Payment, PaymentMode, PaymentSubmission, PushSubscription, ReceiptCounter,
                            Route, Stop, StopFee, StoredFile, Student, StudentEnrolment, Transfer, User,
                            WhatsAppMessage, WhatsAppOptOut, WhatsAppTemplate)
from balseva.services import datareset as dr
from tests.conftest import PASSWORD, login, make_user

PHRASE = dr.PHRASES


def n(model, *where):
    from balseva.extensions import db
    q = select(func.count()).select_from(model)
    return db.session.scalar(q.where(*where) if where else q)


@pytest.fixture
def full(app, db):
    """The synthetic demo school (payments, dues, fuel with photos, expenses, transfers, driver collections),
    plus an owner, a second superadmin, odometer readings, an opening balance, messages and settings."""
    from balseva.demo import seed, seed_m2
    from balseva.services import ledger, odometer, offsite
    seed()
    db.session.flush()
    seed_m2()
    owner = make_user("owner", "superadmin")
    make_user("partner", "superadmin")
    make_user("accounts", "accountant")
    drv = db.session.scalar(select(User).where(User.username == "demo-driver"))
    bus = db.session.scalar(select(Bus).where(Bus.driver_id == drv.driver_id))
    from werkzeug.datastructures import FileStorage
    from balseva.demo import _photo
    odometer.record(drv, bus, "start", 52000, FileStorage(_photo(["ODO 052000"]), filename="odo.jpg",
                                                          content_type="image/jpeg"), day=date(2026, 11, 14))
    sess = db.session.scalar(select(AcademicSession))
    db.session.add(OpeningBalance(account_id=ledger.account("cash").id, session_id=sess.id, amount=5000,
                                  entered_by_id=owner.id))
    stu = db.session.scalar(select(Student).order_by(Student.id))
    pay = db.session.scalar(select(Payment).order_by(Payment.id))
    db.session.add_all([
        WhatsAppMessage(student_id=stu.id, payment_id=pay.id, phone="+919876500001", template_key="receipt"),
        WhatsAppMessage(student_id=stu.id, phone="+919876500001", template_key="fee_reminder"),
        WhatsAppMessage(phone="+919876500009", direction="in", status="received", body="hello"),
        WhatsAppOptOut(phone="+919876500005"),
        PushSubscription(user_id=drv.id, endpoint="https://push.example/drv", p256dh="k", auth="a"),
        PushSubscription(user_id=owner.id, endpoint="https://push.example/owner", p256dh="k", auth="a"),
        AppSetting(key="daily_summary", value=json.dumps({"enabled": True, "method": "push",
                                                         "user_ids": [owner.id], "time": "19:30"})),
    ])
    db.session.commit()
    offsite.record(True, "balseva-backup-20261114-210000.tar.gz.age")
    from balseva.services.fees import ensure_synced
    ensure_synced()
    return {"owner": owner, "driver": drv, "bus": bus}


def post(client, action, password=PASSWORD, phrase=None, **extra):
    data = {"password": password, "phrase": PHRASE[action] if phrase is None else phrase, **extra}
    url = "/admin/data-reset/restore" if action == "restore" else f"/admin/data-reset/{action}"
    return client.post(url, data=data)


def snapshot():
    return {m.__tablename__: n(m) for m in (Student, StudentEnrolment, Payment, FeeCharge, JournalLine, Expense,
                                             FuelEntry, OdometerReading, Transfer, Bus, Route, Stop, StopFee, Driver,
                                             Conductor, User, FeeSlab, AcademicSession, PaymentSubmission,
                                             StoredFile, WhatsAppMessage, PaymentMode, ExpenseCategory, Account)}


def assert_app_works(client, app, db, driver_too=True):
    """Dashboard, collect fee, reports and the driver home all load."""
    db.session.commit()
    for url in ("/dashboard", "/payments/collect", "/payments", "/approvals", "/students", "/reports/collection",
                "/reports/daily-summary", "/accounts", "/accounts/reports/income", "/accounts/reports/buspnl",
                "/expenses", "/fuel", "/fuel/odometer", "/admin/data-reset", "/admin/audit"):
        r = client.get(url, follow_redirects=True)
        assert r.status_code == 200, url
    if driver_too:
        d = Driver(name="New Driver")
        db.session.add(d)
        db.session.flush()
        make_user("newdriver", "driver", d)
        db.session.commit()
        login(client, "newdriver")
        for url in ("/driver/", "/driver/students", "/driver/collect", "/driver/odometer", "/driver/fuel"):
            assert client.get(url, follow_redirects=True).status_code == 200, url


# ---------------------------------------------------------------- who may

@pytest.mark.parametrize("user", ["demo-admin", "accounts", "demo-driver"])
def test_only_superadmin(app, db, client, full, user):
    before = snapshot()
    login(client, user, "Demo-pass-2026" if user.startswith("demo-") else PASSWORD)
    assert client.get("/admin/data-reset").status_code in (302, 403)
    for action in dr.ACTIONS + ("restore",):
        r = post(client, action, "Demo-pass-2026" if user.startswith("demo-") else PASSWORD, backup="x")
        assert r.status_code in (302, 403)
        if r.status_code == 302:
            assert "/data-reset" not in r.headers["Location"]
    assert snapshot() == before
    assert not os.path.isdir(app.config["BACKUP_DIR"]) or not os.listdir(app.config["BACKUP_DIR"])
    if user != "demo-driver":
        assert b"/admin/data-reset" not in client.get("/dashboard").data


def test_page_shows_live_counts(app, db, client, full):
    login(client, "owner")
    assert b"/admin/data-reset" in client.get("/dashboard").data  # in the Settings menu
    r = client.get("/admin/data-reset")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert f"{n(Payment)} payments (with their receipts)" in html
    assert f"{n(FeeCharge)} fee charges (dues)" in html
    assert f"{n(JournalLine)} ledger lines" in html
    from balseva.money import inr
    assert inr(1087, symbol=False) == "1,087"  # counts use Indian grouping (the demo has fewer than 1,000)
    for phrase in PHRASE.values():
        if phrase != "RESTORE BACKUP":
            assert phrase in html
    assert "Not possible yet." in html  # drivers still have fuel/collections
    # Hindi: the phrase stays in English
    client.post("/language", data={"lang": "hi"})
    html = client.get("/admin/data-reset").get_data(as_text=True)
    assert "DELETE STUDENTS" in html and "डेटा" in html


# ---------------------------------------------------------------- safety

def test_wrong_password_or_phrase_deletes_nothing_and_rate_limits(app, db, client, full):
    login(client, "owner")
    before = snapshot()
    post(client, "students", password="wrong-password-1")
    post(client, "students", phrase="delete students")
    post(client, "students", phrase="DELETE TRANSACTIONS")
    assert snapshot() == before
    assert not os.path.isdir(app.config["BACKUP_DIR"]) or not os.listdir(app.config["BACKUP_DIR"])
    assert n(AuditLog, AuditLog.action == "refused") == 1
    post(client, "students", password="wrong-password-2")
    post(client, "students", password="wrong-password-3")
    r = post(client, "students")  # right this time, but the 6th try in 15 minutes
    assert r.status_code == 429 and snapshot() == before


def test_failed_backup_aborts(app, db, client, full, monkeypatch):
    import balseva.services.backup as backup

    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(backup, "create_backup", broken)
    login(client, "owner")
    before = snapshot()
    r = post(client, "everything")
    assert r.status_code == 302
    assert snapshot() == before
    html = client.get("/admin/data-reset").get_data(as_text=True)
    assert "The backup could not be made, so nothing was deleted" in html and "disk full" in html


def test_failure_mid_way_rolls_back(app, db, client, full, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(dr, "_clear_students", boom)
    login(client, "owner")
    before = snapshot()
    post(client, "everything")  # transactions are deleted first, then this fails: all rolled back
    assert snapshot() == before
    assert "nothing was deleted" in client.get("/admin/data-reset").get_data(as_text=True)


# ---------------------------------------------------------------- each action

def test_clear_transactions(app, db, client, full):
    login(client, "owner")
    before = snapshot()
    keys = list(db.session.scalars(select(StoredFile.storage_key)))
    assert keys and before["payments"] and before["fuel_entries"] and before["expenses"] and before["transfers"]
    last_receipt = db.session.scalar(select(func.max(ReceiptCounter.last_no)))
    r = post(client, "transactions")
    assert r.status_code == 302
    db.session.expire_all()
    after = snapshot()
    for t in ("payments", "fee_charges", "journal_lines", "expenses", "fuel_entries", "odometer_readings",
              "transfers", "payment_submissions", "stored_files"):
        assert after[t] == 0, t
    assert n(OpeningBalance) == 0
    assert n(WhatsAppMessage, WhatsAppMessage.payment_id.is_not(None)) == 0
    assert n(WhatsAppMessage) == before["whatsapp_messages"] - 1  # the receipt message went, the others stay
    for t in ("students", "student_enrolments", "buses", "routes", "stops", "stop_fees", "drivers", "conductors",
              "users", "fee_slabs", "academic_sessions", "payment_modes", "expense_categories", "accounts"):
        assert after[t] == before[t], t
    assert db.session.scalar(select(func.max(ReceiptCounter.last_no))) == last_receipt  # numbering carries on
    from balseva.services.storage import get_storage
    assert not any(get_storage()._path(k).exists() for k in keys)  # photo bytes removed (they are in the backup)
    entry = db.session.scalar(select(AuditLog).where(AuditLog.action == "reset"))
    data = json.loads(entry.after)
    assert entry.entity_id == "transactions" and data["deleted"]["payments"] == before["payments"]
    assert data["backup"].endswith("-pre-clear-transactions.tar.gz") and entry.actor_user_id == full["owner"].id
    assert os.path.exists(os.path.join(app.config["BACKUP_DIR"], data["backup"]))
    assert open(os.path.join(app.config["BACKUP_DIR"], "offsite-request")).read().strip() == data["backup"]
    # Dues are worked out again (nothing paid), and the app works.
    assert_app_works(client, app, db, driver_too=False)
    db.session.expire_all()
    assert n(FeeCharge) > 0 and n(Payment) == 0
    login(client, "owner")
    stu = db.session.scalar(select(Student).order_by(Student.id))
    r = client.post("/payments/collect", data={"student_id": stu.id, "amount": "500", "mode": "cash",
                                               "paid_on": "2026-11-15"}, follow_redirects=True)
    assert r.status_code == 200 and n(Payment) == 1
    assert db.session.scalar(select(Payment.receipt_no)).endswith(f"/{last_receipt + 1:05d}")


def test_clear_transactions_can_restart_receipts(app, db, client, full):
    login(client, "owner")
    post(client, "transactions", restart_receipts="1")
    db.session.expire_all()
    assert n(ReceiptCounter) == 0
    from balseva.services.payments import record_payment
    stu = db.session.scalar(select(Student).order_by(Student.id))
    p = record_payment(stu, 500, "cash", paid_on=date(2026, 11, 15), actor=full["owner"])
    db.session.commit()
    assert p.payment.receipt_no.endswith("/00001")


def test_clear_students(app, db, client, full):
    login(client, "owner")
    before = snapshot()
    post(client, "students")
    db.session.expire_all()
    after = snapshot()
    for t in ("students", "student_enrolments", "payments", "fee_charges", "payment_submissions"):
        assert after[t] == 0, t
    assert n(WhatsAppMessage) == 1  # only the incoming message with no student
    # Expense, fuel and transfer ledger lines stay; the fee ones went.
    assert 0 < after["journal_lines"] < before["journal_lines"]
    for t in ("expenses", "fuel_entries", "odometer_readings", "transfers", "buses", "routes", "stops", "drivers",
              "users", "stored_files", "fee_slabs", "academic_sessions"):
        assert after[t] == before[t], t
    from balseva.services.ledger import journal_is_balanced
    assert journal_is_balanced()
    assert_app_works(client, app, db)


def test_clear_drivers_blocked_until_transactions_cleared(app, db, client, full):
    login(client, "owner")
    before = snapshot()
    post(client, "drivers")
    db.session.expire_all()
    assert snapshot() == before  # blocked: fuel entries and collections still name a driver
    assert "Clear transactions first" in client.get("/admin/data-reset").get_data(as_text=True)
    post(client, "transactions")
    post(client, "drivers")
    db.session.expire_all()
    after = snapshot()
    assert after["drivers"] == 0
    assert n(User, User.role == "driver") == 0
    assert {u.username for u in db.session.scalars(select(User))} == {"demo-admin", "owner", "partner", "accounts"}
    assert n(Bus, Bus.driver_id.is_not(None)) == 0 and after["buses"] == before["buses"]
    assert n(PushSubscription) == 1  # the driver's phone sign-up went, the owner's stayed
    assert after["students"] == before["students"]
    entry = db.session.scalar(select(AuditLog).where(AuditLog.action == "reset", AuditLog.entity_id == "drivers"))
    assert json.loads(entry.after)["deleted"] == {"drivers": 3, "driver_logins": 1}
    assert_app_works(client, app, db)


def test_reset_everything(app, db, client, full):
    login(client, "owner")
    modes_before = n(PaymentMode)
    db.session.add(PaymentMode(code="cardx", label="Card", account_code="bank"))
    db.session.commit()
    post(client, "everything")
    db.session.expire_all()
    after = snapshot()
    for t, v in after.items():
        if t in ("users", "academic_sessions"):
            assert v == 1, t  # the owner; a new empty session for this year
        elif t in ("payment_modes", "expense_categories", "accounts"):
            assert v > 0, t
        else:
            assert v == 0, t
    assert n(PaymentMode) == modes_before  # back to the built-in ones
    assert db.session.scalar(select(User.username)) == "owner"
    assert n(ReceiptCounter) == 0
    assert db.session.scalar(select(AcademicSession)).label == "2026-2027"
    logs = db.session.scalars(select(AuditLog)).all()
    assert len(logs) == 1 and logs[0].entity_id == "everything" and logs[0].action == "reset"
    assert json.loads(logs[0].after)["backup"].endswith("-pre-reset-everything.tar.gz")
    # Settings needed to run are kept.
    assert json.loads(db.session.get(AppSetting, "daily_summary").value)["time"] == "19:30"
    assert db.session.get(AppSetting, "offsite_backup") is not None
    assert n(WhatsAppTemplate) > 0 and n(WhatsAppOptOut) == 1
    assert n(PushSubscription) == 1
    assert_app_works(client, app, db)


# ---------------------------------------------------------------- undo

def test_restore_brings_back_identical_counts(app, db, client, full):
    login(client, "owner")
    before = dr.table_counts()
    photos = [k for k in db.session.scalars(select(StoredFile.storage_key))]
    post(client, "everything")
    db.session.expire_all()
    assert n(Student) == 0
    page = client.get("/admin/data-reset").get_data(as_text=True)
    [b] = dr.list_backups()
    assert b["action"] == "everything" and b["name"] in page and b["counts"]["students"] == before["students"]
    assert not b["offsite"]
    # A wrong phrase restores nothing.
    post(client, "restore", phrase="RESTORE", backup=b["name"])
    db.session.expire_all()
    assert n(Student) == 0
    post(client, "restore", backup=b["name"])
    db.session.expire_all()
    after = dr.table_counts()
    # The backup was taken after the try counter was saved (one more app_settings row) and the restore adds its
    # own audit entry; every other table is back exactly.
    assert after["audit_log"] == before["audit_log"] + 1
    assert after["app_settings"] == before["app_settings"] + 1
    assert {k: v for k, v in after.items() if k not in ("audit_log", "app_settings")} == \
        {k: v for k, v in before.items() if k not in ("audit_log", "app_settings")}
    from balseva.services.storage import get_storage
    assert photos and all(get_storage()._path(k).exists() for k in photos)
    entry = db.session.scalar(select(AuditLog).where(AuditLog.action == "restore"))
    assert entry.after and b["name"] in entry.after
    # The state before the restore was saved too, and the page lists it, so the restore can be undone.
    names = [x["name"] for x in dr.list_backups()]
    assert len(names) == 2 and any(x.endswith("-pre-restore.tar.gz") for x in names)
    assert_app_works(client, app, db)


def test_restore_refuses_unknown_backup(app, db, client, full):
    login(client, "owner")
    assert post(client, "restore", backup="../../etc/passwd").status_code == 404
    assert post(client, "restore", backup="balseva-backup-20261114-210000.tar.gz").status_code == 404


def test_offsite_retention_keeps_reset_backups():
    from balseva.services import offsite
    names = [f"balseva-backup-202612{d:02d}-210000.tar.gz.age" for d in range(1, 9)]
    names.append("balseva-backup-20250101-100000-pre-reset-everything.tar.gz.age")
    assert offsite.expired(names, keep_daily=2, keep_monthly=1) == [n for n in sorted(names[:6], reverse=True)]
