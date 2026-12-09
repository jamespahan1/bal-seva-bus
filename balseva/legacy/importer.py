"""Importer for the old app's transfer CSV (Data -> Export Data, TRANSFER_COLUMNS L:8-18).

Idempotent: every record is keyed by a legacy identifier (session label, bus/route name,
student Id, PaymentKey, user id), so re-running adds only what is new.

Mapping decisions (see docs/LEGACY_IMPORT.md):
- Each STUDENT row becomes a StudentEnrolment of one Student (matched across sessions by Id);
  MonthlyFee becomes a versioned fee override effective from that session's June.
- OpeningBalance -> an 'opening' charge. PAYMENT -> Payment (legacy receipt series in date
  order) allocated to the month it was entered against, exactly as in the old app.
- Settlement above a charge (the old app ignored it) is kept as *held* credit on the payment,
  not auto-applied, pending the owner's decision.
- DELETED_PAYMENT -> Payment + PaymentReversal (nothing is lost).
- A student marked Left keeps months up to the left month. The export has no left month, so it
  is inferred as the last month with a payment (flagged), or no monthly billing if none.
- 2025-26 -> 2026-27 carry-forward: old charges are closed with carry_forward adjustments equal to
  the opening balance found in the next session. Students the old app failed to carry (carry > 0
  but missing next session) are created in the next session with that balance (owner decision),
  carrying the old dues only (status left, no monthly billing).
- USER -> users with the argon2 hash kept, no role, forced password change.
- DIESEL and other operational records are reported but not imported (later milestones).
"""
from __future__ import annotations

import csv
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from ..extensions import db
from ..models import (AcademicSession, Bus, Driver, Expense, FeeAdjustment, FeeCharge, FuelEntry, JournalEntry,
                      JournalLine, Payment, PaymentAllocation,
                      PaymentReversal, Route, Stop, Student, StudentEnrolment, StudentFeeRate, StudentPause, User)
from ..money import D, ZERO, inr
from ..months import month_for_name, month_start
from ..services import audit
from ..services.fees import _charges_for, chargeable_months, current_month, rate_for, student_balance
from ..services.payments import format_receipt, next_receipt_number, payment_signature, receipt_series
from . import formulas as old

LEGACY_REASON = "Legacy import"
MODE_MAP = {"cash": "cash", "upi": "upi", "other": "other", "cheque": "cheque", "bank transfer": "bank_transfer"}


class VerificationFailed(RuntimeError):
    pass


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    created: Counter = field(default_factory=Counter)

    def line(self, text=""):
        self.lines.append(text)

    def check(self, label, expected, actual, fmt=str):
        ok = expected == actual
        self.lines.append(f"  [{'OK' if ok else 'FAIL'}] {label}: expected {fmt(expected)}, got {fmt(actual)}")
        if not ok:
            self.failures.append(f"{label}: expected {fmt(expected)}, got {fmt(actual)}")
        return ok

    @property
    def ok(self):
        return not self.failures

    def text(self):
        return "\n".join(self.lines)


def read_rows(path, only_session: str | None = None) -> list[dict]:
    """Rows of a transfer file. only_session keeps that session's rows plus the rows without a session
    (users, current session, diesel): the old app exports every session in one file."""
    rows = _read_rows(path)
    if only_session:
        if only_session not in {r.get("Session") for r in rows}:
            raise ValueError(f"Session {only_session} is not in this file")
        rows = [r for r in rows if not r.get("Session") or r.get("Session") == only_session]
    return rows


def _read_rows(path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if "RecordType" not in (reader.fieldnames or []):
            raise ValueError("Not a Bal Seva transfer file (no RecordType column)")
        rows = []
        for i, row in enumerate(reader):
            row = {k: (v or "").strip() for k, v in row.items() if k}
            row["RecordType"] = row.get("RecordType", "").upper().replace(" ", "_").replace("-", "_")
            row["_index"] = i
            if row["RecordType"]:
                rows.append(row)
    return rows


def _start_year(label: str) -> int:
    return int(label.split("-")[0])


def _parse_date(value: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _parse_dt(value: str) -> datetime | None:
    value = (value or "").strip().replace("Z", "")
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value[:26], fmt)
        except ValueError:
            continue
    return None


def _phone(value):
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else (digits or None)


class Importer:
    def __init__(self, path, actor=None, only_session=None):
        self.rows = read_rows(path, only_session)
        self.only_session = only_session
        self.by_type = defaultdict(list)
        for r in self.rows:
            self.by_type[r["RecordType"]].append(r)
        self.actor = actor
        self.report = Report()
        self.sessions: dict[str, AcademicSession] = {}
        self.students: dict[str, Student] = {}  # legacy Id -> Student
        self.enrolments: dict[tuple[str, str], StudentEnrolment] = {}  # (session, StudentKey) -> enrolment
        self.charge_cache: dict[int, list[FeeCharge]] = {}
        self.inferred_left = 0
        self.unbillable_payments = 0
        self.uncarried_created: list[tuple[str, Decimal]] = []
        self.uncarried_zero = 0
        self.new_students: set[str] = set()  # legacy Ids created by this run (only these get details overwritten)
        self.current_label: str | None = None  # the session that is current after the import
        self.db_next: AcademicSession | None = None  # next session already in the database, not in the file
        self.due_before = ZERO
        self.open_before = ZERO  # unpaid on the file's sessions before the run
        self.uncarried_new_total = ZERO  # opening balances this run created for students the old app did not carry
        self.past_only = False  # every session in the file is older than the database's current session

    # ------------------------------------------------------------ helpers
    def _session_rows(self, rtype, label):
        return [r for r in self.by_type[rtype] if r.get("Session") == label]

    def _charges(self, student: Student):
        if student.id not in self.charge_cache:
            self.charge_cache[student.id] = list(_charges_for(student.id))
        return self.charge_cache[student.id]

    def _get_charge(self, enr: StudentEnrolment, kind, period):
        return next((c for c in self._charges(enr.student) if c.enrolment_id == enr.id and c.kind == kind
                     and c.period == period), None)

    def _make_charge(self, enr: StudentEnrolment, kind, period, amount, source="legacy"):
        charge = self._get_charge(enr, kind, period)
        if charge is None:
            charge = FeeCharge(student_id=enr.student_id, session_id=enr.session_id, enrolment_id=enr.id, kind=kind,
                               period=period, base_amount=D(amount), discount_amount=ZERO, amount=D(amount),
                               rate_source=source)
            db.session.add(charge)
            self._charges(enr.student).append(charge)
            self.report.created["charges"] += 1
        return charge

    # ------------------------------------------------------------ import steps
    def run(self) -> Report:
        labels = sorted({r["Session"] for r in self.rows if r.get("Session")}, key=_start_year)
        file_current = next((r["CurrentSession"] for r in self.by_type["CURRENT_SESSION"] if r.get("CurrentSession")),
                            labels[-1] if labels else None)
        # The file's CurrentSession is only the session selected in the old app when it exported (the old app
        # exports every session whatever is selected). A newer current session already in the database wins:
        # importing an older session's file never makes it current or reopens a closed session.
        db_current = db.session.scalar(select(AcademicSession).where(AcademicSession.is_current.is_(True)))
        current = file_current
        if db_current is not None and (current is None or db_current.start_year >= _start_year(current)):
            current = db_current.label
        if current not in labels and (db_current is None or db_current.label != current):
            current = labels[-1] if labels else None  # the file's current session was filtered out
        self.current_label = current
        self.past_only = bool(labels) and db_current is not None and _start_year(labels[-1]) < db_current.start_year
        self.due_before = _total_due()
        self.open_before = _open_on(labels)
        for label in labels:
            sess = db.session.scalar(select(AcademicSession).where(AcademicSession.label == label))
            if sess is None:
                sess = AcademicSession.build(_start_year(label))
                db.session.add(sess)
                self.report.created["sessions"] += 1
            self.sessions[label] = sess
        db.session.flush()
        if labels:
            nxt_year = _start_year(labels[-1]) + 1
            self.db_next = db.session.scalar(select(AcademicSession).where(AcademicSession.start_year == nxt_year,
                                                                          AcademicSession.is_upcoming.is_(False)))
        for label, sess in self.sessions.items():
            if label == current:
                sess.is_current = True
            elif sess.is_current:
                sess.is_current = False
        if current not in self.sessions and db_current is not None:
            db_current.is_current = True
        self._import_users()
        self._import_buses_routes(labels)
        db.session.flush()
        for label in labels:
            self._import_students(label)
        db.session.flush()
        for label in labels:
            self._materialise_charges(label, current)
        db.session.flush()
        self._import_payments(labels)
        db.session.flush()
        for prev, nxt in zip(labels, labels[1:]):
            self._carry_forward(prev, nxt)
        if labels and self.db_next is not None and self.db_next.label not in self.sessions:
            self._carry_forward(labels[-1], None)  # link to the next session already in the database
        for label, sess in self.sessions.items():
            if _start_year(label) < _start_year(current):
                if not sess.is_closed:
                    sess.closed_at = datetime.now()
                sess.is_closed = True  # never reopened by an import
        db.session.flush()
        self._import_diesel()
        from ..services import ledger
        self.report.created["journal_entries"] += ledger.post_all_missing()
        if not self.report.created["journal_entries"]:
            del self.report.created["journal_entries"]
        db.session.flush()
        audit.record("create", None, f"Legacy import: {dict(self.report.created)}", entity_type="legacy_import",
                     after=dict(self.report.created), actor=self.actor)
        return self.report

    def _import_diesel(self):
        """DIESEL rows -> approved FuelEntry (full tank unknown) + approved fuel Expense. The bill images
        themselves are not in the export. A reading or litres of 0 means 'not recorded'."""
        from ..services import ledger
        from ..services.expenses import fuel_category
        for r in self.by_type["DIESEL"]:
            key = "diesel-" + hashlib.sha1("|".join(r.get(k, "") for k in (
                "Vehicle", "ExpenseDate", "OdometerReading", "Liters", "Amount", "StoredFile")).encode()).hexdigest()[:20]
            if db.session.scalar(select(FuelEntry).where(FuelEntry.legacy_key == key)):
                continue
            bus = db.session.scalar(select(Bus).where(Bus.name == r.get("Vehicle")))
            if bus is None:
                self.report.failures.append("DIESEL row for a vehicle that is not a known bus")
                continue
            odo, litres = old.num(r.get("OdometerReading")), old.num(r.get("Liters"))
            when = _parse_date(r.get("ExpenseDate"))
            entry = FuelEntry(bus_id=bus.id, driver_id=bus.driver_id, status="approved", fill_date=when,
                              litres=litres or None, odometer_km=odo or None, amount=old.num(r.get("Amount")),
                              full_tank=None, legacy_key=key, ocr_provider="legacy",
                              driver_notes=("Legacy import; bill file not in export: " + (r.get("StoredFile") or ""))[:500])
            db.session.add(entry)
            db.session.flush()
            exp = Expense(expense_date=when, bus_id=bus.id, driver_id=bus.driver_id, category_id=fuel_category().id,
                          amount=entry.amount, status="approved", source="legacy", fuel_entry_id=entry.id,
                          paid_from_account_id=ledger.account("cash").id, legacy_key=key,
                          description="Diesel (legacy import)" + (f", {r.get('Note')}" if r.get("Note") else ""),
                          approved_at=datetime.now())
            db.session.add(exp)
            db.session.flush()
            self.report.created["fuel_entries"] += 1

    def _import_users(self):
        for r in self.by_type["USER"]:
            uid = r.get("UserId")
            if not uid or db.session.scalar(select(User).where(User.legacy_user_id == uid)):
                continue
            username = uid
            if db.session.scalar(select(User).where(func.lower(User.username) == uid.lower())):
                username = f"legacy-{uid}"
            db.session.add(User(username=username[:64], name=r.get("DisplayName") or uid, legacy_user_id=uid,
                                password_hash=r.get("PasswordHash") or "!", role=None, must_change_password=True,
                                active=old.is_true(r.get("Active"))))
            self.report.created["users"] += 1

    def _import_buses_routes(self, labels):
        drivers = {}
        for label in labels:  # later sessions win
            for r in self._session_rows("BUS", label):
                dname = r.get("DriverName")
                driver = None
                if dname:
                    driver = drivers.get(dname.lower()) or db.session.scalar(
                        select(Driver).where(func.lower(Driver.name) == dname.lower()))
                    if driver is None:
                        driver = Driver(name=dname, phone=_phone(r.get("DriverPhone")))
                        db.session.add(driver)
                        self.report.created["drivers"] += 1
                    elif r.get("DriverPhone") and not driver.phone:
                        driver.phone = _phone(r.get("DriverPhone"))
                    drivers[dname.lower()] = driver
                bus = db.session.scalar(select(Bus).where(Bus.name == r["Name"]))
                if bus is None:
                    bus = Bus(name=r["Name"], notes="Imported from the old app; add registration and documents.")
                    db.session.add(bus)
                    self.report.created["buses"] += 1
                if driver is not None and bus.driver_id is None:
                    db.session.flush()
                    bus.driver_id = driver.id
            for r in self._session_rows("STOP", label):
                route = db.session.scalar(select(Route).where(Route.name == r["Name"]))
                if route is None:
                    route = Route(name=r["Name"], notes="Imported from the old app (old 'stop').")
                    db.session.add(route)
                    db.session.flush()
                    db.session.add(Stop(route_id=route.id, name=r["Name"], sequence=1))
                    self.report.created["routes"] += 1

    def _import_students(self, label):
        sess = self.sessions[label]
        buses = {b.name: b for b in db.session.scalars(select(Bus))}
        routes = {r.name: r for r in db.session.scalars(select(Route))}
        for r in self._session_rows("STUDENT", label):
            lid = r.get("Id") or "legacy-" + hashlib.sha1(old.student_key(r).encode()).hexdigest()[:12]
            student = self.students.get(lid) or db.session.scalar(select(Student).where(Student.legacy_id == lid))
            bus, route = buses.get(r.get("Bus")), routes.get(r.get("Stop"))
            stop = route.stops[0] if route is not None and route.stops else None
            left = old.is_true(r.get("Left"))
            if student is None:
                student = Student(legacy_id=lid, name=r["Name"], status="active")
                db.session.add(student)
                self.report.created["students"] += 1
                self.new_students.add(lid)
            if lid in self.new_students:
                # Within this import later sessions overwrite the current details. A student who was already in
                # the database keeps the details the office has (an older session's file never overwrites them).
                student.name = r["Name"]
                student.bus, student.route, student.pickup_stop = bus, route, stop
                student.trip_type = r.get("TripType") if r.get("TripType") in ("Pickup - Drop", "Pickup Only",
                                                                             "Drop Only") else "Pickup - Drop"
                student.status = "left" if left else "active"
            for attr, col in (("class_name", "Class"), ("admission_no", "CardNumber"), ("parent_phone", "Phone")):
                if r.get(col) and not getattr(student, attr):
                    setattr(student, attr, r[col])
            db.session.flush()
            self.students[lid] = student
            enr = db.session.scalar(select(StudentEnrolment).where(StudentEnrolment.student_id == student.id,
                                                                   StudentEnrolment.session_id == sess.id))
            if enr is None:
                end = old.billing_end_month(r)
                enr = StudentEnrolment(student=student, session=sess, bus=bus, route=route,
                                       join_month=month_for_name(sess.start_year, old.joining_month(r)),
                                       end_month=month_for_name(sess.start_year, end) if end else None,
                                       status="left" if left else "active", legacy_key=old.student_key(r))
                for m in old.normalize_paused(r.get("PausedMonths")):
                    enr.pauses.append(StudentPause(month=month_for_name(sess.start_year, m)))
                db.session.add(enr)
                db.session.flush()
                self.report.created["enrolments"] += 1
            if not enr.class_name and r.get("Class"):
                enr.class_name = r["Class"][:20]  # the class in that session
            self.enrolments[(label, old.student_key(r))] = enr
            self._adopt_placeholder(old.student_key(r), student)
            fee = old.monthly_fee(r)
            if not any(fr.effective_from == sess.start_date for fr in student.fee_rates):
                rate = StudentFeeRate(student_id=student.id, effective_from=sess.start_date, monthly_fee=fee,
                                      monthly_discount=ZERO, reason=f"{LEGACY_REASON}: {label} monthly fee")
                db.session.add(rate)
                student.fee_rates.append(rate)
            ob = old.num(r.get("OpeningBalance"))
            if ob > 0:
                self._make_charge(enr, "opening", sess.start_date, ob, source="legacy-opening")

    def _adopt_placeholder(self, key: str, student: Student):
        """A deleted payment imported earlier for a student who was not in that file got a placeholder student.
        Now that the real student is here (an older session's file), the payment moves to them and the empty
        placeholder goes."""
        lid = "orphan-" + hashlib.sha1(key.encode()).hexdigest()[:12]
        ph = db.session.scalar(select(Student).where(Student.legacy_id == lid))
        if ph is None or ph.id == student.id:
            return
        pays = db.session.scalars(select(Payment).where(Payment.student_id == ph.id)).all()
        if any(p.status != "reversed" or p.allocations for p in pays):
            return
        for p in pays:
            p.student_id = student.id
        db.session.flush()
        if not db.session.scalar(select(StudentEnrolment.id).where(StudentEnrolment.student_id == ph.id).limit(1)):
            db.session.delete(ph)
            self.report.created["placeholders_merged"] += 1

    def _payment_months(self, label):
        months = defaultdict(set)
        for rtype in ("PAYMENT",):
            for p in self._session_rows(rtype, label):
                if p.get("ChargeMonth") and p["ChargeMonth"] != old.PREVIOUS_BALANCE:
                    months[p.get("StudentKey")].add(p["ChargeMonth"])
        return months

    def _materialise_charges(self, label, current_label):
        sess = self.sessions[label]
        as_of = sess.end_month if _start_year(label) < _start_year(current_label) else current_month()
        paid_months = self._payment_months(label)
        for r in self._session_rows("STUDENT", label):
            key = old.student_key(r)
            enr = self.enrolments[(label, key)]
            student = enr.student
            months_paid = {month_for_name(sess.start_year, m) for m in paid_months.get(key, ())}
            if enr.status == "left" and enr.left_month is None and months_paid:
                enr.left_month = max(months_paid)
                enr.left_month_inferred = True
                self.inferred_left += 1
            billable = set(chargeable_months(enr))
            wanted = sorted({m for m in billable if m <= as_of} | (months_paid & billable))
            for m in wanted:
                rate = rate_for(student, m)
                if rate is not None:
                    self._make_charge(enr, "monthly", m, rate.net, source="legacy-fee")

    def _resolve_student(self, label, p) -> tuple[Student | None, StudentEnrolment | None]:
        key = p.get("StudentKey") or ""
        enr = self.enrolments.get((label, key))
        if enr is not None:
            return enr.student, enr
        for (lab, k), e in self.enrolments.items():  # same student, another session
            if k == key:
                return e.student, None
        lid = "orphan-" + hashlib.sha1((key or p.get("Name", "")).encode()).hexdigest()[:12]
        student = db.session.scalar(select(Student).where(Student.legacy_id == lid))
        if student is None:
            student = Student(legacy_id=lid, name=p.get("Name") or "Unknown legacy student", status="left",
                              notes="Placeholder: only appears in a deleted payment of the old app.")
            db.session.add(student)
            db.session.flush()
            self.report.created["placeholder_students"] += 1
        return student, None

    def _import_payments(self, labels):
        users = {u.legacy_user_id: u for u in db.session.scalars(select(User).where(User.legacy_user_id.is_not(None)))}
        existing = set(db.session.scalars(select(Payment.legacy_key).where(Payment.legacy_key.is_not(None))))
        for label in labels:
            sess = self.sessions[label]
            items = [("PAYMENT", p) for p in self._session_rows("PAYMENT", label)]
            items += [("DELETED_PAYMENT", p) for p in self._session_rows("DELETED_PAYMENT", label)]
            items.sort(key=lambda x: (_parse_date(x[1].get("Date")) or date.min, x[1]["_index"]))
            series = receipt_series(sess, legacy=True)
            for rtype, p in items:
                key = p.get("PaymentKey")
                if not key or key in existing:
                    continue
                student, enr = self._resolve_student(label, p)
                amount, discount = old.num(p.get("Amount")), max(ZERO, old.num(p.get("Discount")))
                mode = MODE_MAP.get((p.get("Mode") or "").lower(), "other")
                paid_on = _parse_date(p.get("Date")) or sess.start_date
                user = users.get(p.get("CollectedByUserId"))
                payment = Payment(receipt_no=format_receipt(series, next_receipt_number(series), 4),
                                  session_id=sess.id, student_id=student.id, amount=amount, discount=discount,
                                  mode=mode, reference=p.get("PaymentNote") or None, paid_on=paid_on, source="legacy",
                                  legacy_key=key, signature=payment_signature(student.id, amount, discount, mode,
                                                                              p.get("PaymentNote"), paid_on),
                                  collected_by_name=p.get("CollectedByName") or None,
                                  received_by_user_id=user.id if user else None,
                                  notes=f"Legacy charge month: {p.get('ChargeMonth')}")
                db.session.add(payment)
                db.session.flush()
                existing.add(key)
                if rtype == "PAYMENT":
                    self._allocate(payment, enr, p.get("ChargeMonth"), amount, discount, sess)
                    self.report.created["payments"] += 1
                else:
                    db.session.add(PaymentReversal(payment=payment, legacy=True,
                                                   reason=p.get("DeleteReason") or "Deleted in the old app",
                                                   reversed_by_name=p.get("DeletedByName") or None,
                                                   reversed_at=_parse_dt(p.get("DeletedAt")) or datetime.now()))
                    payment.status = "reversed"
                    self.report.created["reversals"] += 1

    def _allocate(self, payment: Payment, enr, charge_month, amount, discount, sess):
        charge = None
        if enr is not None:
            if charge_month == old.PREVIOUS_BALANCE:
                charge = self._get_charge(enr, "opening", sess.start_date)
            else:
                m = month_for_name(sess.start_year, charge_month)
                charge = self._get_charge(enr, "monthly", m) if m else None
        if charge is None:
            payment.credit_hold = payment.amount > 0
            self.unbillable_payments += 1
            return
        room = charge.outstanding
        if discount > 0 and room > 0:
            take = min(discount, room)
            adj = FeeAdjustment(charge=charge, kind="discount", amount=take, payment=payment,
                                reason=f"{LEGACY_REASON}: discount")
            db.session.add(adj)
            room -= take
        take = min(amount, room)
        if take > 0:
            db.session.add(PaymentAllocation(payment=payment, charge=charge, amount=take))
        if amount - take > 0:
            payment.credit_hold = True  # over-settlement the old app ignored: keep, but do not auto-apply

    def _db_next_openings(self, nxt: AcademicSession) -> dict[str, tuple[StudentEnrolment, Decimal]]:
        """Next session already in the database (an older session's file imported after the newer one):
        legacy student Id -> (enrolment, opening balance found there)."""
        out = {}
        for enr in db.session.scalars(select(StudentEnrolment).where(StudentEnrolment.session_id == nxt.id)):
            lid = enr.student.legacy_id
            if not lid:
                continue
            opening = sum((c.amount for c in self._charges(enr.student)
                           if c.enrolment_id == enr.id and c.kind == "opening" and not c.void), ZERO)
            out[lid] = (enr, opening)
        return out

    def _carry_forward(self, prev_label, next_label):
        """Close the previous session's charges with carry_forward adjustments equal to the next session's opening
        balance (the old app's computeCarryForward), so the same debt is never counted in both sessions.
        next_label None = the next session is already in the database (not in this file)."""
        prev = self.sessions[prev_label]
        nxt = self.sessions[next_label] if next_label else self.db_next
        next_label = nxt.label
        if next_label in self.sessions:
            next_by_id = {r.get("Id"): r for r in self._session_rows("STUDENT", next_label)}
            next_amount = {i: old.num(r.get("OpeningBalance")) for i, r in next_by_id.items()}
        else:
            found = self._db_next_openings(nxt)
            next_by_id = {i: e for i, (e, _a) in found.items()}
            next_amount = {i: a for i, (_e, a) in found.items()}
        old_prev = old.OldSession(self._session_rows("STUDENT", prev_label), self._session_rows("PAYMENT", prev_label))
        for r in self._session_rows("STUDENT", prev_label):
            enr = self.enrolments[(prev_label, old.student_key(r))]
            charges = self._charges(enr.student)
            already = any(a.kind == "carry_forward" and a.reversed_at is None
                          for c in charges if c.enrolment_id == enr.id for a in c.adjustments)
            nrow = next_by_id.get(r.get("Id"))
            if nrow is not None:
                amount = next_amount[r.get("Id")]
            else:
                amount = old_prev.carry_forward(old.student_key(r))
                if amount <= 0:
                    self.uncarried_zero += 1
                    continue
                self.uncarried_created.append((r.get("Id"), amount))
                new_enr = db.session.scalar(select(StudentEnrolment).where(
                    StudentEnrolment.student_id == enr.student_id, StudentEnrolment.session_id == nxt.id))
                if new_enr is None:
                    new_enr = StudentEnrolment(student=enr.student, session=nxt, bus_id=enr.bus_id,
                                               route_id=enr.route_id, join_month=nxt.start_date, status="left",
                                               legacy_key="carried-for-old-dues-only")
                    db.session.add(new_enr)
                    db.session.flush()
                    enr.student.status = "left"
                    enr.student.notes = ((enr.student.notes or "") +
                                         " Carried into the next session for old dues only (not carried by the "
                                         "old app; owner decision). Switch to active to bill monthly.").strip()
                    self.report.created["uncarried_students_carried"] += 1
                    self.uncarried_new_total += amount
                self._make_charge(new_enr, "opening", nxt.start_date, amount, source="legacy-uncarried")
            if already or amount <= 0:
                continue
            remaining = amount
            for c in sorted([c for c in charges if c.enrolment_id == enr.id and not c.void and c.outstanding > 0],
                            key=lambda c: (c.period, 0 if c.kind == "opening" else 1)):
                take = min(c.outstanding, remaining)
                if take <= 0:
                    break
                db.session.add(FeeAdjustment(charge=c, kind="carry_forward", amount=take,
                                             reason=f"Carried forward to {next_label} (legacy)"))
                remaining -= take
            if remaining > 0:
                self.report.failures.append(f"carry-forward: new {prev_label} outstanding is lower than the "
                                            f"{next_label} opening balance for one student by {remaining}")


def _open_on(labels) -> Decimal:
    ids = list(db.session.scalars(select(AcademicSession.id).where(AcademicSession.label.in_(labels or ["-"]))))
    return sum((c.outstanding for c in db.session.scalars(select(FeeCharge).where(
        FeeCharge.session_id.in_(ids or [-1]), FeeCharge.void.is_(False)))), ZERO)


def _total_due() -> Decimal:
    """Everything owed today across all students (the figure that must not double when a past session is added)."""
    from ..services.fees import balances_for
    return sum((b.due for b in balances_for(db.session.scalars(select(Student)).all()).values()), ZERO)


# ---------------------------------------------------------------- verification

def verify(path, importer: Importer | None = None, only_session=None) -> Report:
    """Recompute everything from the CSV with the OLD formulas and compare with the database."""
    rows = read_rows(path, only_session or (importer.only_session if importer else None))
    by_type = defaultdict(list)
    for r in rows:
        by_type[r["RecordType"]].append(r)
    rep = Report()
    fmt_m = lambda v: inr(v)  # noqa: E731
    labels = sorted({r["Session"] for r in rows if r.get("Session")}, key=_start_year)
    sessions = {s.label: s for s in db.session.scalars(select(AcademicSession))}
    legacy_payments = {p.legacy_key: p for p in db.session.scalars(select(Payment).where(Payment.source == "legacy"))}
    # Payments of the sessions in this file (the database may hold other sessions' legacy payments too).
    file_ids = {sessions[lab].id for lab in labels if lab in sessions}
    file_payments = {k: p for k, p in legacy_payments.items() if p.session_id in file_ids}

    rep.line("== Row counts per RecordType and session (export -> database)")
    counts = Counter((r["RecordType"], r.get("Session") or "-") for r in rows)
    for (rtype, label), n in sorted(counts.items()):
        if rtype == "BUS":
            got = db.session.scalar(select(func.count(Bus.id)).where(
                Bus.name.in_([r["Name"] for r in by_type["BUS"] if r.get("Session") == label])))
        elif rtype == "STOP":
            got = db.session.scalar(select(func.count(Route.id)).where(
                Route.name.in_([r["Name"] for r in by_type["STOP"] if r.get("Session") == label])))
        elif rtype == "STUDENT":
            got = db.session.scalar(select(func.count(StudentEnrolment.id)).where(
                StudentEnrolment.session_id == sessions[label].id,
                StudentEnrolment.legacy_key.is_not(None),
                StudentEnrolment.legacy_key != "carried-for-old-dues-only"))
        elif rtype in ("PAYMENT", "DELETED_PAYMENT"):
            keys = [r["PaymentKey"] for r in by_type[rtype] if r.get("Session") == label]
            want = "active" if rtype == "PAYMENT" else "reversed"
            got = sum(1 for k in keys if k in legacy_payments and legacy_payments[k].status == want)
        elif rtype == "USER":
            got = db.session.scalar(select(func.count(User.id)).where(User.legacy_user_id.is_not(None)))
        elif rtype == "DIESEL":
            got = db.session.scalar(select(func.count(FuelEntry.id)).where(FuelEntry.legacy_key.like("diesel-%")))
        elif rtype == "CURRENT_SESSION":
            # The file's session, or a newer current session that was already in the database.
            cur = next((s for s in sessions.values() if s.is_current), None)
            want = by_type["CURRENT_SESSION"][0].get("CurrentSession")
            got = 1 if cur and want and (cur.label == want or cur.start_year > _start_year(want)) else 0
        else:
            rep.line(f"  [SKIP] {rtype} {label}: {n} row(s) not imported in this milestone"
                     + (f" (total {fmt_m(sum((old.num(r.get('Amount')) for r in by_type[rtype]), ZERO))})"
                        if rtype == "DIESEL" else ""))
            continue
        rep.check(f"{rtype} {label}", n, got)

    rep.line("")
    rep.line("== Payment totals per session (active payments)")
    for label in labels:
        src = [r for r in by_type["PAYMENT"] if r.get("Session") == label]
        dbp = [legacy_payments[r["PaymentKey"]] for r in src if r["PaymentKey"] in legacy_payments]
        rep.check(f"{label} amount", sum((old.num(r["Amount"]) for r in src), ZERO),
                  sum((p.amount for p in dbp if p.status == "active"), ZERO), fmt_m)
        rep.check(f"{label} discount", sum((max(ZERO, old.num(r["Discount"])) for r in src), ZERO),
                  sum((p.discount for p in dbp if p.status == "active"), ZERO), fmt_m)
    all_src = by_type["PAYMENT"]
    rep.check("All sessions amount", sum((old.num(r["Amount"]) for r in all_src), ZERO),
              sum((p.amount for p in file_payments.values() if p.status == "active"), ZERO), fmt_m)

    rep.line("")
    rep.line("== Mode split (count)")
    src_modes = Counter(MODE_MAP.get(r.get("Mode", "").lower(), "other") for r in all_src)
    db_modes = Counter(p.mode for p in file_payments.values() if p.status == "active")
    for mode in sorted(set(src_modes) | set(db_modes)):
        rep.check(f"mode {mode}", src_modes[mode], db_modes[mode])

    rep.line("")
    rep.line("== Deleted payments (imported as payment + reversal)")
    dsrc = by_type["DELETED_PAYMENT"]
    ddb = [legacy_payments[r["PaymentKey"]] for r in dsrc if r["PaymentKey"] in legacy_payments]
    rep.check("deleted count", len(dsrc), sum(1 for p in ddb if p.status == "reversed" and p.reversal is not None))
    rep.check("deleted total", sum((old.num(r["Amount"]) for r in dsrc), ZERO),
              sum((p.amount for p in ddb if p.status == "reversed"), ZERO), fmt_m)
    rep.check("deleted payments with active allocations", 0,
              sum(1 for p in ddb for a in p.allocations if a.released_at is None))

    rep.line("")
    rep.line("== Opening balances")
    for label in labels:
        sess = sessions[label]
        src = sum((old.num(r.get("OpeningBalance")) for r in by_type["STUDENT"] if r.get("Session") == label), ZERO)
        got = D(db.session.scalar(select(func.coalesce(func.sum(FeeCharge.amount), 0)).where(
            FeeCharge.session_id == sess.id, FeeCharge.kind == "opening", FeeCharge.rate_source == "legacy-opening")))
        rep.check(f"{label} opening balances (export)", src, got, fmt_m)
        extra = D(db.session.scalar(select(func.coalesce(func.sum(FeeCharge.amount), 0)).where(
            FeeCharge.session_id == sess.id, FeeCharge.kind == "opening", FeeCharge.rate_source == "legacy-uncarried")))
        n_extra = db.session.scalar(select(func.count(FeeCharge.id)).where(
            FeeCharge.session_id == sess.id, FeeCharge.kind == "opening", FeeCharge.rate_source == "legacy-uncarried"))
        if n_extra:
            rep.line(f"  [INFO] {label} + students the old app failed to carry (owner decision): "
                     f"{n_extra} students, {fmt_m(extra)} -> adjusted opening balances {fmt_m(got + extra)}")

    rep.line("")
    rep.line("== Per-student figures recomputed with the OLD formulas vs the new database")
    total_students = 0
    mism = Counter()
    explain = Counter()
    explain_amt = defaultdict(lambda: ZERO)
    prev_rem_old = prev_rem_new = ZERO
    held_total = ZERO
    held_students = 0
    for label in labels:
        sess = sessions[label]
        srows = [r for r in by_type["STUDENT"] if r.get("Session") == label]
        prows = [r for r in by_type["PAYMENT"] if r.get("Session") == label]
        osess = old.OldSession(srows, prows)
        for r in srows:
            total_students += 1
            key = old.student_key(r)
            enr = db.session.scalar(select(StudentEnrolment).where(StudentEnrolment.session_id == sess.id,
                                                                   StudentEnrolment.legacy_key == key))
            if enr is None:
                mism["student missing"] += 1
                continue
            pays = [legacy_payments[p["PaymentKey"]] for p in osess.payments[key] if p["PaymentKey"] in legacy_payments]
            pays = [p for p in pays if p.status == "active"]
            if sum((p.amount for p in pays), ZERO) != osess.total_paid(key):
                mism["paid"] += 1
            if sum((p.discount for p in pays), ZERO) != osess.total_discount(key):
                mism["discount"] += 1
            charges = [c for c in _charges_for(enr.student_id) if c.enrolment_id == enr.id and not c.void]
            opening = [c for c in charges if c.kind == "opening"]
            carried = lambda c: sum((a.amount for a in c.adjustments  # noqa: E731
                                     if a.kind == "carry_forward" and a.reversed_at is None), ZERO)
            new_prev = sum((c.outstanding + carried(c) for c in opening), ZERO)
            old_prev = osess.previous_remaining(key)
            prev_rem_old += old_prev
            prev_rem_new += new_prev
            if new_prev != old_prev:
                mism["previous balance remaining"] += 1
            # whole-session due (old) vs new due-to-date + upcoming (+ anything carried out)
            monthly = [c for c in charges if c.kind == "monthly"]
            new_due = sum((c.outstanding + carried(c) for c in monthly), ZERO)
            if not sess.is_closed:
                bal_months = {c.period for c in monthly}
                for m in chargeable_months(enr):
                    if m not in bal_months:
                        rate = rate_for(enr.student, m)
                        new_due += rate.net if rate else ZERO
            old_due = osess.current_due(key)
            over = osess.over_settled(key)
            if over > 0:
                held_students += 1
                held_total += over
            if new_due != old_due:
                if old.is_true(r.get("Left")):
                    explain["left student billed to inferred left month (Left-bug fix)"] += 1
                    explain_amt["left student billed to inferred left month (Left-bug fix)"] += new_due - old_due
                else:
                    mism["session due"] += 1
    for label in ("paid", "discount", "previous balance remaining", "session due", "student missing"):
        rep.check(f"students with a {label} mismatch (of {total_students} student-session rows)", 0, mism[label])
    rep.check("previous-balance remaining, all sessions (old formula)", prev_rem_old, prev_rem_new, fmt_m)
    for k, n in explain.items():
        rep.line(f"  [INFO] explained difference - {k}: {n} rows, {fmt_m(explain_amt[k])} more due than the old app showed")
    db_held = sum((p.unallocated for p in file_payments.values() if p.credit_hold and p.status == "active"), ZERO)
    rep.check("over-settlement the old app ignored, kept as HELD credit", held_total, db_held, fmt_m)
    rep.line(f"  [INFO] held credit is on {held_students} student-session rows; owner decides refund / apply / write-off")

    if len(labels) > 1:
        rep.line("")
        rep.line("== Carry-forward")
        for prev_label, next_label in zip(labels, labels[1:]):
            prows = [r for r in by_type["STUDENT"] if r.get("Session") == prev_label]
            osess = old.OldSession(prows, [r for r in by_type["PAYMENT"] if r.get("Session") == prev_label])
            next_ids = {r.get("Id"): r for r in by_type["STUDENT"] if r.get("Session") == next_label}
            carried_ok = carried_n = 0
            uncarried = [(r, osess.carry_forward(old.student_key(r))) for r in prows if r.get("Id") not in next_ids]
            for r in prows:
                if r.get("Id") in next_ids:
                    carried_n += 1
                    carried_ok += osess.carry_forward(old.student_key(r)) == old.num(next_ids[r["Id"]].get("OpeningBalance"))
            rep.check(f"{prev_label} -> {next_label}: old computeCarryForward equals next opening balance", carried_n,
                      carried_ok)
            sess = sessions[prev_label]
            cf = D(db.session.scalar(select(func.coalesce(func.sum(FeeAdjustment.amount), 0)).join(FeeCharge).where(
                FeeCharge.session_id == sess.id, FeeAdjustment.kind == "carry_forward",
                FeeAdjustment.reversed_at.is_(None))))
            owed = [(r, a) for r, a in uncarried if a > 0]
            want = sum((old.num(next_ids[r["Id"]].get("OpeningBalance")) for r in prows if r.get("Id") in next_ids),
                       ZERO) + sum((a for _, a in owed), ZERO)
            rep.check(f"{prev_label} charges closed by carry-forward", want, cf, fmt_m)
            rep.line(f"  [INFO] students missing from {next_label}: {len(uncarried)} "
                     f"({len(owed)} owing {fmt_m(sum((a for _, a in owed), ZERO))} -> carried for old dues only; "
                     f"{len(uncarried) - len(owed)} owing nothing -> not created)")
            nsess = sessions[next_label]
            got_n = db.session.scalar(select(func.count(FeeCharge.id)).where(
                FeeCharge.session_id == nsess.id, FeeCharge.rate_source == "legacy-uncarried"))
            rep.check("uncarried students carried (count)", len(owed), got_n)

    _verify_db_link(rep, by_type, labels, sessions, importer, fmt_m)

    if by_type["DIESEL"]:
        rep.line("")
        rep.line("== Diesel (fuel entries + fuel expenses)")
        legacy_fuel = db.session.scalars(select(FuelEntry).where(FuelEntry.legacy_key.like("diesel-%"))).all()
        rep.check("diesel amount", sum((old.num(r.get("Amount")) for r in by_type["DIESEL"]), ZERO),
                  sum((f.amount or ZERO for f in legacy_fuel), ZERO), fmt_m)
        rep.check("diesel litres", sum((old.num(r.get("Liters")) for r in by_type["DIESEL"]), ZERO),
                  sum((f.litres or ZERO for f in legacy_fuel), ZERO))
        rep.check("diesel posted as approved fuel expenses", sum((old.num(r.get("Amount")) for r in by_type["DIESEL"]), ZERO),
                  sum((f.expense.amount for f in legacy_fuel if f.expense and f.expense.status == "approved"), ZERO), fmt_m)
        rep.line("  [INFO] legacy fuel rows have full tank = unknown; a reading or litres of 0 is stored as not recorded")

    rep.line("")
    rep.line("== Accounts journal (every payment, reversal and expense posted, balanced)")
    from ..services import ledger
    fee_income = ledger.account("fee_income")
    dr, cr = ledger.movement(fee_income, None, None)
    active_total = sum((p.amount for p in legacy_payments.values() if p.status == "active"), ZERO)
    rep.check("legacy fee income posted (net of reversals)", active_total,
              cr - dr - sum((p.amount for p in db.session.scalars(select(Payment).where(Payment.source != "legacy",
                                                                                       Payment.status == "active"))), ZERO),
              fmt_m)
    n_fee = db.session.scalar(select(func.count(JournalEntry.id)).where(JournalEntry.kind == "fee",
                                                                       JournalEntry.payment_id.in_([p.id for p in legacy_payments.values()])))
    rep.check("legacy payments with a fee posting", sum(1 for p in legacy_payments.values() if p.amount > 0), n_fee)
    n_rev = db.session.scalar(select(func.count(JournalEntry.id)).where(JournalEntry.kind == "fee_reversal",
                                                                       JournalEntry.payment_id.in_([p.id for p in legacy_payments.values()])))
    rep.check("legacy deleted payments with a reversal posting", sum(1 for p in legacy_payments.values() if p.status == "reversed"), n_rev)
    rep.check("journal balanced (total debits = total credits)", True, ledger.journal_is_balanced())

    rep.line("")
    rep.line("== New-system position as of today (dues exclude future months)")
    due = upcoming = credit = held = ZERO
    for s in db.session.scalars(select(Student)):
        b = student_balance(s)
        due += b.due
        upcoming += b.upcoming
        credit += b.credit
        held += b.held_credit
    rep.line(f"  outstanding as of {current_month():%b %Y}: {fmt_m(due)}; upcoming (not yet due): {fmt_m(upcoming)}; "
             f"free credit: {fmt_m(credit)}; held credit: {fmt_m(held)}")
    if importer is not None:
        rep.line(f"  left students with inferred left month: {importer.inferred_left}; "
                 f"payments without a billable month (held): {importer.unbillable_payments}")
    return rep


def _verify_db_link(rep: Report, by_type, labels, sessions, importer, fmt_m):
    """The file's last session was followed by a session already in the database (e.g. 2025-26 imported after
    2026-27): its unpaid balances are already the next session's opening balances, so they must be closed by
    carry-forward and today's total due must not grow by them (no double counting)."""
    if not labels:
        return
    last = sessions.get(labels[-1])
    nxt = db.session.scalar(select(AcademicSession).where(AcademicSession.start_year == last.start_year + 1,
                                                          AcademicSession.is_upcoming.is_(False))) if last else None
    if nxt is None or nxt.label in labels:
        return
    rep.line("")
    rep.line(f"== No double counting: {last.label} (this file) -> {nxt.label} (already in the database)")
    prows = [r for r in by_type["STUDENT"] if r.get("Session") == last.label]
    osess = old.OldSession(prows, [r for r in by_type["PAYMENT"] if r.get("Session") == last.label])
    ids = {r.get("Id") for r in prows}
    openings = {}
    for enr in db.session.scalars(select(StudentEnrolment).where(StudentEnrolment.session_id == nxt.id)):
        if enr.student.legacy_id in ids:
            openings[enr.student.legacy_id] = sum((c.amount for c in _charges_for(enr.student_id)
                                                   if c.enrolment_id == enr.id and c.kind == "opening" and not c.void),
                                                  ZERO)
    matched = sum(1 for r in prows if r.get("Id") in openings
                  and osess.carry_forward(old.student_key(r)) == openings[r.get("Id")])
    with_next = sum(1 for r in prows if r.get("Id") in openings)
    rep.check(f"{last.label} students in {nxt.label}: old computeCarryForward equals the {nxt.label} opening balance",
              with_next, matched)
    cf = D(db.session.scalar(select(func.coalesce(func.sum(FeeAdjustment.amount), 0)).join(FeeCharge).where(
        FeeCharge.session_id == last.id, FeeAdjustment.kind == "carry_forward", FeeAdjustment.reversed_at.is_(None))))
    rep.check(f"{last.label} charges closed by carry-forward = {nxt.label} opening balances of these students",
              sum(openings.values(), ZERO), cf, fmt_m)
    left_open = sum((c.outstanding for c in db.session.scalars(select(FeeCharge).where(
        FeeCharge.session_id == last.id, FeeCharge.void.is_(False)))), ZERO)
    rep.line(f"  [INFO] {last.label} still unpaid after carry-forward (not in any {nxt.label} opening balance): "
             f"{fmt_m(left_open)}")
    if importer is not None:
        rep.line(f"  [INFO] today's total due: before {fmt_m(importer.due_before)}, after {fmt_m(_total_due())}")
        rep.check(f"today's total due grew only by balances not already in {nxt.label} (no double counting)",
                  importer.due_before + importer.uncarried_new_total + (_open_on(labels) - importer.open_before),
                  _total_due(), fmt_m)


def import_legacy(path, actor=None, commit=True, only_session=None) -> tuple[Report, Report]:
    importer = Importer(path, actor, only_session)
    run_report = importer.run()
    db.session.flush()
    rep = verify(path, importer)
    rep.failures = run_report.failures + rep.failures
    if rep.failures:
        db.session.rollback()
        raise VerificationFailed(rep)
    if commit:
        db.session.commit()
    return run_report, rep
