"""Dashboard figures."""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..i18n import N_, _, ldate
from ..models import Bus, Driver, Payment, PaymentSubmission, Student, mode_label
from ..money import ZERO, D
from .fees import balances_for, current_month, current_session, today


def _next_month(m: date) -> date:
    return date(m.year + (m.month == 12), m.month % 12 + 1, 1)


def summary(sess=None) -> dict:
    """Dashboard figures for one session (the one picked with the session switcher, default the current one).
    A past session shows its last month (April) and its own students, payments and dues."""
    from ..models import StudentEnrolment
    from .sessions import default_month
    sess = sess or current_session()
    month = default_month(sess) if sess else current_month()
    stmt = select(Student).options(selectinload(Student.enrolments), selectinload(Student.fee_rates),
                                   selectinload(Student.bus))
    if sess is not None:
        stmt = stmt.where(Student.id.in_(select(StudentEnrolment.student_id).where(StudentEnrolment.session_id == sess.id)))
    students = db.session.scalars(stmt).all()

    def _enr(st):
        return next((e for e in st.enrolments if sess is not None and e.session_id == sess.id), None)
    if sess is not None and not sess.is_current:  # active in that session
        active = [s for s in students if (_enr(s) and _enr(s).status == "active")]
    else:
        active = [s for s in students if s.status == "active"]
    outstanding = upcoming = credit = held = ZERO
    by_bus = {}
    balances = balances_for(students, session=sess)
    for s in students:
        b = balances[s.id]
        outstanding += b.due
        upcoming += b.upcoming
        credit += b.credit
        held += b.held_credit
        key = (s.bus.name, s.bus.id) if s.bus else (_("No bus"), 0)
        by_bus[key] = by_bus.get(key, ZERO) + b.net_due
    month_total = D(db.session.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(
        Payment.status == "active", Payment.paid_on >= month, Payment.paid_on < _next_month(month))))
    modes = {m: D(t) for m, t in db.session.execute(
        select(Payment.mode, func.sum(Payment.amount)).where(Payment.status == "active", Payment.paid_on >= month,
                                                             Payment.paid_on < _next_month(month))
        .group_by(Payment.mode))}
    # Collections by month: received for months up to now; for this month and later months of the session the
    # fee expected from current students (an outline: "upcoming", never counted as collected or due).
    from .fees import chargeable_months, rate_for
    expected = {}
    if sess and not sess.is_closed:
        for st in students:
            for enr in st.enrolments:
                if enr.session_id != sess.id:
                    continue
                for cm in chargeable_months(enr):
                    if cm >= month:
                        r = rate_for(st, cm)
                        if r is not None:
                            expected[cm] = expected.get(cm, ZERO) + r.net
    trend = []
    if sess:
        for m in sess.months:
            if m > month:
                trend.append((ldate(m, "%b"), 0.0, m.strftime("%Y-%m"), float(expected.get(m, ZERO))))
                continue
            total = db.session.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.status == "active", Payment.paid_on >= m, Payment.paid_on < _next_month(m)))
            # This month also carries what is expected, drawn as an outline behind what has come in.
            trend.append((ldate(m, "%b"), float(D(total)), m.strftime("%Y-%m"), float(expected.get(m, ZERO)) if m == month else 0.0))
    from ..models import Expense, ExpenseCategory, FuelEntry, JournalEntry, JournalLine
    from . import accounts as acc, ledger
    month_end = _next_month(month) - timedelta(days=1)
    m = acc.summary(month, month_end)
    sess_sum = (acc.summary(ledger.session_range(sess)[0], min(today(), ledger.session_range(sess)[1])) if sess
                else {"income": 0, "expenses": 0, "net": 0})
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
    expiring = []  # (title, subtitle, date, state, icon) state: expired | soon (<=14 days) | later
    icons = {"Insurance": "bi-shield-check", "Permit": "bi-file-earmark-text", "Fitness": "bi-clipboard-check",
             "PUC": "bi-cloud-haze2", "Licence": "bi-person-vcard"}

    def _state(d):
        return "expired" if d < today() else ("soon" if (d - today()).days <= 14 else "later")
    for bus in db.session.scalars(select(Bus).where(Bus.active.is_(True))):
        for label, attr in ((N_("Insurance"), "insurance_expiry"), (N_("Permit"), "permit_expiry"),
                            (N_("Fitness"), "fitness_expiry"), (N_("PUC"), "puc_expiry")):
            d = getattr(bus, attr)
            if d and d <= soon:
                expiring.append((f"{_(label)} · {bus.name}", bus.registration_no or "", d, _state(d), icons[label]))
    for drv in db.session.scalars(select(Driver).where(Driver.active.is_(True), Driver.license_expiry.is_not(None))):
        if drv.license_expiry <= soon:
            expiring.append((f"{_('Licence')} · {drv.name}", _("Driver"), drv.license_expiry, _state(drv.license_expiry),
                             icons["Licence"]))

    # Month-on-month deltas for the KPI cards
    prev = date(month.year - (month.month == 1), (month.month - 2) % 12 + 1, 1)
    prev_total = D(db.session.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(
        Payment.status == "active", Payment.paid_on >= prev, Payment.paid_on < month)))
    prev_exp = acc.summary(prev, month - timedelta(days=1))["expenses"]

    def _delta(now, before):
        if not before:
            return None
        return float(round((D(now) - D(before)) / D(before) * 100, 1))
    # "Joined this month": the student's real joining month in the current session is this month, and they
    # were not carried over from an earlier session. Never the row's created_at (an import is not a join).
    joined = 0
    if sess:
        for st in active:
            enr = next((e for e in st.enrolments if e.session_id == sess.id), None)
            earlier = any(e.session_id != sess.id and e.join_month and e.join_month < sess.start_date
                          for e in st.enrolments)
            if enr and enr.join_month and enr.join_month == month and not earlier:
                joined += 1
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
        "recent_fuel": db.session.scalars(_in_session(select(FuelEntry).where(FuelEntry.status != "draft"),
                                                      FuelEntry.fill_date, sess)
                                          .order_by(FuelEntry.created_at.desc()).limit(6)).all(),
        # Newest payments by payment date (an imported or late-entered old payment does not jump to the top).
        "recent": db.session.scalars((select(Payment).where(Payment.session_id == sess.id) if sess else select(Payment))
                                     .order_by(Payment.paid_on.desc(), Payment.id.desc()).limit(8)).all(),
        "trend": trend, "by_bus": sorted(((k[0], float(v), k[1]) for k, v in by_bus.items()), key=lambda x: -x[1]),
        "expiring": sorted(expiring, key=lambda x: x[2]),
        "prev_month": prev, "collections_delta": _delta(month_total, prev_total),
        "expenses_delta": _delta(m["expenses"], prev_exp), "joined": joined,
        "mode_rows": sorted(((k, mode_label(k), v) for k, v in modes.items()), key=lambda x: -x[2]),
        "mode_counts": dict(db.session.execute(select(Payment.mode, func.count(Payment.id)).where(
            Payment.status == "active", Payment.paid_on >= month, Payment.paid_on < _next_month(month))
            .group_by(Payment.mode)).all()),
        "oldest_pending": db.session.scalar(select(func.min(PaymentSubmission.created_at)).where(
            PaymentSubmission.status == "pending")),
    }
    out["pending"] = out["fee_pending"] + fuel_pending + expense_pending
    out["waiting"] = _waiting()
    return out


def _in_session(stmt, column, sess):
    if sess is None:
        return stmt
    from . import ledger
    start, end = ledger.session_range(sess)
    return stmt.where(column >= start, column <= end)


def _waiting(limit=4):
    """The oldest entries waiting for the office: driver fee collections, fuel fills and bills (dashboard list)."""
    from ..models import Expense, FuelEntry
    rows = []
    for sub in db.session.scalars(select(PaymentSubmission).where(PaymentSubmission.status == "pending")
                                  .options(selectinload(PaymentSubmission.student), selectinload(PaymentSubmission.driver_user))
                                  .order_by(PaymentSubmission.created_at).limit(limit)):
        rows.append({"kind": "fee", "when": sub.created_at, "amount": sub.amount, "title": sub.student.name,
                     "sub": f"{sub.driver_user.name if sub.driver_user else ''} · {sub.mode_label}",
                     "endpoint": "approvals.index", "args": {}})
    for f in db.session.scalars(select(FuelEntry).where(FuelEntry.status == "pending")
                                .options(selectinload(FuelEntry.bus)).order_by(FuelEntry.created_at).limit(limit)):
        rows.append({"kind": "fuel", "when": f.created_at, "amount": f.amount, "title": f.bus.name if f.bus else "",
                     "sub": f"{f.litres or ''} L" if f.litres else "", "endpoint": "fuel.detail", "args": {"entry_id": f.id}})
    for e in db.session.scalars(select(Expense).where(Expense.status == "pending")
                                .options(selectinload(Expense.bus), selectinload(Expense.category)).order_by(Expense.created_at).limit(limit)):
        rows.append({"kind": "bill", "when": e.created_at, "amount": e.amount,
                     "title": e.category.name if e.category else "", "sub": e.bus.name if e.bus else (e.vendor or ""),
                     "endpoint": "expenses.detail", "args": {"expense_id": e.id}})
    return sorted(rows, key=lambda r: r["when"])[:limit]
