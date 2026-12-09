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


def _announce(kind: str, row: OdometerReading, actor, old_km=None, reason=None) -> None:
    """Owner notification (services/notifications.py): driver, bus, reading, km run today once the end is in, and
    a start that does not match the previous reading."""
    from . import notifications
    from .fees import session_for_date
    params = {"driver": actor.name, "bus": row.bus.name, "reading": row.kind, "km": str(row.km)}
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


def check_order(bus_id: int, day: date, kind: str, km: Decimal) -> None:
    """Same-day order: end not below that day's start, start not above that day's end."""
    other = db.session.scalar(select(OdometerReading).where(
        OdometerReading.bus_id == bus_id, OdometerReading.day == day,
        OdometerReading.kind == ("end" if kind == "start" else "start")))
    if other is None:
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
