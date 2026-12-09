"""WhatsApp via the official Meta WhatsApp Cloud API (Graph API). No unofficial automation.

Configuration comes from the environment only (see docs/WHATSAPP_SETUP.md). With any value missing
the feature reports "not set up" and nothing is sent. Messages outside a 24h customer window must
use Meta-approved templates, so every outgoing message here is a template message."""
from __future__ import annotations

from ..i18n import N_, _
import hashlib
import hmac
import json
import mimetypes
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.parse import quote

from flask import current_app
from sqlalchemy import select

from ..blueprints._forms import FormError, normalise_phone
from ..extensions import db
from ..models import Payment, Student, WhatsAppMessage, WhatsAppOptOut, WhatsAppTemplate, utcnow
from ..money import inr
from . import audit, jobs
from .fees import current_month, student_balance, today

ENV_KEYS = ["WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_BUSINESS_ACCOUNT_ID", "WHATSAPP_APP_SECRET",
            "WHATSAPP_VERIFY_TOKEN"]

# The texts to submit to Meta (utility category). {{n}} are the body variables we fill.
TEMPLATES = {
    "fee_reminder": {
        "label": N_("Monthly fee reminder"),
        "suggested_name": "bus_fee_reminder",
        "body": "Dear {{1}}, this is a reminder that the school bus fee for {{2}} of Rs {{3}} is due by {{4}}. "
                "Please ignore if already paid. - Bal Seva Transport",
        "vars": ["parent name", "student name", "amount due (as of today)", "due date"],
        "needs_due": True,
    },
    "outstanding": {
        "label": N_("Outstanding fee notification"),
        "suggested_name": "bus_fee_outstanding",
        "body": "Dear {{1}}, our records show an outstanding school bus fee of Rs {{2}} for {{3}} "
                "(months: {{4}}). Please clear it at the earliest. - Bal Seva Transport",
        "vars": ["parent name", "amount due (as of today)", "student name", "months pending"],
        "needs_due": True,
    },
    "payment_confirmation": {
        "label": N_("Payment confirmation"),
        "suggested_name": "bus_fee_payment_received",
        "body": "Dear {{1}}, we have received Rs {{2}} for {{3}}'s school bus fee. Receipt no {{4}}, paid on {{5}}. "
                "Thank you. - Bal Seva Transport",
        "vars": ["parent name", "amount paid", "student name", "receipt no", "payment date and mode"],
    },
    "receipt": {
        "label": N_("Receipt sharing (PDF)"),
        "suggested_name": "bus_fee_receipt",
        "body": "Dear {{1}}, please find attached the bus fee receipt {{2}} for {{3}} (Rs {{4}}). - Bal Seva Transport",
        "vars": ["parent name", "receipt no", "student name", "amount paid"],
        "header": "DOCUMENT",
    },
    "announcement": {
        "label": N_("Transport announcement"),
        "suggested_name": "bus_transport_update",
        "body": "Dear {{1}}, transport update from Bal Seva: {{2}}",
        "vars": ["parent name", "announcement text"],
    },
    # To the owner, not to parents: sent by the daily summary job (services/daily_summary.py), never from
    # WhatsApp > Send. Meta rejects variables with line breaks, so each variable is one line.
    "daily_summary": {
        "label": N_("Daily summary to the owner"),
        "suggested_name": "bus_daily_summary",
        "body": "Bal Seva daily summary for {{1}}\n\nCollected: {{2}}\nOutstanding: {{3}}\nTo approve: {{4}}\n\n"
                "Buses: {{5}}\n\n- Bal Seva Transport",
        "vars": ["date", "collected with cash / UPI / bank split", "outstanding total", "approvals waiting",
                 "per bus: collected, fuel, km, km per litre"],
        "owner": True,
    },
}


class NotConfigured(RuntimeError):
    pass


class WhatsAppError(RuntimeError):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def config() -> dict | None:
    cfg = {k: os.environ.get(k) or current_app.config.get(k) for k in ENV_KEYS}
    return cfg if all(cfg.values()) else None


def missing_config() -> list[str]:
    return [k for k in ENV_KEYS if not (os.environ.get(k) or current_app.config.get(k))]


def e164(raw) -> str | None:
    """Indian mobile -> +91XXXXXXXXXX, or None when not a valid mobile."""
    try:
        digits = normalise_phone(raw)
    except FormError:
        return None
    return f"+91{digits}" if digits else None


def template(key) -> WhatsAppTemplate:
    t = db.session.scalar(select(WhatsAppTemplate).where(WhatsAppTemplate.key == key))
    if t is None:
        t = WhatsAppTemplate(key=key, meta_name=None, language="en")
        db.session.add(t)
        db.session.flush()
    return t


def ensure_templates():
    for key in TEMPLATES:
        template(key)


# ---------------------------------------------------------------- variables

def due_date() -> date:
    """This month's due day (FEE_DUE_DAY); once it has passed, today (dues are already overdue)."""
    day = int(current_app.config.get("FEE_DUE_DAY", 10))
    m = current_month()
    return max(date(m.year, m.month, min(day, 28)), today())


def _pending_months(student) -> str:
    from .fees import ledger
    months = [r.label.replace(" 20", " '") for r in ledger(student) if r.status in ("due", "partial")]
    return ", ".join(months[:6]) + ("…" if len(months) > 6 else "") or "-"


def variables(key: str, student: Student, payment: Payment | None = None, text: str | None = None) -> list[str]:
    parent = student.parent_name or "Parent"
    if key in ("fee_reminder", "outstanding"):
        due = student_balance(student).net_due  # as of today; future months are never included
        if key == "fee_reminder":
            return [parent, student.name, inr(due, symbol=False), due_date().strftime("%d %b %Y")]
        return [parent, inr(due, symbol=False), student.name, _pending_months(student)]
    if key == "payment_confirmation":
        return [parent, inr(payment.amount, symbol=False), student.name, payment.receipt_no,
                f"{payment.paid_on:%d %b %Y} ({payment.mode_label})"]
    if key == "receipt":
        return [parent, payment.receipt_no, student.name, inr(payment.amount, symbol=False)]
    if key == "announcement":
        return [parent, (text or "").strip()]
    raise ValueError(_('Unknown template %(key)s', key=key))


def render(key: str, params: list[str]) -> str:
    body = TEMPLATES[key]["body"]
    for i, v in enumerate(params, 1):
        body = body.replace("{{%d}}" % i, str(v))
    return body


def manual_link(phone_e164: str, text: str) -> str:
    """Official click-to-chat link for a one-off MANUAL send from the user's own WhatsApp."""
    return f"https://wa.me/{phone_e164.lstrip('+')}?text={quote(text)}"


def is_opted_out(phone: str) -> bool:
    o = db.session.scalar(select(WhatsAppOptOut).where(WhatsAppOptOut.phone == phone))
    return bool(o and o.opted_out)


# ---------------------------------------------------------------- queueing

@dataclass
class QueueResult:
    batch: str
    queued: list
    skipped: list  # (student, reason)


def queue(key: str, students, actor, payment: Payment | None = None, text: str | None = None,
          require_config=True) -> QueueResult:
    if key not in TEMPLATES or TEMPLATES[key].get("owner"):
        raise ValueError("Unknown message type")
    if require_config and config() is None:
        raise NotConfigured("WhatsApp is not set up: " + ", ".join(missing_config()) + " missing. See docs/WHATSAPP_SETUP.md.")
    t = template(key)
    if not t.meta_name or not t.active:
        raise NotConfigured(f"Map '{TEMPLATES[key]['label']}' to its Meta-approved template name first (WhatsApp > Templates).")
    if key == "announcement" and not (text or "").strip():
        raise ValueError(_('Write the announcement text'))
    batch = uuid.uuid4().hex[:12]
    result = QueueResult(batch, [], [])
    for s in students:
        phone = e164(s.parent_phone)
        reason = None
        if phone is None:
            reason = "no phone"
        elif is_opted_out(phone):
            reason = "opted out"
        elif TEMPLATES[key].get("needs_due") and student_balance(s).net_due <= 0:
            reason = "nothing due"
        params = None if reason else variables(key, s, payment, text)
        msg = WhatsAppMessage(student_id=s.id, phone=phone, template_key=key, batch=batch, created_by_id=actor.id,
                              payment_id=payment.id if payment else None,
                              params=json.dumps(params) if params else None,
                              body=render(key, params) if params else None,
                              status="skipped" if reason else "queued", skip_reason=reason)
        db.session.add(msg)
        db.session.flush()
        if reason:
            result.skipped.append((s, reason))
        else:
            jobs.enqueue("whatsapp.send", {"message_id": msg.id})
            result.queued.append(msg)
    audit.record("create", None, f"WhatsApp {key}: {len(result.queued)} queued, {len(result.skipped)} skipped "
                 f"(batch {batch})", entity_type="whatsapp_batch", entity_id=batch,
                 after={"queued": len(result.queued), "skipped": [(s.id, r) for s, r in result.skipped]}, actor=actor)
    return result


# ---------------------------------------------------------------- Graph API client

class CloudClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = f"https://graph.facebook.com/{current_app.config.get('WHATSAPP_API_VERSION', 'v21.0')}"

    def _request(self, url, data: bytes, content_type: str) -> dict:
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Authorization": f"Bearer {self.cfg['WHATSAPP_TOKEN']}", "Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            raise WhatsAppError(f"HTTP {exc.code}: {body}", retryable=exc.code in (429, 500, 502, 503, 504))
        except (urllib.error.URLError, TimeoutError) as exc:
            raise WhatsAppError(f"Network error: {exc}", retryable=True)

    def send(self, payload: dict) -> dict:
        url = f"{self.base}/{self.cfg['WHATSAPP_PHONE_NUMBER_ID']}/messages"
        return self._request(url, json.dumps(payload).encode(), "application/json")

    def upload_media(self, data: bytes, mime: str, filename: str) -> str:
        boundary = uuid.uuid4().hex
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="messaging_product"\r\n\r\nwhatsapp\r\n'.encode(),
            f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\n{mime}\r\n'.encode(),
            (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
             f'Content-Type: {mime}\r\n\r\n').encode() + data + b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
        url = f"{self.base}/{self.cfg['WHATSAPP_PHONE_NUMBER_ID']}/media"
        return self._request(url, b"".join(parts), f"multipart/form-data; boundary={boundary}")["id"]


_client_factory = None


def set_client_factory(factory):
    """Tests inject a fake client here; no real network calls."""
    global _client_factory
    _client_factory = factory


def client() -> CloudClient:
    cfg = config()
    if cfg is None:
        raise NotConfigured("WhatsApp is not set up")
    return _client_factory(cfg) if _client_factory else CloudClient(cfg)


_last_send = [0.0]


def _rate_limit():
    per_sec = float(current_app.config.get("WHATSAPP_RATE_PER_SEC", 5))
    gap = 1.0 / per_sec if per_sec > 0 else 0
    wait = _last_send[0] + gap - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_send[0] = time.monotonic()


def build_payload(msg: WhatsAppMessage, cli) -> dict:
    t = template(msg.template_key)
    params = json.loads(msg.params or "[]")
    components = [{"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in params]}]
    if TEMPLATES[msg.template_key].get("header") == "DOCUMENT":
        from .receipts import receipt_pdf
        pdf = receipt_pdf(msg.payment, lang="en").getvalue()  # WhatsApp templates are English-only for now
        fname = f"receipt-{msg.payment.receipt_no.replace('/', '-')}.pdf"
        media_id = cli.upload_media(pdf, "application/pdf", fname)
        components.insert(0, {"type": "header", "parameters": [{"type": "document",
                                                                 "document": {"id": media_id, "filename": fname}}]})
    return {"messaging_product": "whatsapp", "to": msg.phone.lstrip("+"), "type": "template",
            "template": {"name": t.meta_name, "language": {"code": t.language}, "components": components}}


@jobs.handler("whatsapp.send")
def _send_job(payload):
    msg = db.session.get(WhatsAppMessage, payload["message_id"])
    if msg is None or msg.status not in ("queued", "sending"):
        return
    if is_opted_out(msg.phone):
        msg.status, msg.skip_reason = "skipped", "opted out"
        return
    try:
        cli = client()
    except NotConfigured as exc:
        raise jobs.PermanentFailure(str(exc))
    msg.status = "sending"
    _rate_limit()
    try:
        resp = cli.send(build_payload(msg, cli))
    except WhatsAppError as exc:
        msg.error = str(exc)[:1000]
        if exc.retryable:
            raise
        raise jobs.PermanentFailure(str(exc))
    msg.wa_message_id = (resp.get("messages") or [{}])[0].get("id")
    msg.status, msg.sent_at, msg.error = "sent", utcnow(), None


@jobs.handler("whatsapp.send:failed")
def _send_failed(payload, error):
    msg = db.session.get(WhatsAppMessage, payload["message_id"])
    if msg is not None and msg.status in ("queued", "sending"):
        msg.status, msg.failed_at, msg.error = "failed", utcnow(), (error or "")[:1000]


# ---------------------------------------------------------------- webhook

def verify_signature(raw: bytes, header: str | None) -> bool:
    secret = os.environ.get("WHATSAPP_APP_SECRET") or current_app.config.get("WHATSAPP_APP_SECRET")
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


STOP_WORDS = {"stop", "unsubscribe", "stop all", "cancel"}
START_WORDS = {"start", "subscribe", "unstop"}


def _ts(value):
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        return utcnow()


def handle_webhook(data: dict) -> dict:
    stats = {"statuses": 0, "inbound": 0, "opt_outs": 0}
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for st in value.get("statuses", []):
                msg = db.session.scalar(select(WhatsAppMessage).where(WhatsAppMessage.wa_message_id == st.get("id")))
                if msg is None:
                    continue
                when = _ts(st.get("timestamp"))
                status = st.get("status")
                order = {"queued": 0, "sending": 1, "sent": 2, "delivered": 3, "read": 4}
                if status == "failed":
                    msg.status, msg.failed_at = "failed", when
                    msg.error = json.dumps(st.get("errors", []))[:1000]
                elif status in ("sent", "delivered", "read"):
                    setattr(msg, {"sent": "sent_at", "delivered": "delivered_at", "read": "read_at"}[status], when)
                    if order.get(status, 0) > order.get(msg.status, -1):
                        msg.status = status
                stats["statuses"] += 1
            for m in value.get("messages", []):
                phone = "+" + str(m.get("from", "")).lstrip("+")
                text = (m.get("text") or {}).get("body") or (m.get("button") or {}).get("text") or ""
                db.session.add(WhatsAppMessage(direction="in", phone=phone, body=text[:2000], status="received",
                                               wa_message_id=m.get("id"),
                                               student_id=_student_for(phone)))
                stats["inbound"] += 1
                word = text.strip().lower()
                if word in STOP_WORDS or word in START_WORDS:
                    o = db.session.scalar(select(WhatsAppOptOut).where(WhatsAppOptOut.phone == phone)) or \
                        WhatsAppOptOut(phone=phone)
                    o.opted_out = word in STOP_WORDS
                    o.changed_at, o.note = utcnow(), f"Parent replied '{text.strip()[:20]}'"
                    db.session.add(o)
                    db.session.flush()
                    audit.record("update", o, f"WhatsApp {'opt-out' if o.opted_out else 'opt-in'} for {phone}",
                                 after={"opted_out": o.opted_out})
                    stats["opt_outs"] += o.opted_out
    return stats


def _student_for(phone_e164):
    digits = phone_e164[-10:]
    s = db.session.scalar(select(Student).where(Student.parent_phone == digits))
    return s.id if s else None
