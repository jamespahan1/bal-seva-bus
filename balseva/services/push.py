"""Web Push (VAPID). Keys come from the environment (VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, VAPID_SUBJECT);
generate them with `flask vapid-keys`. Without keys, or on browsers without push (iOS Safari unless the
app is installed to the home screen), everything is a silent no-op."""
from __future__ import annotations

from ..i18n import _
import base64
import json
import os

from flask import current_app
from sqlalchemy import select

from ..extensions import db
from ..models import PushSubscription, User
from . import jobs


def keys() -> dict | None:
    pub = os.environ.get("VAPID_PUBLIC_KEY") or current_app.config.get("VAPID_PUBLIC_KEY")
    priv = os.environ.get("VAPID_PRIVATE_KEY") or current_app.config.get("VAPID_PRIVATE_KEY")
    subj = os.environ.get("VAPID_SUBJECT") or current_app.config.get("VAPID_SUBJECT") or "mailto:admin@example.invalid"
    return {"public": pub, "private": priv, "subject": subj} if pub and priv else None


def generate_keys() -> tuple[str, str]:
    """(public key for the browser, private key for the server) as base64url strings."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    priv = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return b64(pub), b64(priv)


def subscribe(user, sub: dict, user_agent=None) -> PushSubscription:
    endpoint = sub.get("endpoint", "")
    k = sub.get("keys") or {}
    if not endpoint.startswith("https://") or not k.get("p256dh") or not k.get("auth"):
        raise ValueError(_('Invalid push subscription'))
    row = db.session.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint))
    fields = dict(user_id=user.id, p256dh=k["p256dh"], auth=k["auth"], active=True, user_agent=(user_agent or "")[:255])
    if row is None:
        row = PushSubscription(endpoint=endpoint, **fields)
        db.session.add(row)
    else:
        for key, v in fields.items():
            setattr(row, key, v)
    db.session.flush()
    return row


def unsubscribe(user, endpoint):
    row = db.session.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint,
                                                           PushSubscription.user_id == user.id))
    if row:
        row.active = False


def notify_users(users, title, body, url="/"):
    """Queue a push to every active subscription of these users (no-op without keys)."""
    if keys() is None:
        return 0
    from ..i18n import _, force_locale, valid
    n = 0
    for u in users:
        with force_locale(valid(getattr(u, "language", None)) or "en"):
            t = _(title)  # title is an N_()-marked English string; each user gets it in their language
        for s in db.session.scalars(select(PushSubscription).where(PushSubscription.user_id == u.id,
                                                                   PushSubscription.active.is_(True))):
            jobs.enqueue("push.send", {"subscription_id": s.id, "title": t, "body": body, "url": url},
                         max_attempts=3)
            n += 1
    return n


def notify_admins(title, body, url):
    admins = db.session.scalars(select(User).where(User.role.in_(("admin", "superadmin")), User.active.is_(True)))
    return notify_users(admins, title, body, url)


_sender = None


def set_sender(fn):
    """Tests inject a fake sender; production uses pywebpush."""
    global _sender
    _sender = fn


def _send(sub: PushSubscription, data: str, k: dict):
    if _sender:
        return _sender(sub, data, k)
    from py_vapid import Vapid
    from pywebpush import webpush
    return webpush({"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}, data,
                   vapid_private_key=Vapid.from_string(k["private"]), vapid_claims={"sub": k["subject"]}, ttl=86400)


@jobs.handler("push.send")
def _push_job(payload):
    sub = db.session.get(PushSubscription, payload["subscription_id"])
    k = keys()
    if sub is None or not sub.active or k is None:
        return
    data = json.dumps({"title": payload["title"], "body": payload["body"], "url": payload.get("url", "/"),
                       **({"tag": payload["tag"]} if payload.get("tag") else {})})
    from ..models import utcnow
    try:
        resp = _send(sub, data, k)
    except Exception as exc:  # pywebpush.WebPushException carries the response
        status = getattr(getattr(exc, "response", None), "status_code", None)
        sub.last_push_at, sub.last_push_status = utcnow(), status
        current_app.logger.warning("push to subscription %s failed: %s", sub.id, status or exc)
        if status in (404, 410):  # subscription expired or revoked
            sub.active = False
            return
        raise  # retried with backoff (the status above is kept only for 404/410)
    # The push service's answer (201 Created = accepted for delivery), shown in Settings > Notifications.
    sub.last_push_at, sub.last_push_status = utcnow(), getattr(resp, "status_code", None)
    current_app.logger.info("push to subscription %s: %s", sub.id, sub.last_push_status)
