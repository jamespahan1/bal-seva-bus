"""Admin: fuel approvals and the mileage report."""
from ..i18n import _, ldate, lmonth
from datetime import date, timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import Bus, FuelEntry
from ..money import ZERO
from ..permissions import require
from ..services import fuel, ledger
from ..services.accounts import Table, table_pdf, table_xlsx
from ..services.fees import today
from ..services.sessions import viewed_session as current_session

bp = Blueprint("fuel", __name__, url_prefix="/fuel")


@bp.route("/")
@require("fuel.view")
def index():
    status = request.args.get("status", "pending")
    from ..services.sessions import viewed_session
    s0, s1 = ledger.session_range(viewed_session())
    q = select(FuelEntry).where(FuelEntry.status != "draft").order_by(FuelEntry.created_at.desc())
    if status != "pending":  # fills of the session picked in the top bar; pending ones always show
        q = q.where(FuelEntry.fill_date >= s0, FuelEntry.fill_date <= s1)
    if status in ("pending", "approved", "rejected"):
        q = q.where(FuelEntry.status == status)
    rows = db.session.scalars(q.limit(300)).all()
    warns = {e.id: fuel.warnings(e) for e in rows if e.status == "pending"}
    return render_template("fuel/index.html", rows=rows, status=status, warns=warns)


@bp.route("/<int:entry_id>", methods=["GET", "POST"])
@require("fuel.view")
def detail(entry_id):
    e = db.session.get(FuelEntry, entry_id) or abort(404)
    if e.status == "draft":
        abort(404)
    if request.method == "POST":
        from ..permissions import can
        if not can(current_user, "fuel.approve"):
            abort(403)
        try:
            if request.form.get("action") == "reject":
                fuel.reject(e, current_user, request.form.get("reason", ""))
                flash(_('Fuel entry #%(id)s rejected.', id=e.id), "info")
            else:
                code = request.form.get("paid_from", "cash")
                if code not in ledger.ASSET_CODES:
                    raise fuel.FuelError(_('Choose the account it was paid from'))
                fuel.approve(e, current_user, request.form, ledger.account(code))
                flash(_('Fuel entry #%(id)s approved and posted as an expense.', id=e.id), "success")
            db.session.commit()
            return redirect(url_for("fuel.index"))
        except fuel.FuelError as exc:
            db.session.rollback()
            e = db.session.get(FuelEntry, entry_id)
            flash(str(exc), "danger")
    return render_template("fuel/detail.html", e=e, ocr=fuel.ocr_fields(e), warn=fuel.warnings(e),
                           fuel_types=fuel.FUEL_TYPES, accounts=ledger.asset_accounts())


def _period():
    sess = current_session()
    s0, s1 = ledger.session_range(sess)
    try:
        start = date.fromisoformat(request.args["from"]) if request.args.get("from") else s0
        end = date.fromisoformat(request.args["to"]) if request.args.get("to") else min(s1, today())
    except ValueError:
        start, end = s0, min(s1, today())
    return start, end


def _mileage(start, end):
    bus_id = request.args.get("bus", type=int)
    buses = db.session.scalars(select(Bus).where(Bus.active.is_(True)).order_by(Bus.name)).all()
    chosen = [b for b in buses if not bus_id or b.id == bus_id]
    return buses, bus_id, [fuel.bus_mileage(b, start, end) for b in chosen]


@bp.route("/mileage")
@require("fuel.view")
def mileage():
    start, end = _period()
    buses, bus_id, reports = _mileage(start, end)
    return render_template("fuel/mileage.html", buses=buses, bus_id=bus_id, reports=reports, start=start, end=end)


@bp.route("/mileage.<fmt>")
@require("reports.export")
def mileage_export(fmt):
    start, end = _period()
    _a, _b, reports = _mileage(start, end)
    t = Table(_("Fuel and mileage %(start)s - %(end)s", start=ldate(start), end=ldate(end)),
              [_("Bus"), _("Date"), _("Odometer km"), _("Distance km"), _("Litres"), _("Amount"), _("Full tank"),
               _("Full-to-full km"), _("Full-to-full litres"), _("km/litre"), _("Cost per km"), _("Note")], numeric={5, 10})
    for r in reports:
        for row in r.rows:
            e = row.entry
            t.rows.append([r.bus.name, e.fill_date, e.odometer_km, row.distance, e.litres, e.amount or ZERO,
                           {True: _("Yes"), False: _("No"), None: _("Unknown")}[e.full_tank], row.segment_km,
                           row.segment_litres, row.mileage, row.cost_per_km, row.note])
    t.rows.append([])
    t.rows.append([_("Monthly"), _("Month"), _("Fills"), _("Distance km"), _("Litres"), _("Spend"), "", "", "", _("km/litre"),
                   _("Cost per km"), ""])
    for r in reports:
        for m in r.months:
            t.rows.append([r.bus.name, lmonth(m.month, short=True), m.fills, m.km, m.litres, m.spend, "", "", "",
                           m.kmpl, m.cost_per_km, ""])
    t.notes.append(_("Mileage is full tank to full tank: all litres filled after the previous full tank up to this one, "
                     "divided into the km between the two full-tank readings."))
    if fmt == "xlsx":
        return send_file(table_xlsx(t), as_attachment=True, download_name="fuel-mileage.xlsx")
    if fmt == "pdf":
        return send_file(table_pdf(t, current_app.config["SCHOOL_NAME"]), as_attachment=True,
                         download_name="fuel-mileage.pdf", mimetype="application/pdf")
    abort(404)


@bp.route("/odometer")
@require("fuel.view")
def odometer():
    """Daily odometer readings (item 22): per bus, the month's km in a summary and the latest day (item 23), then
    the month's history on demand: every day from the first reading (days with no reading at all included, so gaps
    show), each reading with View photo and Correct, and Add reading for the office. ?show=all opens the history,
    ?show=problems opens it at the days that need a look (the toggle works in the browser; these are for links and
    pages without JavaScript)."""
    from ..months import parse_month
    from ..services import odometer as odo
    from ..services.sessions import default_month
    sess = current_session()
    month = parse_month(request.args.get("month")) or (today().replace(day=1) if sess.is_current
                                                       else default_month(sess))
    this_month = odo.today().replace(day=1)
    if month > this_month:
        month = this_month
    bus_id = request.args.get("bus", type=int)
    show = request.args.get("show") if request.args.get("show") in ("all", "problems") else ""
    buses = db.session.scalars(select(Bus).where(Bus.active.is_(True)).order_by(Bus.name)).all()
    report = [odo.month_of(b, month) for b in buses if not bus_id or b.id == bus_id]
    prev_month = (month - timedelta(days=1)).replace(day=1)
    next_month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    return render_template("fuel/odometer.html", report=report, buses=buses, bus_id=bus_id, month=month,
                           prev_month=prev_month, next_month=next_month if next_month <= this_month else None,
                           this_month=this_month, show=show, odo_today=odo.today(),
                           is_problem=odo.is_problem)


def _odo_back(day, bus_id):
    """Back to the month of the changed day, scrolled to its row."""
    return url_for("fuel.odometer", month=day.isoformat()[:7], bus=request.form.get("bus") or None,
                   show=request.form.get("show") or None) + f"#odo-{bus_id}-{day.isoformat()}"


def _odo_reply(ok: bool, message: str, url: str):
    """The dialogs post with fetch and want JSON (an error stays in the dialog); without JS it is a redirect."""
    wants_json = request.accept_mimetypes.best == "application/json"
    if ok:
        flash(message, "success")
    if wants_json:
        return {"ok": ok, "error": None if ok else message, "url": url}, (200 if ok else 422)
    if not ok:
        flash(message, "danger")
    return redirect(url)


@bp.route("/odometer/<int:reading_id>", methods=["POST"])
@require("fuel.approve")
def odometer_correct(reading_id):
    from ..models import OdometerReading
    from ..services import odometer as odo
    row = db.session.get(OdometerReading, reading_id) or abort(404)
    url = _odo_back(row.day, row.bus_id)
    try:
        odo.correct(row, request.form.get("km"), request.form.get("reason"), current_user)
        db.session.commit()
        return _odo_reply(True, _('Reading corrected.'), url)
    except odo.OdometerError as exc:
        db.session.rollback()
        return _odo_reply(False, str(exc), url)


@bp.route("/odometer/add", methods=["POST"])
@require("fuel.approve")
def odometer_add():
    """The office adds a reading the driver did not send (item 22)."""
    from ..services import odometer as odo
    from ..services.uploads import UploadError
    bus = db.session.get(Bus, request.form.get("bus_id", type=int) or 0) or abort(404)
    day = request.form.get("day") or ""
    try:
        when = date.fromisoformat(day)
    except ValueError:
        when = today()
    url = _odo_back(when, bus.id)
    try:
        odo.office_add(current_user, bus, day, request.form.get("kind"), request.form.get("km"),
                       request.form.get("reason"), request.files.get("photo"))
        db.session.commit()
        return _odo_reply(True, _('Reading added.'), url)
    except (odo.OdometerError, UploadError) as exc:
        db.session.rollback()
        return _odo_reply(False, str(exc), url)
