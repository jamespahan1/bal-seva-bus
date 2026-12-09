"""Fuel entries: driver submission with OCR, admin approval (posts a fuel expense),
duplicate detection, odometer checks and mileage maths."""
from __future__ import annotations

from ..i18n import N_, _, ldate, ngettext, status_label
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import or_, select

from ..extensions import db
from ..models import Bus, FuelEntry, StoredFile, utcnow
from ..money import D, ZERO
from . import audit
from .fees import today
from .ocr import Extraction, get_provider
from .uploads import read_file, store_upload

FUEL_TYPES = ("Diesel", "Petrol", "CNG")
Q3 = Decimal("0.001")


class FuelError(ValueError):
    pass


def num(value, places=Q3) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        v = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise FuelError(_('Not a number: %(value)s', value=value))
    if v < 0:
        raise FuelError(_('Values cannot be negative'))
    return v.quantize(places)


# ---------------------------------------------------------------- submission

def start_submission(driver_user, bus: Bus, bill_upload, odometer_upload, client_key=None) -> FuelEntry:
    """Store both photos on one draft entry and run extraction. The driver reviews next.
    client_key makes an offline replay idempotent: the same key returns the same entry."""
    if client_key:
        existing = db.session.scalar(select(FuelEntry).where(FuelEntry.client_key == client_key))
        if existing is not None:
            return existing
    if bill_upload is None or odometer_upload is None:
        raise FuelError(_('Add both the fuel bill photo and the odometer photo'))
    bill = store_upload(bill_upload, "fuel_bill", allow_pdf=True, user=driver_user)
    odo = store_upload(odometer_upload, "odometer", allow_pdf=False, user=driver_user)
    entry = FuelEntry(bus_id=bus.id, driver_id=driver_user.driver_id, submitted_by_id=driver_user.id,
                      status="draft", bill_file_id=bill.id, odometer_file_id=odo.id, client_key=client_key)
    db.session.add(entry)
    db.session.flush()
    run_extraction(entry)
    audit.record("create", entry, f"Fuel draft #{entry.id} for bus {bus.name}", actor=driver_user)
    return entry


def run_extraction(entry: FuelEntry):
    provider = get_provider()
    bill_x = provider.extract(read_file(entry.bill_file), entry.bill_file.content_type, "bill")
    odo_x = provider.extract(read_file(entry.odometer_file), entry.odometer_file.content_type, "odometer")
    fields = {**bill_x.fields, **odo_x.fields}
    entry.ocr_provider = bill_x.provider
    entry.ocr_error = bill_x.error or odo_x.error
    entry.ocr_json = json.dumps(fields, sort_keys=True)
    # Prefill from extraction; the driver confirms or corrects every value before submitting.
    x = Extraction(fields=fields)
    for attr, key, conv in (("pump_name", "pump_name", str), ("bill_no", "bill_no", str),
                            ("litres", "litres", num), ("rate", "rate", num), ("amount", "amount", D),
                            ("odometer_km", "odometer_km", num)):
        raw = x.value(key)
        if raw:
            try:
                setattr(entry, attr, conv(raw) if conv is not str else raw.strip()[:120])
            except (FuelError, ValueError):
                pass
    ft = x.value("fuel_type").strip().title()
    entry.fuel_type = ft if ft in FUEL_TYPES else None
    try:
        entry.fill_date = date.fromisoformat(x.value("date")[:10]) if x.value("date") else None
    except ValueError:
        entry.fill_date = None


def ocr_fields(entry: FuelEntry) -> dict:
    return json.loads(entry.ocr_json) if entry.ocr_json else {}


def apply_values(entry: FuelEntry, form) -> None:
    """Validate and set the reviewed values (driver review or admin correction)."""
    try:
        entry.fill_date = date.fromisoformat(form.get("fill_date")) if form.get("fill_date") else None
    except ValueError:
        raise FuelError(_('Enter a valid date'))
    if entry.fill_date is None:
        raise FuelError(_('Enter the bill date'))
    if entry.fill_date > today():
        raise FuelError(_('The bill date cannot be in the future'))
    entry.pump_name = (form.get("pump_name") or "").strip()[:120] or None
    entry.bill_no = (form.get("bill_no") or "").strip()[:60] or None
    ft = (form.get("fuel_type") or "").strip()
    entry.fuel_type = ft if ft in FUEL_TYPES else None
    entry.litres = num(form.get("litres"))
    entry.rate = num(form.get("rate"))
    amount = form.get("amount")
    entry.amount = D(amount) if amount not in (None, "") else None
    entry.odometer_km = num(form.get("odometer_km"), Decimal("0.1"))
    ft_raw = form.get("full_tank")
    entry.full_tank = True if ft_raw in ("yes", "1", "on", "true") else False if ft_raw in ("no", "0", "false") else None
    if not entry.litres or entry.litres <= 0:
        raise FuelError(_('Enter the litres filled'))
    if not entry.amount or entry.amount <= 0:
        raise FuelError(_('Enter the bill amount'))
    if entry.odometer_km is None:
        raise FuelError(_('Enter the odometer reading'))
    if entry.full_tank is None:
        raise FuelError(_('Say whether the tank was filled full'))


def submit(entry: FuelEntry, driver_user, form) -> FuelEntry:
    if entry.status != "draft" or entry.submitted_by_id != driver_user.id:
        raise FuelError(_('This entry cannot be changed any more'))
    apply_values(entry, form)
    entry.driver_notes = (form.get("notes") or "").strip() or None
    entry.status = "pending"
    from . import notifications
    notifications.emit("fuel_submitted", {"driver": driver_user.name, "bus": entry.bus.name, "litres": str(entry.litres),
                                          "amount": str(entry.amount)},
                       f"/fuel/{entry.id}", actor=driver_user, bus_id=entry.bus_id, entity=entry, waiting=True)
    audit.record("update", entry, f"Fuel entry #{entry.id} submitted for approval", actor=driver_user,
                 after=audit.snapshot(entry, ["fill_date", "litres", "amount", "odometer_km", "full_tank", "bill_no"]))
    return entry


# ---------------------------------------------------------------- checks

def previous_reading(entry: FuelEntry) -> FuelEntry | None:
    """Latest approved entry of the same bus before this one (by date, then odometer)."""
    q = select(FuelEntry).where(FuelEntry.bus_id == entry.bus_id, FuelEntry.status == "approved",
                                FuelEntry.id != (entry.id or 0), FuelEntry.odometer_km.is_not(None),
                                FuelEntry.fill_date <= entry.fill_date)
    rows = db.session.scalars(q).all()
    return max(rows, key=lambda e: (e.fill_date, e.odometer_km, e.id)) if rows else None


def warnings(entry: FuelEntry) -> dict:
    """Problems the approver must look at: odometer going backwards, duplicate bills."""
    out = {}
    prev = previous_reading(entry) if entry.fill_date and entry.odometer_km is not None else None
    if prev is not None and entry.odometer_km < prev.odometer_km:
        out["odometer"] = _("Odometer %(km)s km is lower than the previous approved reading %(prev)s km on %(date)s",
                            km=entry.odometer_km, prev=prev.odometer_km, date=ldate(prev.fill_date))
    dups = duplicates(entry)
    if dups:
        out["duplicate"] = ngettext("Possible duplicate of fuel entry %(entries)s", "Possible duplicate of fuel entries %(entries)s",
                                    len(dups), entries=", ".join(f"#{d.id} ({status_label(d.status)})" for d in dups))
    return out


def duplicates(entry: FuelEntry) -> list[FuelEntry]:
    conds = []
    if entry.bill_no and entry.fill_date:
        conds.append((FuelEntry.bus_id == entry.bus_id) & (FuelEntry.bill_no == entry.bill_no)
                     & (FuelEntry.fill_date == entry.fill_date))
    if entry.bill_file is not None:
        same = select(StoredFile.id).where(StoredFile.sha256 == entry.bill_file.sha256)
        conds.append(FuelEntry.bill_file_id.in_(same))
    if not conds:
        return []
    return db.session.scalars(select(FuelEntry).where(or_(*conds), FuelEntry.id != entry.id,
                                                      FuelEntry.status.in_(("pending", "approved")))).all()


# ---------------------------------------------------------------- approval

def approve(entry: FuelEntry, actor, form, paid_from) -> FuelEntry:
    from .expenses import create_fuel_expense
    if entry.status != "pending":
        raise FuelError(_('Only pending entries can be approved'))
    from .sessions import SessionLocked, ensure_date_writable
    try:
        ensure_date_writable(entry.fill_date if form is None or not form.get("fill_date") else
                             date.fromisoformat(form.get("fill_date")))
    except SessionLocked as exc:
        raise FuelError(str(exc)) from exc
    except ValueError:
        pass
    before = audit.snapshot(entry, ["fill_date", "litres", "rate", "amount", "odometer_km", "full_tank", "bill_no"])
    apply_values(entry, form)
    w = warnings(entry)
    if "odometer" in w:
        reason = (form.get("odometer_override_reason") or "").strip()
        if not reason:
            raise FuelError(_("%(problem)s. Give a reason (e.g. meter replaced) to approve anyway.", problem=w["odometer"]))
        entry.odometer_override_reason = reason[:255]
    if "duplicate" in w:
        reason = (form.get("duplicate_override_reason") or "").strip()
        if not reason:
            raise FuelError(_("%(problem)s. Give a reason to approve anyway.", problem=w["duplicate"]))
        entry.duplicate_override_reason = reason[:255]
    entry.status = "approved"
    entry.reviewed_by_id = actor.id
    entry.reviewed_at = utcnow()
    db.session.flush()
    create_fuel_expense(entry, actor, paid_from)
    after = audit.snapshot(entry, list(before))
    if entry.submitted_by is not None:
        from . import push
        push.notify_users([entry.submitted_by], N_("Fuel entry approved"), f"{entry.fill_date:%d %b}: Rs {entry.amount}",
                          "/driver/fuel")
    audit.record("approve", entry, f"Fuel entry #{entry.id} approved" + (" (corrected)" if before != after else ""),
                 before=before, after=after, actor=actor)
    return entry


def reject(entry: FuelEntry, actor, reason: str):
    if entry.status != "pending":
        raise FuelError(_('Only pending entries can be rejected'))
    if not (reason or "").strip():
        raise FuelError(_('A reason is required to reject'))
    entry.status = "rejected"
    entry.reject_reason = reason.strip()[:255]
    entry.reviewed_by_id = actor.id
    entry.reviewed_at = utcnow()
    audit.record("reject", entry, f"Fuel entry #{entry.id} rejected: {reason}"[:255], actor=actor)
    if entry.submitted_by is not None:
        from . import push
        push.notify_users([entry.submitted_by], N_("Fuel entry rejected"), reason[:120], "/driver/fuel")


# ---------------------------------------------------------------- mileage

@dataclass
class MileageRow:
    entry: FuelEntry
    distance: Decimal | None = None  # km since the previous approved entry
    segment_litres: Decimal | None = None  # full-tank-to-full-tank
    segment_km: Decimal | None = None
    mileage: Decimal | None = None  # km per litre, only on a full-tank row closing a segment
    cost_per_km: Decimal | None = None
    note: str = ""


@dataclass
class MonthRow:
    month: date
    fills: int = 0
    litres: Decimal = ZERO
    spend: Decimal = ZERO
    km: Decimal = ZERO

    @property
    def kmpl(self):
        return (self.km / self.litres).quantize(Decimal("0.01")) if self.litres and self.km else None

    @property
    def cost_per_km(self):
        return (self.spend / self.km).quantize(Decimal("0.01")) if self.km else None


@dataclass
class BusMileage:
    bus: Bus
    rows: list[MileageRow] = field(default_factory=list)
    months: list[MonthRow] = field(default_factory=list)

    @property
    def totals(self):
        segs = [r for r in self.rows if r.mileage is not None]
        km = sum((r.segment_km for r in segs), ZERO)
        litres = sum((r.segment_litres for r in segs), ZERO)
        return {"litres": sum((r.entry.litres or ZERO for r in self.rows), ZERO),
                "spend": sum((r.entry.amount or ZERO for r in self.rows), ZERO),
                "kmpl": (km / litres).quantize(Decimal("0.01")) if litres else None}


def compute_mileage(entries: list[FuelEntry]) -> list[MileageRow]:
    """Entries of one bus. Mileage is full-tank to full-tank: at each full-tank fill, litres =
    every fill after the previous full tank up to and including this one, km = difference of the
    two full-tank odometer readings. A reading lower than the previous one breaks the chain
    (meter replaced / wrong entry), so no mileage is computed across it."""
    entries = sorted(entries, key=lambda e: (e.fill_date or date.min, e.odometer_km or 0, e.id))
    rows = [MileageRow(e) for e in entries]
    anchor = None  # index of the last full-tank fill in the current chain
    litres_since = ZERO
    amount_since = ZERO
    prev = None
    for i, row in enumerate(rows):
        e = row.entry
        if e.odometer_km is None:
            row.note = "no odometer reading"
            litres_since += e.litres or ZERO
            amount_since += e.amount or ZERO
            continue
        if prev is not None:
            if e.odometer_km < prev.odometer_km:
                row.note = "odometer went back - mileage chain restarted"
                anchor, litres_since, amount_since = None, ZERO, ZERO
            else:
                row.distance = e.odometer_km - prev.odometer_km
        prev = e
        litres_since += e.litres or ZERO
        amount_since += e.amount or ZERO
        if e.full_tank:
            if anchor is not None and litres_since > 0:
                km = e.odometer_km - rows[anchor].entry.odometer_km
                row.segment_litres, row.segment_km = litres_since, km
                if km > 0:
                    row.mileage = (km / litres_since).quantize(Decimal("0.01"))
                    row.cost_per_km = (amount_since / km).quantize(Decimal("0.01"))
            elif anchor is None and not row.note:
                row.note = "first full tank - mileage starts from here"
            anchor, litres_since, amount_since = i, ZERO, ZERO
        elif e.full_tank is None:
            row.note = row.note or "full tank unknown"
    return rows


def bus_mileage(bus: Bus, start: date | None = None, end: date | None = None) -> BusMileage:
    q = select(FuelEntry).where(FuelEntry.bus_id == bus.id, FuelEntry.status == "approved")
    entries = db.session.scalars(q).all()
    rows = compute_mileage(entries)  # whole history, so segments that start before the period still work
    if start:
        rows = [r for r in rows if r.entry.fill_date and r.entry.fill_date >= start]
    if end:
        rows = [r for r in rows if r.entry.fill_date and r.entry.fill_date <= end]
    months = defaultdict(lambda: None)
    out = BusMileage(bus, rows)
    for r in rows:
        m = r.entry.fill_date.replace(day=1)
        if months[m] is None:
            months[m] = MonthRow(m)
        mr = months[m]
        mr.fills += 1
        mr.litres += r.entry.litres or ZERO
        mr.spend += r.entry.amount or ZERO
        mr.km += r.distance or ZERO
    out.months = [months[m] for m in sorted(months)]
    return out
