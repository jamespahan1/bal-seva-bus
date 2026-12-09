"""Admin: expense register, direct entry, approvals, reversals, corrections, categories."""
from ..i18n import _
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import Bus, Driver, Expense, ExpenseCategory
from ..permissions import can, require
from ..services import audit, ledger
from ..services import expenses as exp
from ..services.fees import today
from ..services.uploads import UploadError, store_upload

bp = Blueprint("expenses", __name__, url_prefix="/expenses")


def _ctx():
    return {"cats": exp.categories(), "buses": db.session.scalars(select(Bus).order_by(Bus.name)).all(),
            "drivers": db.session.scalars(select(Driver).where(Driver.active.is_(True)).order_by(Driver.name)).all(),
            "accounts": ledger.asset_accounts()}


@bp.route("/")
@require("expenses.view")
def index():
    status = request.args.get("status", "")
    from ..services.sessions import viewed_session
    s0, s1 = ledger.session_range(viewed_session())
    # Expenses of the session picked in the top bar (June to May); pending ones always show.
    q = (select(Expense).where((Expense.status == "pending") | ((Expense.expense_date >= s0) & (Expense.expense_date <= s1)))
         .order_by(Expense.expense_date.desc(), Expense.id.desc()))
    if status:
        q = q.where(Expense.status == status)
    if request.args.get("bus", type=int):
        q = q.where(Expense.bus_id == request.args.get("bus", type=int))
    if request.args.get("category", type=int):
        q = q.where(Expense.category_id == request.args.get("category", type=int))
    rows = db.session.scalars(q.limit(500)).all()
    total = sum((e.amount for e in rows if e.status == "approved"), 0)
    pending = db.session.scalar(select(db.func.count(Expense.id)).where(Expense.status == "pending"))
    return render_template("expenses/index.html", rows=rows, status=status, total=total, pending=pending,
                           args=request.args, **_ctx())


@bp.route("/new", methods=["GET", "POST"])
@require("expenses.manage")
def new():
    if request.method == "POST":
        try:
            upload = request.files.get("bill")
            sf = store_upload(upload, "expense_bill", allow_pdf=True, user=current_user) if upload and upload.filename else None
            e = exp.create_by_admin(current_user, request.form, sf)
            db.session.commit()
            flash(_('Expense #%(id)s recorded and posted.', id=e.id), "success")
            return redirect(url_for("expenses.index"))
        except (exp.ExpenseError, UploadError) as err:
            db.session.rollback()
            flash(str(err), "danger")
    return render_template("expenses/new.html", form=request.form, **_ctx())


@bp.route("/<int:expense_id>", methods=["GET", "POST"])
@require("expenses.view")
def detail(expense_id):
    e = db.session.get(Expense, expense_id) or abort(404)
    if request.method == "POST":
        if not can(current_user, "expenses.manage"):
            abort(403)
        action = request.form.get("action")
        try:
            if action == "approve":
                exp.approve(e, current_user, request.form)
                flash(_('Expense approved and posted.'), "success")
            elif action == "reject":
                exp.reject(e, current_user, request.form.get("reason", ""))
                flash(_('Expense rejected.'), "info")
            elif action == "reverse":
                exp.reverse(e, current_user, request.form.get("reason", ""))
                flash(_('Expense reversed. It stays in the register.'), "warning")
            elif action == "correct":
                new = exp.correct(e, current_user, request.form, request.form.get("reason", ""))
                db.session.commit()
                flash(_('Corrected: #%(id)s reversed and replaced by #%(id2)s.', id=e.id, id2=new.id), "success")
                return redirect(url_for("expenses.detail", expense_id=new.id))
            db.session.commit()
        except exp.ExpenseError as err:
            db.session.rollback()
            flash(str(err), "danger")
        return redirect(url_for("expenses.detail", expense_id=expense_id))
    corrected_by = db.session.scalar(select(Expense).where(Expense.corrects_expense_id == e.id))
    return render_template("expenses/detail.html", e=e, corrected_by=corrected_by, **_ctx())


@bp.route("/categories", methods=["GET", "POST"])
@require("expenses.view")
def categories():
    if request.method == "POST":
        if not can(current_user, "expenses.manage"):
            abort(403)
        name = request.form.get("name", "").strip()[:60]
        if name:
            c = ExpenseCategory(name=name, document_field=request.form.get("document_field") or None)
            db.session.add(c)
            try:
                db.session.flush()
                audit.record("create", c, f"Expense category {name} added")
                db.session.commit()
                flash(_('Category added.'), "success")
            except IntegrityError:
                db.session.rollback()
                flash(_('That category exists already.'), "danger")
        return redirect(url_for("expenses.categories"))
    return render_template("expenses/categories.html", cats=exp.categories(active_only=False))
