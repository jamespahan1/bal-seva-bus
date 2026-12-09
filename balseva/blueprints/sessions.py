"""Sessions: the top-bar session switcher and Settings > Sessions (start a new session, allow changes to a
closed one). Starting a session and opening a closed one for changes are owner-only (superadmin)."""
from __future__ import annotations

from urllib.parse import urlparse

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..i18n import _
from ..models import AcademicSession
from ..money import inr
from ..permissions import can, require
from ..services import sessions as svc

bp = Blueprint("sessions", __name__, url_prefix="/masters/sessions")


def _owner():
    if not can(current_user, "sessions.owner"):
        abort(403)


def _safe_next(default):
    target = request.form.get("next") or request.referrer or ""
    parsed = urlparse(target)
    if target and not parsed.netloc and target.startswith("/") and not target.startswith("//"):
        return target
    if parsed.netloc and parsed.netloc == request.host:
        return parsed.path + (f"?{parsed.query}" if parsed.query else "")
    return default


@bp.route("/view", methods=["POST"])
@require("dashboard.view")
def view():
    sess = db.session.get(AcademicSession, request.form.get("session_id", type=int) or 0)
    if sess is None:
        abort(404)
    svc.set_viewed(sess)
    return redirect(_safe_next(url_for("dashboard.index")))


@bp.route("")
@require("masters.view")
def index():
    rows = svc.all_sessions()
    cur = next((s for s in rows if s.is_current), None)
    nxt = svc.by_year(cur.start_year + 1) if cur else None
    return render_template("sessions/index.html", rows=rows, cur_sess=cur, nxt=nxt,
                           can_start=svc.can_start(nxt) if nxt else False, reminder=svc.reminder())


@bp.route("/new", methods=["GET", "POST"])
@require("masters.view")
def new():
    _owner()
    cur = svc.current_session()
    if cur is None:
        flash(_("Create an academic session first"), "danger")
        return redirect(url_for("sessions.index"))
    pv = svc.preview(cur)
    nxt = svc.by_year(pv.start_year)
    if nxt is not None and not nxt.is_upcoming:
        flash(_("Session %(label)s already exists", label=nxt.label), "info")
        return redirect(url_for("sessions.index"))
    if request.method == "POST":
        if request.form.get("confirm") != "1":
            flash(_("Tick the box to confirm."), "danger")
            return redirect(url_for("sessions.new"))
        keep = {int(v) for v in request.form.getlist("keep") if v.isdigit()}
        overrides = {r.student.id: (request.form.get(f"class_{r.student.id}") or "").strip()[:20]
                     for r in pv.rows if (request.form.get(f"class_{r.student.id}") or "").strip()}
        try:
            new_sess, stats = svc.create_next(cur, keep, promote=request.form.get("promote") == "1",
                                              actor=current_user, class_overrides=overrides)
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return redirect(url_for("sessions.new"))
        if new_sess.is_upcoming:
            flash(_("%(label)s created as upcoming with %(n)s students. Start it from 1 June; balances are brought "
                    "forward then.", label=new_sess.label, n=stats["enrolled"]), "success")
        else:
            flash(_("%(label)s started: %(n)s students, %(c)s balances brought forward from %(old)s (total %(total)s).",
                    label=new_sess.label, n=stats["enrolled"], c=stats.get("carried_students", 0), old=cur.label,
                    total=inr(stats.get("carried_total", 0))), "success")
            svc.set_viewed(None)
        return redirect(url_for("sessions.index"))
    existing = set()
    if nxt is not None:
        existing = {e.student_id for e in nxt_enrolments(nxt)}
    return render_template("sessions/new.html", pv=pv, cur_sess=cur, nxt=nxt, existing=existing)


def nxt_enrolments(sess):
    from sqlalchemy import select
    from ..models import StudentEnrolment
    return db.session.scalars(select(StudentEnrolment).where(StudentEnrolment.session_id == sess.id)).all()


@bp.route("/<int:session_id>/start", methods=["POST"])
@require("masters.view")
def start(session_id):
    _owner()
    sess = db.session.get(AcademicSession, session_id) or abort(404)
    old = svc.by_year(sess.start_year - 1)
    try:
        _new, stats = svc.start(sess, current_user)
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("sessions.index"))
    svc.set_viewed(None)
    flash(_("%(label)s started: %(c)s balances brought forward from %(old)s (total %(total)s).", label=sess.label,
            c=stats["carried_students"], old=old.label if old else "-",
            total=inr(stats["carried_total"])), "success")
    return redirect(url_for("sessions.index"))


@bp.route("/<int:session_id>/allow-changes", methods=["POST"])
@require("masters.view")
def allow_changes(session_id):
    _owner()
    sess = db.session.get(AcademicSession, session_id) or abort(404)
    allow = request.form.get("allow") == "1"
    reason = (request.form.get("reason") or "").strip()[:200]
    if allow and not reason:
        flash(_("Give a reason (for the audit log)."), "danger")
        return redirect(_safe_next(url_for("sessions.index")))
    try:
        svc.set_allow_changes(sess, allow, current_user, reason or None)
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(_safe_next(url_for("sessions.index")))
    flash(_("Changes to %(label)s are allowed. Switch it off again when the correction is done.", label=sess.label)
          if allow else _("%(label)s is read-only again.", label=sess.label), "warning" if allow else "success")
    return redirect(_safe_next(url_for("sessions.index")))
