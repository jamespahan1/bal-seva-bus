"""PWA (manifest, service worker, offline page) and Web Push subscription endpoints."""
from flask import Blueprint, current_app, jsonify, make_response, render_template, request, send_from_directory, url_for
from flask_login import current_user, login_required

from .. import i18n
from ..extensions import db
from ..i18n import _
from ..services import push

bp = Blueprint("push", __name__, url_prefix="/push")
root = Blueprint("pwa", __name__)


@root.route("/manifest.webmanifest")
def manifest():
    icon = lambda n, s, purpose="any": {"src": url_for("static", filename=f"icons/{n}", v=current_app.config["ASSET_VERSION"]), "sizes": s,  # noqa: E731
                                         "type": "image/png", "purpose": purpose}
    data = {
        "name": _("Bal Seva Bus"), "short_name": "Bal Seva", "id": "/", "start_url": "/?source=pwa", "scope": "/",
        "lang": i18n.current(),
        "display": "standalone", "orientation": "portrait", "background_color": "#e9eef5", "theme_color": "#e9eef5",
        "description": _("School bus fees, fuel and accounts"),
        "icons": [icon("icon-192.png", "192x192"), icon("icon-512.png", "512x512"),
                  icon("maskable-512.png", "512x512", "maskable")],
        "shortcuts": [{"name": _("Record fee collection"), "url": "/driver/collect"},
                      {"name": _("Fuel fill"), "url": "/driver/fuel/new"}],
    }
    resp = make_response(jsonify(data))
    resp.headers["Content-Type"] = "application/manifest+json"
    return resp


@root.route("/favicon.ico")
def favicon():
    """Browsers and crawlers ask for /favicon.ico without reading the page; pages link the versioned file."""
    resp = send_from_directory(current_app.static_folder, "icons/favicon.ico", mimetype="image/vnd.microsoft.icon")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@root.route("/sw.js")
def service_worker():
    resp = send_from_directory(current_app.static_folder, "js/sw.js")
    resp.headers["Content-Type"] = "application/javascript"
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@root.route("/offline")
def offline():
    """The service worker caches this page once, so it carries all three languages and picks one from the
    `lang` cookie in the browser (the cached copy then follows a later language change)."""
    texts = {}
    for code in i18n.LANGUAGES:
        with i18n.force_locale(code):
            texts[code] = {"title": _("You're offline"), "lede": _("Fee, fuel and bill entries you make while offline stay "
                                                                    "on this phone and are sent automatically when the "
                                                                    "connection is back."),
                           "retry": _("Try again"), "doc": _("Offline · Bal Seva")}
    return render_template("offline.html", texts=texts)


@bp.route("/key")
@login_required
def key():
    k = push.keys()
    return jsonify({"publicKey": k["public"] if k else None})


@bp.route("/subscribe", methods=["POST"])
@login_required
def subscribe():
    if push.keys() is None:
        return jsonify({"ok": False, "reason": _("Push is not set up on the server")}), 200
    try:
        push.subscribe(current_user, request.get_json(force=True, silent=True) or {}, request.headers.get("User-Agent"))
        db.session.commit()
        return jsonify({"ok": True})
    except ValueError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "reason": str(exc)}), 400


@bp.route("/unsubscribe", methods=["POST"])
@login_required
def unsubscribe():
    push.unsubscribe(current_user, (request.get_json(force=True, silent=True) or {}).get("endpoint", ""))
    db.session.commit()
    return jsonify({"ok": True})
