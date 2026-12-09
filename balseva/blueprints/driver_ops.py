"""Driver portal: fuel fills (bill + odometer photo, OCR, review) and maintenance bills.
Everything is scoped to the driver's buses and to entries the driver submitted."""
from ..i18n import _
import uuid

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import Bus, Expense, FuelEntry, StoredFile
from ..permissions import require
from ..services import expenses as exp
from ..services import fuel
from ..services.scope import driver_bus_ids
from ..services.uploads import UploadError, store_upload
from .files import send_stored

bp = Blueprint("driver_ops", __name__, url_prefix="/driver")


def _my_buses():
    return db.session.scalars(select(Bus).where(Bus.id.in_(driver_bus_ids(current_user) or [-1]))
                              .order_by(Bus.name)).all()


def _bus_from_form():
    buses = _my_buses()
    bid = request.form.get("bus_id", type=int) or (buses[0].id if len(buses) == 1 else None)
    bus = next((b for b in buses if b.id == bid), None)
    if bus is None:
        abort(403)
    return bus


def _own_fuel(entry_id) -> FuelEntry:
    e = db.session.get(FuelEntry, entry_id) or abort(404)
    if e.submitted_by_id != current_user.id or e.bus_id not in driver_bus_ids(current_user):
        abort(403)
    return e


@bp.route("/fuel")
@require("driver.portal")
def fuel_list():
    rows = db.session.scalars(select(FuelEntry).where(FuelEntry.submitted_by_id == current_user.id)
                              .order_by(FuelEntry.created_at.desc()).limit(100)).all()
    return render_template("driver/fuel_list.html", rows=rows)


@bp.route("/fuel/new", methods=["GET", "POST"])
@require("driver.portal")
def fuel_new():
    buses = _my_buses()
    if request.method == "POST":
        bus = _bus_from_form()
        try:
            entry = fuel.start_submission(current_user, bus, request.files.get("bill_photo"),
                                          request.files.get("odometer_photo"),
                                          client_key=request.form.get("idempotency_key") or None)
            db.session.commit()
            return redirect(url_for("driver_ops.fuel_review", entry_id=entry.id))
        except (fuel.FuelError, UploadError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    return render_template("driver/fuel_new.html", buses=buses, key=uuid.uuid4().hex)


@bp.route("/fuel/<int:entry_id>", methods=["GET", "POST"])
@require("driver.portal")
def fuel_review(entry_id):
    entry = _own_fuel(entry_id)
    if request.method == "POST":
        try:
            fuel.submit(entry, current_user, request.form)
            db.session.commit()
            flash(_('Fuel entry sent for office approval.'), "success")
            return redirect(url_for("driver_ops.fuel_list"))
        except fuel.FuelError as exc:
            db.session.rollback()
            entry = _own_fuel(entry_id)
            flash(str(exc), "danger")
    return render_template("driver/fuel_review.html", e=entry, ocr=fuel.ocr_fields(entry), fuel_types=fuel.FUEL_TYPES,
                           warn=fuel.warnings(entry) if entry.fill_date else {})


@bp.route("/expenses")
@require("driver.portal")
def expense_list():
    rows = db.session.scalars(select(Expense).where(Expense.submitted_by_id == current_user.id,
                                                    Expense.source == "driver")
                              .order_by(Expense.created_at.desc()).limit(100)).all()
    return render_template("driver/expense_list.html", rows=rows)


@bp.route("/expenses/new", methods=["GET", "POST"])
@require("driver.portal")
def expense_new():
    cats = [c for c in exp.categories() if not c.is_fuel]
    if request.method == "POST":
        bus = _bus_from_form()
        try:
            upload = request.files.get("bill_photo")
            key = request.form.get("idempotency_key") or None
            if key and db.session.scalar(select(Expense).where(Expense.client_key == key)):
                flash(_('This bill was already sent.'), "info")
                return redirect(url_for("driver_ops.expense_list"))
            sf = store_upload(upload, "expense_bill", allow_pdf=True, user=current_user) if upload and upload.filename else None
            exp.submit_by_driver(current_user, bus, request.form, sf, client_key=key)
            db.session.commit()
            flash(_('Bill sent for office approval.'), "success")
            return redirect(url_for("driver_ops.expense_list"))
        except (exp.ExpenseError, UploadError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    return render_template("driver/expense_new.html", buses=_my_buses(), cats=cats, form=request.form,
                           key=uuid.uuid4().hex)


@bp.route("/files/<int:file_id>")
@require("driver.portal")
def file(file_id):
    sf = db.session.get(StoredFile, file_id) or abort(404)
    if sf.uploaded_by_id != current_user.id or sf.kind == "vehicle_doc":
        abort(403)
    return send_stored(sf)


@bp.route("/odometer", methods=["GET", "POST"])
@require("driver.portal")
def odometer_new():
    """Start / end of day odometer reading: a photo and the number."""
    from datetime import date

    from ..services import odometer
    buses = _my_buses()
    kind = request.values.get("kind") if request.values.get("kind") in odometer.KINDS else "start"
    if request.method == "POST":
        bus = _bus_from_form()
        try:
            try:
                day = date.fromisoformat(request.form.get("day") or "")
            except ValueError:
                day = None
            odometer.record(current_user, bus, kind, request.form.get("km"), request.files.get("photo"), day,
                            client_key=request.form.get("idempotency_key") or None)
            db.session.commit()
            flash(_('Start of day reading saved.') if kind == "start" else _('End of day reading saved.'), "success")
            return redirect(url_for("driver.home"))
        except (odometer.OdometerError, UploadError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    bus_id = request.args.get("bus", type=int)
    today_rows = odometer.today_for_driver([b.id for b in buses])
    if request.method == "GET" and bus_id and today_rows.get(bus_id, {}).get(kind) is not None:
        row = today_rows[bus_id][kind]  # already saved today: fix it (or see why not) instead of sending it again
        if odometer.can_driver_change(row, current_user):
            return redirect(url_for("driver_ops.odometer_edit", reading_id=row.id))
    return render_template("driver/odometer_new.html", buses=buses, kind=kind, bus_id=bus_id, key=uuid.uuid4().hex,
                           done=today_rows)


def _my_reading(reading_id):
    """A reading on one of this driver's buses (404 otherwise). Whether they may change it is the service's rule."""
    from ..models import OdometerReading
    row = db.session.get(OdometerReading, reading_id)
    if row is None or row.bus_id not in set(driver_bus_ids(current_user)):
        abort(404)
    return row


@bp.route("/odometer/<int:reading_id>/edit", methods=["GET", "POST"])
@require("driver.portal")
def odometer_edit(reading_id):
    """Fix today's reading: a new number and/or a new photo. Same day only (India time), own readings only."""
    from ..services import odometer
    row = _my_reading(reading_id)
    refusal = odometer.driver_refusal(row, current_user)
    if refusal:
        flash(refusal, "warning")
        return redirect(url_for("driver.home"))
    if request.method == "POST":
        try:
            odometer.driver_edit(current_user, row, request.form.get("km"), request.files.get("photo"))
            db.session.commit()
            flash(_('Start of day reading updated.') if row.kind == "start" else _('End of day reading updated.'),
                  "success")
            return redirect(url_for("driver.home"))
        except (odometer.OdometerError, UploadError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    return render_template("driver/odometer_edit.html", row=row)


@bp.route("/odometer/<int:reading_id>/delete", methods=["POST"])
@require("driver.portal")
def odometer_delete(reading_id):
    from ..services import odometer
    row = _my_reading(reading_id)
    kind = row.kind
    try:
        odometer.driver_delete(current_user, row)
        db.session.commit()
        flash(_('Start of day reading deleted. You can enter it again.') if kind == "start"
              else _('End of day reading deleted. You can enter it again.'), "success")
    except odometer.OdometerError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("driver.home"))
