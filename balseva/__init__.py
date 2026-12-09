"""Bal Seva School Bus Management & Accounts."""
import os
import secrets

from flask import Flask, abort, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import event

from .config import BASE_DIR, Config
from .extensions import csrf, db, login_manager, migrate


def _sqlite_pragmas(engine):
    """SQLite (dev/test only): FK enforcement, WAL, busy timeout, and BEGIN IMMEDIATE so
    concurrent writers queue for the write lock instead of failing on lock upgrade.
    This gives the receipt counter the same serialisation PostgreSQL's row lock gives."""
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):
        dbapi_conn.isolation_level = None
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")


# Blueprints whose POSTs change session data; refused while a closed session is being viewed.
READ_ONLY_IN_PAST = ("students", "payments", "approvals", "bulk", "expenses", "fuel", "accounts", "feeadmin",
                     "whatsapp", "masters", "maintenance")


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, instance_path=str(BASE_DIR / "instance"))
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
    if not app.config.get("SECRET_KEY"):
        if app.config.get("TESTING") or app.debug or os.environ.get("FLASK_DEBUG") == "1":
            app.config["SECRET_KEY"] = secrets.token_hex(32)
        else:
            raise RuntimeError("SECRET_KEY is not set. Copy .env.example to .env and set SECRET_KEY.")

    if app.config.get("TRUST_PROXY"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    db.init_app(app)
    migrate.init_app(app, db, directory=str(BASE_DIR / "migrations"), render_as_batch=True)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "warning"
    from .i18n import _l, init_app as init_i18n
    init_i18n(app)
    login_manager.login_message = _l("Please sign in to open this page.")

    with app.app_context():
        if db.engine.dialect.name == "sqlite":
            _sqlite_pragmas(db.engine)

    from . import models  # noqa: F401
    from .services import notifications  # noqa: F401  (commit hooks that write notifications)

    @login_manager.user_loader
    def load_user(user_id):
        # A deleted or deactivated login is signed out everywhere on its next request.
        user = db.session.get(models.User, int(user_id))
        return user if user is not None and user.is_active else None

    from .blueprints import register_blueprints
    register_blueprints(app)

    from .cli import register_cli
    register_cli(app)

    from .filters import register_filters
    register_filters(app)

    @app.before_request
    def guard():
        endpoint = request.endpoint or ""
        if endpoint.startswith(("static", "auth.", "pwa.", "whatsapp_hook.")) or endpoint == "health":
            return None
        if not current_user.is_authenticated:
            return None  # views are @login_required
        if current_user.must_change_password:
            return redirect(url_for("auth.change_password"))
        if current_user.role is None:
            abort(403)
        # Drivers are confined to the driver portal, whatever URL they try.
        if current_user.role == "driver" and endpoint.split(".")[0] not in ("driver", "driver_ops", "push", "pwa", "ai", "prefs"):
            if endpoint in ("dashboard.index", "index"):
                return redirect(url_for("driver.home"))
            abort(403)
        if request.method == "GET":  # new month -> materialise its charges once
            from .services.fees import ensure_synced
            ensure_synced()
        elif endpoint.split(".")[0] in READ_ONLY_IN_PAST:
            # Viewing a closed session: its pages are read-only (no new payments or edits) unless the owner
            # allowed changes to it. Payments, expenses and corrections are also refused by date in the services.
            from .services.sessions import viewed_session
            sess = viewed_session()
            if sess is not None and sess.read_only:
                from flask import flash
                from .i18n import _
                msg = _("You are viewing %(label)s, which is closed. Switch to the current session to make changes.",
                        label=sess.label)
                if request.headers.get("HX-Request"):
                    return msg, 409
                flash(msg, "danger")
                return redirect(request.referrer or url_for("dashboard.index"))
        return None

    @app.after_request
    def security_headers(resp):
        if request.endpoint == "static" and resp.status_code in (200, 304):
            # Versioned URLs (asset() adds ?v=<newest file mtime>) never change: cache for a year, no revalidation.
            # Unversioned ones (fonts and icon fonts referenced from CSS, icons) are revalidated after a day.
            resp.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if request.args.get("v")
                                             else "public, max-age=86400")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    @app.route("/healthz")
    def health():
        return {"ok": True}

    @app.route("/")
    def index():
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if current_user.role == "driver":
            return redirect(url_for("driver.home"))
        return redirect(url_for("dashboard.index"))

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(_e):
        return render_template("errors/500.html"), 500

    return app
