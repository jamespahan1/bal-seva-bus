"""Daily odometer readings (item 10): start and end of day per bus, km run = end - start, and a flag when a day's
start does not match the previous reading (the bus ran without a reading, or a reading is wrong)."""
from datetime import date
from decimal import Decimal

from balseva.models import AuditLog, OdometerReading
from balseva.services import daily_summary as ds, odometer as odo
from tests.conftest import login
from tests.test_fuel import jpeg

NOV = lambda d: date(2026, 11, d)  # noqa: E731  (TODAY in conftest is 15 Nov 2026)


def _add(db, bus, d, kind, km):
    db.session.add(OdometerReading(bus_id=bus.id, day=NOV(d), kind=kind, km=Decimal(km)))


def _post(client, kind, km, bus=None, day=None, key=None, photo=True):
    data = {"kind": kind, "km": km}
    if bus:
        data["bus_id"] = str(bus.id)
    if day:
        data["day"] = day
    if key:
        data["idempotency_key"] = key
    if photo:
        data["photo"] = (jpeg(), "odo.jpg")
    return client.post("/driver/odometer", data=data, content_type="multipart/form-data")


def test_driver_sends_start_and_end(world, client, db):
    login(client, "driver1")
    home = client.get("/driver/").get_data(as_text=True)
    assert "Odometer today" in home and "/driver/odometer?kind=start" in home
    assert _post(client, "start", "45,210").status_code == 302
    assert _post(client, "end", "45295.4", key="k1").status_code == 302
    assert _post(client, "end", "45295.4", key="k1").status_code == 302  # offline replay: same reading, no error
    d = odo.day_km(world["bus1"].id, NOV(15))
    assert (d.start.km, d.end.km, d.km, d.flags) == (Decimal("45210.000"), Decimal("45295.400"), Decimal("85.400"), [])
    assert d.start.photo_file_id and d.start.submitted_by_id == world["users"]["driver1"].id
    assert "85.4 km today" in client.get("/driver/").get_data(as_text=True)
    _post(client, "end", "45300")  # sent again the same day: replaces the first one
    assert odo.day_km(world["bus1"].id, NOV(15)).km == Decimal("90.000")
    assert db.session.query(OdometerReading).count() == 2
    assert db.session.query(AuditLog).filter(AuditLog.entity_type == "odometer_readings").count() == 3


def test_driver_validation_and_scope(world, client, db):
    login(client, "driver1")
    assert "Add a photo" in client.post("/driver/odometer", data={"kind": "start", "km": "100"}, follow_redirects=True,
                                        content_type="multipart/form-data").get_data(as_text=True)
    assert "Enter the odometer reading" in _post(client, "start", "abc").get_data(as_text=True)
    assert _post(client, "start", "100", bus=world["bus2"]).status_code == 403  # not this driver's bus
    _post(client, "start", "100", day="2026-11-14")  # sent late from offline: keeps the day it was taken
    _post(client, "end", "150", day="2026-10-01")  # too old or in the future: today
    assert {(r.day, r.kind) for r in db.session.query(OdometerReading)} == {(NOV(14), "start"), (NOV(15), "end")}
    assert db.session.query(OdometerReading).count() == 2


def test_km_and_mismatch_flags(world, db):
    bus = world["bus1"]
    _add(db, bus, 10, "start", 1000)
    _add(db, bus, 10, "end", 1050)
    _add(db, bus, 11, "start", 1050)  # matches the previous end
    _add(db, bus, 11, "end", 1100)
    _add(db, bus, 12, "start", 1112)  # 12 km run after the 11th's end without a reading
    _add(db, bus, 12, "end", 1160)
    _add(db, bus, 13, "start", 1150)  # lower than the previous end: a wrong reading
    _add(db, bus, 13, "end", 1140)  # end below start
    _add(db, bus, 14, "start", 1200)  # no end that day
    _add(db, bus, 15, "end", 1300)  # no start today
    db.session.commit()
    days = {d.day.day: d for d in odo.days(bus.id, NOV(1), NOV(15))}
    assert (days[10].km, days[10].flags) == (Decimal("50.000"), [])
    assert (days[11].km, days[11].flags) == (Decimal("50.000"), [])
    assert (days[12].km, days[12].flags, days[12].gap_km, days[12].gap_since) == \
        (Decimal("48.000"), ["ran_unrecorded"], Decimal("12.000"), NOV(11))
    assert days[13].km is None and days[13].flags == ["below_previous", "end_below_start"] and days[13].gap_km == -10
    assert days[14].flags == ["ran_unrecorded", "no_end"] and days[14].gap_since == NOV(13)
    assert days[15].flags == ["no_start"] and days[15].km is None  # 1300 after the 14th's start: not a flag by itself
    assert odo.flag_text(days[12]) == ["ran 12 km without a reading since 11 Nov"]
    assert odo.day_km(bus.id, NOV(9)).flags == [] and odo.day_km(bus.id, NOV(9)).km is None


def test_daily_summary_shows_km_and_flags(world, db):
    bus = world["bus1"]
    _add(db, bus, 14, "start", 500)
    _add(db, bus, 14, "end", 560)
    _add(db, bus, 15, "start", 575)
    db.session.commit()
    body = ds.push_body(ds.build(NOV(15)))
    assert "Bus A: Rs 0, km: no end reading yet ⚠ ran 15 km without a reading since 14 Nov" in body
    _add(db, bus, 15, "end", 640)
    db.session.commit()
    p = ds.params(ds.build(NOV(15)))
    assert "Bus A: Rs 0, no fuel, 65 km ⚠ ran 15 km without a reading since 14 Nov, km/l no reading" in p[4]
    assert "Bus A: Rs 0, 60 km" in ds.push_body(ds.build(NOV(14)))
    assert "\n" not in p[4]


def test_office_pages_and_correction(world, client, db):
    bus = world["bus1"]
    _add(db, bus, 14, "start", 500)
    _add(db, bus, 14, "end", 560)
    _add(db, bus, 15, "start", 575)
    db.session.commit()
    login(client, "accounts")  # read-only staff see readings but cannot correct
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    assert "Ran 15 km without a reading since 14 Nov" in page and "60 km in" in page and "Correct" not in page
    rep = client.get("/reports/daily-summary?date=2026-11-15").get_data(as_text=True)
    assert "no end reading yet" in rep and "Ran 15 km without a reading" in rep
    reading = db.session.query(OdometerReading).filter_by(day=NOV(15), kind="start").one()
    assert client.post(f"/fuel/odometer/{reading.id}", data={"km": "560", "reason": "typo"}).status_code == 403
    login(client, "office")
    r = client.post(f"/fuel/odometer/{reading.id}", data={"km": "560", "reason": ""}, follow_redirects=True)
    assert "Give a reason" in r.get_data(as_text=True)
    client.post(f"/fuel/odometer/{reading.id}", data={"km": "560", "reason": "driver typed 575"})
    assert odo.day_km(bus.id, NOV(15)).flags == []
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    assert "Corrected: driver typed 575" in page and "Ran 15 km" not in page
    login(client, "driver1")
    assert client.get("/fuel/odometer").status_code in (302, 403)
