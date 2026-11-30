from datetime import date

from balseva.models import FeeCharge, FeeSlab, StudentPause
from balseva.money import D
from balseva.services.fees import (chargeable_months, ledger, rate_for, set_fee_terms, slab_fee, student_balance,
                                   sync_student)

from .conftest import make_student


def charges(db, student):
    return sorted((c for c in db.session.scalars(db.select(FeeCharge).where(FeeCharge.student_id == student.id))),
                  key=lambda c: c.period)


def test_slab_ranges_and_versions(world, db):
    sess = world["session"]
    slabs = db.session.scalars(db.select(FeeSlab)).all()
    assert slab_fee(D("0"), sess.start_date, slabs)[0] == D(1000)
    assert slab_fee(D("4.99"), sess.start_date, slabs)[0] == D(1000)
    assert slab_fee(D("5"), sess.start_date, slabs)[0] == D(1500)  # upper bound exclusive
    assert slab_fee(D("40"), sess.start_date, slabs)[0] == D(1500)
    assert slab_fee(None, sess.start_date, slabs) is None
    # A revision effective September only changes September onwards.
    db.session.add(FeeSlab(min_km=D(0), max_km=D(5), monthly_fee=D(1100), effective_from=date(2026, 9, 1)))
    db.session.flush()
    slabs = db.session.scalars(db.select(FeeSlab)).all()
    assert slab_fee(D(3), date(2026, 8, 1), slabs)[0] == D(1000)
    assert slab_fee(D(3), date(2026, 9, 1), slabs)[0] == D(1100)
    assert slab_fee(D(3), date(2027, 3, 1), slabs)[0] == D(1100)


def enable_slabs(db):
    from balseva.models import AppSetting
    db.session.merge(AppSetting(key="fee_slabs_enabled", value="1"))
    db.session.flush()


def test_slab_fee_from_distance_and_stop(world, db):
    enable_slabs(db)
    s = make_student("Distance Kid", world["bus1"], world["session"], distance=7)
    assert rate_for(s, date(2026, 6, 1)).base == D(1500)
    s.distance_km = None
    s.pickup_stop = world["route"].stops[0]  # 4 km stop
    assert rate_for(s, date(2026, 6, 1)).base == D(1000)


def test_override_and_recurring_discount_are_versioned(world, db):
    enable_slabs(db)
    s = make_student("Override Kid", world["bus1"], world["session"], distance=3)
    sync_student(s)
    assert rate_for(s, date(2026, 6, 1)).net == D(1000)  # slab
    set_fee_terms(s, date(2026, 10, 1), 800, 50, "sibling")
    assert rate_for(s, date(2026, 9, 1)).net == D(1000)
    r = rate_for(s, date(2026, 10, 1))
    assert (r.base, r.discount, r.net, r.source) == (D(800), D(50), D(750), "override")
    set_fee_terms(s, date(2026, 11, 1), None, 0, "back to slab")
    assert rate_for(s, date(2026, 11, 1)).net == D(1000)
    c = {x.period: x.amount for x in charges(db, s)}
    assert c[date(2026, 9, 1)] == D(1000) and c[date(2026, 10, 1)] == D(750) and c[date(2026, 11, 1)] == D(1000)


def test_dues_are_as_of_today_and_future_months_are_upcoming(world, db):
    s = world["a"]  # fee 1200 from June, today = 15 Nov 2026
    sync_student(s)
    periods = [c.period for c in charges(db, s)]
    assert periods[0] == date(2026, 6, 1) and periods[-1] == date(2026, 11, 1)  # no future months materialised
    bal = student_balance(s)
    assert bal.due == D(6 * 1200)  # June..November
    assert bal.upcoming == D(5 * 1200)  # December..April, NOT due
    statuses = {r.label: r.status for r in ledger(s)}
    assert statuses["November 2026"] == "due" and statuses["December 2026"] == "upcoming"


def test_joining_fee_till_and_paused_months(world, db):
    sess = world["session"]
    s = make_student("Partial Kid", world["bus1"], sess, fee=1000, join=date(2026, 8, 1), end=date(2027, 2, 1))
    enr = s.enrolments[0]
    enr.pauses.append(StudentPause(month=date(2026, 10, 1)))
    db.session.flush()
    m = chargeable_months(enr)
    assert m[0] == date(2026, 8, 1) and m[-1] == date(2027, 2, 1) and date(2026, 10, 1) not in m
    sync_student(s)
    bal = student_balance(s)
    assert bal.due == D(3000)  # Aug, Sep, Nov
    assert bal.upcoming == D(3000)  # Dec, Jan, Feb


def test_left_student_keeps_unpaid_months_up_to_left_month(world, db):
    sess = world["session"]
    s = make_student("Left Kid", world["bus1"], sess, fee=1000)
    sync_student(s)
    assert student_balance(s).due == D(6000)
    enr = s.enrolments[0]
    enr.status, enr.left_month, s.status = "left", date(2026, 8, 1), "left"
    sync_student(s)
    bal = student_balance(s)
    assert bal.due == D(3000)  # June-August still owed (old app dropped them to 0)
    assert bal.upcoming == 0
    voided = [c for c in charges(db, s) if c.void]
    assert [c.period for c in voided] == [date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)]


def test_left_with_no_left_month_bills_nothing_monthly(world, db):
    s = make_student("Old dues only", world["bus1"], world["session"], fee=1000, status="left")
    sync_student(s)
    assert student_balance(s).due == 0
    assert charges(db, s) == []


def test_pausing_a_paid_month_moves_money_to_credit(world, db):
    from balseva.services.payments import record_payment
    s = make_student("Pause Kid", world["bus1"], world["session"], fee=1000)
    record_payment(s, 6000, "cash", paid_on=date(2026, 11, 10))
    assert student_balance(s).due == 0
    s.enrolments[0].pauses.append(StudentPause(month=date(2026, 7, 1)))
    db.session.flush()
    sync_student(s)
    bal = student_balance(s)
    assert bal.due == 0 and bal.credit == D(1000)


def test_missing_fee_reports_warning_and_no_charge(world, db):
    s = make_student("No fee", world["bus1"], world["session"])  # no distance, no override
    warnings = sync_student(s)
    assert warnings and "No fee configured" in warnings[0]
    assert charges(db, s) == []
    assert student_balance(s).missing_fee_months == 5
