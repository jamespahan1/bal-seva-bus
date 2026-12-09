"""User management (superadmin) and audit log."""
from ..i18n import _
import json

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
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
    show_deleted = request.args.get("deleted") == "1"
    stmt = select(User).order_by(User.deleted_at.is_not(None), User.role.is_(None).desc(), User.username)
    if not show_deleted:
        stmt = stmt.where(User.deleted_at.is_(None))
    rows = db.session.scalars(stmt).all()
    n_deleted = db.session.scalar(select(func.count(User.id)).where(User.deleted_at.is_not(None)))
    from ..models import utcnow
    return render_template("admin/users.html", users=rows, now_utc=utcnow(), show_deleted=show_deleted,
                           n_deleted=n_deleted)


@bp.route("/users/<int:user_id>/delete", methods=["GET", "POST"])
@require("users.manage")
def user_delete(user_id):
    """Delete a login: the owner's password again, then "Delete <username>?". See services/users.py for the rule."""
    from ..security import verify_password
    from ..services import datareset as dr, users as svc
    user = db.session.get(User, user_id)
    if user is None or user.deleted_at is not None:
        abort(404)
    actor = current_user._get_current_object()
    refused = None
    try:
        svc.check(user, actor)
    except svc.DeleteRefused as exc:
        refused = str(exc)
    refs = svc.references(user)
    if request.method == "POST":
        if refused:
            flash(refused, "danger")
            return redirect(url_for("admin.user_delete", user_id=user.id))
        if dr.too_many_attempts(actor):
            flash(_('Too many tries. Wait 15 minutes, then try again.'), "danger")
            return redirect(url_for("admin.user_delete", user_id=user.id))
        if not verify_password(actor.password_hash, request.form.get("password", "")):
            dr.note_attempt(actor)  # only wrong passwords count towards the limit (5 per 15 minutes)
            audit.record("refused", None, f"Delete user {user.username} refused: wrong password",
                         entity_type="users", entity_id=user.id)
            db.session.commit()
            flash(_('That password is not right. Nothing was changed.'), "danger")
            return redirect(url_for("admin.user_delete", user_id=user.id))
        username = user.username
        outcome = svc.delete_user(user, actor)
        db.session.commit()
        flash(_('%(username)s was deleted.', username=username) if outcome == "removed" else
              _('%(username)s was deleted. Their name stays on past records, marked (deleted); the username can '
                'be used again.', username=username), "success")
        return redirect(url_for("admin.users"))
    return render_template("admin/user_delete.html", user=user, refused=refused, kinds=svc.kinds(refs),
                           n_refs=sum(refs.values()))


@bp.route("/users/new", methods=["GET", "POST"])
@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@require("users.manage")
def user_edit(user_id=None):
    user = db.session.get(User, user_id) if user_id else None
    if user_id and (user is None or user.deleted_at is not None):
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
        if not user.username or "~" in user.username:
            flash(_('Username is required.') if not user.username else _('A username cannot contain ~.'), "danger")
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


# ---------------------------------------------------------------- Settings > Data reset (superadmin only)

def _reset_page(status=200):
    from ..services import datareset as dr, offsite
    from ..services.fees import today
    blockers = dr.driver_blockers()
    return render_template("admin/data_reset.html", counts={a: dr.counts(a, current_user) for a in dr.ACTIONS},
                           blockers=blockers, phrases=dr.PHRASES, backups=dr.list_backups(), ist=offsite.india_time,
                           offsite_on=offsite.status() is not None, today=today()), status


def _confirmed(dr, phrase_key):
    """Password again + the typed phrase. Every try counts towards the rate limit (5 per 15 minutes)."""
    from ..security import verify_password
    dr.note_attempt(current_user)
    db.session.commit()
    typed = " ".join(request.form.get("phrase", "").split())
    if not verify_password(current_user.password_hash, request.form.get("password", "")):
        audit.record("refused", None, f"Data reset ({phrase_key}) refused: wrong password", entity_type="data_reset",
                     entity_id=phrase_key)
        db.session.commit()
        flash(_('That password is not right. Nothing was changed.'), "danger")
        return False
    if typed != dr.PHRASES[phrase_key]:
        flash(_('Type %(phrase)s exactly, in capital letters, to confirm. Nothing was changed.',
                phrase=dr.PHRASES[phrase_key]), "danger")
        return False
    return True


@bp.route("/data-reset")
@require("data.reset")
def data_reset():
    """Settings > Data reset: clear transactions, students or drivers, or reset everything; undo by restoring."""
    return _reset_page()


@bp.route("/data-reset/<action>", methods=["POST"])
@require("data.reset")
def data_reset_run(action):
    from ..services import datareset as dr
    if action not in dr.ACTIONS:
        abort(404)
    if dr.too_many_attempts(current_user):
        flash(_('Too many tries. Wait 15 minutes, then try again.'), "danger")
        return _reset_page(429)
    if not _confirmed(dr, action):
        return redirect(url_for("admin.data_reset"))
    if action == "drivers" and dr.driver_blockers():
        flash(_('Drivers still have fuel, odometer, expense or collection records. Clear transactions first. '
                'Nothing was changed.'), "danger")
        return redirect(url_for("admin.data_reset"))
    actor = current_user._get_current_object()
    restart = action == "everything" or (action == "transactions" and bool(request.form.get("restart_receipts")))
    before = dr.counts(action, actor)
    try:
        backup = dr.take_backup(action, actor, before)
    except dr.ResetError as exc:
        audit.record("refused", None, f"Data reset ({action}) aborted: backup failed", entity_type="data_reset",
                     entity_id=action, after={"error": str(exc)})
        db.session.commit()
        flash(str(exc), "danger")
        return redirect(url_for("admin.data_reset"))
    try:
        done, keys = dr.perform(action, actor, restart_receipts=restart)
        audit.record("reset", None, f"Data reset: {action} by {actor.username}; backup {backup}", actor=actor,
                     entity_type="data_reset", entity_id=action,
                     before=before, after={"deleted": done, "backup": backup, "restart_receipts": restart})
        db.session.commit()
    except Exception:  # noqa: BLE001 - one transaction: nothing was deleted
        db.session.rollback()
        current_app.logger.exception("data reset %s failed", action)
        flash(_('Something went wrong, so nothing was deleted. The backup %(name)s was kept.', name=backup), "danger")
        return redirect(url_for("admin.data_reset"))
    dr.remove_files(keys)
    flash(_('Done. A backup of everything before this was saved as %(name)s; restore it below to undo.',
            name=backup), "success")
    return redirect(url_for("admin.data_reset"))


@bp.route("/data-reset/restore", methods=["POST"])
@require("data.reset")
def data_reset_restore():
    from ..services import datareset as dr
    if dr.too_many_attempts(current_user):
        flash(_('Too many tries. Wait 15 minutes, then try again.'), "danger")
        return _reset_page(429)
    name = request.form.get("backup", "")
    try:
        dr.backup_path(name)
    except dr.ResetError:
        abort(404)
    if not _confirmed(dr, "restore"):
        return redirect(url_for("admin.data_reset"))
    actor = current_user._get_current_object()
    uid, username = actor.id, actor.username
    try:
        safety, _result = dr.restore(name, actor)
    except dr.ResetError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin.data_reset"))
    # A new database is in place: write the entry with a fresh session (the owner may not exist in it).
    me = db.session.get(User, uid)
    audit.record("restore", None, f"Restored {name} by {username}; the state before is in {safety}", actor=me,
                 entity_type="data_reset", entity_id="restore", after={"restored": name, "backup": safety})
    db.session.commit()
    if me is None:
        from flask_login import logout_user
        logout_user()
    flash(_('Restored %(name)s. What was there just before is saved as %(safety)s, so this can be undone too.',
            name=name, safety=safety), "success")
    return redirect(url_for("admin.data_reset"))

