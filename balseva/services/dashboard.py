"""Dashboard figures."""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Bus, Driver, Payment, PaymentSubmission, Student
from ..money import ZERO, D
from .fees import current_month, current_session, student_balance, today


def _next_month(m: date) -> date:
    return date(m.year + (m.month == 12), m.month % 12 + 1, 1)


def summary() -> dict:
    sess = current_session()
    month = current_month()
    students = db.session.scalars(select(Student).options(selectinload(Student.enrolments),
                                                          selectinload(Student.fee_rates), selectinload(Student.bus))).all()
    active = [s for s in students if s.status == "active"]
    outstanding = upcoming = credit = held = ZERO
    by_bus = {}
    for s in students:
        b = student_balance(s)
        outstanding += b.due
        upcoming += b.upcoming
        credit += b.credit
        held += b.held_credit
        key = (s.bus.name, s.bus.id) if s.bus else ("No bus", 0)
        by_bus[key] = by_bus.get(key, ZERO) + b.net_due
    month_total = D(db.session.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(
        Payment.status == "active", Payment.paid_on >= month, Payment.paid_on < _next_month(month))))
    modes = {m: D(t) for m, t in db.session.execute(
        select(Payment.mode, func.sum(Payment.amount)).where(Payment.status == "active", Payment.paid_on >= month,
                                                             Payment.paid_on < _next_month(month))
        .group_by(Payment.mode))}
    trend = []
    if sess:
        for m in sess.months:
            if m > month:
                break
            total = db.session.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.status == "active", Payment.paid_on >= m, Payment.paid_on < _next_month(m)))
            trend.append((m.strftime("%b %y"), float(D(total)), m.strftime("%Y-%m")))
    from ..models import Expense, ExpenseCategory, FuelEntry, JournalEntry, JournalLine
    from . import accounts as acc, ledger
    month_end = _next_month(month) - timedelta(days=1)
    m = acc.summary(month, month_end)
    sess_sum = acc.summary(ledger.session_range(sess)[0], today()) if sess else {"income": 0, "expenses": 0, "net": 0}
    fuel_ids = [c.id for c in db.session.scalars(select(ExpenseCategory).where(ExpenseCategory.is_fuel.is_(True)))]
    fuel_spend = D(db.session.scalar(select(func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0))
                                     .join(JournalEntry).where(JournalLine.category_id.in_(fuel_ids or [-1]),
                                                               JournalEntry.entry_date >= month,
                                                               JournalEntry.entry_date <= month_end)))
    fuel_pending = db.session.scalar(select(func.count(FuelEntry.id)).where(FuelEntry.status == "pending"))
    expense_pending = db.session.scalar(select(func.count(Expense.id)).where(Expense.status == "pending"))
    expense_trend = []
    if sess:
        for mm in sess.months:
            if mm > month:
                break
            expense_trend.append(float(acc.summary(mm, _next_month(mm) - timedelta(days=1))["expenses"]))
    soon = today() + timedelta(days=30)
    expiring = []
    for bus in db.session.scalars(select(Bus).where(Bus.active.is_(True))):
        for label, attr in (("Insurance", "insurance_expiry"), ("Permit", "permit_expiry"),
                            ("Fitness", "fitness_expiry"), ("PUC", "puc_expiry")):
            d = getattr(bus, attr)
            if d and d <= soon:
                expiring.append((bus.label, label, d, d < today()))
    out = {
        "session": sess, "month": month,
        "students": len(active), "students_left": len(students) - len(active),
        "no_phone": sum(1 for s in active if not s.parent_phone),
        "buses": db.session.scalar(select(func.count(Bus.id)).where(Bus.active.is_(True))),
        "drivers": db.session.scalar(select(func.count(Driver.id)).where(Driver.active.is_(True))),
        "month_total": month_total, "modes": modes, "outstanding": outstanding, "upcoming": upcoming,
        "credit": credit, "held_credit": held,
        "fee_pending": db.session.scalar(select(func.count(PaymentSubmission.id)).where(PaymentSubmission.status == "pending")),
        "fuel_pending": fuel_pending, "expense_pending": expense_pending,
        "month_expenses": m["expenses"], "month_net": m["net"], "fuel_spend": fuel_spend,
        "session_net": sess_sum["net"], "session_income": sess_sum["income"], "session_expenses": sess_sum["expenses"],
        "expense_trend": expense_trend,
        "recent_fuel": db.session.scalars(select(FuelEntry).where(FuelEntry.status != "draft")
                                          .order_by(FuelEntry.created_at.desc()).limit(6)).all(),
        "recent": db.session.scalars(select(Payment).order_by(Payment.created_at.desc(), Payment.id.desc()).limit(8)).all(),
        "trend": trend, "by_bus": sorted(((k[0], float(v), k[1]) for k, v in by_bus.items()), key=lambda x: -x[1]),
        "expiring": sorted(expiring, key=lambda x: x[2]),
    }
    out["pending"] = out["fee_pending"] + fuel_pending + expense_pending
    return out
