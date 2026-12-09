"""Service & maintenance (item 18): the per-bus log of services and repairs. Staff read it; admins edit (each entry
with an amount posts its expense, services/maintenance.py)."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..i18n import _
from ..models import SERVICE_TYPE_LABELS, SERVICE_TYPES, Bus, Expense, ServiceEntry
from ..permissions import require
from ..services import ledger
from ..services import maintenance as svc
from ..services.fees import today

bp = Blueprint("maintenance", __name__, url_prefix="/service")


def _ctx(**kw):
    return {"types": [(t, _(SERVICE_TYPE_LABELS[t])) for t in SERVICE_TYPES], "accounts": ledger.asset_accounts(),
            "buses": db.session.scalars(select(Bus).where(Bus.active.is_(True)).order_by(Bus.name)).all(), **kw}


def _entry(entry_id) -> ServiceEntry:
    e = db.session.get(ServiceEntry, entry_id)
    if e is None or e.deleted_at is not None:
        abort(404)
    return e


def _session_filter():
    """Entries belong to a session by their date (June to May), like expenses: the session picked in the top bar.
    ?session=all shows every date."""
    from ..services.sessions import viewed_session
    if request.args.get("session") == "all":
        return "all", None, None
    sess = viewed_session()
    if sess is None:
        return "all", None, None
    start, end = ledger.session_range(sess)
    return sess.label, start, end


@bp.route("/")
@require("service.view")
def index():
    chosen, start, end = _session_filter()
    bus_id = request.args.get("bus", type=int)
    st = request.args.get("type", "")
    rows = svc.entries(bus_id=bus_id, start=start, end=end, service_type=st if st in SERVICE_TYPES else None)
    linked = svc.expenses_by_entry([r.id for r in rows])
    total = sum((linked[r.id].amount for r in rows if r.id in linked), 0)
    return render_template("maintenance/index.html", rows=rows, linked=linked, total=total,
                           chosen=chosen, due=svc.due_list(include_later=True), args=request.args,
                           due_hint=svc.km_window_hint(), **_ctx())


@bp.route("/new", methods=["GET", "POST"])
@require("service.edit")
def new():
    link_id = request.values.get("expense", type=int)
    linked = None
    if link_id:
        try:
            linked = svc.linkable_expense(link_id)
        except svc.ServiceError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("expenses.detail", expense_id=link_id))
    if request.method == "POST":
        try:
            entry = svc.create(request.form, request.files.getlist("files"), current_user, link_expense_id=link_id)
            db.session.commit()
            flash(_("Service entry saved.") + (" " + _("Its expense is in Expenses.") if entry.amount and not linked else ""),
                  "success")
            return redirect(url_for("maintenance.detail", entry_id=entry.id))
        except svc.ServiceError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    if request.method == "POST":
        v = request.form
    elif linked is not None:
        v = {"bus_id": linked.bus_id, "service_date": linked.expense_date.isoformat(), "garage": linked.vendor or "",
             "work_done": linked.description or "", "service_type": "repair"}
    else:
        v = {"bus_id": request.args.get("bus", ""), "service_date": today().isoformat(), "paid_from": "cash"}
    return render_template("maintenance/form.html", entry=None, v=v, linked=linked, **_ctx())


@bp.route("/<int:entry_id>")
@require("service.view")
def detail(entry_id):
    entry = _entry(entry_id)
    history = db.session.scalars(select(Expense).where(Expense.service_entry_id == entry.id)
                                 .order_by(Expense.id.desc())).all()
    return render_template("maintenance/detail.html", entry=entry, expense=svc.expense_of(entry), history=history,
                           due=svc.next_due(entry.bus_id), **_ctx())


@bp.route("/<int:entry_id>/edit", methods=["GET", "POST"])
@require("service.edit")
def edit(entry_id):
    entry = _entry(entry_id)
    if request.method == "POST":
        try:
            svc.update(entry, request.form, request.files.getlist("files"), current_user,
                       remove_file_ids=request.form.getlist("remove_file"))
            db.session.commit()
            flash(_("Service entry saved."), "success")
            return redirect(url_for("maintenance.detail", entry_id=entry.id))
        except svc.ServiceError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            entry = _entry(entry_id)
    v = request.form if request.method == "POST" else {
        "bus_id": entry.bus_id, "service_date": entry.service_date.isoformat(), "service_type": entry.service_type,
        "garage": entry.garage or "", "odometer_km": entry.odometer_km if entry.odometer_km is not None else "",
        "work_done": entry.work_done or "", "amount": entry.amount or "",
        "paid_from": entry.paid_from.code if entry.paid_from else "cash",
        "next_due_date": entry.next_due_date.isoformat() if entry.next_due_date else "",
        "next_due_km": entry.next_due_km if entry.next_due_km is not None else ""}
    return render_template("maintenance/form.html", entry=entry, v=v, linked=None, **_ctx())


@bp.route("/<int:entry_id>/delete", methods=["POST"])
@require("service.edit")
def delete(entry_id):
    entry = _entry(entry_id)
    try:
        svc.delete(entry, current_user)
        db.session.commit()
        flash(_("Service entry deleted. Its expense was reversed."), "info")
    except svc.ServiceError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("maintenance.index"))
