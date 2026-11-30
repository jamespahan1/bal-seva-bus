"""Accounts: balances, opening balances, transfers, reconciliation, and reports (screen + PDF/Excel)."""
from datetime import date

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import AcademicSession, AppSetting, Bus, ExpenseCategory, Reconciliation, Transfer
from ..permissions import can, require
from ..services import accounts as acc
from ..services import audit, ledger
from ..services.fees import current_session, today

bp = Blueprint("accounts", __name__, url_prefix="/accounts")


def _session():
    return db.session.get(AcademicSession, request.values.get("session", type=int) or 0) or current_session()


def _period(sess):
    s0, s1 = ledger.session_range(sess)
    try:
        start = date.fromisoformat(request.args["from"]) if request.args.get("from") else s0
        end = date.fromisoformat(request.args["to"]) if request.args.get("to") else min(s1, today())
    except ValueError:
        start, end = s0, min(s1, today())
    return start, end


@bp.route("/")
@require("accounts.view")
def index():
    sess = _session()
    as_of = min(today(), ledger.session_range(sess)[1])
    rows = []
    for a in ledger.asset_accounts():
        ob, entered = ledger.opening_balance(a, sess)
        rows.append((a, ob, entered, ledger.balance(a, sess, as_of)))
    transfers = db.session.scalars(select(Transfer).order_by(Transfer.transfer_date.desc(), Transfer.id.desc()).limit(20)).all()
    recs = db.session.scalars(select(Reconciliation).order_by(Reconciliation.id.desc()).limit(20)).all()
    s0, _ = ledger.session_range(sess)
    return render_template("accounts/index.html", sess=sess, rows=rows, as_of=as_of,
                           missing_opening=any(not r[2] for r in rows), transfers=transfers, recs=recs,
                           sessions=db.session.scalars(select(AcademicSession).order_by(AcademicSession.start_year.desc())).all(),
                           targets=acc.transfer_targets(), upi_to_bank=ledger.upi_settles_to_bank(),
                           summary=acc.summary(s0, as_of), buses=db.session.scalars(select(Bus).order_by(Bus.name)).all())


def _guard():
    if not can(current_user, "accounts.edit"):
        abort(403)


@bp.route("/opening", methods=["POST"])
@require("accounts.view")
def opening():
    _guard()
    sess = _session()
    try:
        for a in ledger.asset_accounts():
            raw = request.form.get(f"opening_{a.code}", "").strip()
            if raw != "":
                acc.set_opening(a, sess, raw, current_user)
        db.session.commit()
        flash("Opening balances saved.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("accounts.index", session=sess.id))


@bp.route("/transfer", methods=["POST"])
@require("accounts.view")
def transfer():
    _guard()
    f = request.form
    try:
        acc.make_transfer(current_user, f.get("from"), f.get("to"), f.get("amount") or 0,
                          date.fromisoformat(f.get("date") or today().isoformat()), f.get("reference"), f.get("notes"),
                          f.get("bus_id", type=int))
        db.session.commit()
        flash("Transfer recorded.", "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("accounts.index"))


@bp.route("/transfer/<int:tid>/reverse", methods=["POST"])
@require("accounts.view")
def transfer_reverse(tid):
    _guard()
    t = db.session.get(Transfer, tid) or abort(404)
    try:
        acc.reverse_transfer(t, current_user, request.form.get("reason"))
        db.session.commit()
        flash("Transfer reversed.", "warning")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("accounts.index"))


@bp.route("/reconcile", methods=["POST"])
@require("accounts.view")
def reconcile():
    _guard()
    sess = _session()
    try:
        a = ledger.account(request.form.get("account"))
        if a.kind != "asset":
            raise ValueError("Choose Cash, Bank or UPI")
        r = acc.reconcile(current_user, a, sess, date.fromisoformat(request.form.get("as_of") or today().isoformat()),
                          request.form.get("counted") or 0, request.form.get("note"))
        db.session.commit()
        flash(f"Reconciliation saved. Difference: Rs {r.difference} (counted minus system).",
              "success" if r.difference == 0 else "warning")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("accounts.index", session=sess.id))


@bp.route("/settings", methods=["POST"])
@require("accounts.view")
def settings():
    _guard()
    s = db.session.get(AppSetting, "upi_settles_to") or AppSetting(key="upi_settles_to")
    before = s.value
    s.value = "bank" if request.form.get("upi_to_bank") else "upi"
    db.session.add(s)
    audit.record("update", None, f"UPI receipts now post to {s.value}", entity_type="app_settings",
                 entity_id="upi_settles_to", before={"value": before}, after={"value": s.value})
    db.session.commit()
    flash("Setting saved. It applies to receipts recorded from now on.", "success")
    return redirect(url_for("accounts.index"))


REPORTS = {
    "income": "Income register", "expenses": "Expense register", "cashflow": "Cash flow statement",
    "monthly": "Monthly income vs expenses", "buspnl": "Bus-wise profit and loss", "yearly": "Yearly summary",
    "modes": "Collections by mode",
}


def build(name):
    sess = _session()
    start, end = _period(sess)
    if name == "income":
        return acc.income_register(start, end)
    if name == "expenses":
        return acc.expense_register(start, end, request.args.get("bus", type=int), request.args.get("category", type=int))
    if name == "cashflow":
        return acc.cash_flow_table(sess, start, end)
    if name == "monthly":
        return acc.monthly_income_vs_expense(sess)
    if name == "buspnl":
        return acc.bus_pnl(start, end)
    if name == "yearly":
        return acc.yearly_summary()
    if name == "modes":
        modes = acc.collections_by_mode(start, end)
        t = acc.Table(f"Collections by mode {start:%d %b %Y} - {end:%d %b %Y}", ["Mode", "Amount"], numeric={1})
        from ..models import PAYMENT_MODES
        for m in ("cash", "upi", "bank_transfer", "cheque", "other"):
            t.rows.append([PAYMENT_MODES[m], modes.get(m, 0)])
        t.totals = ["Total", sum(modes.values(), 0)]
        return t
    abort(404)


@bp.route("/reports/<name>")
@require("accounts.view")
def report(name):
    if name not in REPORTS:
        abort(404)
    sess = _session()
    start, end = _period(sess)
    t = build(name)
    s = acc.summary(start, end)
    return render_template("accounts/report.html", t=t, name=name, reports=REPORTS, sess=sess, start=start, end=end,
                           summary=s, sessions=db.session.scalars(select(AcademicSession).order_by(AcademicSession.start_year.desc())).all(),
                           buses=db.session.scalars(select(Bus).order_by(Bus.name)).all(),
                           cats=db.session.scalars(select(ExpenseCategory).order_by(ExpenseCategory.sort_order)).all())


@bp.route("/reports/<name>.<fmt>")
@require("reports.export")
def report_export(name, fmt):
    if name not in REPORTS:
        abort(404)
    t = build(name)
    if fmt == "xlsx":
        return send_file(acc.table_xlsx(t), as_attachment=True, download_name=f"{name}.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if fmt == "pdf":
        return send_file(acc.table_pdf(t, current_app.config["SCHOOL_NAME"]), as_attachment=True,
                         download_name=f"{name}.pdf", mimetype="application/pdf")
    abort(404)
