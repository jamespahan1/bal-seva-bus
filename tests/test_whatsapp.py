"""WhatsApp: config gating, bulk skip of no-phone students, opt-out, job queue with retries,
receipt PDF upload, webhook signature and status tracking. The Graph API client is mocked."""
import hashlib
import hmac
import json
from datetime import date

import pytest

from balseva.models import Job, WhatsAppMessage, WhatsAppOptOut
from balseva.money import D
from balseva.services import jobs, whatsapp as wa
from balseva.services.payments import record_payment

from .conftest import login

CFG = {"WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "111", "WHATSAPP_BUSINESS_ACCOUNT_ID": "222",
       "WHATSAPP_APP_SECRET": "app-secret", "WHATSAPP_VERIFY_TOKEN": "verify-me"}


class FakeClient:
    def __init__(self, fail_times=0, retryable=True):
        self.sent, self.uploads = [], []
        self.fail_times, self.retryable = fail_times, retryable

    def __call__(self, cfg):
        return self

    def send(self, payload):
        if self.fail_times:
            self.fail_times -= 1
            raise wa.WhatsAppError("HTTP 503", retryable=self.retryable)
        self.sent.append(payload)
        return {"messages": [{"id": f"wamid.{len(self.sent)}"}]}

    def upload_media(self, data, mime, filename):
        self.uploads.append((len(data), mime, filename))
        return "media-1"


@pytest.fixture
def configured(app, monkeypatch, world, db):
    for k, v in CFG.items():
        monkeypatch.setenv(k, v)
    app.config["WHATSAPP_RATE_PER_SEC"] = 0
    fake = FakeClient()
    wa.set_client_factory(fake)
    for key in wa.TEMPLATES:
        wa.template(key).meta_name = wa.TEMPLATES[key]["suggested_name"]
    db.session.commit()
    yield fake
    wa.set_client_factory(None)


def run_jobs(db):
    db.session.commit()
    return jobs.run_once(100)


def test_not_configured_is_explained_not_crashing(app, world, db, client, monkeypatch):
    for k in CFG:
        monkeypatch.delenv(k, raising=False)
    assert wa.config() is None and set(wa.missing_config()) == set(CFG)
    with pytest.raises(wa.NotConfigured):
        wa.queue("fee_reminder", [world["a"]], world["users"]["admin"])
    login(client, "office")
    page = client.get("/whatsapp/send").get_data(as_text=True)
    assert "WhatsApp is not set up yet" in page and "WHATSAPP_TOKEN" in page
    r = client.post("/whatsapp/send", data={"template": "fee_reminder", "student_id": [str(world["a"].id)]})
    assert r.status_code == 302
    assert db.session.scalar(db.select(db.func.count(WhatsAppMessage.id))) == 0


def test_e164_normalisation():
    assert wa.e164("98765 43210") == "+919876543210"
    assert wa.e164("+91-9876543210") == "+919876543210"
    assert wa.e164("09876543210") == "+919876543210"
    assert wa.e164("12345") is None and wa.e164("5876543210") is None and wa.e164(None) is None


def test_bulk_send_skips_no_phone_and_uses_due_as_of_today(configured, world, db):
    a, b = world["a"], world["b"]
    b.parent_phone = None
    a.parent_name = "Parent A"
    res = wa.queue("fee_reminder", [a, b], world["users"]["admin"])
    assert [s.id for s, r in res.skipped] == [b.id] and res.skipped[0][1] == "no phone"
    msg = res.queued[0]
    params = json.loads(msg.params)
    assert params[:3] == ["Parent A", "Asha Synthetic", "7,200"]  # June..November only, never future months
    assert params[3] == "15 Nov 2026"  # due day (10th) has passed, so "due by" today
    assert msg.phone == "+919876500001" and "Rs 7,200" in msg.body
    skipped = db.session.scalar(db.select(WhatsAppMessage).where(WhatsAppMessage.student_id == b.id))
    assert skipped.status == "skipped" and skipped.skip_reason == "no phone"
    stats = run_jobs(db)
    assert stats["done"] == 1
    sent = configured.sent[0]
    assert sent["to"] == "919876500001" and sent["template"]["name"] == "bus_fee_reminder"
    assert [p["text"] for p in sent["template"]["components"][0]["parameters"]] == params
    db.session.expire_all()
    assert db.session.get(WhatsAppMessage, msg.id).status == "sent"


def test_nothing_due_is_skipped(configured, world, db):
    record_payment(world["a"], 7200, "cash", paid_on=date(2026, 11, 10))
    res = wa.queue("outstanding", [world["a"]], world["users"]["admin"])
    assert res.skipped and res.skipped[0][1] == "nothing due"


def test_retry_then_fail(configured, world, db, app):
    configured.fail_times = 1
    res = wa.queue("fee_reminder", [world["a"]], world["users"]["admin"])
    assert run_jobs(db)["retry"] == 1
    job = db.session.scalar(db.select(Job))
    assert job.status == "queued" and job.attempts == 1
    job.run_after = job.created_at  # due now
    assert run_jobs(db)["done"] == 1
    # permanent failure (400) marks the message failed at once
    configured.fail_times, configured.retryable = 1, False
    res = wa.queue("fee_reminder", [world["a"]], world["users"]["admin"])
    run_jobs(db)
    db.session.expire_all()
    m = db.session.get(WhatsAppMessage, res.queued[0].id)
    assert m.status == "failed" and "503" in m.error


def test_receipt_pdf_sent_as_document(configured, world, db):
    p = record_payment(world["a"], 1200, "upi", reference="U", paid_on=date(2026, 11, 10)).payment
    wa.queue("receipt", [world["a"]], world["users"]["admin"], payment=p)
    run_jobs(db)
    assert configured.uploads[0][1] == "application/pdf" and configured.uploads[0][2].startswith("receipt-BS-2026-27")
    header = configured.sent[0]["template"]["components"][0]
    assert header["type"] == "header" and header["parameters"][0]["document"]["id"] == "media-1"


def _signed(client, body: dict, secret="app-secret"):
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post("/webhooks/whatsapp", data=raw, headers={"X-Hub-Signature-256": sig,
                                                                 "Content-Type": "application/json"})


def test_webhook_verify_signature_and_statuses(configured, world, db, client):
    assert client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=verify-me&hub.challenge=42").data == b"42"
    assert client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=42").status_code == 403
    res = wa.queue("fee_reminder", [world["a"]], world["users"]["admin"])
    run_jobs(db)
    body = {"entry": [{"changes": [{"value": {"statuses": [
        {"id": "wamid.1", "status": "delivered", "timestamp": "1764480000"},
        {"id": "wamid.1", "status": "read", "timestamp": "1764480060"}]}}]}]}
    raw = json.dumps(body).encode()
    assert client.post("/webhooks/whatsapp", data=raw, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 403
    assert client.post("/webhooks/whatsapp", data=raw).status_code == 403
    assert _signed(client, body).status_code == 200
    db.session.expire_all()
    m = db.session.get(WhatsAppMessage, res.queued[0].id)
    assert m.status == "read" and m.delivered_at and m.read_at
    # a late 'delivered' never moves the status backwards
    _signed(client, {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "delivered",
                                                                     "timestamp": "1764480100"}]}}]}]})
    db.session.expire_all()
    assert db.session.get(WhatsAppMessage, m.id).status == "read"


def test_stop_reply_opts_out_and_is_skipped(configured, world, db, client):
    body = {"entry": [{"changes": [{"value": {"messages": [{"from": "919876500001", "id": "in.1",
                                                            "text": {"body": "STOP"}}]}}]}]}
    assert _signed(client, body).status_code == 200
    o = db.session.scalar(db.select(WhatsAppOptOut))
    assert o.phone == "+919876500001" and o.opted_out
    inbound = db.session.scalar(db.select(WhatsAppMessage).where(WhatsAppMessage.direction == "in"))
    assert inbound.student_id == world["a"].id and inbound.body == "STOP"
    res = wa.queue("fee_reminder", [world["a"]], world["users"]["admin"])
    assert res.skipped[0][1] == "opted out"
    _signed(client, {"entry": [{"changes": [{"value": {"messages": [{"from": "919876500001", "id": "in.2",
                                                                     "text": {"body": "start"}}]}}]}]})
    assert wa.queue("fee_reminder", [world["a"]], world["users"]["admin"]).queued


def test_web_bulk_send_and_history(configured, world, db, client):
    world["b"].parent_phone = None
    db.session.commit()
    login(client, "office")
    page = client.get(f"/whatsapp/send?due=1").get_data(as_text=True)
    assert "not sent: no phone" in page and "Asha Synthetic" in page
    r = client.post("/whatsapp/send", data={"template": "fee_reminder",
                                            "student_id": [str(world["a"].id), str(world["b"].id)]})
    assert r.status_code == 302 and "/whatsapp/batch/" in r.headers["Location"]
    batch = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "not sent: no phone" in batch
    run_jobs(db)
    hist = client.get("/whatsapp/?status=sent").get_data(as_text=True)
    assert "Asha Synthetic" in hist
    assert "Asha Synthetic" in client.get(f"/students/{world['a'].id}").get_data(as_text=True)
    login(client, "accounts")
    assert client.post("/whatsapp/send", data={"template": "fee_reminder"}).status_code == 403
    login(client, "driver1")
    assert client.get("/whatsapp/").status_code == 403


def test_manual_link():
    assert wa.manual_link("+919876500001", "Hi there & more") == "https://wa.me/919876500001?text=Hi%20there%20%26%20more"
