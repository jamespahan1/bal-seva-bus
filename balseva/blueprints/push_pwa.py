"""PWA (manifest, service worker, offline page) and Web Push subscription endpoints."""
from flask import Blueprint, current_app, jsonify, make_response, render_template, request, send_from_directory, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..services import push

bp = Blueprint("push", __name__, url_prefix="/push")
root = Blueprint("pwa", __name__)


@root.route("/manifest.webmanifest")
def manifest():
    icon = lambda n, s, purpose="any": {"src": url_for("static", filename=f"icons/{n}"), "sizes": s,  # noqa: E731
                                         "type": "image/png", "purpose": purpose}
    data = {
        "name": "Bal Seva Bus", "short_name": "Bal Seva", "id": "/", "start_url": "/?source=pwa", "scope": "/",
        "display": "standalone", "orientation": "portrait", "background_color": "#070c16", "theme_color": "#070c16",
        "description": "School bus fees, fuel and accounts",
        "icons": [icon("icon-192.png", "192x192"), icon("icon-512.png", "512x512"),
                  icon("maskable-512.png", "512x512", "maskable")],
        "shortcuts": [{"name": "Record fee collection", "url": "/driver/collect"},
                      {"name": "Fuel fill", "url": "/driver/fuel/new"}],
    }
    resp = make_response(jsonify(data))
    resp.headers["Content-Type"] = "application/manifest+json"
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
    return render_template("offline.html")


@bp.route("/key")
@login_required
def key():
    k = push.keys()
    return jsonify({"publicKey": k["public"] if k else None})


@bp.route("/subscribe", methods=["POST"])
@login_required
def subscribe():
    if push.keys() is None:
        return jsonify({"ok": False, "reason": "Push is not set up on the server"}), 200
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
