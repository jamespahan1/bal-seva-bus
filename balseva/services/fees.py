"""Fee engine: rates, chargeable months, charge materialisation, credit application, balances.

Rules (old app L:1378-1452, with its bugs fixed):
- Chargeable months: joining month .. fee-till month (default April), minus paused months.
- A student who left stays chargeable up to and including the left month
  (old app returned [] for left students and lost unpaid months, L:1379).
- Dues are as of today: only months up to the current month are "due". Later months
  of the session are "upcoming" and are never counted as due (old app summed to April).
- Charges are materialised as months arrive (sync); an advance payment is held as credit
  and applied automatically when the next charge is created.
"""
from __future__ import annotations

from ..i18n import _, lmonth
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from flask import current_app, has_app_context
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import (AcademicSession, AppSetting, FeeAdjustment, FeeCharge, FeeSlab, Payment, PaymentAllocation,
                      Student, StudentEnrolment, StudentFeeRate, utcnow)
from ..money import D, ZERO
from ..months import month_start, session_start_year_for
from . import audit


# ---------------------------------------------------------------- dates

def today() -> date:
    if has_app_context() and current_app.config.get("FIXED_TODAY"):
        return date.fromisoformat(current_app.config["FIXED_TODAY"])
    return date.today()


def current_month() -> date:
    return month_start(today())


def current_session() -> AcademicSession | None:
    sess = db.session.scalar(select(AcademicSession).where(AcademicSession.is_current.is_(True)))
    if sess is None:
        sess = db.session.scalar(select(AcademicSession).where(AcademicSession.is_upcoming.is_(False))
                                 .order_by(AcademicSession.start_year.desc()))
    return sess


def session_for_date(d: date) -> AcademicSession | None:
    return db.session.scalar(select(AcademicSession).where(AcademicSession.start_year == session_start_year_for(d)))


# ---------------------------------------------------------------- rates

@dataclass
class Rate:
    base: Decimal
    discount: Decimal
    source: str

    @property
    def net(self) -> Decimal:
        return max(ZERO, self.base - self.discount)


def student_distance(student: Student) -> Decimal | None:
    if student.distance_km is not None:
        return student.distance_km
    if student.pickup_stop is not None and student.pickup_stop.distance_km is not None:
        return student.pickup_stop.distance_km
    return None


def slab_fee(distance: Decimal | None, month: date, slabs: list[FeeSlab] | None = None) -> tuple[Decimal, FeeSlab] | None:
    """Monthly fee for a distance in a month: among active slabs covering the distance,
    the one with the latest effective_from <= month."""
    if distance is None:
        return None
    if slabs is None:
        slabs = db.session.scalars(select(FeeSlab).where(FeeSlab.active.is_(True))).all()
    candidates = [s for s in slabs if s.active and s.effective_from <= month and s.min_km <= distance
                  and (s.max_km is None or distance < s.max_km)]
    if not candidates:
        return None
    best = max(candidates, key=lambda s: (s.effective_from, s.min_km, s.id))
    return best.monthly_fee, best


def effective_terms(student: Student, month: date) -> StudentFeeRate | None:
    rates = [r for r in student.fee_rates if r.effective_from <= month]
    return max(rates, key=lambda r: (r.effective_from, r.id)) if rates else None


def slabs_enabled() -> bool:
    """Distance slabs are kept in code but off by default (owner uses a fixed fee per stop)."""
    s = db.session.get(AppSetting, "fee_slabs_enabled")
    return s is not None and s.value == "1"


def stop_fee(stop, month: date):
    """(fee, StopFee) for a stop in a month: the latest version effective on or before the month."""
    if stop is None:
        return None
    versions = [f for f in stop.fees if f.effective_from <= month]
    if not versions:
        return None
    best = max(versions, key=lambda f: (f.effective_from, f.id))
    return best.monthly_fee, best


def rate_for(student: Student, month: date, slabs=None) -> Rate | None:
    """Monthly fee: per-student override if set, else the pickup stop's fee, else (only when the
    distance-slab setting is on) the km slab."""
    terms = effective_terms(student, month)
    discount = terms.monthly_discount if terms else ZERO
    if terms is not None and terms.monthly_fee is not None:
        base, source = terms.monthly_fee, "override"
    else:
        found = stop_fee(student.pickup_stop, month)
        if found is not None:
            base, source = found[0], f"stop:{found[1].id}"
        else:
            found = slab_fee(student_distance(student), month, slabs) if slabs_enabled() else None
            if found is None:
                return None
            base, source = found[0], f"slab:{found[1].id}"
    return Rate(base=D(base), discount=min(D(discount), D(base)), source=source)


# ---------------------------------------------------------------- months

def chargeable_months(enrolment: StudentEnrolment) -> list[date]:
    months = enrolment.session.months
    start = enrolment.join_month
    end = enrolment.end_month or months[-1]
    if enrolment.status == "left":
        if enrolment.left_month is None:
            return []
        end = min(end, enrolment.left_month)
    paused = set(enrolment.paused_months)
    return [m for m in months if start <= m <= end and m not in paused]


# ---------------------------------------------------------------- charges

def _charges_for(student_id: int) -> list[FeeCharge]:
    return db.session.scalars(
        select(FeeCharge).where(FeeCharge.student_id == student_id)
        .options(selectinload(FeeCharge.allocations), selectinload(FeeCharge.adjustments))
    ).all()


def _charge_order(c: FeeCharge):
    return (c.period, 0 if c.kind == "opening" else 1, c.id or 0)


def _release_excess(charge: FeeCharge, reason: str):
    """After a charge was lowered or voided, release allocations (newest first) and then
    one-off discounts until what is settled no longer exceeds what is billed."""
    target = ZERO if charge.void else charge.amount
    now = utcnow()
    for alloc in sorted([a for a in charge.allocations if a.released_at is None],
                        key=lambda a: (a.created_at, a.id), reverse=True):
        if charge.settled <= target:
            break
        excess = charge.settled - target
        alloc.released_at = now
        alloc.release_reason = reason
        keep = alloc.amount - excess
        if keep > 0:  # partially release: re-add the part that still fits
            db.session.add(PaymentAllocation(payment=alloc.payment, charge=charge, amount=keep))
    for adj in sorted([a for a in charge.adjustments if a.reversed_at is None and a.kind == "discount"],
                      key=lambda a: (a.created_at, a.id), reverse=True):
        if charge.settled <= target:
            break
        adj.reversed_at = now


def sync_enrolment(enrolment: StudentEnrolment, as_of: date | None = None, slabs=None,
                   charges: list[FeeCharge] | None = None) -> list[str]:
    """Bring the monthly charges of one enrolment in line with its billing rules,
    up to the as_of month. Returns warnings (e.g. no fee configured)."""
    warnings = []
    if enrolment.session.is_closed or enrolment.session.is_upcoming:  # nothing is billed before the owner starts it
        return warnings
    as_of = month_start(as_of or current_month())
    student = enrolment.student
    if charges is None:
        charges = _charges_for(student.id)
    existing = {c.period: c for c in charges if c.enrolment_id == enrolment.id and c.kind == "monthly"}
    chargeable = chargeable_months(enrolment)
    chargeable_set = set(chargeable)
    wanted = sorted({m for m in chargeable if m <= as_of} | {p for p in existing if p in chargeable_set})
    for month in wanted:
        rate = rate_for(student, month, slabs)
        charge = existing.get(month)
        if rate is None:
            if charge is None:
                warnings.append(f"No fee configured for {month:%b %Y}")
            continue
        if charge is None:
            charge = FeeCharge(student_id=student.id, session_id=enrolment.session_id, enrolment_id=enrolment.id,
                               kind="monthly", period=month, base_amount=rate.base, discount_amount=rate.discount,
                               amount=rate.net, rate_source=rate.source)
            db.session.add(charge)
            charges.append(charge)
            existing[month] = charge
        elif charge.void or charge.amount != rate.net or charge.base_amount != rate.base:
            before = audit.snapshot(charge, ["amount", "base_amount", "discount_amount", "void"])
            charge.void = False
            charge.void_reason = None
            charge.base_amount, charge.discount_amount, charge.amount = rate.base, rate.discount, rate.net
            charge.rate_source = rate.source
            _release_excess(charge, "repriced")
            audit.record("update", charge, f"Charge {month:%b %Y} repriced", before=before,
                         after=audit.snapshot(charge, ["amount", "base_amount", "discount_amount", "void"]))
    for period, charge in existing.items():
        if period not in chargeable_set and not charge.void:
            charge.void = True
            charge.void_reason = "month no longer billable (pause/left/fee-till change)"
            _release_excess(charge, "charge voided")
            audit.record("update", charge, f"Charge {period:%b %Y} voided", after={"void": True})
    return warnings


def available_credit(student_id: int, payments: list[Payment] | None = None) -> tuple[list[Payment], Decimal, Decimal]:
    """(payments with free credit, free credit total, held credit total).
    `payments` may be the student's active payments preloaded by balances_for()."""
    if payments is None:
        payments = db.session.scalars(
            select(Payment).where(Payment.student_id == student_id, Payment.status == "active")
            .options(selectinload(Payment.allocations), selectinload(Payment.settlements))
            .order_by(Payment.paid_on, Payment.id)
        ).all()
    free = [p for p in payments if not p.credit_hold and p.unallocated > 0]
    held = sum((p.unallocated for p in payments if p.credit_hold), ZERO)
    return free, sum((p.unallocated for p in free), ZERO), held


def apply_credit(student: Student, charges: list[FeeCharge] | None = None) -> Decimal:
    """Allocate unallocated (non-held) payment money to open charges, oldest charge first,
    oldest payment first. Returns the amount newly allocated."""
    db.session.flush()
    sources, total, _held = available_credit(student.id)
    if total <= 0:
        return ZERO
    if charges is None:
        charges = _charges_for(student.id)
    open_charges = sorted([c for c in charges if not c.void and c.outstanding > 0], key=_charge_order)
    applied = ZERO
    src_iter = iter(sources)
    src = next(src_iter, None)
    remaining = src.unallocated if src else ZERO
    for charge in open_charges:
        need = charge.outstanding
        while need > 0 and src is not None:
            take = min(need, remaining)
            alloc = PaymentAllocation(payment=src, charge=charge, amount=take)
            db.session.add(alloc)
            need -= take
            remaining -= take
            applied += take
            if remaining <= 0:
                src = next(src_iter, None)
                remaining = src.unallocated if src else ZERO
        if src is None:
            break
    db.session.flush()
    return applied


def sync_student(student: Student, as_of: date | None = None, slabs=None) -> list[str]:
    charges = _charges_for(student.id)
    warnings = []
    for enrolment in student.enrolments:
        warnings += sync_enrolment(enrolment, as_of, slabs, charges)
    db.session.flush()
    apply_credit(student)
    return warnings


def sync_all(as_of: date | None = None) -> int:
    """Materialise charges for every student up to the as_of month (idempotent)."""
    as_of = month_start(as_of or current_month())
    slabs = db.session.scalars(select(FeeSlab).where(FeeSlab.active.is_(True))).all()
    students = db.session.scalars(select(Student).options(
        selectinload(Student.enrolments).selectinload(StudentEnrolment.pauses),
        selectinload(Student.fee_rates)).execution_options(populate_existing=True)).all()
    for student in students:
        sync_student(student, as_of, slabs)
    setting = db.session.get(AppSetting, "charges_synced_through") or AppSetting(key="charges_synced_through")
    setting.value = as_of.isoformat()
    db.session.add(setting)
    db.session.flush()
    return len(students)


def ensure_synced():
    """Called on staff page loads: materialise the new month's charges once per month."""
    setting = db.session.get(AppSetting, "charges_synced_through")
    if setting is None or setting.value is None or setting.value < current_month().isoformat():
        sync_all()
        db.session.commit()


# ---------------------------------------------------------------- balances

@dataclass
class Balance:
    due: Decimal = ZERO  # outstanding on charges up to the as-of month (incl. opening balances)
    upcoming: Decimal = ZERO  # later months of open sessions (projected), never counted as due
    credit: Decimal = ZERO  # free advance credit, auto-applied to the next charges
    held_credit: Decimal = ZERO  # credit on hold pending a decision (e.g. legacy over-settlement)
    previous_balance: Decimal = ZERO  # outstanding on opening-balance charges
    missing_fee_months: int = 0
    billed: Decimal = ZERO  # session view only: billed in the session (months + brought-forward balance)
    carried: Decimal = ZERO  # session view only: closed by bringing it forward into the next session

    @property
    def net_due(self) -> Decimal:
        return max(ZERO, self.due - self.credit)


def session_as_of(session: AcademicSession) -> date:
    """Dues of one session count up to this month: this month while it runs, April once it is over (May has no
    fee), and nothing before it starts (the month before June)."""
    now = current_month()
    if now < session.start_date:
        return date(session.start_year, 5, 1)
    return min(now, session.end_month)


def student_balance(student: Student, as_of: date | None = None, charges=None, slabs=None, payments=None,
                    session: AcademicSession | None = None) -> Balance:
    """Balance as of a month. With `session`, only that session's charges, payments and months count (the
    session switcher); without it, everything the student owes today across sessions."""
    if session is not None:
        as_of = month_start(as_of or session_as_of(session))
        if charges is None:
            charges = _charges_for(student.id)
        charges = [c for c in charges if c.session_id == session.id]
        if payments is None:
            payments = db.session.scalars(
                select(Payment).where(Payment.student_id == student.id, Payment.status == "active")
                .options(selectinload(Payment.allocations), selectinload(Payment.settlements))
                .order_by(Payment.paid_on, Payment.id)).all()
        payments = [p for p in payments if p.session_id == session.id]
        enrolments = [e for e in student.enrolments if e.session_id == session.id and not e.session.is_closed]
    else:
        as_of = month_start(as_of or current_month())
        if charges is None:
            charges = _charges_for(student.id)
        enrolments = [e for e in student.enrolments if not e.session.is_closed and not e.session.is_upcoming]
    bal = Balance()
    for c in charges:
        if c.void:
            continue
        if session is not None:
            bal.billed += c.amount
            bal.carried += sum((a.amount for a in c.adjustments if a.kind == "carry_forward" and a.reversed_at is None),
                               ZERO)
        if c.kind == "opening" or c.period <= as_of:  # an old balance is due at once
            bal.due += c.outstanding
            if c.kind == "opening":
                bal.previous_balance += c.outstanding
    by_period = {(c.enrolment_id, c.period): c for c in charges if c.kind == "monthly" and not c.void}
    for enrolment in enrolments:
        for month in chargeable_months(enrolment):
            if month <= as_of:
                continue
            charge = by_period.get((enrolment.id, month))
            if charge is not None:
                bal.upcoming += charge.outstanding
            else:
                rate = rate_for(student, month, slabs)
                if rate is None:
                    bal.missing_fee_months += 1
                else:
                    bal.upcoming += rate.net
    _src, bal.credit, bal.held_credit = available_credit(student.id, payments)
    return bal


def balances_for(students, as_of: date | None = None, session: AcademicSession | None = None) -> dict[int, Balance]:
    """student_balance() for many students with a fixed number of queries (no per-student N+1):
    charges, payments, fee terms, enrolments and stop fees are loaded in bulk first."""
    students = list(students)
    if not students:
        return {}
    from ..models import Stop  # local: Stop.fees is attached at the end of models.py
    ids = [s.id for s in students]
    # Fill in the relationships the fee engine reads, on the same (identity-mapped) instances.
    db.session.scalars(select(Student).where(Student.id.in_(ids)).options(
        selectinload(Student.enrolments).selectinload(StudentEnrolment.session),
        selectinload(Student.enrolments).selectinload(StudentEnrolment.pauses),
        selectinload(Student.fee_rates),
        selectinload(Student.pickup_stop).selectinload(Stop.fees))).all()
    charges: dict[int, list[FeeCharge]] = {i: [] for i in ids}
    for c in db.session.scalars(select(FeeCharge).where(FeeCharge.student_id.in_(ids)).options(
            selectinload(FeeCharge.allocations), selectinload(FeeCharge.adjustments))):
        charges[c.student_id].append(c)
    payments: dict[int, list[Payment]] = {i: [] for i in ids}
    for p in db.session.scalars(select(Payment).where(Payment.student_id.in_(ids), Payment.status == "active")
                                .options(selectinload(Payment.allocations), selectinload(Payment.settlements))
                                .order_by(Payment.paid_on, Payment.id)):
        payments[p.student_id].append(p)
    slabs = db.session.scalars(select(FeeSlab).where(FeeSlab.active.is_(True))).all()
    return {s.id: student_balance(s, as_of, charges=charges[s.id], slabs=slabs, payments=payments[s.id],
                                  session=session)
            for s in students}


@dataclass
class LedgerRow:
    label: str
    period: date
    kind: str
    session_label: str
    billed: Decimal
    paid: Decimal
    discount: Decimal
    carried: Decimal
    outstanding: Decimal
    status: str  # paid | partial | due | upcoming | void | carried
    receipts: list[str] = field(default_factory=list)


def ledger(student: Student, as_of: date | None = None) -> list[LedgerRow]:
    """Month-by-month ledger across sessions, including projected upcoming months."""
    as_of = month_start(as_of or current_month())
    charges = sorted(_charges_for(student.id), key=_charge_order)
    rows = []
    seen = set()
    for c in charges:
        seen.add((c.enrolment_id, c.period, c.kind))
        paid = sum((a.amount for a in c.allocations if a.released_at is None), ZERO)
        disc = sum((a.amount for a in c.adjustments if a.reversed_at is None and a.kind in ("discount", "waiver")), ZERO)
        carried = sum((a.amount for a in c.adjustments if a.reversed_at is None and a.kind == "carry_forward"), ZERO)
        if c.void:
            status = "void"
        elif c.outstanding <= 0:
            status = "carried" if carried > 0 and paid + disc < c.amount else "paid"
        elif c.period > as_of and c.kind != "opening":
            status = "upcoming"
        else:
            status = "partial" if paid + disc > 0 else "due"
        receipts = sorted({a.payment.receipt_no for a in c.allocations if a.released_at is None})
        label = opening_label(c.session) if c.kind == "opening" else lmonth(c.period)
        rows.append(LedgerRow(label, c.period, c.kind, c.session.label, c.amount, paid, disc, carried,
                              c.outstanding, status, receipts))
    for enrolment in student.enrolments:
        if enrolment.session.is_closed:
            continue
        for month in chargeable_months(enrolment):
            if month > as_of and (enrolment.id, month, "monthly") not in seen:  # upcoming sessions too (projected)
                rate = rate_for(student, month)
                if rate is not None:
                    rows.append(LedgerRow(lmonth(month), month, "monthly", enrolment.session.label,
                                          rate.net, ZERO, ZERO, ZERO, rate.net, "upcoming"))
    rows.sort(key=lambda r: (r.period, 0 if r.kind == "opening" else 1))
    return rows


def opening_label(session: AcademicSession) -> str:
    """An opening charge is the unpaid balance of the session before it."""
    from ..months import session_short
    return _("Brought forward from %(label)s", label=session_short(session.start_year - 1))


def enrolment_for(student: Student, session: AcademicSession) -> StudentEnrolment | None:
    return next((e for e in student.enrolments if e.session_id == session.id), None)


def set_fee_terms(student: Student, effective_from: date, monthly_fee, monthly_discount, reason, actor=None):
    """Add a fee-history version (override and/or recurring discount) and re-sync."""
    rate = StudentFeeRate(student_id=student.id, effective_from=month_start(effective_from),
                          monthly_fee=None if monthly_fee in (None, "") else D(monthly_fee),
                          monthly_discount=D(monthly_discount or 0), reason=reason,
                          created_by_id=actor.id if actor else None)
    if rate.monthly_fee is not None and rate.monthly_fee < 0:
        raise ValueError(_('Fee cannot be negative'))
    db.session.add(rate)
    student.fee_rates.append(rate)
    db.session.flush()
    audit.record("create", rate, f"Fee terms for student #{student.id} from {rate.effective_from:%b %Y}", actor=actor)
    sync_student(student)
    return rate


def add_adjustment(charge: FeeCharge, kind: str, amount, reason=None, payment=None, actor=None):
    adj = FeeAdjustment(charge=charge, kind=kind, amount=D(amount), payment=payment, reason=reason,
                        created_by_id=actor.id if actor else None)
    db.session.add(adj)
    return adj
