"""Masters: sessions, buses, drivers, conductors, routes + stops, fee slabs.
Nothing here is hard-deleted; records are deactivated."""
from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import AcademicSession, Bus, Conductor, Driver, FeeSlab, Route, Stop
from ..money import D
from ..months import month_start
from ..permissions import require
from ..services import audit
from ..services.sessions import carry_forward, create_session, set_current
from ._forms import Field, FormError, parse_form

bp = Blueprint("masters", __name__, url_prefix="/masters")


def _drivers():
    return [("", "- none -")] + [(d.id, d.name) for d in db.session.scalars(
        select(Driver).where(Driver.active.is_(True)).order_by(Driver.name))]


def _conductors():
    return [("", "- none -")] + [(c.id, c.name) for c in db.session.scalars(
        select(Conductor).where(Conductor.active.is_(True)).order_by(Conductor.name))]


def _buses():
    return [("", "- none -")] + [(b.id, b.label) for b in db.session.scalars(
        select(Bus).where(Bus.active.is_(True)).order_by(Bus.name))]


MASTERS = {
    "buses": dict(
        model=Bus, title="Buses", singular="Bus", icon="bi-bus-front", order=Bus.name,
        columns=[("name", "Name"), ("registration_no", "Reg. No"), ("capacity", "Seats"),
                 ("driver.name", "Driver"), ("conductor.name", "Conductor"),
                 ("insurance_expiry", "Insurance"), ("permit_expiry", "Permit"),
                 ("fitness_expiry", "Fitness"), ("puc_expiry", "PUC")],
        expiry_columns={"insurance_expiry", "permit_expiry", "fitness_expiry", "puc_expiry"},
        fields=[Field("name", "Bus name / code", required=True, col=4),
                Field("registration_no", "Registration no", col=4, attrs={"placeholder": "MH14AB1234"}),
                Field("capacity", "Capacity (seats)", "int", col=4),
                Field("driver_id", "Assigned driver", "select", choices=_drivers),
                Field("conductor_id", "Assigned conductor", "select", choices=_conductors),
                Field("insurance_no", "Insurance policy no", col=6), Field("insurance_expiry", "Insurance expiry", "date", col=6),
                Field("permit_no", "Permit no", col=6), Field("permit_expiry", "Permit expiry", "date", col=6),
                Field("fitness_no", "Fitness certificate no", col=6), Field("fitness_expiry", "Fitness expiry", "date", col=6),
                Field("puc_no", "PUC no", col=6), Field("puc_expiry", "PUC expiry", "date", col=6),
                Field("notes", "Notes", "textarea", col=12)]),
    "drivers": dict(
        model=Driver, title="Drivers", singular="Driver", icon="bi-person-badge", order=Driver.name,
        columns=[("name", "Name"), ("phone", "Phone"), ("license_no", "Licence"), ("license_expiry", "Licence expiry")],
        expiry_columns={"license_expiry"},
        fields=[Field("name", "Name", required=True), Field("phone", "Phone", "tel"),
                Field("license_no", "Licence no"), Field("license_expiry", "Licence expiry", "date"),
                Field("notes", "Notes", "textarea", col=12)]),
    "conductors": dict(
        model=Conductor, title="Conductors", singular="Conductor", icon="bi-person-vcard", order=Conductor.name,
        columns=[("name", "Name"), ("phone", "Phone")], expiry_columns=set(),
        fields=[Field("name", "Name", required=True), Field("phone", "Phone", "tel"),
                Field("notes", "Notes", "textarea", col=12)]),
    "routes": dict(
        model=Route, title="Routes", singular="Route", icon="bi-signpost-split", order=Route.name,
        columns=[("name", "Name"), ("bus.label", "Default bus"), ("stop_count", "Stops"),
                 ("reference_fee", "Reference fee")], expiry_columns=set(),
        fields=[Field("name", "Route name", required=True), Field("bus_id", "Default bus", "select", choices=_buses),
                Field("reference_fee", "Reference fee (info only)", "decimal",
                      help="Not used for billing; fees come from slabs or student overrides."),
                Field("notes", "Notes", "textarea", col=12)]),
}


def _get(obj, path):
    for part in path.split("."):
        if obj is None:
            return None
        if part == "stop_count":
            return len([s for s in obj.stops if s.active])
        obj = getattr(obj, part, None)
    return obj


def _cfg(kind):
    cfg = MASTERS.get(kind)
    if cfg is None:
        abort(404)
    return cfg


@bp.route("/<kind>")
@require("masters.view")
def master_list(kind):
    cfg = _cfg(kind)
    show = request.args.get("show", "active")
    q = select(cfg["model"]).order_by(cfg["order"])
    if show != "all":
        q = q.where(cfg["model"].active.is_(True))
    rows = db.session.scalars(q).all()
    return render_template("masters/list.html", kind=kind, cfg=cfg, rows=rows, get=_get, show=show)


@bp.route("/<kind>/new", methods=["GET", "POST"])
@bp.route("/<kind>/<int:item_id>/edit", methods=["GET", "POST"])
@require("masters.edit")
def master_edit(kind, item_id=None):
    cfg = _cfg(kind)
    model = cfg["model"]
    item = db.session.get(model, item_id) if item_id else None
    if item_id and item is None:
        abort(404)
    values = {f.name: getattr(item, f.name) for f in cfg["fields"]} if item else {}
    if request.method == "POST":
        try:
            values = parse_form(cfg["fields"], request.form)
            before = audit.snapshot(item) if item else None
            if item is None:
                item = model()
                db.session.add(item)
            for k, v in values.items():
                setattr(item, k, v)
            db.session.flush()
            audit.record("update" if before else "create", item, f"{cfg['singular']} {getattr(item, 'name', '')} saved",
                         before=before)
            db.session.commit()
            flash(f"{cfg['singular']} saved.", "success")
            if kind == "routes":
                return redirect(url_for("masters.route_stops", route_id=item.id))
            return redirect(url_for("masters.master_list", kind=kind))
        except FormError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            values = {k: request.form.get(k) for k in request.form}
        except IntegrityError:
            db.session.rollback()
            flash("That name / number is already in use.", "danger")
            values = {k: request.form.get(k) for k in request.form}
    return render_template("masters/form.html", kind=kind, cfg=cfg, item=item, values=values)


@bp.route("/<kind>/<int:item_id>/toggle", methods=["POST"])
@require("masters.edit")
def master_toggle(kind, item_id):
    cfg = _cfg(kind)
    item = db.session.get(cfg["model"], item_id) or abort(404)
    item.active = not item.active
    audit.record("update", item, f"{cfg['singular']} {'re-activated' if item.active else 'deactivated'}",
                 after={"active": item.active})
    db.session.commit()
    flash(f"{cfg['singular']} {'activated' if item.active else 'deactivated'}.", "info")
    return redirect(url_for("masters.master_list", kind=kind))


# ---------------------------------------------------------------- stops

@bp.route("/routes/<int:route_id>/stops", methods=["GET", "POST"])
@require("masters.view")
def route_stops(route_id):
    route = db.session.get(Route, route_id) or abort(404)
    if request.method == "POST":
        if not require_edit():
            abort(403)
        name = request.form.get("name", "").strip()
        try:
            km = D(request.form.get("distance_km")) if request.form.get("distance_km") else None
            seq = int(request.form.get("sequence") or (len(route.stops) + 1))
        except ValueError:
            flash("Distance and order must be numbers.", "danger")
            return redirect(url_for("masters.route_stops", route_id=route.id))
        stop_id = request.form.get("stop_id")
        if not name:
            flash("Stop name is required.", "danger")
        else:
            stop = db.session.get(Stop, int(stop_id)) if stop_id else None
            before = audit.snapshot(stop) if stop else None
            if stop is None:
                stop = Stop(route_id=route.id)
                db.session.add(stop)
            stop.name, stop.distance_km, stop.sequence = name, km, seq
            try:
                db.session.flush()
                audit.record("update" if before else "create", stop, f"Stop {name} on route {route.name}", before=before)
                db.session.commit()
                flash("Stop saved.", "success")
            except IntegrityError:
                db.session.rollback()
                flash("A stop with that name already exists on this route.", "danger")
        return redirect(url_for("masters.route_stops", route_id=route.id))
    return render_template("masters/stops.html", route=route)


@bp.route("/stops/<int:stop_id>/toggle", methods=["POST"])
@require("masters.edit")
def stop_toggle(stop_id):
    stop = db.session.get(Stop, stop_id) or abort(404)
    stop.active = not stop.active
    audit.record("update", stop, f"Stop {stop.name} {'activated' if stop.active else 'deactivated'}",
                 after={"active": stop.active})
    db.session.commit()
    return redirect(url_for("masters.route_stops", route_id=stop.route_id))


def require_edit():
    from ..permissions import can
    return can(current_user, "masters.edit")


# ---------------------------------------------------------------- fee slabs

SLAB_FIELDS = [Field("min_km", "From km (inclusive)", "decimal", required=True, col=3),
               Field("max_km", "To km (exclusive, blank = no limit)", "decimal", col=3),
               Field("monthly_fee", "Monthly fee", "decimal", required=True, col=3),
               Field("effective_from", "Effective from (month)", "date", required=True, col=3,
                     help="Applies to months on/after this date. A newer slab version wins."),
               Field("notes", "Notes", col=12)]


@bp.route("/fee-slabs", methods=["GET", "POST"])
@require("masters.view")
def fee_slabs():
    if request.method == "POST":
        from ..permissions import can
        if not can(current_user, "fees.edit"):
            abort(403)
        try:
            values = parse_form(SLAB_FIELDS, request.form)
            if values["max_km"] is not None and values["max_km"] <= values["min_km"]:
                raise FormError("'To km' must be greater than 'From km'")
            values["effective_from"] = month_start(values["effective_from"])
            slab = FeeSlab(**values, created_by_id=current_user.id)
            db.session.add(slab)
            db.session.flush()
            audit.record("create", slab, f"Fee slab {slab.min_km}-{slab.max_km or '∞'} km = {slab.monthly_fee}")
            from ..services.fees import sync_all
            sync_all()
            db.session.commit()
            flash("Fee slab added. Open charges were re-priced where it applies.", "success")
        except FormError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("masters.fee_slabs"))
    slabs = db.session.scalars(select(FeeSlab).order_by(FeeSlab.effective_from.desc(), FeeSlab.min_km)).all()
    return render_template("masters/fee_slabs.html", slabs=slabs, fields=SLAB_FIELDS)


@bp.route("/fee-slabs/<int:slab_id>/toggle", methods=["POST"])
@require("fees.edit")
def fee_slab_toggle(slab_id):
    slab = db.session.get(FeeSlab, slab_id) or abort(404)
    slab.active = not slab.active
    audit.record("update", slab, f"Fee slab #{slab.id} {'activated' if slab.active else 'retired'}",
                 after={"active": slab.active})
    from ..services.fees import sync_all
    sync_all()
    db.session.commit()
    return redirect(url_for("masters.fee_slabs"))


# ---------------------------------------------------------------- sessions

@bp.route("/sessions", methods=["GET", "POST"])
@require("masters.view")
def sessions():
    if request.method == "POST":
        from ..permissions import can
        if not can(current_user, "sessions.manage"):
            abort(403)
        action = request.form.get("action")
        if action == "create":
            try:
                year = int(request.form.get("start_year", ""))
                create_session(year, make_current=bool(request.form.get("make_current")), actor=current_user)
                db.session.commit()
                flash("Session created.", "success")
            except ValueError:
                flash("Enter the starting year, e.g. 2027.", "danger")
        elif action == "current":
            sess = db.session.get(AcademicSession, int(request.form["session_id"])) or abort(404)
            set_current(sess, current_user)
            db.session.commit()
            flash(f"{sess.label} is now the current session.", "success")
        elif action == "carry":
            sess = db.session.get(AcademicSession, int(request.form["session_id"])) or abort(404)
            if request.form.get("confirm") != sess.label:
                flash(f"Type {sess.label} to confirm closing the session.", "danger")
            else:
                try:
                    new, stats = carry_forward(sess, current_user)
                    db.session.commit()
                    flash(f"{sess.label} closed. {stats['carried_students']} balances carried to {new.label} "
                          f"(total Rs {stats['carried_total']}).", "success")
                except ValueError as exc:
                    db.session.rollback()
                    flash(str(exc), "danger")
        return redirect(url_for("masters.sessions"))
    rows = db.session.scalars(select(AcademicSession).order_by(AcademicSession.start_year.desc())).all()
    return render_template("masters/sessions.html", rows=rows)
