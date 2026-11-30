"""Login with per-account lockout and per-IP throttling (pattern from the TGG ERP)."""
from datetime import timedelta

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, select
from urllib.parse import urlsplit

from ..extensions import db
from ..models import LoginAttempt, User, utcnow
from ..security import hash_password, needs_rehash, password_problem, verify_password
from ..services import audit

bp = Blueprint("auth", __name__)


def _ip():
    return request.remote_addr or "unknown"


def _record_attempt(username, success):
    db.session.add(LoginAttempt(username=username[:64], ip_address=_ip(), success=success))
    db.session.commit()


def _ip_limited():
    since = utcnow() - timedelta(minutes=current_app.config["IP_RATE_LIMIT_WINDOW_MINUTES"])
    fails = db.session.scalar(select(func.count(LoginAttempt.id)).where(
        LoginAttempt.ip_address == _ip(), LoginAttempt.created_at >= since, LoginAttempt.success.is_(False)))
    return fails >= current_app.config["IP_RATE_LIMIT"]


def _landing(user):
    return url_for("driver.home") if user.role == "driver" else url_for("dashboard.index")


def _safe_next(target):
    if not target:
        return None
    parts = urlsplit(target)
    return target if not parts.scheme and not parts.netloc and target.startswith("/") else None


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(_landing(current_user))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if _ip_limited():
            flash("Too many failed attempts from this connection. Wait a few minutes and try again.", "danger")
            return render_template("auth/login.html"), 429
        user = db.session.scalar(select(User).where(func.lower(User.username) == username.lower()))
        if user and user.locked_until and user.locked_until > utcnow():
            mins = int((user.locked_until - utcnow()).total_seconds() // 60) + 1
            flash(f"This account is locked after repeated failed attempts. Try again in about {mins} minute(s).",
                  "danger")
            _record_attempt(username, False)
            return render_template("auth/login.html"), 423
        if user and user.active and verify_password(user.password_hash, password):
            if user.role is None:
                _record_attempt(username, False)
                flash("Your account has not been given a role yet. Ask the administrator to activate it.",
                      "warning")
                return render_template("auth/login.html"), 403
            user.failed_login_count = 0
            user.locked_until = None
            user.last_login_at = utcnow()
            if needs_rehash(user.password_hash):
                user.password_hash = hash_password(password)
            db.session.commit()
            _record_attempt(username, True)
            session.permanent = True
            login_user(user)
            if user.must_change_password:
                return redirect(url_for("auth.change_password"))
            nxt = _safe_next(request.args.get("next"))
            if user.role != "driver" and nxt:
                return redirect(nxt)
            return redirect(_landing(user))
        if user:
            user.failed_login_count = (user.failed_login_count or 0) + 1
            if user.failed_login_count >= current_app.config["MAX_LOGIN_ATTEMPTS"]:
                user.locked_until = utcnow() + timedelta(minutes=current_app.config["ACCOUNT_LOCKOUT_MINUTES"])
                user.failed_login_count = 0
                audit.record("update", user, f"Account {user.username} locked after failed logins",
                             after={"locked_until": user.locked_until}, actor=user)
            db.session.commit()
        flash("Invalid username or password.", "danger")
        _record_attempt(username, False)
        return render_template("auth/login.html"), 401
    return render_template("auth/login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if not verify_password(current_user.password_hash, current):
            flash("Current password is incorrect.", "danger")
        elif new != confirm:
            flash("The new passwords do not match.", "danger")
        elif problem := password_problem(new):
            flash(problem, "danger")
        elif verify_password(current_user.password_hash, new):
            flash("Choose a password different from the current one.", "danger")
        else:
            current_user.password_hash = hash_password(new)
            current_user.must_change_password = False
            audit.record("update", current_user, "Password changed", after={"password": "changed"},
                         actor=current_user)
            db.session.commit()
            flash("Password changed.", "success")
            return redirect(_landing(current_user))
    return render_template("auth/change_password.html")
