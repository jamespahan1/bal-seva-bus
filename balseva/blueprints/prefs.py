"""Per-user display preferences. Theme: Light / Dark / System (the default), switched in the user menu and on
the driver home screen. The browser also keeps the choice in localStorage so every page, including the login
and offline pages, starts in the right theme before first paint (see templates/_theme_head.html)."""
from flask import Blueprint, abort, request
from flask_login import current_user, login_required

from ..extensions import db

THEMES = ("light", "dark", "system")

bp = Blueprint("prefs", __name__, url_prefix="/prefs")


@bp.route("/theme", methods=["POST"])
@login_required
def set_theme():
    choice = request.form.get("theme")
    if choice not in THEMES:
        abort(400)
    if current_user.theme != choice:
        current_user.theme = choice
        db.session.commit()
    return "", 204
