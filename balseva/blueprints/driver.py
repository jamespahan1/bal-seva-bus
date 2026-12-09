"""Driver portal (phone-first). Every query is scoped to the driver's assigned buses."""
from ..i18n import _
import uuid
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Bus, PaymentSubmission, Student
from ..services.ledger import selectable_modes
from ..money import ZERO, D
from ..permissions import require
from ..services.fees import balances_for, student_balance, today
from ..services.payments import PaymentError, submit_collection
from ..services.scope import driver_bus_ids, driver_can_see_student, driver_students_query, driver_submissions_query

bp = Blueprint("driver", __name__, url_prefix="/driver")


def _my_students():
    stmt = driver_students_query(current_user).where(Student.status == "active").options(
        selectinload(Student.pickup_stop), selectinload(Student.enrolments), selectinload(Student.fee_rates))
    students = db.session.scalars(stmt).all()
    students.sort(key=lambda s: ((s.pickup_stop.sequence if s.pickup_stop else 999), s.name))
    return students


@bp.route("/")
@require("driver.portal")
def home():
    buses = db.session.scalars(select(Bus).where(Bus.id.in_(driver_bus_ids(current_user) or [-1]))).all()
    students = _my_students()
    balances = balances_for(students)
    pending_total = sum((b.net_due for b in balances.values()), ZERO)
    subs = db.session.scalars(driver_submissions_query(current_user).order_by(
        PaymentSubmission.created_at.desc()).limit(5)).all()
    # What this driver collected this month (sent to the office, not rejected): the meter on the home card.
    first = today().replace(day=1)
    collected = sum((x.amount for x in db.session.scalars(driver_submissions_query(current_user).where(
        PaymentSubmission.paid_on >= first, PaymentSubmission.status != "rejected"))), ZERO)
    from ..services import odometer
    odo = odometer.today_for_driver([b.id for b in buses])
    odo_editable = {r.id for slots in odo.values() for r in slots.values() if odometer.can_driver_change(r, current_user)}
    return render_template("driver/home.html", buses=buses, students=students, balances=balances, odo=odo,
                           odo_editable=odo_editable,
                           pending_total=pending_total, subs=subs, collected=collected,
                           dues_count=sum(1 for b in balances.values() if b.net_due > 0))


@bp.route("/students")
@require("driver.portal")
def students():
    students = _my_students()
    balances = balances_for(students)
    only_due = request.args.get("due") == "1"
    if only_due:
        students = [s for s in students if balances[s.id].net_due > 0]
    return render_template("driver/students.html", students=students, balances=balances, only_due=only_due)


@bp.route("/collect", methods=["GET", "POST"])
@require("driver.portal")
def collect():
    student = None
    sid = request.values.get("student_id", type=int)
    if sid:
        student = db.session.get(Student, sid)
        if not driver_can_see_student(current_user, student):
            abort(403)
    if request.method == "POST":
        try:
            paid_on = date.fromisoformat(request.form["paid_on"]) if request.form.get("paid_on") else today()
            sub = submit_collection(current_user, student, D(request.form.get("amount") or 0),
                                    request.form.get("mode", ""), paid_on=paid_on,
                                    reference=request.form.get("reference"), notes=request.form.get("notes") or None,
                                    idempotency_key=request.form.get("idempotency_key") or None)
            db.session.commit()
            flash(_('Sent for office approval (#%(id)s). It becomes official once verified.', id=sub.id), "success")
            return redirect(url_for("driver.submissions"))
        except (PaymentError, ValueError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    balance = student_balance(student) if student else None
    month_fee = None
    if student:
        from ..services.fees import current_month, rate_for
        r = rate_for(student, current_month())
        month_fee = r.net if r else None
    buses = db.session.scalars(select(Bus).where(Bus.id.in_(driver_bus_ids(current_user) or [-1]))).all()
    return render_template("driver/collect.html", student=student, students=_my_students(), balance=balance,
                           month_fee=month_fee, buses=buses,
                           modes=selectable_modes(), key=uuid.uuid4().hex)


@bp.route("/submissions")
@require("driver.portal")
def submissions():
    subs = db.session.scalars(driver_submissions_query(current_user).order_by(PaymentSubmission.created_at.desc())
                              .limit(200)).all()
    return render_template("driver/submissions.html", subs=subs)
