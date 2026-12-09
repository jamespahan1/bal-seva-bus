"""Academic sessions: the session being viewed, read-only past sessions, and starting a new session.

A session runs June to May (fees June to April, 11 months; May has no fee). Its states:
- current: the one new payments and billing belong to by default;
- upcoming: created ahead of time (e.g. in May) by the owner; students are listed for it, but nothing is
  billed and no balance is brought forward until the owner starts it (from 1 June);
- past: closed. Read-only unless the owner switches on "Allow changes to this session".

Starting a session (old app createSession / computeCarryForward, L:7550-7628) closes every outstanding charge of
the old session with a carry_forward adjustment and opens one 'opening' charge in the new session for the total
("brought forward from 2026-27"), so a due is never counted twice and the trail from old charge to new balance
is kept."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from flask import has_request_context
from flask import session as cookie
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..i18n import _
from ..models import AcademicSession, FeeCharge, Student, StudentEnrolment, utcnow
from ..money import ZERO, D
from ..months import session_short, session_start_year_for
from . import audit
from .fees import _charges_for, add_adjustment, apply_credit, current_session, rate_for, sync_enrolment, today

VIEW_KEY = "view_session_id"


class SessionLocked(ValueError):
    """A change was attempted in a closed session the owner has not opened for changes."""


# ---------------------------------------------------------------- lookups

def all_sessions() -> list[AcademicSession]:
    return db.session.scalars(select(AcademicSession).order_by(AcademicSession.start_year.desc())).all()


def by_year(start_year: int) -> AcademicSession | None:
    return db.session.scalar(select(AcademicSession).where(AcademicSession.start_year == start_year))


def viewed_session() -> AcademicSession | None:
    """The session the office is looking at: chosen with the session switcher (kept in the login cookie),
    else the current session."""
    if not has_request_context():
        return current_session()
    sid = cookie.get(VIEW_KEY)
    if sid:
        sess = db.session.get(AcademicSession, sid)
        if sess is not None:
            return sess
        cookie.pop(VIEW_KEY, None)
    return current_session()


def set_viewed(sess: AcademicSession | None):
    if sess is None or sess.is_current:
        cookie.pop(VIEW_KEY, None)
    else:
        cookie[VIEW_KEY] = sess.id


def viewing_other() -> bool:
    sess = viewed_session()
    return sess is not None and not sess.is_current


def session_of(d: date) -> AcademicSession | None:
    return by_year(session_start_year_for(d))


def default_month(sess: AcademicSession) -> date:
    """The month a session's pages open on: this month while it runs (April in May, which has no fee), its
    last month once it is over, its first month before it starts."""
    from .fees import current_month
    now = current_month()
    if now in sess.months:
        return now
    if now < sess.start_date:
        return sess.start_date
    return sess.end_month


def as_of_month(sess: AcademicSession) -> date:
    """Dues of a session are counted up to this month: today's month while it runs, all of it once over."""
    from .fees import current_month
    return min(current_month(), sess.end_month) if current_month() >= sess.start_date else sess.start_date


# ---------------------------------------------------------------- read-only guard

def ensure_writable(sess: AcademicSession | None):
    if sess is not None and sess.read_only:
        raise SessionLocked(_("Session %(label)s is closed. Changes are switched off; the owner can allow them "
                              "in Settings > Sessions.", label=sess.label))


def ensure_date_writable(d: date | None):
    """Refuse a payment, expense or correction dated in a closed session."""
    if d is not None:
        ensure_writable(session_of(d))


def set_allow_changes(sess: AcademicSession, allow: bool, actor=None, reason: str | None = None):
    if not sess.is_closed:
        raise ValueError(_("Only a closed session can be locked or opened for changes."))
    before = {"allow_changes": sess.allow_changes}
    sess.allow_changes = bool(allow)
    audit.record("update", sess, f"Session {sess.label}: changes {'allowed' if allow else 'switched off'}"
                 + (f" ({reason})" if reason else ""), before=before, after={"allow_changes": sess.allow_changes},
                 actor=actor)


# ---------------------------------------------------------------- create / current (low level)

def create_session(start_year: int, make_current=False, actor=None, upcoming=False) -> AcademicSession:
    sess = by_year(start_year)
    if sess is None:
        sess = AcademicSession.build(start_year, is_upcoming=upcoming)
        db.session.add(sess)
        db.session.flush()
        audit.record("create", sess, f"Session {sess.label} created" + (" (upcoming)" if upcoming else ""),
                     actor=actor)
    if make_current:
        set_current(sess, actor)
    return sess


def set_current(sess: AcademicSession, actor=None):
    for other in db.session.scalars(select(AcademicSession)):
        other.is_current = other.id == sess.id
    sess.is_upcoming = False
    sess.started_at = sess.started_at or utcnow()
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
    charge = db.session.scalar(select(FeeCharge).where(FeeCharge.enrolment_id == enrolment.id,
                                                       FeeCharge.kind == "opening"))
    if charge is not None:  # never two opening charges: add to the one there
        charge.base_amount += D(amount)
        charge.amount += D(amount)
        return charge
    charge = FeeCharge(student_id=student.id, session_id=sess.id, enrolment_id=enrolment.id, kind="opening",
                       period=sess.start_date, base_amount=D(amount), discount_amount=ZERO, amount=D(amount),
                       rate_source=source)
    db.session.add(charge)
    return charge


# ---------------------------------------------------------------- new session: preview, create, start

def promote_class(name: str | None) -> str | None:
    """'5' -> '6', 'Class 9' -> 'Class 10', 'LKG' -> 'UKG', 'UKG' -> '1', 'Nursery' -> 'LKG'.
    Anything else is kept as it is (the office can correct it)."""
    if not name:
        return name
    text = name.strip()
    named = {"nursery": "LKG", "playgroup": "Nursery", "lkg": "UKG", "ukg": "1", "kg": "1"}
    if text.lower() in named:
        return named[text.lower()]
    m = re.search(r"(\d+)(?!.*\d)", text)
    if m:
        n = int(m.group(1))
        return text[:m.start()] + str(n + 1) + text[m.end():]
    roman = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
    if text.upper() in roman[:-1]:
        return roman[roman.index(text.upper()) + 1]
    return text


@dataclass
class PreviewRow:
    student: Student
    enrolment: StudentEnrolment
    class_now: str | None
    class_next: str | None
    fee: Decimal | None  # monthly fee for June of the new session
    unpaid: Decimal  # brought forward as the opening balance
    continuing: bool  # active now: offered ticked


@dataclass
class Preview:
    from_session: AcademicSession
    start_year: int
    rows: list[PreviewRow] = field(default_factory=list)  # active students (tick list)
    owing_leavers: list[PreviewRow] = field(default_factory=list)  # already left, still owe: old dues only
    starts_now: bool = False  # True from 1 June: create and start at once; before that it is created upcoming

    @property
    def label(self):
        return f"{self.start_year}-{self.start_year + 1}"

    @property
    def short(self):
        return session_short(self.start_year)

    @property
    def unpaid_total(self):
        return sum((r.unpaid for r in self.rows + self.owing_leavers), ZERO)


def _unpaid_at_close(enrolment: StudentEnrolment, charges) -> Decimal:
    """What would be brought forward: everything billed in the session (all 11 months) not yet settled,
    after free credit is used. Read-only estimate for the preview (nothing is written)."""
    from .fees import chargeable_months
    student = enrolment.student
    billed = {c.period: c for c in charges if c.enrolment_id == enrolment.id and c.kind == "monthly" and not c.void}
    total = sum((c.outstanding for c in charges if c.enrolment_id == enrolment.id and not c.void), ZERO)
    if not enrolment.session.is_closed:
        for m in chargeable_months(enrolment):
            if m not in billed:
                rate = rate_for(student, m)
                total += rate.net if rate else ZERO
    return total


def preview(from_session: AcademicSession | None = None) -> Preview:
    from_session = from_session or current_session()
    if from_session is None:
        raise ValueError(_("Create an academic session first"))
    start_year = from_session.start_year + 1
    pv = Preview(from_session=from_session, start_year=start_year,
                 starts_now=today() >= date(start_year, 6, 1))
    enrolments = db.session.scalars(
        select(StudentEnrolment).where(StudentEnrolment.session_id == from_session.id)
        .options(selectinload(StudentEnrolment.pauses), selectinload(StudentEnrolment.student)
                 .selectinload(Student.fee_rates))).all()
    from .fees import available_credit
    for enr in enrolments:
        st = enr.student
        charges = _charges_for(st.id)
        unpaid = _unpaid_at_close(enr, charges)
        _src, credit, _held = available_credit(st.id)
        unpaid = max(ZERO, unpaid - credit)
        continuing = enr.status == "active" and st.status == "active"
        cls = enr.class_name or st.class_name
        rate = rate_for(st, date(start_year, 6, 1))
        row = PreviewRow(st, enr, cls, promote_class(cls), rate.net if rate else None, unpaid, continuing)
        if continuing:
            pv.rows.append(row)
        elif unpaid > 0:
            pv.owing_leavers.append(row)
    pv.rows.sort(key=lambda r: (r.student.bus.name if r.student.bus else "~", r.student.name.lower()))
    pv.owing_leavers.sort(key=lambda r: r.student.name.lower())
    return pv


def create_next(from_session: AcademicSession, keep_ids: set[int], promote: bool, actor=None,
                class_overrides: dict[int, str] | None = None) -> tuple[AcademicSession, dict]:
    """Create the next session with the ticked students (their bus, route and fee settings carry over; fee
    settings are per student and per stop, so they simply continue). From 1 June it is started at once;
    before that it is created as upcoming and the owner starts it later."""
    if from_session.is_closed:
        raise ValueError(_("%(label)s is already closed", label=from_session.label))
    start_year = from_session.start_year + 1
    existing = by_year(start_year)
    if existing is not None and not existing.is_upcoming:
        raise ValueError(_("Session %(label)s already exists", label=existing.label))
    new = existing or create_session(start_year, actor=actor, upcoming=True)
    new.is_upcoming = True
    class_overrides = class_overrides or {}
    pv = preview(from_session)
    stats = {"enrolled": 0, "leaving": 0}
    for row in pv.rows:
        st = row.student
        have = db.session.scalar(select(StudentEnrolment).where(StudentEnrolment.student_id == st.id,
                                                                StudentEnrolment.session_id == new.id))
        if st.id not in keep_ids:
            if have is not None and not _has_money(have):
                db.session.delete(have)
            stats["leaving"] += 1
            continue
        cls = class_overrides.get(st.id) or (row.class_next if promote else row.class_now)
        if row.enrolment.class_name is None:
            row.enrolment.class_name = row.class_now  # keep the old class with the old session
        if have is None:
            have = StudentEnrolment(student=st, session=new, bus_id=st.bus_id, route_id=st.route_id,
                                    join_month=new.start_date, status="active")
            db.session.add(have)
        have.class_name = cls
        have.bus_id, have.route_id, have.status, have.left_month = st.bus_id, st.route_id, "active", None
        stats["enrolled"] += 1
    db.session.flush()
    audit.record("create", new, f"Session {new.label} prepared from {from_session.label}: "
                 f"{stats['enrolled']} students continuing, {stats['leaving']} leaving",
                 after={**stats, "promote_classes": promote}, actor=actor)
    if pv.starts_now:
        _new, more = start(new, actor)
        stats.update(more)
    return new, stats


def _has_money(enr: StudentEnrolment) -> bool:
    return db.session.scalar(select(FeeCharge.id).where(FeeCharge.enrolment_id == enr.id).limit(1)) is not None


def can_start(sess: AcademicSession) -> bool:
    return sess.is_upcoming and today() >= sess.start_date


def start(new: AcademicSession, actor=None, early=False) -> tuple[AcademicSession, dict]:
    """Start an upcoming session (owner's button, from 1 June): bill the old session to April, bring each
    student's unpaid balance forward as an opening balance, close the old session and make the new one current.
    Students not continuing are brought forward only if they still owe money (status left, old dues only)."""
    if not new.is_upcoming:
        raise ValueError(_("%(label)s has already started", label=new.label))
    if today() < new.start_date and not early:
        raise ValueError(_("%(label)s can be started from %(day)s", label=new.label,
                           day=new.start_date.strftime("%d %b %Y")))
    old = by_year(new.start_year - 1)
    stats = {"carried_students": 0, "carried_total": ZERO, "left_carried": 0, "students": 0}
    if old is not None and not old.is_closed:
        enrolments = db.session.scalars(select(StudentEnrolment).where(StudentEnrolment.session_id == old.id)
                                        .options(selectinload(StudentEnrolment.pauses))).all()
        reason = f"Brought forward to {new.label}"
        for enrolment in enrolments:
            student = enrolment.student
            charges = _charges_for(student.id)
            sync_enrolment(enrolment, old.end_month, charges=charges)  # bill the whole session (11 months)
            db.session.flush()
            apply_credit(student, charges)
            total = close_outstanding(enrolment, charges, reason, actor)
            new_enr = db.session.scalar(select(StudentEnrolment).where(StudentEnrolment.student_id == student.id,
                                                                       StudentEnrolment.session_id == new.id))
            continuing = new_enr is not None and new_enr.status == "active"
            if new_enr is None and total > 0:
                new_enr = StudentEnrolment(student=student, session=new, bus_id=enrolment.bus_id,
                                           route_id=enrolment.route_id, join_month=new.start_date, status="left",
                                           class_name=enrolment.class_name or student.class_name,
                                           legacy_key="carried-for-old-dues-only")
                db.session.add(new_enr)
                db.session.flush()
                stats["left_carried"] += 1
            if new_enr is not None:
                stats["students"] += 1
            if total > 0:
                open_balance(student, new, new_enr, total, source=f"carry:{old.short}")
                stats["carried_students"] += 1
                stats["carried_total"] += total
            if continuing:
                if new_enr.class_name:
                    student.class_name = new_enr.class_name
            elif student.status == "active":
                student.status = "left"
                student.notes = ((student.notes or "") + f" Not continuing in {new.label}.").strip()
        old.is_closed = True
        old.closed_at = utcnow()
        old.allow_changes = False
    set_current(new, actor)
    db.session.flush()
    for student in db.session.scalars(select(Student)):
        apply_credit(student)
    audit.record("update", new, f"Session {new.label} started" + (
        f"; {old.label} closed: {stats['carried_students']} balances brought forward, total {stats['carried_total']}"
        if old is not None else ""), after={k: str(v) for k, v in stats.items()}, actor=actor)
    return new, stats


def carry_forward(from_session: AcademicSession, actor=None) -> tuple[AcademicSession, dict]:
    """Old one-step close: every active student continues (no class change); started at once."""
    pv = preview(from_session)
    new, stats = create_next(from_session, {r.student.id for r in pv.rows}, promote=False, actor=actor)
    if new.is_upcoming:  # before 1 June: start anyway (used by scripts and tests)
        new, more = start(new, actor, early=True)
        stats.update(more)
    return new, stats


def reminder() -> dict | None:
    """Dashboard reminder from 1 June: the new session has not been started yet (never started automatically)."""
    cur = current_session()
    if cur is None:
        return None
    nxt_year = cur.start_year + 1
    if today() < date(nxt_year, 6, 1):
        return None
    nxt = by_year(nxt_year)
    return {"label": f"{nxt_year}-{nxt_year + 1}", "upcoming": nxt is not None and nxt.is_upcoming}
