"""Counter fee collection, payments register, receipts, reversals."""
from __future__ import annotations

import uuid
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import or_, select

from ..extensions import db
from ..models import NEW_PAYMENT_MODES, PAYMENT_MODES, Bus, Payment, Student
from ..money import D
from ..permissions import require
from ..services.fees import ledger, student_balance, sync_student, today
from ..services.payments import (DuplicateWarning, PaymentError, payment_breakdown, record_payment_safely,
                                 release_held_credit, reverse_payment)
from ..services.receipts import receipt_pdf
from ..services.scope import driver_can_see_student

bp = Blueprint("payments", __name__, url_prefix="/payments")


@bp.route("/collect", methods=["GET", "POST"])
@require("payments.collect")
def collect():
    student = db.session.get(Student, request.values.get("student_id", type=int) or 0)
    form = request.form
    if request.method == "POST":
        if student is None:
            flash("Choose a student.", "danger")
            return redirect(url_for("payments.collect"))
        try:
            paid_on = date.fromisoformat(form.get("paid_on")) if form.get("paid_on") else today()
            result = record_payment_safely(
                student, D(form.get("amount") or 0), form.get("mode", ""), paid_on=paid_on,
                discount=D(form.get("discount") or 0), reference=form.get("reference"), actor=current_user,
                idempotency_key=form.get("idempotency_key") or None,
                confirm_duplicate=form.get("confirm_duplicate") == "1", notes=form.get("notes") or None)
            if result.replayed:
                flash("This payment was already saved (duplicate submit ignored).", "info")
            else:
                flash(f"Payment saved. Receipt {result.payment.receipt_no}.", "success")
            return redirect(url_for("payments.view", payment_id=result.payment.id))
        except DuplicateWarning as dup:
            db.session.rollback()
            return render_template("payments/collect.html", student=student, form=form, duplicate=dup.existing,
                                   **_collect_context(student, form.get("idempotency_key"))), 409
        except (PaymentError, ValueError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return render_template("payments/collect.html", student=student, form=form, duplicate=None,
                                   **_collect_context(student, form.get("idempotency_key"))), 400
    return render_template("payments/collect.html", student=student, form={}, duplicate=None,
                           **_collect_context(student))


def _collect_context(student, key=None):
    ctx = {"modes": [(m, PAYMENT_MODES[m]) for m in NEW_PAYMENT_MODES], "idempotency_key": key or uuid.uuid4().hex}
    if student is not None:
        sync_student(student)
        db.session.commit()
        ctx["balance"] = student_balance(student)
        ctx["rows"] = [r for r in ledger(student) if r.status in ("due", "partial", "upcoming")]
    return ctx


@bp.route("/student-search")
@require("payments.collect")
def student_search():
    q = request.args.get("q", "").strip()
    results = []
    if len(q) >= 2:
        like = f"%{q}%"
        results = db.session.scalars(select(Student).where(or_(
            Student.name.ilike(like), Student.admission_no.ilike(like), Student.parent_phone.ilike(like)))
            .order_by(Student.status, Student.name).limit(15)).all()
    return render_template("payments/_search_results.html", results=results)


@bp.route("/")
@require("payments.view")
def index():
    stmt = select(Payment).join(Student)
    start = request.args.get("from")
    end = request.args.get("to")
    mode = request.args.get("mode")
    status = request.args.get("status")
    bus_id = request.args.get("bus", type=int)
    q = request.args.get("q", "").strip()
    if start:
        stmt = stmt.where(Payment.paid_on >= date.fromisoformat(start))
    if end:
        stmt = stmt.where(Payment.paid_on <= date.fromisoformat(end))
    if mode:
        stmt = stmt.where(Payment.mode == mode)
    if status:
        stmt = stmt.where(Payment.status == status)
    if bus_id:
        stmt = stmt.where(Student.bus_id == bus_id)
    if q:
        stmt = stmt.where(or_(Student.name.ilike(f"%{q}%"), Payment.receipt_no.ilike(f"%{q}%")))
    payments = db.session.scalars(stmt.order_by(Payment.paid_on.desc(), Payment.id.desc()).limit(500)).all()
    total = sum((p.amount for p in payments if p.status == "active"), D(0))
    return render_template("payments/index.html", payments=payments, total=total, modes=PAYMENT_MODES,
                           buses=db.session.scalars(select(Bus).order_by(Bus.name)).all(), args=request.args)


def _load(payment_id) -> Payment:
    payment = db.session.get(Payment, payment_id) or abort(404)
    if current_user.role == "driver" and not driver_can_see_student(current_user, payment.student):
        abort(403)
    return payment


@bp.route("/<int:payment_id>")
@require("payments.view")
def view(payment_id):
    payment = _load(payment_id)
    return render_template("payments/view.html", payment=payment, breakdown=payment_breakdown(payment))


@bp.route("/<int:payment_id>/receipt.pdf")
@require("payments.view")
def receipt(payment_id):
    payment = _load(payment_id)
    buf = receipt_pdf(payment)
    return send_file(buf, mimetype="application/pdf", download_name=f"receipt-{payment.receipt_no.replace('/', '-')}.pdf",
                     as_attachment=request.args.get("download") == "1")


@bp.route("/<int:payment_id>/reverse", methods=["POST"])
@require("payments.reverse")
def reverse(payment_id):
    payment = _load(payment_id)
    try:
        reverse_payment(payment, request.form.get("reason", ""), current_user)
        db.session.commit()
        flash(f"Receipt {payment.receipt_no} cancelled. A reversal record was kept.", "warning")
    except PaymentError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("payments.view", payment_id=payment.id))


@bp.route("/<int:payment_id>/release-credit", methods=["POST"])
@require("payments.reverse")
def release_credit(payment_id):
    payment = _load(payment_id)
    release_held_credit(payment, current_user)
    db.session.commit()
    flash("Held credit released and applied to open charges.", "success")
    return redirect(url_for("payments.view", payment_id=payment.id))
