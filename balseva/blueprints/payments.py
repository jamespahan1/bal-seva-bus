"""Counter fee collection, payments register, receipts, reversals."""
from __future__ import annotations

from ..i18n import _
import uuid
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy.orm import selectinload
from sqlalchemy import or_, select

from ..extensions import db
from ..models import PAYMENT_MODES, Bus, Payment, Student
from ..services import ledger as books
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
    """Counter collection. `embed=1` is the same flow inside the Students list's Collect dialog (item 26): the form
    and the saved receipt come back as dialog fragments instead of pages, with the list row to update in place."""
    student = db.session.get(Student, request.values.get("student_id", type=int) or 0)
    form = request.form
    embed = request.values.get("embed") == "1"
    back = _safe_back(request.values.get("back"))
    page = "payments/_collect_dialog.html" if embed else "payments/collect.html"
    if embed:
        if student is None:
            abort(404)
        locked = _viewing_locked_session()
        if locked:  # POSTs are refused by the app's guard before they get here; this covers opening the dialog
            return render_template(page, student=student, locked=locked), 409
    if request.method == "POST":
        if student is None:
            flash(_('Choose a student.'), "danger")
            return redirect(url_for("payments.collect"))
        try:
            paid_on = date.fromisoformat(form.get("paid_on")) if form.get("paid_on") else today()
            result = record_payment_safely(
                student, D(form.get("amount") or 0), form.get("mode", ""), paid_on=paid_on,
                discount=D(form.get("discount") or 0), reference=form.get("reference"), actor=current_user,
                idempotency_key=form.get("idempotency_key") or None,
                confirm_duplicate=form.get("confirm_duplicate") == "1", notes=form.get("notes") or None)
            if result.replayed:
                msg, kind = _('This payment was already saved (duplicate submit ignored).'), "info"
            else:
                msg, kind = _('Payment saved. Receipt %(receipt_no)s.', receipt_no=result.payment.receipt_no), "success"
            if embed:
                return _collect_done(result.payment, msg, kind)
            flash(msg, kind)
            return redirect(url_for("payments.view", payment_id=result.payment.id, back=back))
        except DuplicateWarning as dup:
            db.session.rollback()
            return render_template(page, student=student, form=form, duplicate=dup.existing, back=back,
                                   **_collect_context(student, form.get("idempotency_key"))), 409
        except (PaymentError, ValueError) as exc:
            db.session.rollback()
            if not embed:
                flash(str(exc), "danger")
            return render_template(page, student=student, form=form, duplicate=None, error=str(exc), back=back,
                                   **_collect_context(student, form.get("idempotency_key"))), 400
    return render_template(page, student=student, form={}, duplicate=None, back=back, **_collect_context(student))


def _safe_back(url):
    """A way back to the Students list (its filters kept): a local path only."""
    return url if url and url.startswith("/students") and "//" not in url and "\\" not in url else None


def _viewing_locked_session():
    from ..services.sessions import viewed_session
    sess = viewed_session()
    if sess is not None and sess.read_only:
        return _("You are viewing %(label)s, which is closed. Switch to the current session to make changes.",
                 label=sess.label)
    return None


def _collect_done(payment, msg, kind):
    from .students import list_row_html
    return render_template("payments/_collect_done.html", payment=payment, breakdown=payment_breakdown(payment),
                           wa=_wa_context(payment), toast=msg, toast_kind=kind,
                           row_html=list_row_html(payment.student, request.form.get("back")))


def _collect_context(student, key=None):
    ctx = {"modes": books.selectable_modes(), "idempotency_key": key or uuid.uuid4().hex}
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
    from ..services.sessions import viewed_session
    sess = viewed_session()
    stmt = select(Payment).join(Student)
    if sess is not None:  # receipts of the session picked in the top bar
        stmt = stmt.where(Payment.session_id == sess.id)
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
    payments = db.session.scalars(stmt.options(selectinload(Payment.student)).order_by(Payment.paid_on.desc(), Payment.id.desc()).limit(500)).all()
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
    return render_template("payments/view.html", payment=payment, breakdown=payment_breakdown(payment),
                           modes=books.selectable_modes(), wa=_wa_context(payment),
                           back=_safe_back(request.args.get("back")))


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
        flash(_('Receipt %(receipt_no)s cancelled. A reversal record was kept.', receipt_no=payment.receipt_no), "warning")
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
    flash(_('Held credit released and applied to open charges.'), "success")
    return redirect(url_for("payments.view", payment_id=payment.id))


@bp.route("/<int:payment_id>/change-mode", methods=["POST"])
@require("payments.correct")
def change_mode(payment_id):
    from ..services.payments import change_mode as do_change
    payment = _load(payment_id)
    try:
        do_change(payment, request.form.get("mode", ""), request.form.get("reason", ""), current_user,
                  request.form.get("reference"))
        db.session.commit()
        flash(_('Payment mode corrected. Receipt %(receipt_no)s keeps its number.', receipt_no=payment.receipt_no), "success")
    except PaymentError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(request.form.get("next") or url_for("payments.view", payment_id=payment.id))


@bp.route("/needs-mode")
@require("payments.view")
def needs_mode():
    """Receipts parked in the 'Unclassified receipts' account until someone assigns the real mode."""
    unclassified = {m.code for m in books.modes() if m.account_code == "unclassified"}
    rows = db.session.scalars(select(Payment).where(Payment.status == "active", Payment.mode.in_(unclassified or ["-"]))
                              .order_by(Payment.paid_on)).all()
    return render_template("payments/needs_mode.html", rows=rows, modes=books.selectable_modes(),
                           total=sum((p.amount for p in rows), D(0)))


def _wa_context(payment):
    from ..services import whatsapp
    phone = whatsapp.e164(payment.student.parent_phone)
    text = whatsapp.render("payment_confirmation", whatsapp.variables("payment_confirmation", payment.student, payment))
    return {"phone": phone, "configured": whatsapp.config() is not None,
            "manual": whatsapp.manual_link(phone, text) if phone else None}
