"""Owner notification centre and real-time phone notifications (item 21).

How an event travels
--------------------
1. The service where the action happens calls ``emit(kind, ...)`` after its flush. Nothing is written yet: the event
   waits on the database session.
2. When that transaction commits, a ``before_commit`` hook writes one ``Notification`` row per event plus one
   ``notify.push`` job, inside the same commit. If the save fails or is rolled back, the events are dropped with it,
   so nothing is announced that did not save (and a notification never exists without its record).
3. The job worker (``flask run-worker``, a 3-second poll) only sees committed rows. ``notify.push`` works out who
   gets a phone notification (``push_targets``), renders the text in each person's language and queues one
   ``push.send`` per phone. Fee payments can be bundled into one notification per 15 minutes (``notify.bundle``).
4. Open pages learn about it by short polling ``/notifications/feed`` (and at once when the service worker receives
   the push; see static/js/notify.js).

Who sees what
-------------
* Every notification carries the permission that opens its record (``perm``). The centre lists only notifications
  whose permission the viewer has; drivers never see the centre or get these notifications.
* The owner (superadmin) receives them by default; admins and the accountant turn them on in Settings >
  Notifications. Per category, per event, quiet hours (India time) and fee bundling apply to phone notifications;
  the centre always keeps everything for 90 days.
* Nobody gets a phone notification about their own action; it shows as read for them in the centre.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from flask import current_app
from sqlalchemy import and_, delete, event, func, or_, select
from sqlalchemy.orm import Session

from ..extensions import db
from ..i18n import N_, _, force_locale, valid
from ..models import AppSetting, Job, Notification, NotificationRead, PushSubscription, User, utcnow
from ..money import inr

IST = timezone(timedelta(hours=5, minutes=30))
KEEP_DAYS = 90
BUNDLE_MINUTES = 15
STAFF_ROLES = ("superadmin", "admin", "accountant")
CATEGORIES = ("fees", "drivers", "vehicles", "system")
CATEGORY_LABELS = {"fees": N_("Fees"), "drivers": N_("Drivers"), "vehicles": N_("Vehicles"), "system": N_("System")}
CATEGORY_ICONS = {"fees": "bi-cash-coin", "drivers": "bi-person-badge", "vehicles": "bi-bus-front",
                  "system": "bi-gear"}


@dataclass(frozen=True)
class Event:
    category: str
    perm: str  # permission needed to open the record (and so to see the notification)
    label: str  # N_() name for Settings


EVENTS: dict[str, Event] = {
    "payment_recorded": Event("fees", "payments.view", N_("Payment recorded")),
    "collection_submitted": Event("fees", "payments.view", N_("Driver collection sent for approval")),
    "collection_approved": Event("fees", "payments.view", N_("Driver collection approved")),
    "collection_rejected": Event("fees", "payments.view", N_("Driver collection rejected")),
    "payment_reversed": Event("fees", "payments.view", N_("Payment reversed")),
    "odometer_added": Event("drivers", "fuel.view", N_("Odometer reading added")),
    "odometer_edited": Event("drivers", "fuel.view", N_("Odometer reading changed")),
    "odometer_deleted": Event("drivers", "fuel.view", N_("Odometer reading deleted")),
    "fuel_submitted": Event("drivers", "fuel.view", N_("Fuel fill sent for approval")),
    "expense_submitted": Event("drivers", "expenses.view", N_("Bill sent for approval")),
    "driver_login": Event("drivers", "masters.view", N_("Driver signed in")),
    "document_expiring": Event("vehicles", "documents.view", N_("Document expiring")),
    "document_expired": Event("vehicles", "documents.view", N_("Document expired")),
    "service_due": Event("vehicles", "service.view", N_("Service due")),
    "service_overdue": Event("vehicles", "service.view", N_("Service overdue")),
    "backup_failed": Event("system", "audit.view", N_("Backup failed")),
    "offsite_failed": Event("system", "audit.view", N_("Off-site copy failed")),
    "daily_summary_sent": Event("system", "reports.view", N_("Daily summary sent")),
    "daily_summary_failed": Event("system", "reports.view", N_("Daily summary failed")),
}
BUNDLE_KINDS = ("payment_recorded",)  # "bundle fee payments into one notification per 15 minutes"
PENDING_KEY = "notify_pending"


# ---------------------------------------------------------------- 1. emit (after the save, before the commit)

def emit(kind: str, params: dict | None = None, link: str | None = None, actor=None, bus_id=None, session_id=None,
         entity=None, waiting: bool = False, dedupe_key: str | None = None) -> None:
    """Announce an event. It is written when the current transaction commits, and dropped if it rolls back."""
    if kind not in EVENTS:
        raise KeyError(kind)
    if session_id is None:
        try:
            from .fees import current_session
            cur = current_session()
            session_id = cur.id if cur else None
        except Exception:  # noqa: BLE001 - never let a notification break the action
            session_id = None
    actor_id = getattr(actor, "id", actor)
    db.session.info.setdefault(PENDING_KEY, []).append({
        "kind": kind, "params": params or {}, "link": link, "actor_user_id": actor_id, "bus_id": bus_id,
        "session_id": session_id, "entity_type": getattr(entity, "__tablename__", None) if entity is not None else None,
        "entity_id": getattr(entity, "id", None) if entity is not None else None, "waiting": waiting,
        "dedupe_key": dedupe_key})


@event.listens_for(Session, "before_commit")
def _write_pending(session):
    pending = session.info.pop(PENDING_KEY, None)
    if not pending:
        return
    for e in pending:
        ev = EVENTS[e["kind"]]
        n = Notification(category=ev.category, perm=ev.perm, kind=e["kind"],
                         params=json.dumps(e["params"], default=str, ensure_ascii=False),
                         link=e["link"], actor_user_id=e["actor_user_id"], bus_id=e["bus_id"],
                         session_id=e["session_id"], entity_type=e["entity_type"], entity_id=e["entity_id"],
                         waiting=e["waiting"], dedupe_key=e["dedupe_key"])
        session.add(n)
        session.flush()
        # The worker sends the phone notifications; it only ever sees this job once the commit is done.
        session.add(Job(kind="notify.push", payload=json.dumps({"id": n.id}), max_attempts=3, run_after=utcnow()))


@event.listens_for(Session, "after_transaction_end")
def _drop_uncommitted(session, transaction):
    # A committed transaction already took its events (before_commit); anything left belonged to a rollback.
    if transaction.parent is None:
        session.info.pop(PENDING_KEY, None)


# ---------------------------------------------------------------- 2. text (in the reader's language)

def params_of(n: Notification) -> dict:
    try:
        return json.loads(n.params or "{}")
    except ValueError:
        return {}


def money(v) -> str:
    try:
        return "₹" + inr(Decimal(str(v)), symbol=False)
    except Exception:  # noqa: BLE001
        return str(v)


def km(v) -> str:
    try:
        d = Decimal(str(v)).normalize()
        return f"{d:,f}" if d == d.to_integral() else f"{d.quantize(Decimal('0.1')):,f}"
    except Exception:  # noqa: BLE001
        return str(v)


def day_text(iso) -> str:
    """'2026-12-29' as '29 Dec 2026' in the active language."""
    from ..i18n import ldate
    try:
        return ldate(date.fromisoformat(str(iso)), "%d %b %Y")
    except ValueError:
        return str(iso or "")


def _short_day(iso) -> str:
    from ..i18n import ldate
    try:
        return ldate(date.fromisoformat(iso), "%d %b")
    except (TypeError, ValueError):
        return ""


def _kind_label(kind):
    return _("start of day") if kind == "start" else _("end of day")


def _mode(code):
    from ..models import mode_label
    return mode_label(code) if code else ""


def _odo_flags(p) -> list[str]:
    out = []
    flags = p.get("flags") or []
    if "ran_unrecorded" in flags:
        out.append(_("ran %(km)s km without a reading", km=km(p.get("gap_km"))))
    if "below_previous" in flags:
        out.append(_("below the last reading: check"))
    if "end_below_start" in flags:
        out.append(_("end below start: check"))
    return out


def text(n: Notification) -> tuple[str, str]:
    """(title, body) in the active language. The title starts with the category for the phone."""
    p = params_of(n)
    k = n.kind
    if k == "payment_recorded":
        title = _("%(amount)s paid for %(student)s", amount=money(p.get("amount")), student=p.get("student"))
        bits = [_mode(p.get("mode")), _("receipt %(no)s", no=p.get("receipt"))]
        if p.get("collected_by"):
            bits.append(_("collected by %(name)s", name=p["collected_by"]))
        body = " · ".join(b for b in bits if b)
    elif k == "collection_submitted":
        title = _("%(driver)s collected %(amount)s from %(student)s", driver=p.get("driver"),
                  amount=money(p.get("amount")), student=p.get("student"))
        body = " · ".join(b for b in [_mode(p.get("mode")), _("waiting for approval")] if b)
    elif k == "collection_approved":
        title = _("Collection approved: %(amount)s for %(student)s", amount=money(p.get("amount")),
                  student=p.get("student"))
        body = _("Collected by %(driver)s · receipt %(no)s · approved by %(by)s", driver=p.get("driver"),
                 no=p.get("receipt"), by=p.get("by"))
    elif k == "collection_rejected":
        title = _("Collection rejected: %(amount)s for %(student)s", amount=money(p.get("amount")),
                  student=p.get("student"))
        body = _("Collected by %(driver)s · rejected by %(by)s: %(reason)s", driver=p.get("driver"), by=p.get("by"),
                 reason=p.get("reason"))
    elif k == "payment_reversed":
        title = _("Receipt %(no)s reversed (%(amount)s, %(student)s)", no=p.get("receipt"),
                  amount=money(p.get("amount")), student=p.get("student"))
        body = _("By %(by)s: %(reason)s", by=p.get("by"), reason=p.get("reason"))
    elif k in ("odometer_added", "odometer_edited", "odometer_deleted"):
        what = {"odometer_added": _("%(driver)s sent the %(kind)s odometer reading for %(bus)s"),
                "odometer_edited": _("%(driver)s changed the %(kind)s odometer reading for %(bus)s"),
                "odometer_deleted": _("%(driver)s deleted the %(kind)s odometer reading for %(bus)s")}[k]
        title = what % {"driver": p.get("driver"), "kind": _kind_label(p.get("reading")), "bus": p.get("bus")}
        if k == "odometer_added" and p.get("office"):  # typed in by the office for a day the driver missed
            title = _("%(by)s (office) added the %(kind)s odometer reading for %(bus)s, %(date)s",
                      by=p.get("driver"), kind=_kind_label(p.get("reading")), bus=p.get("bus"),
                      date=_short_day(p.get("day")))
        bits = []
        if k == "odometer_edited" and p.get("old_km") is not None:
            bits.append(_("%(old)s → %(new)s km", old=km(p["old_km"]), new=km(p.get("km"))))
        else:
            bits.append(_("%(km)s km", km=km(p.get("km"))))
        if p.get("km_today") is not None:  # end minus start of that day (services/odometer.py BusMonth: the km rule)
            if p.get("office") and p.get("day"):  # the office may fill in a past day: name it, not "today"
                bits.append(_("%(km)s km run on %(date)s", km=km(p["km_today"]), date=_short_day(p["day"])))
            else:
                bits.append(_("%(km)s km today", km=km(p["km_today"])))
        if p.get("reason"):
            bits.append(p["reason"])
        bits += ["⚠ " + f for f in _odo_flags(p)]
        body = " · ".join(bits)
    elif k == "fuel_submitted":
        title = _("%(driver)s sent a fuel fill for %(bus)s", driver=p.get("driver"), bus=p.get("bus"))
        body = _("%(litres)s L · %(amount)s · waiting for approval", litres=km(p.get("litres")),
                 amount=money(p.get("amount")))
    elif k == "expense_submitted":
        title = _("%(driver)s sent a bill for %(bus)s", driver=p.get("driver"), bus=p.get("bus"))
        body = _("%(category)s · %(amount)s · waiting for approval", category=_(p["category"]) if p.get("category") else "",
                 amount=money(p.get("amount")))
    elif k == "driver_login":
        title = _("%(driver)s signed in", driver=p.get("driver"))
        body = p.get("bus") or ""
    elif k in ("document_expiring", "document_expired"):
        doc = _(p["doc"]) if p.get("doc") else ""
        if k == "document_expired":
            title = _("%(bus)s: %(doc)s expired", bus=p.get("bus"), doc=doc)
        else:
            title = _("%(bus)s: %(doc)s expires in %(days)s days", bus=p.get("bus"), doc=doc, days=p.get("days"))
        body = _("Expiry date %(date)s", date=day_text(p.get("expiry")))
    elif k in ("service_due", "service_overdue"):
        title = (_("%(bus)s: service overdue", bus=p.get("bus")) if k == "service_overdue"
                 else _("%(bus)s: service due soon", bus=p.get("bus")))
        bits = []
        if p.get("due_date"):
            bits.append(_("due %(date)s", date=day_text(p["due_date"])))
        if p.get("due_km"):
            bits.append(_("due at %(km)s km", km=km(p["due_km"])))
        body = " · ".join(bits)
    elif k == "backup_failed":
        title = _("The nightly backup failed")
        body = p.get("detail") or ""
    elif k == "offsite_failed":
        title = _("The off-site backup copy failed")
        body = p.get("detail") or ""
    elif k == "daily_summary_sent":
        title = _("Daily summary sent for %(day)s", day=day_text(p.get("day")))
        body = _("Collected %(amount)s from %(n)s receipts", amount=money(p.get("total") or 0), n=p.get("receipts", 0))
    elif k == "daily_summary_failed":
        title = _("Daily summary not sent for %(day)s", day=day_text(p.get("day")))
        body = p.get("detail") or ""
    else:  # pragma: no cover
        title, body = k, ""
    return title, body


def push_title(n: Notification) -> str:
    return f"{_(CATEGORY_LABELS[n.category])} · {text(n)[0]}"


# ---------------------------------------------------------------- 3. settings (per user)

def _key(user_id) -> str:
    return f"notify:{user_id}"


def default_prefs(user) -> dict:
    return {"on": getattr(user, "role", None) == "superadmin", "cats": {c: True for c in CATEGORIES},
            "off": [], "quiet_from": "", "quiet_to": "", "bundle_fees": False, "read_upto": 0}


def prefs(user) -> dict:
    out = default_prefs(user)
    row = db.session.get(AppSetting, _key(user.id))
    if row and row.value:
        try:
            saved = json.loads(row.value)
        except ValueError:
            saved = {}
        out.update({k: v for k, v in saved.items() if k in out})
        out["cats"] = {c: bool((saved.get("cats") or {}).get(c, True)) for c in CATEGORIES}
    return out


def _save(user, data: dict) -> None:
    row = db.session.get(AppSetting, _key(user.id)) or AppSetting(key=_key(user.id))
    row.value = json.dumps(data)
    db.session.add(row)


_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class SettingsError(ValueError):
    pass


def save_prefs(user, on: bool, cats: dict, off_kinds, quiet_from: str, quiet_to: str, bundle_fees: bool) -> dict:
    if user.role not in STAFF_ROLES:
        raise SettingsError(_("Drivers do not get the owner's notifications"))
    quiet_from, quiet_to = (quiet_from or "").strip(), (quiet_to or "").strip()
    if bool(quiet_from) != bool(quiet_to):
        raise SettingsError(_("Give both times for quiet hours, or leave both empty"))
    for t in (quiet_from, quiet_to):
        if t and not _TIME.match(t):
            raise SettingsError(_("Enter the time as HH:MM, for example 20:00"))
    if quiet_from and quiet_from == quiet_to:
        raise SettingsError(_("Quiet hours must start and end at different times"))
    data = prefs(user)
    data.update({"on": bool(on), "cats": {c: bool(cats.get(c)) for c in CATEGORIES},
                 "off": sorted(k for k in set(off_kinds or ()) if k in EVENTS), "quiet_from": quiet_from,
                 "quiet_to": quiet_to, "bundle_fees": bool(bundle_fees)})
    _save(user, data)
    return data


def in_quiet_hours(p: dict, now: datetime | None = None) -> bool:
    if not p.get("quiet_from") or not p.get("quiet_to"):
        return False
    t = (now or datetime.now(timezone.utc)).astimezone(IST).strftime("%H:%M")
    a, b = p["quiet_from"], p["quiet_to"]
    return a <= t < b if a < b else (t >= a or t < b)


# ---------------------------------------------------------------- 4. who sees, who gets the push

def perms_of(user) -> list[str]:
    from ..permissions import can
    if user is None or getattr(user, "role", None) not in STAFF_ROLES:
        return []
    return sorted({e.perm for e in EVENTS.values() if can(user, e.perm)})


def can_see(user, n: Notification) -> bool:
    return n.perm in perms_of(user)


def push_wanted(user, n: Notification, p: dict | None = None, now: datetime | None = None) -> bool:
    """Should this person get a phone notification for this event (their settings, role and quiet hours)?"""
    if user is None or not user.is_active or user.role not in STAFF_ROLES or not can_see(user, n):
        return False
    if n.actor_user_id == user.id:
        return False  # never notified about your own action
    p = p or prefs(user)
    if not p["on"] or not p["cats"].get(n.category, True) or n.kind in p["off"]:
        return False
    if n.kind == "daily_summary_sent" and user.id in (params_of(n).get("pushed_to") or []):
        return False  # the summary itself already reached their phone
    return not in_quiet_hours(p, now)


def receivers() -> list[User]:
    return db.session.scalars(select(User).where(User.role.in_(STAFF_ROLES), User.active.is_(True),
                                                 User.deleted_at.is_(None)).order_by(User.id)).all()


def push_targets(n: Notification, now: datetime | None = None) -> list[User]:
    return [u for u in receivers() if push_wanted(u, n, now=now)]


# ---------------------------------------------------------------- 5. phone notifications (job worker)

def _subs(user):
    return db.session.scalars(select(PushSubscription).where(PushSubscription.user_id == user.id,
                                                             PushSubscription.active.is_(True))).all()


def _lang(user):
    return valid(getattr(user, "language", None)) or "en"


def _queue_push(user, title, body, url, tag=None) -> int:
    from . import jobs, push
    if push.keys() is None:
        return 0
    n = 0
    for s in _subs(user):
        jobs.enqueue("push.send", {"subscription_id": s.id, "title": title, "body": body, "url": url,
                                   **({"tag": tag} if tag else {})}, max_attempts=3)
        n += 1
    return n


def _bundle_job(user_id):
    pattern = '{"user_id": %d, %%' % user_id
    return db.session.scalar(select(Job).where(Job.kind == "notify.bundle", Job.status.in_(("queued", "running")),
                                               Job.payload.like(pattern)).limit(1))


def _bundled_upto(user_id) -> int:
    row = db.session.get(AppSetting, f"notify_bundled:{user_id}")
    return int(row.value) if row and row.value and row.value.isdigit() else 0


def fan_out(n: Notification, now: datetime | None = None) -> dict:
    """Queue the phone notifications for one event. Returns {"sent": [user ids], "bundled": [user ids]}."""
    from . import jobs
    out = {"sent": [], "bundled": []}
    for u in push_targets(n, now):
        p = prefs(u)
        if p["bundle_fees"] and n.kind in BUNDLE_KINDS:
            if n.id <= _bundled_upto(u.id):
                continue
            if _bundle_job(u.id) is None:
                jobs.enqueue("notify.bundle", {"user_id": u.id, "from_id": n.id},
                             delay_seconds=BUNDLE_MINUTES * 60, max_attempts=3)
            out["bundled"].append(u.id)
            continue
        with force_locale(_lang(u)):
            title, body = push_title(n), text(n)[1]
        if _queue_push(u, title, body[:240], f"/notifications/{n.id}/open"):
            out["sent"].append(u.id)
    return out


def send_bundle(user_id: int, from_id: int) -> int:
    """One phone notification for the fee payments since from_id (the 15-minute window)."""
    u = db.session.get(User, user_id)
    if u is None:
        return 0
    rows = [n for n in db.session.scalars(select(Notification).where(Notification.id >= from_id,
                                                                    Notification.kind.in_(BUNDLE_KINDS))
                                          .order_by(Notification.id))
            if n.actor_user_id != u.id and can_see(u, n)]
    if rows:
        row = db.session.get(AppSetting, f"notify_bundled:{u.id}") or AppSetting(key=f"notify_bundled:{u.id}")
        row.value = str(max(n.id for n in rows))
        db.session.add(row)
    p = prefs(u)
    if not rows or not p["on"] or not p["cats"].get("fees", True) or in_quiet_hours(p):
        return 0
    rows = [n for n in rows if n.kind not in p["off"]]
    if not rows:
        return 0
    with force_locale(_lang(u)):
        if len(rows) == 1:
            title, body, url = push_title(rows[0]), text(rows[0])[1], f"/notifications/{rows[0].id}/open"
        else:
            total = sum((Decimal(str(params_of(n).get("amount") or 0)) for n in rows), Decimal(0))
            title = f"{_('Fees')} · " + _("%(n)s payments, %(amount)s", n=len(rows), amount=money(total))
            body = ", ".join(f"{params_of(n).get('student')} {money(params_of(n).get('amount'))}" for n in rows[:8])
            if len(rows) > 8:
                body += " " + _("and %(n)s more", n=len(rows) - 8)
            url = "/notifications/?cat=fees"
    return _queue_push(u, title, body[:240], url, tag="fees-bundle")


def send_test(user) -> int:
    """A clearly marked test notification to this person's own phones (Settings > Notifications)."""
    with force_locale(_lang(user)):
        return _queue_push(user, _("Test") + " · " + _("Bal Seva notifications work"),
                           _("This is a test. Real notifications look like this."), "/notifications/")


def _register_handlers():
    from . import jobs

    @jobs.handler("notify.push")
    def _push(payload):
        n = db.session.get(Notification, payload["id"])
        if n is not None:
            fan_out(n)

    @jobs.handler("notify.bundle")
    def _bundle(payload):
        send_bundle(int(payload["user_id"]), int(payload["from_id"]))


_register_handlers()


# ---------------------------------------------------------------- 6. the centre (read state, lists, counts)

def _since():
    return utcnow() - timedelta(days=KEEP_DAYS)


def visible_q(user):
    return select(Notification).where(Notification.perm.in_(perms_of(user) or ["-"]),
                                      Notification.created_at >= _since())


def is_read_q(user):
    """SQL condition: read by this user (watermark, explicit read, or their own action)."""
    p = prefs(user)
    read_ids = select(NotificationRead.notification_id).where(NotificationRead.user_id == user.id)
    # actor_user_id is NULL for daily alerts and system events: compare it only when set (NULL would make the
    # whole condition NULL and drop the row from the unread count).
    return or_(Notification.id <= int(p.get("read_upto") or 0), Notification.id.in_(read_ids),
               and_(Notification.actor_user_id.is_not(None), Notification.actor_user_id == user.id))


def unread_count(user) -> int:
    q = visible_q(user).where(~is_read_q(user))
    return db.session.scalar(select(func.count()).select_from(q.subquery())) or 0


def latest_id(user) -> int:
    return db.session.scalar(select(func.max(Notification.id)).where(
        Notification.perm.in_(perms_of(user) or ["-"]))) or 0


def read_ids(user, ids) -> set[int]:
    if not ids:
        return set()
    return set(db.session.scalars(select(Notification.id).where(Notification.id.in_(list(ids)), is_read_q(user))))


def mark_read(user, n: Notification) -> None:
    if not db.session.get(NotificationRead, (user.id, n.id)):
        db.session.add(NotificationRead(user_id=user.id, notification_id=n.id))


def mark_all_read(user) -> None:
    upto = latest_id(user)
    p = prefs(user)
    p["read_upto"] = max(int(p.get("read_upto") or 0), upto)
    _save(user, p)
    db.session.execute(delete(NotificationRead).where(NotificationRead.user_id == user.id,
                                                      NotificationRead.notification_id <= upto))


def listing(user, category=None, day_from=None, day_to=None, bus_id=None, unread_only=False, limit=50,
            before_id=None):
    q = visible_q(user)
    if category in CATEGORIES:
        q = q.where(Notification.category == category)
    if day_from:
        q = q.where(Notification.created_at >= _ist_day_start(day_from))
    if day_to:
        q = q.where(Notification.created_at < _ist_day_start(day_to + timedelta(days=1)))
    if bus_id:
        q = q.where(Notification.bus_id == bus_id)
    if unread_only:
        q = q.where(~is_read_q(user))
    if before_id:
        q = q.where(Notification.id < before_id)
    rows = db.session.scalars(q.order_by(Notification.id.desc()).limit(limit)).all()
    return rows


def _ist_day_start(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=IST).astimezone(timezone.utc).replace(tzinfo=None)


def local_time(n: Notification) -> datetime:
    return n.created_at.replace(tzinfo=timezone.utc).astimezone(IST)


def counts_by_category(user) -> dict[str, int]:
    sub = visible_q(user).where(~is_read_q(user)).subquery()
    rows = db.session.execute(select(sub.c.category, func.count()).group_by(sub.c.category)).all()
    return {c: n for c, n in rows}


@dataclass
class Item:
    n: Notification
    title: str
    body: str
    read: bool
    when: datetime
    icon: str
    category_label: str
    session_label: str | None

    @property
    def day(self) -> date:
        return self.when.date()


def items(user, rows) -> list[Item]:
    read = read_ids(user, [n.id for n in rows])
    out = []
    for n in rows:
        t, b = text(n)
        out.append(Item(n, t, b, n.id in read, local_time(n), CATEGORY_ICONS[n.category],
                        _(CATEGORY_LABELS[n.category]), n.session.label if n.session else None))
    return out


def pending_counts() -> dict[str, int]:
    from ..models import Expense, FuelEntry, PaymentSubmission
    c = lambda m: db.session.scalar(select(func.count(m.id)).where(m.status == "pending")) or 0  # noqa: E731
    out = {"fees": c(PaymentSubmission), "fuel": c(FuelEntry), "bills": c(Expense)}
    out["total"] = sum(out.values())
    return out


# ---------------------------------------------------------------- 7. the Today summary

@dataclass
class BusToday:
    bus_id: int
    name: str
    start: object = None
    end: object = None
    km: Decimal | None = None
    flags: list = field(default_factory=list)


@dataclass
class Today:
    day: date
    can_fees: bool = False
    can_drivers: bool = False
    total: Decimal = Decimal(0)
    count: int = 0
    payers: list = field(default_factory=list)  # Payment rows, newest first
    buses: list = field(default_factory=list)
    pending: dict = field(default_factory=dict)

    @property
    def readings_in(self) -> int:
        return sum(1 for b in self.buses if b.start is not None) + sum(1 for b in self.buses if b.end is not None)

    @property
    def missing(self) -> list:
        return [b for b in self.buses if b.start is None or b.end is None]


def today_summary(user, day: date | None = None) -> Today:
    from ..models import Bus, OdometerReading, Payment
    from ..permissions import can
    from . import odometer
    from sqlalchemy.orm import selectinload
    day = day or odometer.today()
    t = Today(day, can_fees=can(user, "payments.view"), can_drivers=can(user, "fuel.view"))
    if t.can_fees:
        t.payers = db.session.scalars(select(Payment).where(Payment.paid_on == day, Payment.status == "active")
                                      .options(selectinload(Payment.student))
                                      .order_by(Payment.id.desc())).all()
        t.total = sum((p.amount for p in t.payers), Decimal(0))
        t.count = len(t.payers)
        t.pending = pending_counts()
    if t.can_drivers:
        buses = db.session.scalars(select(Bus).where(Bus.active.is_(True)).order_by(Bus.name)).all()
        reads = {}
        for r in db.session.scalars(select(OdometerReading).where(OdometerReading.day == day)):
            reads.setdefault(r.bus_id, {})[r.kind] = r
        for b in buses:
            got = reads.get(b.id, {})
            row = BusToday(b.id, b.name, got.get("start"), got.get("end"))
            if row.start is not None and row.end is not None and row.end.km >= row.start.km:
                row.km = row.end.km - row.start.km
            t.buses.append(row)
    return t


# ---------------------------------------------------------------- 8. daily checks and clean-up (job worker)

DAILY_KEY = "notify_daily_last"
DAILY_AT = "07:00"  # India time


def _doc_name(doc) -> str:
    from ..models import DOC_TYPE_LABELS
    return doc.custom_name if doc.doc_type == "other" and doc.custom_name else str(DOC_TYPE_LABELS[doc.doc_type])


def vehicle_alerts() -> int:
    """Documents expiring (30 and 7 days) or expired, services due soon or overdue: once per state, so the owner
    is told when something changes, not every day."""
    from . import documents, maintenance
    n = 0
    seen = set(db.session.scalars(select(Notification.dedupe_key).where(Notification.dedupe_key.is_not(None),
                                                                        Notification.category == "vehicles")))
    for a in documents.alerts():
        d = a.doc
        if a.state == "expired":
            key, kind = f"doc:{d.id}:expired", "document_expired"
        else:
            key, kind = (f"doc:{d.id}:7" if a.days <= 7 else f"doc:{d.id}:30"), "document_expiring"
        if key in seen:
            continue
        emit(kind, {"bus": d.bus.name, "doc": _doc_name(d), "days": a.days, "expiry": d.expiry_date.isoformat()},
             f"/documents/{d.id}", bus_id=d.bus_id, entity=d, dedupe_key=key)
        n += 1
    for due in maintenance.due_list():
        e = due.entry
        key = f"svc:{e.id}:{due.state}"
        if key in seen:
            continue
        emit("service_overdue" if due.state == "overdue" else "service_due",
             {"bus": e.bus.name, "due_date": e.next_due_date.isoformat() if e.next_due_date else None,
              "due_km": str(e.next_due_km) if e.next_due_km is not None else None},
             f"/service/{e.id}", bus_id=e.bus_id, entity=e, dedupe_key=key)
        n += 1
    return n


def cleanup(now: datetime | None = None) -> int:
    cut = (now or utcnow()) - timedelta(days=KEEP_DAYS)
    old = select(Notification.id).where(Notification.created_at < cut)
    db.session.execute(delete(NotificationRead).where(NotificationRead.notification_id.in_(old)))
    res = db.session.execute(delete(Notification).where(Notification.created_at < cut))
    return res.rowcount or 0


def tick(now: datetime | None = None) -> str | None:
    """Called on every worker pass; does its work once a day after 07:00 India time."""
    now_ist = (now or datetime.now(timezone.utc)).astimezone(IST)
    if now_ist.strftime("%H:%M") < DAILY_AT:
        return None
    row = db.session.get(AppSetting, DAILY_KEY)
    if row and row.value == now_ist.date().isoformat():
        return None
    row = row or AppSetting(key=DAILY_KEY)
    row.value = now_ist.date().isoformat()
    db.session.add(row)
    try:
        vehicle_alerts()
        cleanup()
        db.session.commit()
    except Exception:  # noqa: BLE001 - logged; tried again tomorrow
        db.session.rollback()
        current_app.logger.exception("Daily notification checks failed")
        row = db.session.get(AppSetting, DAILY_KEY) or AppSetting(key=DAILY_KEY)
        row.value = now_ist.date().isoformat()
        db.session.add(row)
        db.session.commit()
    return "done"
