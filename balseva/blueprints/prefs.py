"""Per-user display preferences, shown on Settings > Appearance and as quick switches in the user menu and on the
driver home screen:
  * palette: School Bus (the default), Monsoon, Clear Glass, Rose, Marigold or Sandstone;
  * theme: Light / Dark / System (the default).
Both are saved on the user and, by the browser, in localStorage, so every page (including the login and offline
pages) starts with the right colours before first paint (see templates/_theme_head.html). JS switches apply at
once and save with a background POST; without JS the Appearance page's buttons post and come back."""
from flask import Blueprint, abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..i18n import _l

THEMES = ("light", "dark", "system")
PALETTES = ("bus", "monsoon", "clear", "rose", "marigold", "stone")
DEFAULT_PALETTE = "bus"
PALETTE_INFO = {
    "bus": (_l("School Bus"), _l("Chrome yellow and smoked glass, like the bus itself. Easy to read outdoors.")),
    "monsoon": (_l("Monsoon"), _l("Cool rain-grey with a deep teal.")),
    "clear": (_l("Clear Glass"), _l("Neutral glass with a blue accent, like a Mac or iPhone.")),
    "rose": (_l("Rose"), _l("Crisp white on light grey with a rose accent and light, airy numbers.")),
    "marigold": (_l("Marigold"), _l("Warm off-white with a marigold-orange accent and colourful icon tiles.")),
    "stone": (_l("Sandstone"), _l("Charcoal and warm stone with a khaki accent. Calm, and at its best in dark.")),
}

bp = Blueprint("prefs", __name__, url_prefix="/prefs")


def _back():
    """The JS switches get 204; the Appearance page's no-JS buttons (back=1) come back to the page."""
    return redirect(url_for("prefs.appearance")) if request.form.get("back") else ("", 204)


@bp.route("/theme", methods=["POST"])
@login_required
def set_theme():
    choice = request.form.get("theme")
    if choice not in THEMES:
        abort(400)
    if current_user.theme != choice:
        current_user.theme = choice
        db.session.commit()
    return _back()


@bp.route("/palette", methods=["POST"])
@login_required
def set_palette():
    choice = request.form.get("palette")
    if choice not in PALETTES:
        abort(400)
    if current_user.palette != choice:
        current_user.palette = choice
        db.session.commit()
    return _back()


@bp.route("/appearance")
@login_required
def appearance():
    return render_template("prefs/appearance.html", palettes=PALETTES, info=PALETTE_INFO,
                           palette=current_user.palette or DEFAULT_PALETTE, theme=current_user.theme or "system")
