"""Daily odometer readings (item 10): the driver photographs the odometer and types the reading twice a day, at the
start and at the end of the day.

* Km run on a day = that day's end reading - its start reading.
* A day's start reading should equal the bus's previous reading (normally the previous day's end). When it is
  higher, the bus ran that many km with no reading taken ("ran without a reading"); when it is lower, one of the
  two readings is wrong. Both are flagged; neither changes the km run that day.
* An end reading lower than the start of the same day is flagged and gives no km.
A driver can send a reading again the same day (it replaces the first one); the office can correct a reading with a
reason. Every change is in the audit log."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from ..extensions import db
from ..i18n import _
from ..models import Bus, OdometerReading
from . import audit
from .fees import today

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
    if photo_upload is None or not getattr(photo_upload, "filename", ""):
        raise OdometerError(_("Add a photo of the odometer"))
    photo = store_upload(photo_upload, "odometer", allow_pdf=False, user=driver_user)
    row = db.session.scalar(select(OdometerReading).where(OdometerReading.bus_id == bus.id,
                                                          OdometerReading.day == day, OdometerReading.kind == kind))
    before = audit.snapshot(row, ["km"]) if row else None
    if row is None:
        row = OdometerReading(bus_id=bus.id, day=day, kind=kind)
        db.session.add(row)
    row.km, row.photo_file_id, row.client_key = km, photo.id, client_key
    row.driver_id, row.submitted_by_id = driver_user.driver_id, driver_user.id
    row.corrected_by_id = row.correction_reason = None
    db.session.flush()
    audit.record("update" if before else "create", row,
                 f"Odometer {kind} of day {day} for bus {bus.name}: {km} km" + (" (sent again)" if before else ""),
                 before=before, after={"km": str(km)}, actor=driver_user)
    return row


def correct(row: OdometerReading, km, reason: str, actor) -> OdometerReading:
    reason = (reason or "").strip()
    if not reason:
        raise OdometerError(_("Give a reason for the correction"))
    km = parse_km(km)
    before = audit.snapshot(row, ["km"])
    row.km, row.corrected_by_id, row.correction_reason = km, actor.id, reason[:255]
    audit.record("update", row, f"Odometer {row.kind} of {row.day} corrected to {km} km: {reason}"[:255],
                 before=before, after={"km": str(km)}, actor=actor)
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
