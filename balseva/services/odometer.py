"""Daily odometer readings (item 10): the driver types the odometer reading twice a day, at the start and at the
end of the day, with a photo of the odometer if they take one (optional since item 20).

* Km run on a day = that day's end reading - its start reading.
* A day's start reading should equal the bus's previous reading (normally the previous day's end). When it is
  higher, the bus ran that many km with no reading taken ("ran without a reading"); when it is lower, one of the
  two readings is wrong. Both are flagged; neither changes the km run that day.
* An end reading lower than the start of the same day is flagged and gives no km.
A driver can fix (new number and/or photo) or delete a reading they entered, on the same calendar day in India time
only, while the office has not corrected it; after midnight only the office can change it. Sending the same kind
again that day replaces it under the same rules. Rules for a driver's change (new, fixed or replaced reading):
* an end reading may not be below the same day's start, nor a start above the same day's end (refused);
* a reading below the previous day's reading is flagged, not refused: the older reading may be the wrong one and
  only the office can correct it, so refusing would lock the driver out;
* a start reading cannot be deleted while that day's end reading exists: delete or fix the end reading first.
The office can correct a reading with a reason. Every change is in the audit log (old km and photo, who, when)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from ..extensions import db
from ..i18n import _
from ..models import Bus, OdometerReading
from . import audit


IST = timezone(timedelta(hours=5, minutes=30))


def today() -> date:
    """The calendar day in India (the server runs on UTC). Tests pin it with FIXED_TODAY."""
    from flask import current_app, has_app_context
    if has_app_context() and current_app.config.get("FIXED_TODAY"):
        return date.fromisoformat(current_app.config["FIXED_TODAY"])
    return datetime.now(IST).date()

KINDS = ("start", "end")
MAX_KM = Decimal("9999999")
BACKDATE_DAYS = 2  # an offline reading sent late still counts for the day it was taken


class OdometerError(ValueError):
    pass


def parse_km(value) -> Decimal:
    try:
        km = Decimal(str(value or "").replace(",", "").replace(" ", "").strip())
    except (InvalidOperation, ValueError):
        raise OdometerError(_("Enter the odometer reading in km"))
    if not km.is_finite() or km <= 0 or km > MAX_KM:
        raise OdometerError(_("Enter the odometer reading in km"))
    return km.quantize(Decimal("0.1"))


def record(driver_user, bus: Bus, kind: str, km, photo_upload, day: date | None = None,
           client_key: str | None = None) -> OdometerReading:
    """Save the driver's reading. The same bus, day and kind again replaces the earlier reading."""
    from .uploads import store_upload
    if client_key:
        done = db.session.scalar(select(OdometerReading).where(OdometerReading.client_key == client_key))
        if done is not None:
            return done
    if kind not in KINDS:
        raise OdometerError(_("Choose start or end of day"))
    day = day or today()
    if day > today() or day < today() - timedelta(days=BACKDATE_DAYS):
        day = today()
    km = parse_km(km)
    has_photo = photo_upload is not None and getattr(photo_upload, "filename", "")
    row = db.session.scalar(select(OdometerReading).where(OdometerReading.bus_id == bus.id,
                                                          OdometerReading.day == day, OdometerReading.kind == kind))
    if row is not None:
        refusal = driver_refusal(row, driver_user)
        if refusal:
            raise OdometerError(refusal)
    check_order(bus.id, day, kind, km)
    photo = store_upload(photo_upload, "odometer", allow_pdf=False, user=driver_user) if has_photo else None
    before = audit.snapshot(row, AUDIT_FIELDS) if row else None
    if row is None:
        row = OdometerReading(bus_id=bus.id, day=day, kind=kind)
        db.session.add(row)
    else:
        row.driver_edited_at = datetime.utcnow()
    row.km, row.client_key = km, client_key
    if photo is not None:  # sent again without a photo: the earlier photo stays
        row.photo_file_id = photo.id
    row.driver_id, row.submitted_by_id = driver_user.driver_id, driver_user.id
    db.session.flush()
    audit.record("update" if before else "create", row,
                 f"Odometer {kind} of day {day} for bus {bus.name}: {km} km" + (" (sent again)" if before else ""),
                 before=before, after=audit.snapshot(row, AUDIT_FIELDS), actor=driver_user)
    _announce("odometer_edited" if before else "odometer_added", row, driver_user,
              old_km=before["km"] if before else None)
    return row


def _announce(kind: str, row: OdometerReading, actor, old_km=None, reason=None, office=False) -> None:
    """Owner notification (services/notifications.py): driver, bus, reading, km run today once the end is in, and
    a start that does not match the previous reading. office=True: the office typed it in for a day the driver
    missed (the day is named, it may be in the past)."""
    from . import notifications
    from .fees import session_for_date
    params = {"driver": actor.name, "bus": row.bus.name, "reading": row.kind, "km": str(row.km)}
    if office:
        params["office"], params["day"] = True, row.day.isoformat()
    if old_km is not None and str(old_km) != str(row.km):
        params["old_km"] = str(old_km)
    if reason:
        params["reason"] = reason[:200]
    if kind != "odometer_deleted":
        d = day_km(row.bus_id, row.day)
        if d.km is not None:
            params["km_today"] = str(d.km)
        flags = [f for f in d.flags if f in ("ran_unrecorded", "below_previous", "end_below_start")]
        if flags:
            params["flags"] = flags
            if d.gap_km is not None:
                params["gap_km"] = str(abs(d.gap_km))
    sess = session_for_date(row.day)
    notifications.emit(kind, params, f"/fuel/odometer?month={row.day:%Y-%m}&bus={row.bus_id}", actor=actor,
                       bus_id=row.bus_id, session_id=sess.id if sess else None,
                       entity=row if kind != "odometer_deleted" else None)


AUDIT_FIELDS = ["km", "photo_file_id", "submitted_by_id"]


def driver_refusal(row: OdometerReading, user) -> str | None:
    """Why this driver may not change this reading now (None: they may). The page hides the buttons on the same
    rule; the server checks it again on every change."""
    from .scope import driver_bus_ids
    if row.bus_id not in set(driver_bus_ids(user)) or row.submitted_by_id != user.id:
        return _("You can only change readings you entered for your bus.")
    if row.day != today():
        return _("You can change a reading only on the day it was taken. Ask the office to correct it.")
    if row.corrected_by_id:
        return _("The office has corrected this reading. Ask the office to change it.")
    return None


def can_driver_change(row: OdometerReading | None, user) -> bool:
    return row is not None and driver_refusal(row, user) is None


def check_order(bus_id: int, day: date, kind: str, km: Decimal, office: bool = False) -> None:
    """Same-day order: end not below that day's start, start not above that day's end."""
    other = db.session.scalar(select(OdometerReading).where(
        OdometerReading.bus_id == bus_id, OdometerReading.day == day,
        OdometerReading.kind == ("end" if kind == "start" else "start")))
    if other is None:
        return
    if office:  # the office may be entering any past day: name the day, not "today"
        if kind == "end" and km < other.km:
            raise OdometerError(_("The end of day reading cannot be below the start reading of %(date)s (%(km)s km).",
                                  date=_day(day), km=_fmt(other.km)))
        if kind == "start" and km > other.km:
            raise OdometerError(_("The start of day reading cannot be above the end reading of %(date)s (%(km)s km).",
                                  date=_day(day), km=_fmt(other.km)))
        return
    if kind == "end" and km < other.km:
        raise OdometerError(_("The end of day reading cannot be below today's start reading (%(km)s km). "
                              "Fix the start reading first if that one is wrong.", km=_fmt(other.km)))
    if kind == "start" and km > other.km:
        raise OdometerError(_("The start of day reading cannot be above today's end reading (%(km)s km). "
                              "Fix the end reading first if that one is wrong.", km=_fmt(other.km)))


def driver_edit(driver_user, row: OdometerReading, km, photo_upload=None) -> OdometerReading:
    """The driver fixes their own reading the same day: a new number and/or a new photo."""
    from .uploads import store_upload
    refusal = driver_refusal(row, driver_user)
    if refusal:
        raise OdometerError(refusal)
    km = parse_km(km)
    check_order(row.bus_id, row.day, row.kind, km)
    has_photo = photo_upload is not None and getattr(photo_upload, "filename", "")
    if km == row.km and not has_photo:
        raise OdometerError(_("Change the reading or add a new photo."))
    before = audit.snapshot(row, AUDIT_FIELDS)
    if has_photo:
        row.photo_file_id = store_upload(photo_upload, "odometer", allow_pdf=False, user=driver_user).id
    row.km, row.driver_edited_at = km, datetime.utcnow()
    db.session.flush()
    audit.record("update", row, f"Odometer {row.kind} of day {row.day} for bus {row.bus.name} edited by the driver: "
                 f"{_fmt(before['km'])} -> {_fmt(km)} km" + (" (new photo)" if has_photo else ""),
                 before=before, after=audit.snapshot(row, AUDIT_FIELDS), actor=driver_user)
    _announce("odometer_edited", row, driver_user, old_km=before["km"])
    return row


def driver_delete(driver_user, row: OdometerReading) -> None:
    """The driver deletes their own reading the same day so they can enter it again. The photo file is kept and
    the audit log has the old km and photo. A start reading goes only after that day's end reading."""
    refusal = driver_refusal(row, driver_user)
    if refusal:
        raise OdometerError(refusal)
    if row.kind == "start" and db.session.scalar(select(OdometerReading.id).where(
            OdometerReading.bus_id == row.bus_id, OdometerReading.day == row.day, OdometerReading.kind == "end")):
        raise OdometerError(_("Delete or fix the end of day reading first."))
    before = audit.snapshot(row, AUDIT_FIELDS + ["day", "kind", "bus_id"])
    audit.record("delete", row, f"Odometer {row.kind} of day {row.day} for bus {row.bus.name} deleted by the driver: "
                 f"{_fmt(row.km)} km", before=before, after=None, actor=driver_user)
    _announce("odometer_deleted", row, driver_user)
    db.session.delete(row)
    db.session.flush()


def correct(row: OdometerReading, km, reason: str, actor) -> OdometerReading:
    reason = (reason or "").strip()
    if not reason:
        raise OdometerError(_("Give a reason for the correction"))
    from .sessions import SessionLocked, ensure_date_writable
    try:
        ensure_date_writable(row.day)
    except SessionLocked as exc:
        raise OdometerError(str(exc)) from exc
    km = parse_km(km)
    before = audit.snapshot(row, ["km"])
    row.km, row.corrected_by_id, row.correction_reason = km, actor.id, reason[:255]
    audit.record("update", row, f"Odometer {row.kind} of {row.day} corrected to {km} km: {reason}"[:255],
                 before=before, after={"km": str(km)}, actor=actor)
    db.session.flush()
    _announce("odometer_edited", row, actor, old_km=before["km"], reason=reason)
    return row


def office_add(actor, bus: Bus, day, kind: str, km, reason: str, photo_upload=None) -> OdometerReading:
    """The office types in a reading the driver did not send (item 22). Same checks as a driver's reading: the
    same day's start and end in order (refused), a reading below the previous one flagged, not refused. The
    date may be any past day up to today, in a session open for changes; never in the future. Marked "Added by
    office" with who and why, audited, announced; km, flags and the daily summary follow from the readings."""
    from .sessions import SessionLocked, ensure_date_writable
    from .uploads import store_upload
    if kind not in KINDS:
        raise OdometerError(_("Choose start or end of day"))
    if isinstance(day, str):
        try:
            day = date.fromisoformat(day.strip())
        except ValueError:
            raise OdometerError(_("Choose the date of the reading"))
    if not isinstance(day, date):
        raise OdometerError(_("Choose the date of the reading"))
    if day > today():
        raise OdometerError(_("The date cannot be in the future."))
    reason = (reason or "").strip()
    if not reason:
        raise OdometerError(_("Give a reason for adding the reading"))
    try:
        ensure_date_writable(day)
    except SessionLocked as exc:
        raise OdometerError(str(exc)) from exc
    km = parse_km(km)
    if db.session.scalar(select(OdometerReading.id).where(OdometerReading.bus_id == bus.id, OdometerReading.day == day,
                                                          OdometerReading.kind == kind)):
        raise OdometerError(_("%(date)s already has a reading for the %(kind)s. Use Correct to change it.",
                              kind=kind_label(kind), date=_day(day)))
    check_order(bus.id, day, kind, km, office=True)
    has_photo = photo_upload is not None and getattr(photo_upload, "filename", "")
    photo = store_upload(photo_upload, "odometer", allow_pdf=False, user=actor) if has_photo else None
    row = OdometerReading(bus_id=bus.id, day=day, kind=kind, km=km, driver_id=bus.driver_id,
                          submitted_by_id=actor.id, added_by_id=actor.id, added_reason=reason[:255],
                          photo_file_id=photo.id if photo else None)
    db.session.add(row)
    db.session.flush()
    audit.record("create", row, f"Odometer {kind} of day {day} for bus {bus.name} added by the office: {km} km: "
                 f"{reason}"[:255], before=None, after=audit.snapshot(row, AUDIT_FIELDS + ["added_by_id"]), actor=actor)
    _announce("odometer_added", row, actor, reason=reason, office=True)
    return row


def kind_label(kind: str) -> str:
    return _("start of day") if kind == "start" else _("end of day")


def _day(d: date) -> str:
    from ..i18n import ldate
    return ldate(d, "%d %b")


@dataclass
class DayKm:
    bus_id: int
    day: date
    start: OdometerReading | None = None
    end: OdometerReading | None = None
    previous: OdometerReading | None = None  # the bus's last reading before this day's start
    km: Decimal | None = None  # run that day (end - start)
    gap_km: Decimal | None = None  # start - previous reading: > 0 ran without a reading, < 0 a wrong reading
    flags: list[str] = field(default_factory=list)  # ran_unrecorded | below_previous | end_below_start | no_start | no_end
    # (month view only) missing: no reading at all on a past day | waiting: today, nothing sent yet

    @property
    def gap_since(self) -> date | None:
        return self.previous.day if self.previous else None


def _order(r: OdometerReading):
    return (r.day, KINDS.index(r.kind))


def days(bus_id: int, start: date, end: date) -> list[DayKm]:
    """Every day from start to end that has a reading, oldest first, with km and flags."""
    rows = db.session.scalars(select(OdometerReading).where(OdometerReading.bus_id == bus_id,
                                                            OdometerReading.day <= end)).all()
    rows.sort(key=_order)
    out: dict[date, DayKm] = {}
    last = None
    for r in rows:
        d = out.get(r.day) or DayKm(bus_id, r.day)
        out[r.day] = d
        if r.kind == "start":
            d.start, d.previous = r, last
        else:
            d.end = r
            if d.start is None:
                d.previous = last
        last = r
    result = []
    for d in sorted(out.values(), key=lambda x: x.day):
        if d.day < start:
            continue
        if d.previous is not None and d.start is not None and d.start.km != d.previous.km:
            d.gap_km = d.start.km - d.previous.km
            d.flags.append("ran_unrecorded" if d.gap_km > 0 else "below_previous")
        elif d.previous is not None and d.start is None and d.end.km < d.previous.km:
            d.gap_km = d.end.km - d.previous.km  # no start that day: only a reading going backwards is certain
            d.flags.append("below_previous")
        if d.start and d.end:
            if d.end.km >= d.start.km:
                d.km = d.end.km - d.start.km
            else:
                d.flags.append("end_below_start")
        elif d.end:
            d.flags.append("no_start")
        elif d.start and d.day < today():
            d.flags.append("no_end")
        result.append(d)
    return result


def day_km(bus_id: int, day: date) -> DayKm:
    found = days(bus_id, day, day)
    return found[0] if found else DayKm(bus_id, day)


def flag_text(d: DayKm) -> list[str]:
    """Short English lines for the owner's message (the app screens use the translated labels)."""
    out = []
    if "ran_unrecorded" in d.flags:
        out.append(f"ran {_fmt(d.gap_km)} km without a reading since {d.gap_since:%d %b}")
    if "below_previous" in d.flags:
        out.append(f"start is {_fmt(-d.gap_km)} km below the reading of {d.gap_since:%d %b}: check")
    if "end_below_start" in d.flags:
        out.append("end reading below start: check")
    if "no_start" in d.flags:
        out.append("no start reading")
    if "no_end" in d.flags:
        out.append("no end reading")
    return out


def _fmt(v: Decimal) -> str:
    v = v.normalize()
    return f"{v:f}" if v == v.to_integral() else f"{v.quantize(Decimal('0.1')):f}"


def today_for_driver(bus_ids) -> dict[int, dict[str, OdometerReading]]:
    """{bus_id: {"start": reading, "end": reading}} for today (driver home)."""
    out = {b: {} for b in bus_ids}
    for r in db.session.scalars(select(OdometerReading).where(OdometerReading.bus_id.in_(list(bus_ids) or [-1]),
                                                              OdometerReading.day == today())):
        out[r.bus_id][r.kind] = r
    return out


# ---------------------------------------------------------------- office month view (item 22)

PROBLEM_FLAGS = ("missing", "ran_unrecorded", "below_previous", "end_below_start", "no_start", "no_end")


@dataclass
class BusMonth:
    """One bus's month on the office Odometer readings page: every day from the bus's first reading (or the
    month's first day) to the month's end or today, newest first; days with no reading at all included."""
    bus: Bus
    month: date
    rows: list[DayKm]
    km: Decimal
    days_run: int
    today: DayKm | None  # today's row when the month is the current one
    last: OdometerReading | None  # the bus's latest reading up to the end of the month
    missing_days: int
    open_days: int  # a past day with a start but no end, or an end but no start
    mismatches: int
    unrecorded_km: Decimal
    readings: list[dict]  # [{day, kind, km}] around the month, for the Add reading dialog's hints

    # The km rule, the same on this page, in the daily summary and in the owner's notifications: km run is the sum
    # of end minus start of each day with both readings. Km between two days (a start above the reading before it)
    # is not a day run: it is shown apart as "km without a reading" (unrecorded_km) and is not in km, days_run or
    # the average.

    @property
    def avg(self) -> Decimal | None:
        return (self.km / self.days_run).quantize(Decimal("1")) if self.days_run else None

    @property
    def problems(self) -> int:
        return self.missing_days + self.open_days + self.mismatches

    @property
    def latest(self) -> DayKm | None:
        """The day shown by default (item 23): today when the month is the current one (a reading or an open slot),
        otherwise the latest day with a reading. None when the month has no reading at all."""
        return next((r for r in self.rows if r.day == today() or r.start or r.end), None)

    @property
    def earlier(self) -> list[DayKm]:
        """The history behind "Show all days (N)": every day before the latest-day card (item 23), newest first, so
        no day shows twice."""
        latest = self.latest
        return [r for r in self.rows if latest is None or r.day < latest.day]

    @property
    def problem_days(self) -> int:
        """Earlier days the "Needs a look" filter of the history shows (the latest day's badges are on its card)."""
        return sum(1 for r in self.earlier if is_problem(r))


def is_problem(d: DayKm) -> bool:
    return any(f in PROBLEM_FLAGS for f in d.flags)


def month_of(bus: Bus, month: date) -> BusMonth:
    first_day = month.replace(day=1)
    month_end = (first_day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    t = today()
    end = min(month_end, t)
    found = {d.day: d for d in days(bus.id, first_day, end)} if end >= first_day else {}
    first_ever = db.session.scalar(select(OdometerReading.day).where(OdometerReading.bus_id == bus.id)
                                   .order_by(OdometerReading.day).limit(1))
    rows = []
    if first_ever is not None and end >= first_day:
        d = max(first_day, first_ever)
        while d <= end:
            row = found.get(d)
            if row is None:
                row = DayKm(bus.id, d)
                row.flags.append("waiting" if d == t else "missing")
            rows.append(row)
            d += timedelta(days=1)
    rows.reverse()
    last = db.session.scalar(select(OdometerReading).where(OdometerReading.bus_id == bus.id,
                                                           OdometerReading.day <= month_end)
                             .order_by(OdometerReading.day.desc(), OdometerReading.kind.asc()).limit(1))  # "end" < "start"
    near = db.session.scalars(select(OdometerReading).where(
        OdometerReading.bus_id == bus.id, OdometerReading.day >= first_day - timedelta(days=62),
        OdometerReading.day <= month_end + timedelta(days=62))).all()
    near.sort(key=_order)
    km_rows = [r for r in rows if r.km is not None]
    return BusMonth(
        bus=bus, month=first_day, rows=rows, km=sum((r.km for r in km_rows), Decimal(0)),
        days_run=sum(1 for r in km_rows if r.km > 0),
        today=next((r for r in rows if r.day == t), DayKm(bus.id, t)) if first_day <= t <= month_end else None,
        last=last,
        missing_days=sum(1 for r in rows if "missing" in r.flags),
        open_days=sum(1 for r in rows if "no_start" in r.flags or "no_end" in r.flags),
        mismatches=sum(1 for r in rows if {"ran_unrecorded", "below_previous", "end_below_start"} & set(r.flags)),
        unrecorded_km=sum((r.gap_km for r in rows if "ran_unrecorded" in r.flags), Decimal(0)),
        readings=[{"day": r.day.isoformat(), "label": _day(r.day), "kind": r.kind, "km": _fmt(r.km)} for r in near])
