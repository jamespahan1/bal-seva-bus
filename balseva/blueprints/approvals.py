"""Admin verification of driver-reported collections."""
from ..i18n import _
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import Payment, PaymentSubmission
from ..services.ledger import selectable_modes
from ..money import D
from ..permissions import require
from ..services.fees import balances_for
from ..services.payments import (DuplicateWarning, PaymentError, approve_submission, payment_signature,
                                 reject_submission)

bp = Blueprint("approvals", __name__, url_prefix="/approvals")


@bp.route("/")
@require("payments.view")
def index():
    status = request.args.get("status", "pending")
    stmt = select(PaymentSubmission).order_by(PaymentSubmission.created_at.desc())
    if status in ("pending", "approved", "rejected"):
        stmt = stmt.where(PaymentSubmission.status == status)
    subs = db.session.scalars(stmt.limit(300)).all()
    pending_students = {s.student_id: s.student for s in subs if s.status == "pending"}
    balances = balances_for(pending_students.values())
    dups = {}
    for s in subs:
        if s.status == "pending":
            sig = payment_signature(s.student_id, s.amount, s.discount, s.mode, s.reference, s.paid_on)
            dups[s.id] = db.session.scalar(select(Payment).where(Payment.signature == sig, Payment.status == "active"))
    return render_template("approvals/index.html", subs=subs, status=status, balances=balances, dups=dups,
                           modes=selectable_modes())


@bp.route("/<int:sub_id>/approve", methods=["POST"])
@require("approvals.manage")
def approve(sub_id):
    sub = db.session.get(PaymentSubmission, sub_id) or abort(404)
    try:
        payment = approve_submission(sub, current_user, amount=D(request.form.get("amount") or sub.amount),
                                     discount=D(request.form.get("discount") or 0),
                                     mode=request.form.get("mode") or sub.mode,
                                     reference=request.form.get("reference", sub.reference),
                                     confirm_duplicate=request.form.get("confirm_duplicate") == "1")
        _mark_ai(f"Approved as receipt {payment.receipt_no}")
        db.session.commit()
        flash(_('Approved. Receipt %(receipt_no)s issued.', receipt_no=payment.receipt_no), "success")
    except DuplicateWarning as dup:
        db.session.rollback()
        flash(_("%(dup)s Tick 'not a duplicate' to approve anyway.", dup=dup), "warning")
    except PaymentError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("approvals.index"))


@bp.route("/<int:sub_id>/reject", methods=["POST"])
@require("approvals.manage")
def reject(sub_id):
    sub = db.session.get(PaymentSubmission, sub_id) or abort(404)
    try:
        reject_submission(sub, current_user, request.form.get("reason", ""))
        _mark_ai("Rejected")
        db.session.commit()
        flash(_('Submission rejected.'), "info")
    except PaymentError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("approvals.index"))


def _mark_ai(result):
    aid = request.form.get("ai_action_id")
    if aid and aid.isdigit():
        from ..services.ai import mark_confirmed
        mark_confirmed(int(aid), current_user, result)
