"""Assistant UI (side panel + full page), action cards, and the AI audit viewer."""
import json

from flask import Blueprint, abort, render_template, request
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import AiAction, AiAudit, utcnow
from ..permissions import can, require
from ..services import ai

bp = Blueprint("ai", __name__, url_prefix="/ai")


def _allowed():
    if not (can(current_user, "ai.use") or can(current_user, "ai.driver")):
        abort(403)


@bp.route("/")
@require()
def page():
    _allowed()
    recent = db.session.scalars(select(AiAudit).where(AiAudit.user_id == current_user.id)
                                .order_by(AiAudit.id.desc()).limit(5)).all()
    return render_template("ai/page.html", recent=list(reversed(recent)), configured=ai.configured())


@bp.route("/ask", methods=["POST"])
@require()
def ask():
    _allowed()
    q = request.form.get("q", "").strip()
    if not q:
        return "", 204
    res = ai.ask(current_user, q)
    db.session.commit()
    return render_template("ai/_answer.html", q=q, res=res)


@bp.route("/audit")
@require("audit.view")
def audit_log():
    rows = db.session.scalars(select(AiAudit).order_by(AiAudit.id.desc()).limit(200)).all()
    now = utcnow().date()  # created_at is stored in UTC
    return render_template("ai/audit.html", rows=rows, loads=lambda s: json.loads(s) if s else [],
                           usage=ai.month_usage(now.replace(day=1), now), cost=ai.cost_usd)
