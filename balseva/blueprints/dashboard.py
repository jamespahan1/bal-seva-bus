from flask import Blueprint, render_template

from ..permissions import require
from ..services.dashboard import summary

bp = Blueprint("dashboard", __name__)


@bp.route("/dashboard")
@require("dashboard.view")
def index():
    from flask_login import current_user

    from ..permissions import can
    from ..services import offsite
    from ..services.sessions import reminder, viewed_session
    off = offsite.status() if can(current_user, "audit.view") else None
    return render_template("dashboard.html", s=summary(viewed_session()), offsite=off, ist=offsite.india_time,
                           new_session=reminder())


@bp.route("/search")
@require("dashboard.view")
def search():
    """The top bar's search box: a receipt number (BS/…, or digits with a slash) opens Payments, anything else
    (a name, admission number or parent phone) opens Students, both already filtered."""
    import re

    from flask import redirect, request, url_for
    q = request.args.get("q", "").strip()
    if not q:
        return redirect(url_for("students.index"))
    if "/" in q or re.match(r"(?i)^bsl?\b", q):
        return redirect(url_for("payments.index", q=q))
    return redirect(url_for("students.index", q=q))
