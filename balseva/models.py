"""Database models.

Design rules (see docs/ARCHITECTURE.md):
- Money is Numeric(12,2) / Decimal everywhere (the Money type).
- Nothing with financial history is ever hard-deleted. Masters are deactivated,
  payments are reversed (PaymentReversal), allocations are released, not deleted.
- Charges (FeeCharge) are materialised per student x month as months arrive;
  payments settle them through PaymentAllocation rows; one-off discounts and
  carry-forward closures are FeeAdjustment rows.
"""
from __future__ import annotations

from .i18n import N_, _
from datetime import date, datetime, timezone
from decimal import Decimal

from flask_login import UserMixin
from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, String, Text,
                        UniqueConstraint, types)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .extensions import db
from .money import D
from .months import session_label, session_months, session_short


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Money(types.TypeDecorator):
    """Numeric(12,2) that always hands back a 2-place Decimal (SQLite returns floats)."""
    impl = Numeric(12, 2)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else str(D(value)) if dialect.name == "sqlite" else D(value)

    def process_result_value(self, value, dialect):
        return None if value is None else D(value)


class Km(types.TypeDecorator):
    impl = Numeric(7, 2)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None or value == "":
            return None
        return str(D(value)) if dialect.name == "sqlite" else D(value)

    def process_result_value(self, value, dialect):
        return None if value is None else D(value)


ROLES = ("superadmin", "admin", "accountant", "driver")
TRIP_TYPES = ("Pickup - Drop", "Pickup Only", "Drop Only")
PAYMENT_MODES = {"cash": N_("Cash"), "upi": "UPI", "bank_transfer": N_("Bank Transfer"), "cheque": N_("Cheque"),
                 "other": N_("Other")}
NEW_PAYMENT_MODES = ("cash", "upi", "bank_transfer", "cheque")  # built-in; see PaymentMode for custom ones


def mode_label(code, english=False):
    """Label of a payment mode, including admin-added custom modes (built-in ones in the user's language;
    english=True for WhatsApp texts and exports that must stay English)."""
    if code in PAYMENT_MODES:
        return PAYMENT_MODES[code] if english else _(PAYMENT_MODES[code])
    try:
        m = db.session.scalar(db.select(PaymentMode).where(PaymentMode.code == code))
    except Exception:  # pragma: no cover - outside an app context
        m = None
    return m.label if m else code


# ---------------------------------------------------------------- auth

class User(UserMixin, db.Model):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    # Stored as `name`; read through the `name` property below so a deleted login shows "Name (deleted)".
    full_name: Mapped[str] = mapped_column("name", String(120))
    email: Mapped[str | None] = mapped_column(String(160))
    phone: Mapped[str | None] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(255))
    # NULL role = imported/pending account that cannot log in until a superadmin assigns one.
    role: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)
    language: Mapped[str | None] = mapped_column(String(5))  # 'en' | 'hi' | 'bn'; NULL = English / cookie
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"))
    legacy_user_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    driver = relationship("Driver", foreign_keys=[driver_id])
    deleted_by = relationship("User", foreign_keys="User.deleted_by_id", remote_side="User.id")
    # Appearance: 'light' | 'dark' | 'system'; NULL = not chosen yet (the device's saved choice, else system).
    theme: Mapped[str | None] = mapped_column(String(6))
    # Colour palette: 'bus' (School Bus, the default) | 'monsoon' | 'clear' | 'rose' | 'marigold' | 'stone' (Sandstone);
    # NULL = not chosen yet. Keys stay within 8 characters.
    palette: Mapped[str | None] = mapped_column(String(8))
    # Deleted login (item 19). A login that records point at is never removed: it becomes a tombstone that cannot
    # sign in, is hidden from the users list and every picker, and gives its username back (username becomes
    # "deleted~<id>"; the old one is kept here). Past receipts, reports and the audit log still show the name.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    deleted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    deleted_username: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (CheckConstraint("role IS NULL OR role IN ('superadmin','admin','accountant','driver')",
                                      name="role_valid"),)

    @hybrid_property
    def name(self):
        if self.deleted_at is not None:
            return _("%(name)s (deleted)", name=self.full_name)
        return self.full_name

    @name.inplace.setter
    def _name_setter(self, value):
        self.full_name = value

    @name.inplace.expression
    @classmethod
    def _name_expression(cls):
        return cls.full_name

    @property
    def shown_username(self):
        """Username for history pages (audit log, AI audit): the old username, marked, for a deleted login."""
        if self.deleted_at is not None:
            return _("%(name)s (deleted)", name=self.deleted_username or self.username)
        return self.username

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    @property
    def is_active(self):  # Flask-Login
        return bool(self.active) and self.deleted_at is None

    def has_role(self, *roles):
        return self.role in roles


class LoginAttempt(db.Model):
    __tablename__ = "login_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64))
    ip_address: Mapped[str] = mapped_column(String(64), index=True)
    success: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class AppSetting(db.Model):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)


class AuditLog(db.Model):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(32), index=True)  # create/update/approve/reject/reverse/...
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    entity_id: Mapped[str | None] = mapped_column(String(40))
    summary: Mapped[str | None] = mapped_column(String(255))
    before: Mapped[str | None] = mapped_column(Text)  # JSON
    after: Mapped[str | None] = mapped_column(Text)  # JSON
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    actor = relationship("User")


# ---------------------------------------------------------------- masters

class AcademicSession(db.Model):
    """Academic session June..April; also the receipt-numbering year."""
    __tablename__ = "academic_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    start_year: Mapped[int] = mapped_column(Integer, unique=True)
    label: Mapped[str] = mapped_column(String(16), unique=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    is_closed: Mapped[bool] = mapped_column(Boolean, default=False)
    # Created ahead of time (e.g. in May) and not started yet: no billing, balances not brought forward.
    is_upcoming: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Owner-only switch: a closed session normally refuses new payments and edits.
    allow_changes: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    @property
    def state(self) -> str:
        """'current' | 'upcoming' | 'past'."""
        if self.is_current:
            return "current"
        if self.is_upcoming:
            return "upcoming"
        return "past"

    @property
    def read_only(self) -> bool:
        """Closed sessions refuse payments and edits unless the owner allowed changes."""
        return bool(self.is_closed and not self.allow_changes)

    @property
    def end_date(self) -> date:
        """Last day of the session year (31 May): May has no fee but belongs to the session."""
        return date(self.start_year + 1, 5, 31)

    @classmethod
    def build(cls, start_year: int, **kw):
        return cls(start_year=start_year, label=session_label(start_year), **kw)

    @property
    def months(self) -> list[date]:
        return session_months(self.start_year)

    @property
    def short(self) -> str:
        return session_short(self.start_year)

    @property
    def start_date(self) -> date:
        return self.months[0]

    @property
    def end_month(self) -> date:
        return self.months[-1]


class Driver(db.Model):
    __tablename__ = "drivers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    license_no: Mapped[str | None] = mapped_column(String(40))
    license_expiry: Mapped[date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    buses = relationship("Bus", back_populates="driver", foreign_keys="Bus.driver_id")


class Conductor(db.Model):
    __tablename__ = "conductors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Bus(db.Model):
    __tablename__ = "buses"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)  # short name used in the old app
    registration_no: Mapped[str | None] = mapped_column(String(20), unique=True)
    capacity: Mapped[int | None] = mapped_column(Integer)
    insurance_no: Mapped[str | None] = mapped_column(String(60))
    insurance_expiry: Mapped[date | None] = mapped_column(Date)
    permit_no: Mapped[str | None] = mapped_column(String(60))
    permit_expiry: Mapped[date | None] = mapped_column(Date)
    fitness_no: Mapped[str | None] = mapped_column(String(60))
    fitness_expiry: Mapped[date | None] = mapped_column(Date)
    puc_no: Mapped[str | None] = mapped_column(String(60))
    puc_expiry: Mapped[date | None] = mapped_column(Date)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"), index=True)
    conductor_id: Mapped[int | None] = mapped_column(ForeignKey("conductors.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    driver = relationship("Driver", back_populates="buses", foreign_keys=[driver_id])
    conductor = relationship("Conductor")

    @property
    def label(self):
        return f"{self.name} ({self.registration_no})" if self.registration_no else self.name


class Route(db.Model):
    __tablename__ = "routes"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"))
    reference_fee: Mapped[Decimal | None] = mapped_column(Money)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    bus = relationship("Bus")
    stops = relationship("Stop", back_populates="route", order_by="Stop.sequence")


class Stop(db.Model):
    __tablename__ = "stops"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    distance_km: Mapped[Decimal | None] = mapped_column(Km)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    route = relationship("Route", back_populates="stops")
    __table_args__ = (UniqueConstraint("route_id", "name", name="uq_stops_route_name"),)


class Student(db.Model):
    __tablename__ = "students"
    id: Mapped[int] = mapped_column(primary_key=True)
    legacy_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    admission_no: Mapped[str | None] = mapped_column(String(40), unique=True)
    class_name: Mapped[str | None] = mapped_column(String(20))
    division: Mapped[str | None] = mapped_column(String(10))
    parent_name: Mapped[str | None] = mapped_column(String(120))
    parent_phone: Mapped[str | None] = mapped_column(String(20))
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"), index=True)
    route_id: Mapped[int | None] = mapped_column(ForeignKey("routes.id"))
    pickup_stop_id: Mapped[int | None] = mapped_column(ForeignKey("stops.id"))
    drop_stop_id: Mapped[int | None] = mapped_column(ForeignKey("stops.id"))
    trip_type: Mapped[str] = mapped_column(String(20), default="Pickup - Drop")
    distance_km: Mapped[Decimal | None] = mapped_column(Km)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | left
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    bus = relationship("Bus")
    route = relationship("Route")
    pickup_stop = relationship("Stop", foreign_keys=[pickup_stop_id])
    drop_stop = relationship("Stop", foreign_keys=[drop_stop_id])
    enrolments = relationship("StudentEnrolment", back_populates="student", order_by="StudentEnrolment.session_id")
    fee_rates = relationship("StudentFeeRate", back_populates="student", order_by="StudentFeeRate.effective_from")

    __table_args__ = (CheckConstraint("status IN ('active','left')", name="status_valid"),)

    @property
    def class_division(self):
        return "-".join(x for x in (self.class_name, self.division) if x) or "-"


class StudentEnrolment(db.Model):
    """A student's billing parameters for one session (old app: per-session student row)."""
    __tablename__ = "student_enrolments"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("academic_sessions.id"), index=True)
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"), index=True)
    route_id: Mapped[int | None] = mapped_column(ForeignKey("routes.id"))
    join_month: Mapped[date] = mapped_column(Date)
    end_month: Mapped[date | None] = mapped_column(Date)  # "fee till" month, NULL = April
    # Class in this session (NULL = not recorded; the student's current class is shown instead).
    class_name: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | left
    # Last billable month for a student who left. NULL with status=left means no monthly billing
    # (e.g. carried forward only for an old balance).
    left_month: Mapped[date | None] = mapped_column(Date)
    left_month_inferred: Mapped[bool] = mapped_column(Boolean, default=False)
    legacy_key: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    student = relationship("Student", back_populates="enrolments")
    session = relationship("AcademicSession")
    bus = relationship("Bus")
    route = relationship("Route")
    pauses = relationship("StudentPause", back_populates="enrolment", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("student_id", "session_id", name="uq_enrolment_student_session"),
                      CheckConstraint("status IN ('active','left')", name="status_valid"))

    @property
    def paused_months(self) -> list[date]:
        return sorted(p.month for p in self.pauses)


class StudentPause(db.Model):
    __tablename__ = "student_pauses"
    id: Mapped[int] = mapped_column(primary_key=True)
    enrolment_id: Mapped[int] = mapped_column(ForeignKey("student_enrolments.id"), index=True)
    month: Mapped[date] = mapped_column(Date)
    enrolment = relationship("StudentEnrolment", back_populates="pauses")
    __table_args__ = (UniqueConstraint("enrolment_id", "month", name="uq_pause_enrolment_month"),)


# ---------------------------------------------------------------- fees

class FeeSlab(db.Model):
    """Distance slab: min_km <= distance < max_km (max NULL = no upper bound) -> monthly fee,
    from effective_from onwards (latest effective version wins)."""
    __tablename__ = "fee_slabs"
    id: Mapped[int] = mapped_column(primary_key=True)
    min_km: Mapped[Decimal] = mapped_column(Km)
    max_km: Mapped[Decimal | None] = mapped_column(Km)
    monthly_fee: Mapped[Decimal] = mapped_column(Money)
    effective_from: Mapped[date] = mapped_column(Date, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(String(255))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (CheckConstraint("monthly_fee >= 0", name="fee_nonneg"),)


class StudentFeeRate(db.Model):
    """Versioned per-student fee terms: an override of the slab fee (NULL = use slab)
    and a recurring monthly discount, effective from a month onwards."""
    __tablename__ = "student_fee_rates"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    effective_from: Mapped[date] = mapped_column(Date)
    monthly_fee: Mapped[Decimal | None] = mapped_column(Money)
    monthly_discount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    reason: Mapped[str | None] = mapped_column(String(255))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    student = relationship("Student", back_populates="fee_rates")
    created_by = relationship("User")
    __table_args__ = (CheckConstraint("monthly_discount >= 0", name="discount_nonneg"),)


class FeeCharge(db.Model):
    __tablename__ = "fee_charges"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("academic_sessions.id"), index=True)
    enrolment_id: Mapped[int] = mapped_column(ForeignKey("student_enrolments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # monthly | opening
    period: Mapped[date] = mapped_column(Date, index=True)  # month; opening = session start
    base_amount: Mapped[Decimal] = mapped_column(Money)
    discount_amount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Money)  # net billed = base - recurring discount
    rate_source: Mapped[str | None] = mapped_column(String(40))
    void: Mapped[bool] = mapped_column(Boolean, default=False)
    void_reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    student = relationship("Student")
    session = relationship("AcademicSession")
    enrolment = relationship("StudentEnrolment")
    allocations = relationship("PaymentAllocation", back_populates="charge")
    adjustments = relationship("FeeAdjustment", back_populates="charge")

    __table_args__ = (UniqueConstraint("enrolment_id", "kind", "period", name="uq_charge_enrolment_kind_period"),
                      CheckConstraint("kind IN ('monthly','opening')", name="kind_valid"),
                      CheckConstraint("amount >= 0", name="amount_nonneg"))

    @property
    def settled(self) -> Decimal:
        return (sum((a.amount for a in self.allocations if a.released_at is None), D(0))
                + sum((a.amount for a in self.adjustments if a.reversed_at is None), D(0)))

    @property
    def outstanding(self) -> Decimal:
        return D(0) if self.void else max(D(0), self.amount - self.settled)


class FeeAdjustment(db.Model):
    """Non-cash settlement of a charge: one-off discount, waiver, or carry-forward closure."""
    __tablename__ = "fee_adjustments"
    id: Mapped[int] = mapped_column(primary_key=True)
    charge_id: Mapped[int] = mapped_column(ForeignKey("fee_charges.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # discount | waiver | carry_forward
    amount: Mapped[Decimal] = mapped_column(Money)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"), index=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime)

    charge = relationship("FeeCharge", back_populates="adjustments")
    payment = relationship("Payment", back_populates="adjustments")
    __table_args__ = (CheckConstraint("amount > 0", name="amount_pos"),
                      CheckConstraint("kind IN ('discount','waiver','carry_forward')", name="kind_valid"))


# ---------------------------------------------------------------- payments

class ReceiptCounter(db.Model):
    """One row per receipt series (e.g. 'BS/2026-27'). Incremented atomically with
    UPDATE ... RETURNING, which row-locks on PostgreSQL and takes the write lock on SQLite."""
    __tablename__ = "receipt_counters"
    id: Mapped[int] = mapped_column(primary_key=True)
    series: Mapped[str] = mapped_column(String(32), unique=True)
    last_no: Mapped[int] = mapped_column(Integer, default=0)


class Payment(db.Model):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(32), unique=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("academic_sessions.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    discount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))  # one-off discount given with it
    mode: Mapped[str] = mapped_column(String(16))
    reference: Mapped[str | None] = mapped_column(String(120))
    paid_on: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | reversed
    source: Mapped[str] = mapped_column(String(10), default="counter")  # counter | driver | legacy
    legacy_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    signature: Mapped[str | None] = mapped_column(String(255), index=True)
    # Unallocated remainder of a held payment is not auto-applied (e.g. legacy over-settlement).
    credit_hold: Mapped[bool] = mapped_column(Boolean, default=False)
    balance_before: Mapped[Decimal | None] = mapped_column(Money)
    balance_after: Mapped[Decimal | None] = mapped_column(Money)
    notes: Mapped[str | None] = mapped_column(Text)
    received_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    collected_by_name: Mapped[str | None] = mapped_column(String(120))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    session = relationship("AcademicSession")
    student = relationship("Student")
    allocations = relationship("PaymentAllocation", back_populates="payment")
    adjustments = relationship("FeeAdjustment", back_populates="payment")
    reversal = relationship("PaymentReversal", back_populates="payment", uselist=False)
    received_by = relationship("User", foreign_keys=[received_by_user_id])
    created_by = relationship("User", foreign_keys=[created_by_id])
    submission = relationship("PaymentSubmission", primaryjoin="Payment.id == foreign(PaymentSubmission.payment_id)",
                              uselist=False, viewonly=True)

    __table_args__ = (CheckConstraint("amount >= 0", name="amount_nonneg"),
                      CheckConstraint("status IN ('active','reversed')", name="status_valid"))

    @property
    def mode_label(self):
        return mode_label(self.mode)

    @property
    def allocated(self) -> Decimal:
        return sum((a.amount for a in self.allocations if a.released_at is None), D(0))

    @property
    def settled_credit(self) -> Decimal:
        """Held credit refunded or written off (CreditSettlement)."""
        return sum((s.amount for s in getattr(self, "settlements", []) or []), D(0))

    @property
    def unallocated(self) -> Decimal:
        return D(0) if self.status != "active" else self.amount - self.allocated - self.settled_credit


class PaymentAllocation(db.Model):
    __tablename__ = "payment_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), index=True)
    charge_id: Mapped[int] = mapped_column(ForeignKey("fee_charges.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    released_at: Mapped[datetime | None] = mapped_column(DateTime)
    release_reason: Mapped[str | None] = mapped_column(String(120))

    payment = relationship("Payment", back_populates="allocations")
    charge = relationship("FeeCharge", back_populates="allocations")
    __table_args__ = (CheckConstraint("amount > 0", name="amount_pos"),)


class PaymentReversal(db.Model):
    __tablename__ = "payment_reversals"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), unique=True)
    reason: Mapped[str] = mapped_column(String(255))
    reversed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reversed_by_name: Mapped[str | None] = mapped_column(String(120))  # legacy deletedByName
    reversed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    legacy: Mapped[bool] = mapped_column(Boolean, default=False)

    payment = relationship("Payment", back_populates="reversal")
    reversed_by = relationship("User")


class PaymentSubmission(db.Model):
    """Driver-reported collection awaiting admin verification. Never an official record."""
    __tablename__ = "payment_submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    driver_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    discount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    mode: Mapped[str] = mapped_column(String(16))
    reference: Mapped[str | None] = mapped_column(String(120))
    paid_on: Mapped[date] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    reject_reason: Mapped[str | None] = mapped_column(String(255))
    approved_amount: Mapped[Decimal | None] = mapped_column(Money)
    approved_discount: Mapped[Decimal | None] = mapped_column(Money)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"))

    driver_user = relationship("User", foreign_keys=[driver_user_id])
    resolved_by = relationship("User", foreign_keys=[resolved_by_id])
    student = relationship("Student")
    payment = relationship("Payment", foreign_keys=[payment_id])

    __table_args__ = (CheckConstraint("status IN ('pending','approved','rejected')", name="status_valid"),
                      CheckConstraint("amount > 0", name="amount_pos"))

    @property
    def mode_label(self):
        return mode_label(self.mode)


# ================================================================ Milestone 2
# Uploads, fuel, expenses, accounts (double-entry journal).

class StoredFile(db.Model):
    """An uploaded file. Bytes live in the storage backend (local disk now, S3-compatible later);
    they are only ever served through permission-checked routes."""
    __tablename__ = "stored_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    original_name: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(80))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)  # of the bytes as uploaded
    kind: Mapped[str] = mapped_column(String(20))  # fuel_bill | odometer | expense_bill
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    uploaded_by = relationship("User")


class Odo(types.TypeDecorator):
    """Odometer / litres / rate: Numeric(12,3) as Decimal."""
    impl = Numeric(12, 3)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None or value == "":
            return None
        return str(Decimal(str(value))) if dialect.name == "sqlite" else Decimal(str(value))

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(str(value)).quantize(Decimal("0.001"))


class FuelEntry(db.Model):
    __tablename__ = "fuel_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    bus_id: Mapped[int] = mapped_column(ForeignKey("buses.id"), index=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"))
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    # draft (driver still reviewing OCR) | pending | approved | rejected
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)
    fill_date: Mapped[date | None] = mapped_column(Date, index=True)
    pump_name: Mapped[str | None] = mapped_column(String(120))
    bill_no: Mapped[str | None] = mapped_column(String(60))
    fuel_type: Mapped[str | None] = mapped_column(String(20))
    litres: Mapped[Decimal | None] = mapped_column(Odo)
    rate: Mapped[Decimal | None] = mapped_column(Odo)
    amount: Mapped[Decimal | None] = mapped_column(Money)
    odometer_km: Mapped[Decimal | None] = mapped_column(Odo)
    full_tank: Mapped[bool | None] = mapped_column(Boolean)  # NULL = unknown (legacy)
    bill_file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    odometer_file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    ocr_provider: Mapped[str | None] = mapped_column(String(40))
    ocr_json: Mapped[str | None] = mapped_column(Text)  # raw extracted fields + confidence
    ocr_error: Mapped[str | None] = mapped_column(String(255))
    driver_notes: Mapped[str | None] = mapped_column(Text)
    odometer_override_reason: Mapped[str | None] = mapped_column(String(255))
    duplicate_override_reason: Mapped[str | None] = mapped_column(String(255))
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    reject_reason: Mapped[str | None] = mapped_column(String(255))
    legacy_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    client_key: Mapped[str | None] = mapped_column(String(64), unique=True)  # offline replay idempotency
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    bus = relationship("Bus")
    driver = relationship("Driver")
    submitted_by = relationship("User", foreign_keys=[submitted_by_id])
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_id])
    bill_file = relationship("StoredFile", foreign_keys=[bill_file_id])
    odometer_file = relationship("StoredFile", foreign_keys=[odometer_file_id])
    expense = relationship("Expense", back_populates="fuel_entry", uselist=False)

    __table_args__ = (CheckConstraint("status IN ('draft','pending','approved','rejected')", name="status_valid"),)


class OdometerReading(db.Model):
    """The driver's odometer reading at the start and at the end of each day (photo + number).
    Km run that day = end - start; a start that differs from the previous reading is flagged (services/odometer.py)."""
    __tablename__ = "odometer_readings"
    id: Mapped[int] = mapped_column(primary_key=True)
    bus_id: Mapped[int] = mapped_column(ForeignKey("buses.id"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(5))  # start | end
    km: Mapped[Decimal] = mapped_column(Odo)
    photo_file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"))
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    corrected_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    correction_reason: Mapped[str | None] = mapped_column(String(255))
    driver_edited_at: Mapped[datetime | None] = mapped_column(DateTime)  # the driver fixed it the same day (audit log)
    added_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # entered by the office (item 22)
    added_reason: Mapped[str | None] = mapped_column(String(255))
    client_key: Mapped[str | None] = mapped_column(String(64), unique=True)  # offline replay idempotency
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    bus = relationship("Bus")
    photo_file = relationship("StoredFile")
    submitted_by = relationship("User", foreign_keys=[submitted_by_id])
    corrected_by = relationship("User", foreign_keys=[corrected_by_id])
    added_by = relationship("User", foreign_keys=[added_by_id])
    driver = relationship("Driver")

    __table_args__ = (UniqueConstraint("bus_id", "day", "kind", name="uq_odometer_bus_day_kind"),
                      CheckConstraint("kind IN ('start','end')", name="kind_valid"),
                      CheckConstraint("km >= 0", name="km_nonneg"))


class ExpenseCategory(db.Model):
    __tablename__ = "expense_categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    # insurance | permit | fitness | puc: approving an expense in this category may update that bus document
    document_field: Mapped[str | None] = mapped_column(String(20))
    is_fuel: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)


class Account(db.Model):
    """Chart of accounts. kind: asset (Cash/Bank/UPI - money you hold), income, expense, equity."""
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(10))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (CheckConstraint("kind IN ('asset','income','expense','equity')", name="kind_valid"),)


class Expense(db.Model):
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    expense_date: Mapped[date] = mapped_column(Date, index=True)
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"), index=True)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("drivers.id"))
    category_id: Mapped[int] = mapped_column(ForeignKey("expense_categories.id"))
    amount: Mapped[Decimal] = mapped_column(Money)
    description: Mapped[str | None] = mapped_column(Text)
    vendor: Mapped[str | None] = mapped_column(String(120))
    bill_file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    # pending | approved | rejected | reversed
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    paid_from_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    source: Mapped[str] = mapped_column(String(10), default="admin")  # admin | driver | fuel | legacy
    fuel_entry_id: Mapped[int | None] = mapped_column(ForeignKey("fuel_entries.id"), unique=True)
    document_no: Mapped[str | None] = mapped_column(String(60))
    document_expiry: Mapped[date | None] = mapped_column(Date)
    corrects_expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id"))
    # The service & maintenance entry this expense pays for (services/maintenance.py keeps them in sync). An edited
    # entry reverses its expense and creates a new one, so several rows may point here; at most one is approved.
    service_entry_id: Mapped[int | None] = mapped_column(ForeignKey("service_entries.id"), index=True)
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    reject_reason: Mapped[str | None] = mapped_column(String(255))
    reversal_reason: Mapped[str | None] = mapped_column(String(255))
    reversed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime)
    legacy_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    client_key: Mapped[str | None] = mapped_column(String(64), unique=True)  # offline replay idempotency
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    bus = relationship("Bus")
    driver = relationship("Driver")
    category = relationship("ExpenseCategory")
    bill_file = relationship("StoredFile")
    paid_from = relationship("Account")
    fuel_entry = relationship("FuelEntry", back_populates="expense")
    submitted_by = relationship("User", foreign_keys=[submitted_by_id])
    approved_by = relationship("User", foreign_keys=[approved_by_id])
    reversed_by = relationship("User", foreign_keys=[reversed_by_id])
    corrects = relationship("Expense", remote_side=[id])
    service_entry = relationship("ServiceEntry", foreign_keys=[service_entry_id])

    __table_args__ = (CheckConstraint("amount > 0", name="amount_pos"),
                      CheckConstraint("status IN ('pending','approved','rejected','reversed')", name="status_valid"))


class Transfer(db.Model):
    """Money moved between accounts (cash deposited to bank, cash handed to owner, ...)."""
    __tablename__ = "transfers"
    id: Mapped[int] = mapped_column(primary_key=True)
    transfer_date: Mapped[date] = mapped_column(Date)
    from_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    to_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    amount: Mapped[Decimal] = mapped_column(Money)
    reference: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"))
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | reversed
    reversal_reason: Mapped[str | None] = mapped_column(String(255))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    from_account = relationship("Account", foreign_keys=[from_account_id])
    to_account = relationship("Account", foreign_keys=[to_account_id])
    bus = relationship("Bus")
    created_by = relationship("User")
    __table_args__ = (CheckConstraint("amount > 0", name="amount_pos"),)


class JournalEntry(db.Model):
    """One balanced posting. `source` is unique (e.g. 'payment:12', 'expense-reversal:5'),
    which makes posting idempotent."""
    __tablename__ = "journal_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_date: Mapped[date] = mapped_column(Date, index=True)
    source: Mapped[str] = mapped_column(String(60), unique=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # fee | fee_reversal | expense | expense_reversal | transfer | transfer_reversal
    description: Mapped[str | None] = mapped_column(String(255))
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"), index=True)
    expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id"), index=True)
    transfer_id: Mapped[int | None] = mapped_column(ForeignKey("transfers.id"), index=True)
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    lines = relationship("JournalLine", back_populates="entry", cascade="all, delete-orphan")
    payment = relationship("Payment")
    expense = relationship("Expense")
    transfer = relationship("Transfer")
    bus = relationship("Bus")


class JournalLine(db.Model):
    __tablename__ = "journal_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    debit: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    credit: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("expense_categories.id"))

    entry = relationship("JournalEntry", back_populates="lines")
    account = relationship("Account")
    category = relationship("ExpenseCategory")
    __table_args__ = (CheckConstraint("debit >= 0 AND credit >= 0", name="nonneg"),)


class OpeningBalance(db.Model):
    __tablename__ = "opening_balances"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    session_id: Mapped[int] = mapped_column(ForeignKey("academic_sessions.id"))
    amount: Mapped[Decimal] = mapped_column(Money)
    entered_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    entered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    account = relationship("Account")
    __table_args__ = (UniqueConstraint("account_id", "session_id", name="uq_opening_account_session"),)


class Reconciliation(db.Model):
    __tablename__ = "reconciliations"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    as_of: Mapped[date] = mapped_column(Date)
    counted_amount: Mapped[Decimal] = mapped_column(Money)
    system_balance: Mapped[Decimal] = mapped_column(Money)
    difference: Mapped[Decimal] = mapped_column(Money)  # counted - system
    note: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    account = relationship("Account")
    created_by = relationship("User")


class StopFee(db.Model):
    """Monthly fee for a stop, versioned by effective-from month (the owner's fixed fee list).
    A student's fee = their override if they have one, otherwise their pickup stop's fee."""
    __tablename__ = "stop_fees"
    id: Mapped[int] = mapped_column(primary_key=True)
    stop_id: Mapped[int] = mapped_column(ForeignKey("stops.id"), index=True)
    monthly_fee: Mapped[Decimal] = mapped_column(Money)
    effective_from: Mapped[date] = mapped_column(Date)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    stop = relationship("Stop", back_populates="fees")
    __table_args__ = (CheckConstraint("monthly_fee >= 0", name="fee_nonneg"),)


Stop.fees = relationship("StopFee", back_populates="stop", order_by="StopFee.effective_from")


class CreditSettlement(db.Model):
    """How held credit on a payment was settled: refunded to the parent (money out of an account)
    or written off (kept as income). Reduces the payment's unallocated credit; never deleted."""
    __tablename__ = "credit_settlements"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # refund | write_off
    amount: Mapped[Decimal] = mapped_column(Money)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    reference: Mapped[str | None] = mapped_column(String(120))
    reason: Mapped[str] = mapped_column(String(255))
    settled_on: Mapped[date] = mapped_column(Date)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    payment = relationship("Payment", back_populates="settlements")
    account = relationship("Account")
    created_by = relationship("User")
    __table_args__ = (CheckConstraint("amount > 0", name="amount_pos"),
                      CheckConstraint("kind IN ('refund','write_off')", name="kind_valid"))


Payment.settlements = relationship("CreditSettlement", back_populates="payment")


# ================================================================ Milestone 3
# Background jobs, WhatsApp, Web Push, AI assistant audit.

class Job(db.Model):
    """DB-backed job queue (run by `flask run-worker`). Rows are kept as a record."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)  # queued|running|done|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class WhatsAppTemplate(db.Model):
    """Maps an app message type to the Meta-approved template name + language."""
    __tablename__ = "whatsapp_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(30), unique=True)
    meta_name: Mapped[str | None] = mapped_column(String(120))
    language: Mapped[str] = mapped_column(String(10), default="en")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class WhatsAppMessage(db.Model):
    __tablename__ = "whatsapp_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    direction: Mapped[str] = mapped_column(String(3), default="out")  # out | in
    student_id: Mapped[int | None] = mapped_column(ForeignKey("students.id"), index=True)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"))
    phone: Mapped[str | None] = mapped_column(String(20), index=True)  # E.164
    template_key: Mapped[str | None] = mapped_column(String(30), index=True)
    params: Mapped[str | None] = mapped_column(Text)  # JSON list of body variables
    body: Mapped[str | None] = mapped_column(Text)  # rendered preview (out) or text received (in)
    # queued | sending | sent | delivered | read | failed | skipped | received
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)
    skip_reason: Mapped[str | None] = mapped_column(String(60))
    error: Mapped[str | None] = mapped_column(Text)
    wa_message_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    batch: Mapped[str | None] = mapped_column(String(40), index=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime)

    student = relationship("Student")
    payment = relationship("Payment")
    created_by = relationship("User")


class WhatsAppOptOut(db.Model):
    __tablename__ = "whatsapp_opt_outs"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    note: Mapped[str | None] = mapped_column(String(255))


class PushSubscription(db.Model):
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    endpoint: Mapped[str] = mapped_column(String(600), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # The push service's answer to the last notification sent to this phone (201 = accepted).
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_push_status: Mapped[int | None] = mapped_column(Integer)
    user = relationship("User")


class AiAudit(db.Model):
    """Every assistant question, tool call (name, args, rows) and answer."""
    __tablename__ = "ai_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str | None] = mapped_column(String(20))
    question: Mapped[str] = mapped_column(Text)
    tool_calls: Mapped[str | None] = mapped_column(Text)  # JSON [{name, args, rows}]
    answer: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(15), default="ok")  # ok | ungrounded | error | not_configured
    ungrounded: Mapped[str | None] = mapped_column(Text)  # figures not found in tool output
    model: Mapped[str | None] = mapped_column(String(60))
    # Token usage summed over the question's API calls (rounds); cost is estimated from these.
    api_calls: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    user = relationship("User")
    actions = relationship("AiAction", back_populates="audit")


class AiAction(db.Model):
    """A write action the assistant PROPOSED. It runs only when an authorised user confirms it
    through the normal permission-checked endpoint."""
    __tablename__ = "ai_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("ai_audit.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # approve_submission | reject_submission | send_reminders
    params: Mapped[str] = mapped_column(Text)  # JSON
    summary: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(10), default="proposed")  # proposed | confirmed | failed
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    result: Mapped[str | None] = mapped_column(String(255))
    audit = relationship("AiAudit", back_populates="actions")
    confirmed_by = relationship("User")


class PaymentMode(db.Model):
    """Payment methods. Built-in: cash, upi, bank_transfer, cheque, other (legacy, unclassified).
    Admins may add more. Each mode posts to one asset account (configurable)."""
    __tablename__ = "payment_modes"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    label: Mapped[str] = mapped_column(String(40))
    account_code: Mapped[str] = mapped_column(String(30))
    needs_reference: Mapped[bool] = mapped_column(Boolean, default=False)
    selectable: Mapped[bool] = mapped_column(Boolean, default=True)  # offered for new payments
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)


# ================================================================ Vehicle documents, service & maintenance

DOC_TYPES = ("rc", "insurance", "permit", "fitness", "puc", "road_tax", "other")
DOC_TYPE_LABELS = {"rc": N_("RC (registration)"), "insurance": N_("Insurance"), "permit": N_("Permit / school bus permit"),
                   "fitness": N_("Fitness certificate"), "puc": N_("PUC"), "road_tax": N_("Road tax"), "other": N_("Other")}


class VehicleDocument(db.Model):
    """One version of a bus document (RC, insurance, permit, ...). Renewing adds a new current version and keeps the
    old one (is_current False, superseded_by_id set) for history. Files live in the separate documents storage area
    and are served only to the roles with documents.view (services/documents.py)."""
    __tablename__ = "vehicle_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    bus_id: Mapped[int] = mapped_column(ForeignKey("buses.id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(12))
    custom_name: Mapped[str | None] = mapped_column(String(80))  # the name of an "other" document
    number: Mapped[str | None] = mapped_column(String(60))
    issue_date: Mapped[date | None] = mapped_column(Date)
    expiry_date: Mapped[date | None] = mapped_column(Date, index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    superseded_by_id: Mapped[int | None] = mapped_column(ForeignKey("vehicle_documents.id"))
    source: Mapped[str] = mapped_column(String(10), default="office")  # office | migrated | expense
    expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id"))  # renewal recorded from an expense
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    bus = relationship("Bus")
    created_by = relationship("User", foreign_keys=[created_by_id])
    updated_by = relationship("User", foreign_keys=[updated_by_id])
    files = relationship("VehicleDocumentFile", order_by="VehicleDocumentFile.position", cascade="all, delete-orphan")

    __table_args__ = (CheckConstraint("doc_type IN ('rc','insurance','permit','fitness','puc','road_tax','other')",
                                      name="doc_type_valid"),)

    @property
    def type_label(self) -> str:
        if self.doc_type == "other" and self.custom_name:
            return self.custom_name
        return _(DOC_TYPE_LABELS.get(self.doc_type, self.doc_type))


class VehicleDocumentFile(db.Model):
    """A page of a document: a photo or a PDF (several per document)."""
    __tablename__ = "vehicle_document_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("vehicle_documents.id"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"))
    position: Mapped[int] = mapped_column(Integer, default=1)

    file = relationship("StoredFile")


SERVICE_TYPES = ("regular", "repair", "tyres", "battery", "oil", "brakes", "body", "other")
SERVICE_TYPE_LABELS = {"regular": N_("Regular service"), "repair": N_("Repair"), "tyres": N_("Tyres"),
                       "battery": N_("Battery"), "oil": N_("Oil change"), "brakes": N_("Brakes"),
                       "body": N_("Body work"), "other": N_("Other")}


class ServiceEntry(db.Model):
    """A service or repair of a bus. An entry with an amount has exactly one approved expense
    (Expense.service_entry_id), created and kept in sync by services/maintenance.py."""
    __tablename__ = "service_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    bus_id: Mapped[int] = mapped_column(ForeignKey("buses.id"), index=True)
    service_date: Mapped[date] = mapped_column(Date, index=True)
    service_type: Mapped[str] = mapped_column(String(10))
    garage: Mapped[str | None] = mapped_column(String(120))
    odometer_km: Mapped[Decimal | None] = mapped_column(Odo)
    work_done: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(Money)
    paid_from_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    next_due_date: Mapped[date | None] = mapped_column(Date)
    next_due_km: Mapped[Decimal | None] = mapped_column(Odo)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    bus = relationship("Bus")
    paid_from = relationship("Account")
    created_by = relationship("User", foreign_keys=[created_by_id])
    files = relationship("ServiceEntryFile", order_by="ServiceEntryFile.position", cascade="all, delete-orphan")

    __table_args__ = (CheckConstraint("service_type IN ('regular','repair','tyres','battery','oil','brakes','body','other')",
                                      name="service_type_valid"),
                      CheckConstraint("amount IS NULL OR amount > 0", name="amount_pos"))

    @property
    def type_label(self) -> str:
        return _(SERVICE_TYPE_LABELS.get(self.service_type, self.service_type))


class ServiceEntryFile(db.Model):
    """A bill photo or PDF of a service entry (several allowed)."""
    __tablename__ = "service_entry_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("service_entries.id"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"))
    position: Mapped[int] = mapped_column(Integer, default=1)

    file = relationship("StoredFile")


# ================================================================ Notification centre (item 21)

class Notification(db.Model):
    """One event for the owner's notification centre and phone (services/notifications.py). The title and body are
    rendered from `kind` + `params` in the reader's language, so the centre and each push follow the recipient's
    language. Kept 90 days."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    category: Mapped[str] = mapped_column(String(12), index=True)  # fees | drivers | vehicles | system
    kind: Mapped[str] = mapped_column(String(32), index=True)  # payment_recorded, odometer_added, ...
    params: Mapped[str] = mapped_column(Text, default="{}")  # JSON: what the text is made of
    link: Mapped[str | None] = mapped_column(String(255))  # the record (a path in the app)
    perm: Mapped[str] = mapped_column(String(32))  # who may see it: the permission that opens the record
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    bus_id: Mapped[int | None] = mapped_column(ForeignKey("buses.id"), index=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("academic_sessions.id"))
    entity_type: Mapped[str | None] = mapped_column(String(40))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    waiting: Mapped[bool] = mapped_column(Boolean, default=False)  # an item now waiting for approval
    dedupe_key: Mapped[str | None] = mapped_column(String(80), unique=True)  # daily alerts: once per state

    actor = relationship("User")
    bus = relationship("Bus")
    session = relationship("AcademicSession")


class NotificationRead(db.Model):
    """A notification the user has read (above their "mark all read" watermark, kept in their settings)."""
    __tablename__ = "notification_reads"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    notification_id: Mapped[int] = mapped_column(ForeignKey("notifications.id", ondelete="CASCADE"), primary_key=True)
    read_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
