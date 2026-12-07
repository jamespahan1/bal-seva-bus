"""Stop fees (grid + Excel), override-differs report, fee-slab setting, held-credit review."""
from ..i18n import _, lmonth, ngettext
from datetime import date

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from ..extensions import db
from ..models import AppSetting, Payment
from ..months import parse_month
from ..permissions import can, require
from ..services import audit, heldcredit, ledger, stopfees
from ..services.accounts import table_pdf, table_xlsx
from ..services.fees import current_month, slabs_enabled, stop_fee
from ..services.payments import PaymentError

bp = Blueprint("feeadmin", __name__, url_prefix="/fees")


@bp.route("/stops", methods=["GET", "POST"])
@require("masters.view")
def stop_fees():
    if request.method == "POST":
        if not can(current_user, "fees.edit"):
            abort(403)
        eff = parse_month(request.form.get("effective_from"))
        if eff is None:
            flash(_('Choose the month the fees apply from.'), "danger")
            return redirect(url_for("feeadmin.stop_fees"))
        changes = {int(k[4:]): v for k, v in request.form.items() if k.startswith("fee_") and v.strip() != ""}
        try:
            n = stopfees.set_fees(changes, eff, current_user)
            db.session.commit()
            flash(ngettext('%(num)s stop fee saved from %(month)s. Students with their own override were not changed.', '%(num)s stop fees saved from %(month)s. Students with their own override were not changed.', n, month=lmonth(eff)), "success")
        except stopfees.StopFeeError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("feeadmin.stop_fees"))
    month = current_month()
    rows = [(s, stop_fee(s, month), s.fees[-1] if s.fees else None) for s in stopfees.stops()]
    return render_template("fees/stop_fees.html", rows=rows, month=month, slabs_on=slabs_enabled())


@bp.route("/stops.xlsx")
@require("masters.view")
def stop_fees_export():
    return send_file(stopfees.export_xlsx(), as_attachment=True, download_name="stop-fees.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/stops/import", methods=["POST"])
@require("fees.edit")
def stop_fees_import():
    eff = parse_month(request.form.get("effective_from"))
    f = request.files.get("file")
    if eff is None or not f or not f.filename.lower().endswith(".xlsx"):
        flash(_('Choose the filled .xlsx and the month the fees apply from.'), "danger")
        return redirect(url_for("feeadmin.stop_fees"))
    try:
        result = stopfees.import_xlsx(f.stream, eff, current_user)
    except stopfees.StopFeeError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("feeadmin.stop_fees"))
    if not result["ok"]:
        db.session.rollback()
        return render_template("bulk/import_errors.html", errors=result["errors"]), 422
    db.session.commit()
    flash(ngettext('Stop fee list imported: %(num)s fee changed.', 'Stop fee list imported: %(num)s fees changed.', result['changed']), "success")
    return redirect(url_for("feeadmin.stop_fees"))


@bp.route("/slabs-setting", methods=["POST"])
@require("fees.edit")
def slabs_setting():
    s = db.session.get(AppSetting, "fee_slabs_enabled") or AppSetting(key="fee_slabs_enabled")
    before = s.value
    s.value = "1" if request.form.get("enabled") else "0"
    db.session.add(s)
    audit.record("update", None, f"Distance fee slabs {'enabled' if s.value == '1' else 'disabled'}",
                 entity_type="app_settings", entity_id="fee_slabs_enabled", before={"value": before},
                 after={"value": s.value})
    from ..services.fees import sync_all
    sync_all()
    db.session.commit()
    flash(_('Setting saved.'), "success")
    return redirect(url_for("feeadmin.stop_fees"))


@bp.route("/differs")
@bp.route("/differs.<fmt>")
@require("fees.view")
def differs(fmt=None):
    t = stopfees.differs_report()
    if fmt == "xlsx":
        return send_file(table_xlsx(t), as_attachment=True, download_name="fee-differs.xlsx")
    if fmt == "pdf":
        return send_file(table_pdf(t, current_app.config["SCHOOL_NAME"]), as_attachment=True,
                         download_name="fee-differs.pdf", mimetype="application/pdf")
    from ..models import Student
    from sqlalchemy import select
    names = {s.name: s.id for s in db.session.scalars(select(Student))}
    return render_template("fees/differs.html", t=t, names=names)


@bp.route("/held-credit")
@require("payments.view")
def held_credit():
    return render_template("fees/held_credit.html", cases=heldcredit.cases(), accounts=ledger.asset_accounts())


@bp.route("/held-credit/case/<int:student_id>/<int:session_id>", methods=["POST"])
@require("payments.reverse")
def held_credit_case(student_id, session_id):
    case = heldcredit.find_case(student_id, session_id) or abort(404)
    f = request.form
    action = f.get("action")
    try:
        if action == "apply":
            heldcredit.apply_case(case, current_user, f.get("reason"))
            msg = _("Held credit released and applied to the next dues.")
        elif action == "refund":
            heldcredit.refund_case(case, current_user, f.get("amount") or 0, f.get("account"), f.get("reference"),
                                   f.get("reason"), date.fromisoformat(f["date"]) if f.get("date") else None)
            msg = _("Refund recorded.")
        elif action == "write_off":
            heldcredit.write_off_case(case, current_user, f.get("amount") or 0, f.get("reason"))
            msg = _("Held credit written off (kept as income).")
        else:
            abort(400)
        db.session.commit()
        flash(msg, "success")
    except (PaymentError, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("feeadmin.held_credit"))


@bp.route("/held-credit/payment/<int:payment_id>/reverse", methods=["POST"])
@require("payments.reverse")
def held_credit_reverse(payment_id):
    p = db.session.get(Payment, payment_id) or abort(404)
    try:
        heldcredit.reverse_duplicate(p, current_user, request.form.get("reason"))
        db.session.commit()
        flash(_('Duplicate receipt %(receipt_no)s reversed.', receipt_no=p.receipt_no), "success")
    except PaymentError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("feeadmin.held_credit"))
