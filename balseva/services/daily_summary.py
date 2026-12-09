"""Daily summary for the owner (item 10): the day's collections, approvals waiting, what is outstanding, and per
bus the collections, fuel and mileage. Totals only: never a child's name.

The message is English for now (it goes to the owner's phone, not shown in the app's language). How it is sent is
pluggable: a sender is anything with send(phone_e164, summary); register one with register_sender(). The default
is the official WhatsApp Cloud API with the Meta-approved template "daily_summary". `flask run-worker` calls
tick() on every pass, which sends once a day at the time set in Settings > Daily summary.

Mileage: the app records odometer readings only on fuel fills (FuelEntry.odometer_km with full_tank). Km run on a
given day needs a start and an end reading for that day, which nothing records yet, so "Km today" shows "no
reading". Km per litre is the last full-tank-to-full-tank figure from services.fuel.compute_mileage."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Protocol

from sqlalchemy import select

from ..extensions import db
from ..models import (AppSetting, Bus, Expense, FuelEntry, Payment, PaymentSubmission, Student, StudentEnrolment,
                      mode_label)
from ..money import ZERO, inr

KEY = "daily_summary"
DEFAULT_TIME = "20:00"  # India time
IST = timezone(timedelta(hours=5, minutes=30))
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAIN_MODES = (("cash", "Cash"), ("upi", "UPI"), ("bank_transfer", "Bank"))


class SettingsError(ValueError):
    pass


@dataclass
class BusDay:
    bus_id: int
    name: str
    collected: Decimal = ZERO
    receipts: int = 0
    litres: Decimal = ZERO
    fuel_cost: Decimal = ZERO
    fills: int = 0
    fills_pending: int = 0  # fills of the day still waiting for approval (counted in litres/cost)
    km: Decimal | None = None  # km run that day: needs a start and end odometer reading (not recorded yet)
    kmpl: Decimal | None = None  # last full-tank-to-full-tank mileage up to the day
    kmpl_on: date | None = None


@dataclass
class DailySummary:
    day: date
    total: Decimal = ZERO
    receipts: int = 0
    by_mode: dict[str, Decimal] = field(default_factory=dict)
    pending_fees: int = 0
    pending_fuel: int = 0
    pending_bills: int = 0
    outstanding: Decimal = ZERO
    buses: list[BusDay] = field(default_factory=list)

    @property
    def pending(self) -> int:
        return self.pending_fees + self.pending_fuel + self.pending_bills


def build(day: date) -> DailySummary:
    from .fees import balances_for
    from .fuel import compute_mileage
    out = DailySummary(day)
    buses = {b.id: BusDay(b.id, b.name) for b in db.session.scalars(select(Bus).where(Bus.active.is_(True)))}

    def bus_row(bus_id):
        if bus_id not in buses:
            b = db.session.get(Bus, bus_id) if bus_id else None
            buses[bus_id or 0] = BusDay(bus_id or 0, b.name if b else "No bus")
        return buses[bus_id or 0]

    # Collections: receipts dated that day and not reversed. A payment counts for the bus the student rode in the
    # payment's session (the enrolment), falling back to the student's current bus.
    pays = db.session.execute(select(Payment.amount, Payment.mode, Payment.student_id, Payment.session_id)
                              .where(Payment.status == "active", Payment.paid_on == day)).all()
    enr_bus = {}
    if pays:
        sids = {p.student_id for p in pays}
        enr_bus = {(e.student_id, e.session_id): e.bus_id for e in db.session.execute(
            select(StudentEnrolment.student_id, StudentEnrolment.session_id, StudentEnrolment.bus_id)
            .where(StudentEnrolment.student_id.in_(sids)))}
        cur_bus = dict(db.session.execute(select(Student.id, Student.bus_id).where(Student.id.in_(sids))).all())
    for p in pays:
        out.total += p.amount
        out.receipts += 1
        out.by_mode[p.mode] = out.by_mode.get(p.mode, ZERO) + p.amount
        row = bus_row(enr_bus.get((p.student_id, p.session_id)) or cur_bus.get(p.student_id))
        row.collected += p.amount
        row.receipts += 1

    # Fuel bought that day: approved fills plus those still waiting (flagged), never drafts or rejected ones.
    for f in db.session.scalars(select(FuelEntry).where(FuelEntry.fill_date == day,
                                                        FuelEntry.status.in_(("pending", "approved")))):
        row = bus_row(f.bus_id)
        row.litres += f.litres or ZERO
        row.fuel_cost += f.amount or ZERO
        row.fills += 1
        row.fills_pending += f.status == "pending"

    # Km per litre: the latest full-tank segment closed on or before the day (approved fills only).
    approved = db.session.scalars(select(FuelEntry).where(FuelEntry.status == "approved",
                                                          FuelEntry.bus_id.in_([k for k in buses if k]))).all()
    per_bus = {}
    for f in approved:
        per_bus.setdefault(f.bus_id, []).append(f)
    for bus_id, entries in per_bus.items():
        done = [r for r in compute_mileage(entries) if r.mileage is not None and r.entry.fill_date <= day]
        if done:
            buses[bus_id].kmpl, buses[bus_id].kmpl_on = done[-1].mileage, done[-1].entry.fill_date

    out.pending_fees = db.session.query(PaymentSubmission).filter(PaymentSubmission.status == "pending").count()
    out.pending_fuel = db.session.query(FuelEntry).filter(FuelEntry.status == "pending").count()
    out.pending_bills = db.session.query(Expense).filter(Expense.status == "pending").count()
    students = db.session.scalars(select(Student)).all()
    out.outstanding = sum((b.due for b in balances_for(students, as_of=day).values()), ZERO)
    out.buses = sorted(buses.values(), key=lambda b: (b.bus_id == 0, b.name.lower()))
    return out


def _qty(v: Decimal) -> str:
    return f"{v.normalize():f}" if v == v.to_integral() else f"{v.quantize(Decimal('0.01')).normalize():f}"


def _bus_line(b: BusDay) -> str:
    parts = [f"{b.name}: {inr(b.collected)}" + (f" ({b.receipts})" if b.receipts else "")]
    if b.fills:
        parts.append(f"fuel {_qty(b.litres)} L {inr(b.fuel_cost)}" + (f" ({b.fills_pending} to approve)"
                                                                      if b.fills_pending else ""))
    else:
        parts.append("no fuel")
    if b.bus_id:
        parts.append(f"{_qty(b.km)} km" if b.km is not None else "km no reading")
        parts.append(f"{b.kmpl} km/l" if b.kmpl is not None else "km/l no reading")
    return ", ".join(parts)


def params(s: DailySummary) -> list[str]:
    """The five variables of the WhatsApp template "daily_summary" (services/whatsapp.TEMPLATES). Meta rejects
    variables with line breaks, tabs or long runs of spaces, so each is one line; buses are joined with " | "."""
    receipts = f"{s.receipts} receipt" + ("" if s.receipts == 1 else "s")
    modes = [f"{label} {inr(s.by_mode.get(code, ZERO))}" for code, label in MAIN_MODES]
    modes += [f"{mode_label(code, english=True)} {inr(v)}" for code, v in sorted(s.by_mode.items())
              if code not in dict(MAIN_MODES) and v]
    approve = (f"{s.pending_fees} fee, {s.pending_fuel} fuel, {s.pending_bills} bill" if s.pending else "nothing")
    buses = " | ".join(_bus_line(b) for b in s.buses if b.bus_id or b.receipts or b.fills)
    return [s.day.strftime("%a, %d %b %Y").replace(" 0", " "), f"{inr(s.total)} from {receipts} ({', '.join(modes)})",
            inr(s.outstanding), approve, buses[:700] or "none"]


def render(s: DailySummary) -> str:
    """The message exactly as the owner receives it."""
    from .whatsapp import render as wa_render
    return wa_render("daily_summary", params(s))


def text_for(day: date) -> str:
    return render(build(day))


# ---------------------------------------------------------------- settings

def settings() -> dict:
    row = db.session.get(AppSetting, KEY)
    data = json.loads(row.value) if row and row.value else {}
    return {"enabled": bool(data.get("enabled")), "phone": data.get("phone") or "",
            "time": data.get("time") or DEFAULT_TIME}


def save_settings(enabled: bool, phone: str, time: str) -> dict:
    """phone is stored as +91XXXXXXXXXX. Raises SettingsError (already translated) on bad input."""
    from ..i18n import _
    from .whatsapp import e164
    phone = (phone or "").strip()
    norm = e164(phone) if phone else None
    if phone and norm is None:
        raise SettingsError(_("Enter a 10-digit Indian mobile number"))
    if enabled and not norm:
        raise SettingsError(_("Add the mobile number before turning the daily summary on"))
    time = (time or "").strip() or DEFAULT_TIME
    if not _TIME.match(time):
        raise SettingsError(_("Enter the time as HH:MM, for example 20:00"))
    data = {"enabled": bool(enabled), "phone": norm or "", "time": time}
    row = db.session.get(AppSetting, KEY) or AppSetting(key=KEY)
    row.value = json.dumps(data)
    db.session.add(row)
    return data


# ---------------------------------------------------------------- sending (pluggable)

class Sender(Protocol):
    def send(self, phone_e164: str, summary: DailySummary) -> None: ...


_SENDERS: dict[str, Callable[[], Sender]] = {}
DEFAULT_SENDER = "whatsapp"
LAST_KEY = "daily_summary_last"


def register_sender(name: str, factory: Callable[[], Sender]) -> None:
    _SENDERS[name] = factory


class WhatsAppSender:
    """Official WhatsApp Cloud API, through the app's message queue (WhatsApp > History shows delivery)."""

    def send(self, phone_e164: str, summary: DailySummary) -> None:
        from ..models import WhatsAppMessage
        from . import jobs, whatsapp as wa
        if wa.config() is None:
            raise LookupError("WhatsApp is not set up: " + ", ".join(wa.missing_config()) + " missing")
        t = wa.template("daily_summary")
        if not t.meta_name or not t.active:
            raise LookupError("Map the daily summary to its Meta-approved template name (WhatsApp > Templates)")
        p = params(summary)
        msg = WhatsAppMessage(phone=phone_e164, template_key="daily_summary", params=json.dumps(p),
                              body=wa.render("daily_summary", p), status="queued")
        db.session.add(msg)
        db.session.flush()
        jobs.enqueue("whatsapp.send", {"message_id": msg.id})


register_sender("whatsapp", WhatsAppSender)


def send(day: date, sender: str = DEFAULT_SENDER) -> str:
    """Build the day's summary and hand it to a registered sender for the owner's number. Returns the text."""
    if sender not in _SENDERS:
        raise LookupError(f"No sender '{sender}'. Registered: {', '.join(sorted(_SENDERS))}")
    cfg = settings()
    if not cfg["phone"]:
        raise LookupError("No mobile number set in Settings > Daily summary")
    summary = build(day)
    _SENDERS[sender]().send(cfg["phone"], summary)
    return render(summary)


def last_run() -> dict | None:
    row = db.session.get(AppSetting, LAST_KEY)
    return json.loads(row.value) if row and row.value else None


def tick(now: datetime | None = None) -> str | None:
    """Called on every worker pass: once a day, at or after the set India time, send that day's summary.
    The day is marked done before sending, so a failure is recorded (Settings shows it) and not retried every
    few seconds. Returns what happened, or None when it is not time."""
    cfg = settings()
    if not cfg["enabled"]:
        return None
    now = (now or datetime.now(timezone.utc)).astimezone(IST)
    if now.strftime("%H:%M") < cfg["time"]:
        return None
    last = last_run() or {}
    if last.get("day") == now.date().isoformat():
        return None
    row = db.session.get(AppSetting, LAST_KEY) or AppSetting(key=LAST_KEY)
    try:
        send(now.date())
        result = {"day": now.date().isoformat(), "ok": True, "detail": None}
    except Exception as exc:  # noqa: BLE001 - record any failure for Settings and move on
        db.session.rollback()
        row = db.session.get(AppSetting, LAST_KEY) or AppSetting(key=LAST_KEY)
        result = {"day": now.date().isoformat(), "ok": False, "detail": str(exc)[:300]}
    result["at"] = now.isoformat(timespec="minutes")
    row.value = json.dumps(result)
    db.session.add(row)
    db.session.commit()
    return "sent" if result["ok"] else "failed"
