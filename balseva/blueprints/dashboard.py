from flask import Blueprint, render_template

from ..permissions import require
from ..services.dashboard import summary

bp = Blueprint("dashboard", __name__)


@bp.route("/dashboard")
@require("dashboard.view")
def index():
    return render_template("dashboard.html", s=summary())
