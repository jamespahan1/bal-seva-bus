"""Academic sessions and carry-forward (old app createSession / computeCarryForward, L:7550-7628).

Carry-forward closes every outstanding charge of the old session with a carry_forward
adjustment and opens one 'opening' charge in the new session for the total, so a due is
never counted twice and the trail from old charge to new balance is kept."""
from __future__ import annotations

from ..i18n import _
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import AcademicSession, FeeCharge, Student, StudentEnrolment
from ..money import ZERO, D
from . import audit
from .fees import _charges_for, add_adjustment, apply_credit, sync_enrolment


def create_session(start_year: int, make_current=False, actor=None) -> AcademicSession:
    sess = db.session.scalar(select(AcademicSession).where(AcademicSession.start_year == start_year))
    if sess is None:
        sess = AcademicSession.build(start_year)
        db.session.add(sess)
        db.session.flush()
        audit.record("create", sess, f"Session {sess.label} created", actor=actor)
    if make_current:
        set_current(sess, actor)
    return sess


def set_current(sess: AcademicSession, actor=None):
    for other in db.session.scalars(select(AcademicSession)):
        other.is_current = other.id == sess.id
    audit.record("update", sess, f"Session {sess.label} set as current", after={"is_current": True}, actor=actor)


def close_outstanding(enrolment: StudentEnrolment, charges, reason: str, actor=None, amount_cap=None):
    """Close the outstanding charges of an enrolment with carry_forward adjustments (oldest first).
    Returns the total closed."""
    total = ZERO
    for charge in sorted([c for c in charges if c.enrolment_id == enrolment.id and not c.void and c.outstanding > 0],
                         key=lambda c: (c.period, 0 if c.kind == "opening" else 1, c.id)):
        take = charge.outstanding if amount_cap is None else min(charge.outstanding, amount_cap - total)
        if take <= 0:
            break
        add_adjustment(charge, "carry_forward", take, reason=reason, actor=actor)
        total += take
    return total


def open_balance(student: Student, sess: AcademicSession, enrolment: StudentEnrolment, amount, source="carry"):
    charge = FeeCharge(student_id=student.id, session_id=sess.id, enrolment_id=enrolment.id, kind="opening",
                       period=sess.start_date, base_amount=D(amount), discount_amount=ZERO, amount=D(amount),
                       rate_source=source)
    db.session.add(charge)
    return charge


def carry_forward(from_session: AcademicSession, actor=None) -> tuple[AcademicSession, dict]:
    """Create the next session, bring students forward with their outstanding as an
    opening balance, close the old session. Students who left are brought forward only
    if they still owe money (status stays 'left')."""
    if from_session.is_closed:
        raise ValueError(_('%(from_session)s is already closed', from_session=from_session.label))
    new = create_session(from_session.start_year + 1, actor=actor)
    stats = {"students": 0, "carried_students": 0, "carried_total": ZERO, "left_carried": 0}
    enrolments = db.session.scalars(select(StudentEnrolment).where(StudentEnrolment.session_id == from_session.id)
                                    .options(selectinload(StudentEnrolment.pauses))).all()
    for enrolment in enrolments:
        student = enrolment.student
        charges = _charges_for(student.id)
        sync_enrolment(enrolment, from_session.end_month, charges=charges)  # bill the whole session
        db.session.flush()
        apply_credit(student, charges)
        total = close_outstanding(enrolment, charges, f"Carried forward to {new.label}", actor)
        still_active = enrolment.status == "active" and student.status == "active"
        if not still_active and total <= 0:
            continue
        if db.session.scalar(select(StudentEnrolment).where(StudentEnrolment.student_id == student.id,
                                                            StudentEnrolment.session_id == new.id)):
            continue
        new_enr = StudentEnrolment(student=student, session=new, bus_id=student.bus_id,
                                   route_id=student.route_id, join_month=new.start_date,
                                   status="active" if still_active else "left")
        db.session.add(new_enr)
        db.session.flush()
        stats["students"] += 1
        if total > 0:
            open_balance(student, new, new_enr, total)
            stats["carried_students"] += 1
            stats["carried_total"] += total
            if not still_active:
                stats["left_carried"] += 1
    from_session.is_closed = True
    set_current(new, actor)
    db.session.flush()
    for student in db.session.scalars(select(Student)):
        apply_credit(student)
    audit.record("create", new, f"Carry-forward {from_session.label} -> {new.label}: "
                 f"{stats['carried_students']} balances, total {stats['carried_total']}", after=stats, actor=actor)
    return new, stats
