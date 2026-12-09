"""Notification centre (item 21): the bell panel, the Notifications page, the live feed and Settings > Notifications.

Live updates use short polling, not Server-Sent Events: gunicorn runs 2 processes x 4 threads on a 1 vCPU server,
and an SSE stream would hold one of those 8 threads for as long as a tab is open. /notifications/feed is one small
indexed query; open pages ask every 20 s while visible (never while hidden), and at once when the service worker
receives a push, so a new event shows within the push delay (a few seconds) without any long-lived connection."""
from datetime import date

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from ..extensions import db
from ..i18n import _
from ..models import Bus, Notification, PushSubscription
from ..services import notifications as svc
from ..services.odometer import today as odo_today  # the calendar day in India

bp = Blueprint("notifications", __name__, url_prefix="/notifications")


@bp.before_request
@login_required
def staff_only():
    if current_user.role not in svc.STAFF_ROLES:
        abort(403)


def _date(name):
    try:
        return date.fromisoformat(request.args.get(name) or "")
    except ValueError:
        return None


def _filters():
    cat = request.args.get("cat")
    return {"category": cat if cat in svc.CATEGORIES else None, "day_from": _date("from"), "day_to": _date("to"),
            "bus_id": request.args.get("bus", type=int), "unread_only": request.args.get("unread") == "1"}


@bp.route("/")
def index():
    f = _filters()
    before = request.args.get("before", type=int)
    rows = svc.listing(current_user, limit=50, before_id=before, **f)
    older = None
    if len(rows) == 50:
        args = {k: v for k, v in request.args.items() if k not in ("before", "part")}
        older = url_for("notifications.index", before=rows[-1].id, **args)
    ctx = {"items": svc.items(current_user, rows), "f": f, "more": older, "today": odo_today(),
           "latest": svc.latest_id(current_user), "unread": svc.unread_count(current_user),
           "by_cat": svc.counts_by_category(current_user), "prefs": svc.prefs(current_user)}
    if request.args.get("part") == "list":
        return render_template("notifications/_list.html", **ctx)
    today = svc.today_summary(current_user)
    if request.args.get("part") == "today":
        return render_template("notifications/_today.html", t=today)
    buses = db.session.scalars(select(Bus).order_by(Bus.active.desc(), Bus.name)).all()
    return render_template("notifications/index.html", t=today, buses=buses, cats=svc.CATEGORIES,
                           cat_labels=svc.CATEGORY_LABELS, cat_icons=svc.CATEGORY_ICONS, **ctx)


@bp.route("/panel")
def panel():
    """The bell's drop-down: the latest few, the unread count and what is waiting for approval."""
    rows = svc.listing(current_user, limit=8)
    return render_template("notifications/_panel.html", items=svc.items(current_user, rows), today=odo_today(),
                           unread=svc.unread_count(current_user), pending=svc.pending_counts(),
                           latest=svc.latest_id(current_user))


@bp.route("/feed")
def feed():
    """Tiny JSON for the live check: unread count and the newest id this person can see."""
    resp = jsonify({"unread": svc.unread_count(current_user), "latest": svc.latest_id(current_user)})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _load(nid) -> Notification:
    n = db.session.get(Notification, nid) or abort(404)
    if not svc.can_see(current_user, n):
        abort(403)
    return n


@bp.route("/<int:nid>/open")
def open_(nid):
    """Tapping a notification (bell, page or phone) marks it read and opens its record."""
    n = _load(nid)
    svc.mark_read(current_user, n)
    db.session.commit()
    return redirect(n.link if n.link and n.link.startswith("/") and not n.link.startswith("//")
                    else url_for("notifications.index"))


@bp.route("/<int:nid>/read", methods=["POST"])
def read(nid):
    svc.mark_read(current_user, _load(nid))
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify({"ok": True, "unread": svc.unread_count(current_user)})
    return redirect(request.referrer or url_for("notifications.index"))


@bp.route("/read-all", methods=["POST"])
def read_all():
    svc.mark_all_read(current_user)
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify({"ok": True, "unread": 0})
    flash(_("All notifications marked read."), "success")
    return redirect(request.referrer or url_for("notifications.index"))


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        form = request.form
        if form.get("action") == "test":
            n = svc.send_test(current_user)
            db.session.commit()
            flash(_("Test notification sent to %(n)s phone(s).", n=n) if n else
                  _("Turn on notifications on this phone first."), "success" if n else "warning")
            return redirect(url_for("notifications.settings"))
        try:
            svc.save_prefs(current_user, form.get("on") == "1",
                           {c: form.get(f"cat_{c}") == "1" for c in svc.CATEGORIES},
                           [k for k in svc.EVENTS if form.get(f"ev_{k}") != "1"],
                           form.get("quiet_from", ""), form.get("quiet_to", ""), form.get("bundle_fees") == "1")
            db.session.commit()
            flash(_("Notification settings saved."), "success")
            return redirect(url_for("notifications.settings"))
        except svc.SettingsError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    from ..services import push
    subs = db.session.scalars(select(PushSubscription).where(PushSubscription.user_id == current_user.id,
                                                             PushSubscription.active.is_(True))
                              .order_by(PushSubscription.created_at.desc())).all()
    events = {c: [(k, e) for k, e in svc.EVENTS.items() if e.category == c and k in _visible_kinds()]
              for c in svc.CATEGORIES}
    return render_template("notifications/settings.html", p=svc.prefs(current_user), events=events,
                           cats=[c for c in svc.CATEGORIES if events[c]], cat_labels=svc.CATEGORY_LABELS,
                           cat_icons=svc.CATEGORY_ICONS, subs=subs, push_ready=push.keys() is not None,
                           bundle_minutes=svc.BUNDLE_MINUTES)


def _visible_kinds():
    perms = set(svc.perms_of(current_user))
    return {k for k, e in svc.EVENTS.items() if e.perm in perms}
