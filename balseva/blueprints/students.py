"""Students: list, add/edit, ledger, billing settings (join/fee-till/pauses/left), fee terms."""
from __future__ import annotations

from ..i18n import _, _l
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..i18n import trip_label
from ..models import TRIP_TYPES, Bus, Payment, Route, Stop, Student, StudentEnrolment, StudentPause
from ..months import parse_month
from ..permissions import require
from ..services import audit
from ..services.fees import (balances_for, current_session, enrolment_for, ledger, set_fee_terms, student_balance,
                             sync_student)
from ._forms import Field, FormError, parse_form

bp = Blueprint("students", __name__, url_prefix="/students")


def _bus_choices():
    return [("", _("- none -"))] + [(b.id, b.label) for b in db.session.scalars(
        select(Bus).where(Bus.active.is_(True)).order_by(Bus.name))]


def _route_choices():
    return [("", _("- none -"))] + [(r.id, r.name) for r in db.session.scalars(
        select(Route).where(Route.active.is_(True)).order_by(Route.name))]


def _stop_choices():
    return [("", _("- none -"))] + [(s.id, f"{s.route.name} / {s.name}" + (f" ({s.distance_km} km)" if s.distance_km else ""))
                                 for s in db.session.scalars(select(Stop).where(Stop.active.is_(True))
                                                             .join(Route).order_by(Route.name, Stop.sequence))]


STUDENT_FIELDS = [
    Field("name", _l('Student name'), required=True, col=6),
    Field("admission_no", _l('Admission no'), col=3),
    Field("class_name", _l('Class'), col=3, attrs={"placeholder": _l("e.g. 5")}),
    Field("division", _l('Division'), col=3, attrs={"placeholder": _l("e.g. A")}),
    Field("parent_name", _l('Parent name'), col=5),
    Field("parent_phone", _l('Parent phone'), "tel", col=4),
    Field("bus_id", _l('Bus'), "select", choices=_bus_choices, col=4),
    Field("route_id", _l('Route'), "select", choices=_route_choices, col=4),
    Field("trip_type", _l('Trip type'), "select", required=True, choices=lambda: [(t, trip_label(t)) for t in TRIP_TYPES], col=4),
    Field("pickup_stop_id", _l('Pickup stop'), "select", choices=_stop_choices, col=4),
    Field("drop_stop_id", _l('Drop stop'), "select", choices=_stop_choices, col=4),
    Field("distance_km", _l('Distance (km)'), "decimal", col=4,
          help=_l('Used for the slab fee. Blank = pickup stop distance.')),
    Field("notes", _l('Notes'), "textarea", col=12),
]


@bp.route("/")
@require("students.view")
def index():
    q = request.args.get("q", "").strip()
    bus_id = request.args.get("bus", type=int)
    status = request.args.get("status", "active")
    stmt = select(Student).options(selectinload(Student.bus), selectinload(Student.route),
                                   selectinload(Student.enrolments), selectinload(Student.fee_rates))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Student.name.ilike(like), Student.admission_no.ilike(like),
                              Student.parent_phone.ilike(like), Student.parent_name.ilike(like)))
    if bus_id:
        stmt = stmt.where(Student.bus_id == bus_id)
    if status in ("active", "left"):
        stmt = stmt.where(Student.status == status)
    students = db.session.scalars(stmt.order_by(Student.name)).all()
    balances = balances_for(students)
    buses = db.session.scalars(select(Bus).order_by(Bus.name)).all()
    template = "students/_rows.html" if request.headers.get("HX-Request") else "students/index.html"
    return render_template(template, students=students, balances=balances, buses=buses, q=q, bus_id=bus_id,
                           status=status)


def _sync_current_enrolment(student: Student, join_month: date | None = None):
    sess = current_session()
    if sess is None:
        return None
    enr = enrolment_for(student, sess)
    if enr is None:
        enr = StudentEnrolment(student=student, session=sess, join_month=join_month or sess.start_date,
                               status=student.status)
        db.session.add(enr)
    enr.bus_id, enr.route_id = student.bus_id, student.route_id
    return enr


@bp.route("/new", methods=["GET", "POST"])
@bp.route("/<int:student_id>/edit", methods=["GET", "POST"])
@require("students.edit")
def edit(student_id=None):
    student = db.session.get(Student, student_id) if student_id else None
    if student_id and student is None:
        abort(404)
    sess = current_session()
    values = {f.name: getattr(student, f.name) for f in STUDENT_FIELDS} if student else {"trip_type": TRIP_TYPES[0]}
    if request.method == "POST":
        try:
            values = parse_form(STUDENT_FIELDS, request.form)
            if not values.get("admission_no"):
                values["admission_no"] = None
            before = audit.snapshot(student) if student else None
            is_new = student is None
            if is_new:
                student = Student(status="active")
                db.session.add(student)
            for k, v in values.items():
                setattr(student, k, v)
            db.session.flush()
            join = parse_month(request.form.get("join_month")) if is_new else None
            _sync_current_enrolment(student, join)
            if is_new and request.form.get("monthly_fee"):
                set_fee_terms(student, (join or (sess.start_date if sess else date.today())),
                              request.form.get("monthly_fee"), 0, "Fee at admission", current_user)
            audit.record("update" if before else "create", student, f"Student #{student.id} saved", before=before)
            sync_student(student)
            db.session.commit()
            flash(_('Student saved.'), "success")
            return redirect(url_for("students.detail", student_id=student.id))
        except FormError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            values = {k: request.form.get(k) for k in request.form}
        except IntegrityError:
            db.session.rollback()
            flash(_('That admission number is already used by another student.'), "danger")
            values = {k: request.form.get(k) for k in request.form}
    return render_template("students/form.html", student=student, fields=STUDENT_FIELDS, values=values,
                           session=sess)


@bp.route("/<int:student_id>")
@require("students.view")
def detail(student_id):
    student = db.session.get(Student, student_id) or abort(404)
    rows = ledger(student)
    balance = student_balance(student)
    payments = db.session.scalars(select(Payment).where(Payment.student_id == student.id)
                                  .order_by(Payment.paid_on.desc(), Payment.id.desc())).all()
    sess = current_session()
    enrolment = enrolment_for(student, sess) if sess else None
    from ..models import WhatsAppMessage
    from ..services import whatsapp as wa
    phone = wa.e164(student.parent_phone)
    wa_ctx = {"phone": phone, "opted_out": wa.is_opted_out(phone) if phone else False,
              "configured": wa.config() is not None,
              "manual": wa.manual_link(phone, wa.render("fee_reminder", wa.variables("fee_reminder", student)))
              if phone and balance.net_due > 0 else (f"https://wa.me/{phone.lstrip('+')}" if phone else None),
              "messages": db.session.scalars(select(WhatsAppMessage).where(WhatsAppMessage.student_id == student.id)
                                             .order_by(WhatsAppMessage.id.desc()).limit(10)).all()}
    return render_template("students/detail.html", student=student, rows=rows, balance=balance,
                           payments=payments, enrolment=enrolment, session=sess, wa=wa_ctx)


@bp.route("/<int:student_id>/billing", methods=["POST"])
@require("students.edit")
def billing(student_id):
    """Join month, fee-till month, paused months, left/rejoin for the current session."""
    student = db.session.get(Student, student_id) or abort(404)
    sess = current_session()
    enr = enrolment_for(student, sess) or _sync_current_enrolment(student)
    db.session.flush()
    before = {"join": enr.join_month, "end": enr.end_month, "status": enr.status, "left": enr.left_month,
              "paused": [m.isoformat() for m in enr.paused_months]}
    months = set(sess.months)
    join = parse_month(request.form.get("join_month"))
    end = parse_month(request.form.get("end_month")) if request.form.get("end_month") else None
    if join not in months or (end is not None and (end not in months or end < join)):
        flash(_('Choose valid joining / fee-till months for this session.'), "danger")
        return redirect(url_for("students.detail", student_id=student.id))
    enr.join_month, enr.end_month = join, end
    paused = {parse_month(v) for v in request.form.getlist("paused")} & months
    for p in list(enr.pauses):
        if p.month not in paused:
            enr.pauses.remove(p)
    have = {p.month for p in enr.pauses}
    for m in sorted(paused - have):
        enr.pauses.append(StudentPause(month=m))
    status = request.form.get("status", "active")
    if status == "left":
        left = parse_month(request.form.get("left_month"))
        if left not in months:
            flash(_('Choose the last month the student used the bus (left month).'), "danger")
            return redirect(url_for("students.detail", student_id=student.id))
        enr.status, enr.left_month, enr.left_month_inferred = "left", left, False
        student.status = "left"
    else:
        enr.status, enr.left_month = "active", None
        student.status = "active"
    db.session.flush()
    sync_student(student)
    audit.record("update", enr, f"Billing settings for student #{student.id} ({sess.label})", before=before,
                 after={"join": enr.join_month, "end": enr.end_month, "status": enr.status, "left": enr.left_month,
                        "paused": [m.isoformat() for m in enr.paused_months]})
    db.session.commit()
    flash(_('Billing settings saved; charges updated.'), "success")
    return redirect(url_for("students.detail", student_id=student.id))


@bp.route("/<int:student_id>/fee-terms", methods=["POST"])
@require("fees.edit")
def fee_terms(student_id):
    student = db.session.get(Student, student_id) or abort(404)
    eff = parse_month(request.form.get("effective_from"))
    if eff is None:
        flash(_('Choose the month the new terms start.'), "danger")
        return redirect(url_for("students.detail", student_id=student.id))
    try:
        set_fee_terms(student, eff, request.form.get("monthly_fee") or None, request.form.get("monthly_discount") or 0,
                      request.form.get("reason", "").strip() or None, current_user)
        db.session.commit()
        flash(_('Fee terms saved; charges from that month were re-priced.'), "success")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("students.detail", student_id=student.id))
