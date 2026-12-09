"""Push notifications, PWA endpoints, offline-replay idempotency, payment modes and accounts,
collection report WhatsApp text, dashboard cards."""
import io
import json
from datetime import date

import pytest
from PIL import Image

from balseva.models import (Expense, FuelEntry, Job, JournalEntry, Payment, PaymentSubmission, PushSubscription)
from balseva.money import D
from balseva.services import jobs, ledger, push
from balseva.services.payments import PaymentError, change_mode, record_payment, submit_collection

from .conftest import login

SUB = {"endpoint": "https://push.example.invalid/abc", "keys": {"p256dh": "BPpub", "auth": "authkey"}}


@pytest.fixture
def vapid(app, monkeypatch):
    pub, priv = push.generate_keys()
    monkeypatch.setenv("VAPID_PUBLIC_KEY", pub)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", priv)
    sent = []
    push.set_sender(lambda sub, data, k: sent.append((sub.endpoint, json.loads(data))))
    yield sent
    push.set_sender(None)


# ---------------------------------------------------------------- push

def test_push_subscribe_and_notifications_on_submission_flow(world, db, client, vapid):
    login(client, "office")
    assert client.get("/push/key").get_json()["publicKey"]
    assert client.post("/push/subscribe", json=SUB).get_json()["ok"]
    client.post("/notifications/settings", data={"on": "1", **{f"cat_{c}": "1" for c in ("fees", "drivers")},
                                                 "ev_collection_submitted": "1"})  # an admin opts in (item 21)
    login(client, "driver1")
    assert client.post("/push/subscribe", json={**SUB, "endpoint": "https://push.example.invalid/drv"}).get_json()["ok"]
    assert client.post("/push/subscribe", json={"endpoint": "http://insecure"}).status_code == 400
    # driver submits -> admins notified
    client.post("/driver/collect", data={"student_id": world["a"].id, "amount": "1200", "mode": "cash",
                                         "idempotency_key": "k-1"})
    db.session.commit()
    jobs.run_once()
    jobs.run_once()  # notify.push queues the push.send jobs, sent on the next pass
    assert vapid[0][0].endswith("/abc") and vapid[0][1]["title"] == "Fees · Driver1 collected ₹1,200 from Asha Synthetic"
    # admin approves -> driver notified
    sub = db.session.scalar(db.select(PaymentSubmission))
    login(client, "office")
    client.post(f"/approvals/{sub.id}/approve", data={"amount": "1200"})
    jobs.run_once()
    assert vapid[-1][0].endswith("/drv") and vapid[-1][1]["title"] == "Collection approved"


def test_push_is_a_noop_without_keys_and_drops_dead_subscriptions(world, db, client, monkeypatch, vapid):
    s = push.subscribe(world["users"]["admin"], SUB)
    db.session.commit()

    class Gone(Exception):
        response = type("R", (), {"status_code": 410})()

    push.set_sender(lambda *a: (_ for _ in ()).throw(Gone()))
    push.notify_admins("t", "b", "/")
    jobs.run_once()
    db.session.expire_all()
    assert db.session.get(PushSubscription, s.id).active is False
    monkeypatch.delenv("VAPID_PUBLIC_KEY")
    assert push.notify_admins("t", "b", "/") == 0
    login(client, "office")
    assert client.get("/push/key").get_json()["publicKey"] is None
    assert client.post("/push/subscribe", json=SUB).get_json()["ok"] is False


# ---------------------------------------------------------------- PWA

def test_manifest_service_worker_offline(client):
    m = client.get("/manifest.webmanifest")
    data = m.get_json()
    assert m.headers["Content-Type"].startswith("application/manifest+json")
    assert data["name"] == "Bal Seva Bus" and data["display"] == "standalone"
    assert {i["sizes"] for i in data["icons"]} == {"192x192", "512x512"} and any(i["purpose"] == "maskable" for i in data["icons"])
    sw = client.get("/sw.js")
    assert sw.headers["Service-Worker-Allowed"] == "/" and b"showNotification" in sw.data and b"/offline" in sw.data
    assert b"offline" in client.get("/offline").data
    for icon in ("icon-192.png", "icon-512.png", "maskable-512.png", "apple-touch-icon.png", "favicon.ico", "favicon.svg"):
        assert client.get(f"/static/icons/{icon}").status_code == 200


def test_bus_icons_versioned_and_sized(app, client):
    """Item 15: yellow school-bus icons; every reference carries the asset version so browsers refetch."""
    v = app.config["ASSET_VERSION"]
    for i in client.get("/manifest.webmanifest").get_json()["icons"]:
        assert i["src"].endswith(f"?v={v}")
    html = client.get("/login").get_data(as_text=True)
    for ref in (f"icons/favicon.ico?v={v}", f"icons/favicon.svg?v={v}", f"icons/apple-touch-icon.png?v={v}",
                f"/manifest.webmanifest?v={v}"):
        assert ref in html
    assert "favicon-32.png" not in html
    ico = client.get("/favicon.ico")
    assert ico.status_code == 200 and ico.data[:4] == b"\x00\x00\x01\x00"
    assert sorted(Image.open(io.BytesIO(ico.data)).ico.sizes()) == [(16, 16), (32, 32), (48, 48)]
    for name, size in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512),
                       ("maskable-512.png", 512)):
        im = Image.open(io.BytesIO(client.get(f"/static/icons/{name}").data)).convert("RGBA")
        assert im.size == (size, size)
    # apple-touch and maskable are opaque full-bleed squares; the favicon SVG has no background
    for name in ("apple-touch-icon.png", "maskable-512.png"):
        im = Image.open(io.BytesIO(client.get(f"/static/icons/{name}").data)).convert("RGBA")
        assert im.getpixel((0, 0))[3] == 255
    svg = client.get("/static/icons/favicon.svg").get_data(as_text=True)
    assert "#F7B500" in svg and "#17140D" in svg


# ---------------------------------------------------------------- offline replay idempotency

def _jpeg():
    b = io.BytesIO()
    Image.new("RGB", (200, 200), (5, 5, 5)).save(b, "JPEG")
    b.seek(0)
    return b


def test_offline_replays_never_double(world, db, client):
    from balseva.services import ocr
    ocr.set_provider(ocr.NoProvider("off"))
    login(client, "driver1")
    for _ in range(2):  # the phone resends the queued fee collection
        client.post("/driver/collect", data={"student_id": world["a"].id, "amount": "500", "mode": "cash",
                                             "idempotency_key": "offline-fee-1"})
    assert db.session.scalar(db.select(db.func.count(PaymentSubmission.id))) == 1
    for _ in range(2):  # fuel photos resent
        client.post("/driver/fuel/new", data={"idempotency_key": "offline-fuel-1", "bill_photo": (_jpeg(), "b.jpg"),
                                              "odometer_photo": (_jpeg(), "o.jpg")}, content_type="multipart/form-data")
    assert db.session.scalar(db.select(db.func.count(FuelEntry.id))) == 1
    exp_id = None
    for _ in range(2):  # bill resent
        client.post("/driver/expenses/new", data={"idempotency_key": "offline-bill-1", "category_id": "2",
                                                  "amount": "300", "expense_date": "2026-11-10"})
    from balseva.services.expenses import ensure_categories
    assert db.session.scalar(db.select(db.func.count(Expense.id))) == 1
    ocr.set_provider(None)


# ---------------------------------------------------------------- payment modes / accounts (owner decisions)

def bal(code, world):
    return ledger.balance(ledger.account(code), world["session"], date(2027, 5, 31))  # session end: mode changes are dated with the real clock


def test_upi_goes_to_director_and_other_to_unclassified(world, db):
    record_payment(world["a"], 1200, "upi", reference="U1", paid_on=date(2026, 11, 3))
    assert bal("director", world) == D(1200)
    assert ledger.account("director").name == "Director account"
    p = Payment(receipt_no="BSL/2026-27/0001", session_id=world["session"].id, student_id=world["a"].id,
                amount=D(700), mode="other", paid_on=date(2026, 11, 2), source="legacy", reference="cheque 12")
    db.session.add(p)
    db.session.flush()
    ledger.post_payment(p)
    assert bal("unclassified", world) == D(700)


def test_change_mode_moves_money_keeps_receipt_and_audits(world, db, client):
    p = Payment(receipt_no="BSL/2026-27/0001", session_id=world["session"].id, student_id=world["a"].id,
                amount=D(700), mode="other", paid_on=date(2026, 11, 2), source="legacy", reference="cheque 12")
    db.session.add(p)
    db.session.flush()
    ledger.post_payment(p)
    db.session.commit()
    login(client, "office")
    assert "BSL/2026-27/0001" in client.get("/payments/needs-mode").get_data(as_text=True)
    client.post(f"/payments/{p.id}/change-mode", data={"mode": "cheque", "reason": ""})
    db.session.expire_all()
    assert db.session.get(Payment, p.id).mode == "other"  # reason required
    client.post(f"/payments/{p.id}/change-mode", data={"mode": "cheque", "reason": "Owner checked: cheque"})
    db.session.expire_all()
    p = db.session.get(Payment, p.id)
    assert p.mode == "cheque" and p.receipt_no == "BSL/2026-27/0001"
    assert bal("unclassified", world) == 0 and bal("bank", world) == D(700)
    je = db.session.scalar(db.select(JournalEntry).where(JournalEntry.kind == "fee_mode_change"))
    assert je and ledger.journal_is_balanced()
    from balseva.models import AuditLog
    assert db.session.scalar(db.select(AuditLog).where(AuditLog.summary.like("Payment mode of BSL/2026-27/0001%")))
    # a later reversal takes the money out of the account it now sits in
    from balseva.services.payments import reverse_payment
    reverse_payment(p, "test", world["users"]["admin"])
    assert bal("bank", world) == 0 and bal("unclassified", world) == 0
    assert "Every receipt has a mode" in client.get("/payments/needs-mode").get_data(as_text=True)
    # income is unaffected by a mode change
    from balseva.services.accounts import collections_by_mode
    assert sum(collections_by_mode(date(2026, 6, 1), date(2027, 5, 31)).values(), D(0)) == 0


def test_change_mode_rules(world, db, client):
    p = record_payment(world["a"], 1200, "cash", paid_on=date(2026, 11, 3)).payment
    with pytest.raises(PaymentError):
        change_mode(p, "cash", "same", world["users"]["admin"])
    with pytest.raises(PaymentError):
        change_mode(p, "bank_transfer", "no ref", world["users"]["admin"])  # needs a reference
    change_mode(p, "bank_transfer", "parent paid by NEFT", world["users"]["admin"], reference="UTR-9")
    assert bal("cash", world) == 0 and bal("bank", world) == D(1200)
    db.session.commit()
    login(client, "accounts")
    assert client.post(f"/payments/{p.id}/change-mode", data={"mode": "cash", "reason": "x"}).status_code == 403


def test_custom_mode_and_account_rename(world, db, client):
    login(client, "office")
    client.post("/accounts/modes", data={"action": "add", "code": "card", "label": "Card", "account": "bank"})
    client.post("/accounts/modes", data={"action": "rename", "account": "director", "name": "Mr. Director (personal)"})
    assert ledger.account("director").name == "Mr. Director (personal)"
    assert ("card", "Card") in ledger.selectable_modes()
    p = record_payment(world["a"], 600, "card", paid_on=date(2026, 11, 3)).payment
    assert p.mode_label == "Card" and bal("bank", world) == D(600)
    from balseva.services.accounts import cash_flow_table
    t = cash_flow_table(world["session"], date(2026, 6, 1), date(2026, 11, 30))
    names = [r[0].rstrip(" *") for r in t.rows]
    assert "Mr. Director (personal)" in names and "Unclassified receipts" in names
    login(client, "accounts")
    assert client.post("/accounts/modes", data={"action": "add", "code": "x", "label": "X", "account": "bank"}).status_code == 403


# ---------------------------------------------------------------- reports + dashboard

def test_collection_whatsapp_text(world, db, client):
    record_payment(world["a"], 1200, "cash", paid_on=date(2026, 11, 3))
    db.session.commit()
    login(client, "accounts")
    txt = client.get("/reports/collection.txt?month=2026-11").get_data(as_text=True)
    assert "*Bus A*: 1 student" in txt and "Pending" in txt and "Asha" not in txt
    page = client.get("/reports/collection?month=2026-11").get_data(as_text=True)
    assert "Copy WhatsApp text" in page
    assert client.get("/reports/collection.xlsx?driver=%d" % world["d1"].id).status_code == 200


def test_dashboard_has_every_card(world, db, client):
    login(client, "office")
    html = client.get("/dashboard").get_data(as_text=True)
    for label in ("Active students", "Buses", "active drivers", "This month's collections", "Outstanding as of today",
                  "Monthly expenses", "Fuel spend", "Net surplus", "Recent payments",
                  "Recent fuel submissions", "Pending approvals"):
        assert label in html, label
