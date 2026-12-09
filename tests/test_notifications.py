"""Owner notification centre and phone notifications (item 21)."""
import io
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from PIL import Image
from sqlalchemy import select

from balseva.models import AppSetting, Job, Notification, NotificationRead, Payment, PaymentSubmission
from balseva.services import jobs, notifications as nt, push
from balseva.services.payments import PaymentError, record_payment, reverse_payment
from tests.conftest import login, make_user
from tests.test_fuel import REVIEW, fake_ocr, upload  # noqa: F401  (fixture)
from tests.test_odometer import _post as odo_post

SUB = {"keys": {"p256dh": "BPpub", "auth": "authkey"}}
IST = timezone(timedelta(hours=5, minutes=30))
NOON = datetime(2026, 11, 15, 12, 0, tzinfo=IST)


@pytest.fixture
def sent(app, monkeypatch):
    """VAPID keys set and a fake push service that records (endpoint, payload)."""
    pub, priv = push.generate_keys()
    monkeypatch.setenv("VAPID_PUBLIC_KEY", pub)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", priv)
    out = []

    def fake(sub, data, k):
        out.append((sub.endpoint, json.loads(data)))
        return type("R", (), {"status_code": 201})()
    push.set_sender(fake)
    yield out
    push.set_sender(None)


def phone(db, user, name):
    s = push.subscribe(user, {**SUB, "endpoint": f"https://push.example.invalid/{name}"})
    db.session.commit()
    return s


def work():
    """The worker: notify.push queues push.send jobs, which go out on the next pass."""
    for _ in range(3):
        jobs.run_once()


def notes(db, kind=None, logins=False):
    q = select(Notification).order_by(Notification.id)
    if kind:
        q = q.where(Notification.kind == kind)
    elif not logins:
        q = q.where(Notification.kind != "driver_login")
    return db.session.scalars(q).all()


def pay(world, db, amount=1200, actor="admin", student="a", **kw):
    r = record_payment(world[student], amount, "cash", actor=world["users"][actor], **kw)
    db.session.commit()
    return r.payment


# ---------------------------------------------------------------- events: one each, only after commit

def test_counter_payment_creates_exactly_one_notification_after_commit(world, db, client):
    login(client, "office")
    r = client.post("/payments/collect", data={"student_id": world["a"].id, "amount": "1200", "mode": "cash",
                                               "idempotency_key": "k1"})
    assert r.status_code == 302
    client.post("/payments/collect", data={"student_id": world["a"].id, "amount": "1200", "mode": "cash",
                                           "idempotency_key": "k1"})  # double submit: replayed, not announced again
    [n] = notes(db)
    p = db.session.scalar(select(Payment))
    assert (n.category, n.kind, n.link, n.bus_id, n.session_id, n.actor_user_id) == (
        "fees", "payment_recorded", f"/payments/{p.id}", world["bus1"].id, p.session_id, world["users"]["admin"].id)
    assert nt.params_of(n) == {"student": "Asha Synthetic", "amount": "1200.00", "mode": "cash",
                               "receipt": p.receipt_no, "collected_by": "Office"}
    title, body = nt.text(n)
    assert title == "₹1,200 paid for Asha Synthetic" and body == f"Cash · receipt {p.receipt_no} · collected by Office"
    assert db.session.scalars(select(Job).where(Job.kind == "notify.push")).one()


def test_no_notification_when_the_save_fails_or_rolls_back(world, db, client):
    login(client, "office")
    client.post("/payments/collect", data={"student_id": world["a"].id, "amount": "0", "mode": "cash"})
    client.post("/payments/collect", data={"student_id": world["a"].id, "amount": "100", "mode": "nope"})
    assert notes(db) == []
    record_payment(world["a"], 500, "cash", actor=world["users"]["admin"])  # saved in the session ...
    db.session.rollback()  # ... but never committed
    db.session.commit()
    assert notes(db) == [] and db.session.query(Job).count() == 0
    with pytest.raises(PaymentError):
        record_payment(world["a"], -1, "cash", actor=world["users"]["admin"])
    db.session.rollback()
    assert notes(db) == []


def test_driver_collection_submitted_approved_rejected_and_reversal(world, db, client):
    login(client, "driver1")
    client.post("/driver/collect", data={"student_id": world["a"].id, "amount": "1200", "mode": "cash",
                                         "idempotency_key": "d1"})
    client.post("/driver/collect", data={"student_id": world["a"].id, "amount": "300", "mode": "upi",
                                         "idempotency_key": "d2"})
    subs = db.session.scalars(select(PaymentSubmission).order_by(PaymentSubmission.id)).all()
    assert [n.kind for n in notes(db)] == ["collection_submitted", "collection_submitted"]
    assert notes(db)[0].waiting and notes(db)[0].actor_user_id == world["users"]["driver1"].id
    login(client, "office")
    client.post(f"/approvals/{subs[0].id}/approve", data={"amount": "1200"})
    client.post(f"/approvals/{subs[1].id}/reject", data={"reason": "Parent says not paid"})
    kinds = [n.kind for n in notes(db)]
    assert kinds == ["collection_submitted", "collection_submitted", "collection_approved", "collection_rejected"]
    approved = notes(db, "collection_approved")[0]
    assert "receipt" in nt.text(approved)[1] and nt.params_of(approved)["driver"] == "Driver1"
    assert "Parent says not paid" in nt.text(notes(db, "collection_rejected")[0])[1]
    pay_id = db.session.scalar(select(Payment.id))
    client.post(f"/payments/{pay_id}/reverse", data={"reason": "Entered twice"})
    [rev] = notes(db, "payment_reversed")
    assert rev.link == f"/payments/{pay_id}" and "Entered twice" in nt.text(rev)[1]


def test_odometer_readings_announce_km_today_and_mismatch(world, db, client):
    from balseva.models import OdometerReading
    db.session.add(OdometerReading(bus_id=world["bus1"].id, day=datetime(2026, 11, 14).date(), kind="end",
                                   km=Decimal("45000")))
    db.session.commit()
    login(client, "driver1")
    odo_post(client, "start", "45210", photo=False)
    odo_post(client, "end", "45295.4")
    [start, end] = notes(db)
    assert (start.kind, start.category, start.bus_id) == ("odometer_added", "drivers", world["bus1"].id)
    ps = nt.params_of(start)
    assert ps["flags"] == ["ran_unrecorded"] and ps["gap_km"] == "210.000" and "km_today" not in ps
    assert "ran 210 km without a reading" in nt.text(start)[1]
    assert nt.params_of(end)["km_today"] == "85.400"
    assert nt.text(end) == ("Driver1 sent the end of day odometer reading for Bus A",
                            "45,295.4 km · 85.4 km today · ⚠ ran 210 km without a reading")
    assert end.link == f"/fuel/odometer?month=2026-11&bus={world['bus1'].id}"
    row = db.session.scalar(select(OdometerReading).where(OdometerReading.kind == "end",
                                                          OdometerReading.day == datetime(2026, 11, 15).date()))
    client.post(f"/driver/odometer/{row.id}/edit", data={"km": "45300"})
    edited = notes(db, "odometer_edited")[-1]
    assert nt.params_of(edited)["old_km"] == "45295.400" and "45,295.4 → 45,300 km" in nt.text(edited)[1]
    client.post(f"/driver/odometer/{row.id}/delete")
    assert [n.kind for n in notes(db)][-1] == "odometer_deleted"
    assert len(notes(db)) == 4


def test_fuel_bill_and_driver_login_events(world, db, client, fake_ocr):  # noqa: F811
    login(client, "driver1")
    assert [n.kind for n in notes(db, logins=True)] == ["driver_login"]
    assert nt.text(notes(db, logins=True)[0]) == ("Driver1 signed in", "Bus A")
    r = upload(client)
    assert notes(db, "fuel_submitted") == []  # a draft is not announced
    client.post(r.headers["Location"], data=REVIEW)
    [f] = notes(db, "fuel_submitted")
    assert f.waiting and nt.text(f)[1] == "40.5 L · ₹3,730.05 · waiting for approval"
    from tests.test_accounts import cat
    buf = io.BytesIO()
    Image.new("RGB", (300, 300)).save(buf, "PNG")
    buf.seek(0)
    client.post("/driver/expenses/new", data={"bus_id": str(world["bus1"].id), "category_id": str(cat("Tyres").id),
                                              "amount": "8000", "expense_date": "2026-11-08", "vendor": "Tyre shop",
                                              "bill_photo": (buf, "bill.png")}, content_type="multipart/form-data")
    [e] = notes(db, "expense_submitted")
    assert e.category == "drivers" and nt.text(e)[0] == "Driver1 sent a bill for Bus A"


def test_failed_driver_upload_is_not_announced(world, db, client):
    login(client, "driver1")
    n0 = len(notes(db))
    assert "Enter the odometer reading" in odo_post(client, "start", "abc").get_data(as_text=True)
    assert len(notes(db)) == n0


# ---------------------------------------------------------------- push: right people, settings

def test_push_goes_to_the_owner_only_by_default_never_to_drivers_or_the_actor(world, db, sent):
    u = world["users"]
    phone(db, u["superadmin"], "owner")
    phone(db, u["admin"], "office")
    phone(db, u["accountant"], "accounts")
    phone(db, u["driver1"], "driver")
    pay(world, db)
    work()
    assert [e for e, _ in sent] == ["https://push.example.invalid/owner"]
    data = sent[0][1]
    assert data["title"] == "Fees · ₹1,200 paid for Asha Synthetic"
    assert data["url"] == f"/notifications/{notes(db)[0].id}/open"
    sent.clear()
    pay(world, db, 300, actor="superadmin")  # the owner's own payment: no phone notification for the owner
    work()
    assert sent == []
    nt.save_prefs(u["admin"], True, {c: True for c in nt.CATEGORIES}, [], "", "", False)  # an admin opts in
    db.session.commit()
    pay(world, db, 400, actor="superadmin")
    work()
    assert [e for e, _ in sent] == ["https://push.example.invalid/office"]
    sub = db.session.scalar(select(push.PushSubscription).where(push.PushSubscription.endpoint.endswith("office")))
    assert sub.last_push_status == 201 and sub.last_push_at is not None
    with pytest.raises(nt.SettingsError):
        nt.save_prefs(u["driver1"], True, {}, [], "", "", False)


def test_category_event_and_quiet_hours_settings(world, db, sent):
    owner = world["users"]["superadmin"]
    phone(db, owner, "owner")
    nt.save_prefs(owner, True, {"fees": False, "drivers": True, "vehicles": True, "system": True}, [], "", "", False)
    db.session.commit()
    pay(world, db)
    work()
    assert sent == []  # Fees switched off
    n = notes(db)[0]
    assert nt.unread_count(owner) == 1  # ... but it is in the centre
    nt.save_prefs(owner, True, {c: True for c in nt.CATEGORIES}, ["payment_recorded"], "", "", False)
    assert not nt.push_wanted(owner, n)  # this event switched off
    nt.save_prefs(owner, True, {c: True for c in nt.CATEGORIES}, [], "22:00", "07:00", False)
    late = datetime(2026, 11, 15, 23, 30, tzinfo=IST)
    early = datetime(2026, 11, 16, 6, 59, tzinfo=IST)
    assert not nt.push_wanted(owner, n, now=late) and not nt.push_wanted(owner, n, now=early)
    assert nt.push_wanted(owner, n, now=datetime(2026, 11, 16, 7, 0, tzinfo=IST))
    nt.save_prefs(owner, True, {c: True for c in nt.CATEGORIES}, [], "13:00", "15:00", False)
    assert nt.push_wanted(owner, n, now=NOON) and not nt.push_wanted(owner, n, now=NOON.replace(hour=14))
    nt.save_prefs(owner, False, {c: True for c in nt.CATEGORIES}, [], "", "", False)
    assert not nt.push_wanted(owner, n)  # all off
    with pytest.raises(nt.SettingsError):
        nt.save_prefs(owner, True, {}, [], "22:00", "", False)
    with pytest.raises(nt.SettingsError):
        nt.save_prefs(owner, True, {}, [], "25:00", "07:00", False)


def test_settings_page_saves_and_shows_ios_hint_and_test_push(world, db, client, sent):
    login(client, "root")
    page = client.get("/notifications/settings").get_data(as_text=True)
    assert "ios-hint" in page and "Add to Home Screen" in page and 'name="ev_payment_recorded"' in page
    assert "Document expiring" in page  # the owner may open vehicle documents
    form = {"on": "1", "cat_fees": "1", "cat_drivers": "1", "cat_vehicles": "1", "cat_system": "1",
            "quiet_from": "22:00", "quiet_to": "06:30", "bundle_fees": "1",
            **{f"ev_{k}": "1" for k in nt.EVENTS if k != "driver_login"}}
    assert client.post("/notifications/settings", data=form).status_code == 302
    p = nt.prefs(world["users"]["superadmin"])
    assert (p["quiet_from"], p["quiet_to"], p["bundle_fees"], p["off"]) == ("22:00", "06:30", True, ["driver_login"])
    phone(db, world["users"]["superadmin"], "owner")
    client.post("/notifications/settings", data={"action": "test"})
    work()
    assert sent and sent[-1][1]["title"].startswith("Test · ")
    login(client, "accounts")
    page = client.get("/notifications/settings").get_data(as_text=True)
    assert "Document expiring" not in page  # the accountant cannot open vehicle documents


def test_fee_payments_bundle_into_one_push_per_window(world, db, sent):
    owner = world["users"]["superadmin"]
    phone(db, owner, "owner")
    nt.save_prefs(owner, True, {c: True for c in nt.CATEGORIES}, [], "", "", True)
    db.session.commit()
    pay(world, db, 100)
    pay(world, db, 200, student="b")
    work()
    assert sent == []
    [bundle] = db.session.scalars(select(Job).where(Job.kind == "notify.bundle")).all()
    assert bundle.run_after > datetime.utcnow() + timedelta(minutes=14)
    pay(world, db, 300)
    work()
    assert db.session.query(Job).filter(Job.kind == "notify.bundle").count() == 1
    bundle.run_after = datetime.utcnow()  # 15 minutes later
    db.session.commit()
    work()
    assert len(sent) == 1
    assert sent[0][1]["title"] == "Fees · 3 payments, ₹600" and sent[0][1]["tag"] == "fees-bundle"
    assert "Asha Synthetic ₹100" in sent[0][1]["body"] and sent[0][1]["url"] == "/notifications/?cat=fees"
    # Something that is not a fee payment is never held back.
    login_n = nt.emit("driver_login", {"driver": "D", "bus": "Bus A"}, "/masters/drivers")
    db.session.commit()
    work()
    assert len(sent) == 2 and login_n is None
    pay(world, db, 50)  # the next payment opens a new window
    work()
    assert len(sent) == 2 and db.session.query(Job).filter(Job.kind == "notify.bundle",
                                                           Job.status == "queued").count() == 1


def test_push_in_the_recipients_language(world, db, sent):
    owner = world["users"]["superadmin"]
    owner.language = "hi"
    phone(db, owner, "owner")
    pay(world, db)
    work()
    title = sent[0][1]["title"]
    assert title.startswith("फ़ीस · ") and "Asha Synthetic" in title and "₹1,200" in title


# ---------------------------------------------------------------- the centre: read state, roles, pages

def test_mark_read_mark_all_and_open(world, db, client):
    owner = world["users"]["superadmin"]
    for amount in (100, 200, 300):
        pay(world, db, amount)
    login(client, "root")
    assert client.get("/notifications/feed").get_json() == {"unread": 3, "latest": notes(db)[-1].id}
    page = client.get("/notifications/").get_data(as_text=True)
    assert page.count('class="nitem cat-fees unread"') == 3 and "₹1,200" not in page
    first = notes(db)[0]
    assert client.post(f"/notifications/{first.id}/read", headers={"X-Requested-With": "fetch"}).get_json() == {
        "ok": True, "unread": 2}
    r = client.get(f"/notifications/{notes(db)[1].id}/open")
    assert r.status_code == 302 and r.headers["Location"].endswith(notes(db)[1].link)
    assert nt.unread_count(owner) == 1
    client.post("/notifications/read-all")
    assert nt.unread_count(owner) == 0 and db.session.query(NotificationRead).count() == 0
    pay(world, db, 400)
    assert nt.unread_count(owner) == 1  # newer than the watermark
    pay(world, db, 500, actor="superadmin")
    assert nt.unread_count(owner) == 1  # your own action is never unread


def test_roles_drivers_and_records_you_cannot_open(world, db, client):
    from balseva.services import documents
    documents.create(world["bus1"], {"doc_type": "insurance", "expiry_date": "2026-11-20", "number": "P1"}, [],
                     world["users"]["admin"])
    db.session.commit()
    nt.vehicle_alerts()
    pay(world, db)
    db.session.commit()
    acc = world["users"]["accountant"]
    assert {n.kind for n in nt.listing(acc)} == {"payment_recorded"}  # no vehicle documents for the accountant
    assert {n.kind for n in nt.listing(world["users"]["admin"])} == {"payment_recorded", "document_expiring"}
    doc_n = notes(db, "document_expiring")[0]
    login(client, "accounts")
    assert client.get(f"/notifications/{doc_n.id}/open").status_code == 403
    assert "Driver collection" not in client.get("/notifications/").get_data(as_text=True)
    login(client, "driver1")
    for url in ("/notifications/", "/notifications/feed", "/notifications/panel", "/notifications/settings"):
        assert client.get(url).status_code == 403, url
    assert 'id="bell"' not in client.get("/driver/").get_data(as_text=True)
    # The bell: the owner by default; an admin only after opting in.
    login(client, "office")
    assert 'id="bell"' not in client.get("/dashboard/").get_data(as_text=True)
    login(client, "root")
    dash = client.get("/dashboard/").get_data(as_text=True)
    assert 'id="bell"' in dash and 'class="bell-count"' in dash


def test_pages_render_today_summary_tabs_and_filters(world, db, client, app):
    from balseva.models import OdometerReading
    pay(world, db, 1200)
    pay(world, db, 1500, student="b")
    db.session.add(OdometerReading(bus_id=world["bus1"].id, day=datetime(2026, 11, 15).date(), kind="start",
                                   km=Decimal("100")))
    db.session.commit()
    t = nt.today_summary(world["users"]["superadmin"])
    assert (t.total, t.count, t.readings_in, [b.name for b in t.missing]) == (Decimal("2700.00"), 2, 1,
                                                                             ["Bus A", "Bus B"])
    login(client, "root")
    for lang in ("en", "hi", "bn"):
        client.post("/language", data={"lang": lang})
        page = client.get("/notifications/")
        assert page.status_code == 200
    client.post("/language", data={"lang": "en"})
    page = client.get("/notifications/").get_data(as_text=True)
    for text in ("Collected today", "Who paid today", "Bilal Synthetic", "Odometer by bus", "Missing", "Today",
                 'aria-current=page', "Drivers", "Vehicles", "System"):
        assert text in page, text
    assert "Bilal Synthetic" not in client.get("/notifications/?cat=drivers&part=list").get_data(as_text=True)
    only_b = client.get(f"/notifications/?bus={world['bus2'].id}&part=list").get_data(as_text=True)
    assert "Bilal Synthetic" in only_b and "Asha Synthetic" not in only_b
    assert "Asha" not in client.get("/notifications/?from=2026-01-01&to=2026-01-02&part=list").get_data(as_text=True)
    panel = client.get("/notifications/panel").get_data(as_text=True)
    assert "Mark all read" in panel and "See all" in panel and "Asha Synthetic" in panel
    assert "Who paid today" in client.get("/notifications/?part=today").get_data(as_text=True)


def test_every_event_renders_in_every_language(world, db, app):
    from balseva.i18n import force_locale
    samples = {"amount": "100", "student": "S", "mode": "cash", "receipt": "R", "collected_by": "C", "driver": "D",
               "by": "B", "reason": "x", "bus": "Bus A", "reading": "end", "km": "10", "km_today": "5",
               "flags": ["below_previous", "end_below_start", "ran_unrecorded"], "gap_km": "3", "old_km": "9",
               "litres": "4", "category": "Tyres", "doc": "Insurance", "days": 7, "expiry": "2026-12-01",
               "due_date": "2026-12-01", "due_km": "50000", "detail": "disk full", "day": "2026-11-15",
               "total": "100", "receipts": 1}
    for kind, ev in nt.EVENTS.items():
        n = Notification(kind=kind, category=ev.category, perm=ev.perm, params=json.dumps(samples))
        for lang in ("en", "hi", "bn"):
            with force_locale(lang):
                title, body = nt.text(n)
                assert title and "%(" not in title + body, (kind, lang)


# ---------------------------------------------------------------- daily checks, system events, clean-up

def test_vehicle_alerts_once_per_state_and_cleanup(world, db, app):
    from balseva.services import documents, maintenance
    documents.create(world["bus1"], {"doc_type": "puc", "expiry_date": "2026-12-10", "number": "P"}, [],
                     world["users"]["admin"])
    documents.create(world["bus2"], {"doc_type": "permit", "expiry_date": "2026-11-01", "number": "Q"}, [],
                     world["users"]["admin"])
    maintenance.create({"bus_id": str(world["bus1"].id), "service_type": "regular", "service_date": "2026-05-01",
                        "garage": "G", "work_done": "Oil", "amount": "100", "paid_from": "cash",
                        "next_due_date": "2026-11-01"}, [], world["users"]["admin"])
    db.session.commit()
    assert nt.tick(datetime(2026, 11, 15, 6, 0, tzinfo=IST)) is None  # before 07:00
    assert nt.tick(NOON) == "done"
    kinds = sorted(n.kind for n in notes(db))
    assert kinds == ["document_expired", "document_expiring", "service_overdue"]
    assert nt.tick(NOON) is None  # once a day
    db.session.execute(db.delete(AppSetting).where(AppSetting.key == nt.DAILY_KEY))
    nt.tick(NOON)
    assert len(notes(db)) == 3  # the next day: nothing changed, nothing new
    old = notes(db)[0]
    old.created_at = datetime.utcnow() - timedelta(days=91)
    db.session.add(NotificationRead(user_id=world["users"]["superadmin"].id, notification_id=old.id))
    db.session.commit()
    assert nt.cleanup() == 1
    db.session.commit()
    assert len(notes(db)) == 2 and db.session.query(NotificationRead).count() == 0


def test_system_events_backup_offsite_daily_summary(world, db, app, monkeypatch):
    from balseva.services import daily_summary as ds, offsite
    offsite.record(False, detail="upload to Google Drive failed")
    offsite.record(True, file="x.age")
    assert [n.kind for n in notes(db)] == ["offsite_failed"]
    monkeypatch.setattr("balseva.services.backup.create_backup", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    r = app.test_cli_runner().invoke(args=["backup"])
    assert r.exit_code != 0
    [b] = notes(db, "backup_failed")
    assert nt.text(b) == ("The nightly backup failed", "disk full") and b.link == "/admin/backups"
    ds.save_settings(True, "", "20:00", "push", [world["users"]["superadmin"].id])
    db.session.commit()
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "x")
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "y")
    push.subscribe(world["users"]["superadmin"], {**SUB, "endpoint": "https://push.example.invalid/o"})
    db.session.commit()
    assert ds.tick(datetime(2026, 11, 15, 20, 5, tzinfo=IST)) == "sent"
    [s] = notes(db, "daily_summary_sent")
    # The owner already got the summary itself on the phone: no second notification about it.
    assert not nt.push_wanted(world["users"]["superadmin"], s)


def test_user_delete_and_data_reset_handle_notifications(world, db, client):
    from balseva.services import datareset, users
    extra = make_user("temp-admin", "admin")
    db.session.commit()
    pay(world, db)
    nt.mark_read(extra, notes(db)[0])
    nt.save_prefs(extra, True, {c: True for c in nt.CATEGORIES}, [], "", "", False)
    db.session.commit()
    assert users.delete_user(extra, world["users"]["superadmin"]) == "removed"  # reads and settings are not history
    db.session.commit()
    assert db.session.get(AppSetting, f"notify:{extra.id}") is None
    datareset.perform("transactions", world["users"]["superadmin"])
    db.session.commit()
    assert notes(db) == []


def test_events_without_an_actor_count_as_unread(world, db):
    owner = world["users"]["superadmin"]
    nt.emit("offsite_failed", {"detail": "timeout"}, "/admin/backups")
    db.session.commit()
    assert nt.unread_count(owner) == 1 and nt.counts_by_category(owner) == {"system": 1}
    n = notes(db)[0]
    assert nt.read_ids(owner, [n.id]) == set()
