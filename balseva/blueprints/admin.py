"""User management (superadmin) and audit log."""
from ..i18n import _
import json

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import ROLES, AuditLog, Driver, User
from ..permissions import require
from ..security import hash_password, password_problem
from ..services import audit

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/users")
@require("users.manage")
def users():
    rows = db.session.scalars(select(User).order_by(User.role.is_(None).desc(), User.username)).all()
    from ..models import utcnow
    return render_template("admin/users.html", users=rows, now_utc=utcnow())


@bp.route("/users/new", methods=["GET", "POST"])
@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@require("users.manage")
def user_edit(user_id=None):
    user = db.session.get(User, user_id) if user_id else None
    if user_id and user is None:
        abort(404)
    drivers = db.session.scalars(select(Driver).where(Driver.active.is_(True)).order_by(Driver.name)).all()
    if request.method == "POST":
        f = request.form
        role = f.get("role") or None
        if role not in ROLES and role is not None:
            abort(400)
        driver_id = f.get("driver_id", type=int) if role == "driver" else None
        if role == "driver" and not driver_id:
            flash(_('Link a driver record to a driver login (it decides which bus they can see).'), "danger")
            return render_template("admin/user_form.html", user=user, drivers=drivers, roles=ROLES, form=f)
        if user is not None and user.id == current_user.id and role != "superadmin":
            flash(_('You cannot remove your own superadmin role.'), "danger")
            return redirect(url_for("admin.user_edit", user_id=user.id))
        password = f.get("password", "")
        if (user is None or password) and (problem := password_problem(password)):
            flash(problem, "danger")
            return render_template("admin/user_form.html", user=user, drivers=drivers, roles=ROLES, form=f)
        before = audit.snapshot(user) if user else None
        if user is None:
            user = User(username=f.get("username", "").strip(), password_hash=hash_password(password),
                        must_change_password=True)
            db.session.add(user)
        elif password:
            user.password_hash = hash_password(password)
            user.must_change_password = True
            user.locked_until = None
            user.failed_login_count = 0
        user.name = f.get("name", "").strip() or user.username
        user.phone = f.get("phone", "").strip() or None
        user.role = role
        user.driver_id = driver_id
        user.active = bool(f.get("active")) if user.id != current_user.id else True
        if not user.username:
            flash(_('Username is required.'), "danger")
            db.session.rollback()
            return render_template("admin/user_form.html", user=None, drivers=drivers, roles=ROLES, form=f)
        try:
            db.session.flush()
            audit.record("update" if before else "create", user, f"User {user.username} saved", before=before)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash(_('That username is taken.'), "danger")
            return render_template("admin/user_form.html", user=None, drivers=drivers, roles=ROLES, form=f)
        flash(_("User saved. They must change the password at next login.") if password else _("User saved."), "success")
        return redirect(url_for("admin.users"))
    return render_template("admin/user_form.html", user=user, drivers=drivers, roles=ROLES, form={})


@bp.route("/audit")
@require("audit.view")
def audit_log():
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    entity = request.args.get("entity")
    action = request.args.get("action")
    if entity:
        stmt = stmt.where(AuditLog.entity_type == entity)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    page = max(1, request.args.get("page", 1, type=int))
    rows = db.session.scalars(stmt.limit(100).offset((page - 1) * 100)).all()
    entities = [e for (e,) in db.session.execute(select(AuditLog.entity_type).distinct().order_by(AuditLog.entity_type))]
    return render_template("admin/audit.html", rows=rows, entities=entities, entity=entity, action=action, page=page,
                           loads=lambda s: json.loads(s) if s else None)


@bp.route("/backups")
@require("audit.view")
def backups():
    """Settings > Backups: the nightly backup kept on the server and the encrypted copy on Google Drive."""
    import os
    from datetime import datetime, timezone

    from flask import current_app

    from ..services import offsite
    folder = current_app.config["BACKUP_DIR"]
    local = []
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.startswith("balseva-backup-") and name.endswith(".tar.gz"):
                st = os.stat(os.path.join(folder, name))
                local.append({"name": name, "size": st.st_size,
                              "at": datetime.fromtimestamp(st.st_mtime, timezone.utc).replace(tzinfo=None)})
    local.sort(key=lambda r: r["at"], reverse=True)
    return render_template("admin/backups.html", off=offsite.status(), local=local, ist=offsite.india_time,
                           folder=offsite.DRIVE_FOLDER, keep_daily=offsite.KEEP_DAILY, keep_monthly=offsite.KEEP_MONTHLY)


@bp.route("/daily-summary", methods=["GET", "POST"])
@require("users.manage")
def daily_summary():
    """Settings > Daily summary: the owner's evening summary (on/off, how, to whom, when) and today's preview."""
    from ..models import PushSubscription
    from ..services import daily_summary as ds, push, whatsapp as wa
    from ..services.fees import today
    cfg = ds.settings()
    if request.method == "POST":
        before = dict(cfg)
        form = dict(enabled=bool(request.form.get("enabled")), phone=request.form.get("phone", ""),
                    time=request.form.get("time", ""), method=request.form.get("method", "push"),
                    user_ids=request.form.getlist("user_id"))
        try:
            cfg = ds.save_settings(**form)
        except ds.SettingsError as exc:
            flash(str(exc), "danger")
            cfg = {**form, "user_ids": [int(i) for i in form["user_ids"] if i.isdigit()]}
        else:
            audit.record("update", None, f"Daily summary {'on' if cfg['enabled'] else 'off'} by {cfg['method']} "
                         f"at {cfg['time']}", entity_type="app_settings", entity_id=ds.KEY, before=before, after=cfg)
            db.session.commit()
            flash(_('Setting saved.'), "success")
            return redirect(url_for("admin.daily_summary"))
    staff = db.session.scalars(select(User).where(User.active.is_(True), User.role.in_(
        ("superadmin", "admin", "accountant"))).order_by(User.name)).all()
    devices = dict(db.session.execute(select(PushSubscription.user_id, func.count(PushSubscription.id))
                                      .where(PushSubscription.active.is_(True)).group_by(PushSubscription.user_id)).all())
    day = today()
    summary = ds.build(day)
    return render_template("admin/daily_summary.html", cfg=cfg, day=day, preview=ds.render(summary),
                           push_preview=ds.push_body(summary), staff=staff, devices=devices,
                           push_ready=push.keys() is not None, wa_ready=wa.config() is not None,
                           mapped=bool(wa.template("daily_summary").meta_name), last=ds.last_run())
