"""Daily odometer readings (item 10): start and end of day per bus, km run = end - start, and a flag when a day's
start does not match the previous reading (the bus ran without a reading, or a reading is wrong)."""
import re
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
    assert "Ran 15 km without a reading since 14 Nov" in page and "Km in November 2026" in page
    assert "data-odo-correct" not in page and "data-odo-add" not in page and 'id="odoAdd"' not in page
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


# --- Item 14: the driver fixes or deletes a wrong reading the same day (India time) -----------------------------

def _reading(db, bus, kind, d=15):
    return db.session.query(OdometerReading).filter_by(bus_id=bus.id, day=NOV(d), kind=kind).one_or_none()


def test_driver_edits_and_deletes_same_day(world, client, db):
    from balseva.models import AuditLog
    bus = world["bus1"]
    _add(db, bus, 14, "end", 1000)
    db.session.commit()
    login(client, "driver1")
    _post(client, "start", "1100")  # typo: 100 km too high, flagged as run without a reading
    start = _reading(db, bus, "start")
    old_photo = start.photo_file_id
    assert odo.day_km(bus.id, NOV(15)).flags == ["ran_unrecorded"]
    home = client.get("/driver/").get_data(as_text=True)
    assert f"/driver/odometer/{start.id}/edit" in home and f"/driver/odometer/{start.id}/delete" in home
    assert "Delete this reading?" in home
    assert client.get("/driver/odometer?kind=start&bus=%d" % bus.id).headers["Location"].endswith(
        f"/driver/odometer/{start.id}/edit")  # tapping a saved slot opens the fix screen
    page = client.get(f"/driver/odometer/{start.id}/edit").get_data(as_text=True)
    assert "Fix start of day reading" in page and 'value="1100"' in page
    r = client.post(f"/driver/odometer/{start.id}/edit", data={"km": "1000"}, content_type="multipart/form-data")
    assert r.status_code == 302
    db.session.refresh(start)
    assert start.km == Decimal("1000") and start.photo_file_id == old_photo and start.driver_edited_at
    assert odo.day_km(bus.id, NOV(15)).flags == []  # flags recomputed
    # a new photo alone is a change too
    client.post(f"/driver/odometer/{start.id}/edit", data={"km": "1000", "photo": (jpeg(), "o.jpg")},
                content_type="multipart/form-data")
    db.session.refresh(start)
    assert start.photo_file_id != old_photo
    assert "Change the reading or add a new photo" in client.post(
        f"/driver/odometer/{start.id}/edit", data={"km": "1000"}, follow_redirects=True,
        content_type="multipart/form-data").get_data(as_text=True)
    log = db.session.query(AuditLog).filter(AuditLog.entity_type == "odometer_readings",
                                            AuditLog.entity_id == str(start.id)).order_by(AuditLog.id).all()
    assert '"km": "1100.000"' in log[1].before and str(old_photo) in log[1].before
    assert log[1].actor_user_id == world["users"]["driver1"].id and "edited by the driver" in log[1].summary
    # same checks as a new reading: end not below start, start not above end
    _post(client, "end", "1080")
    end = _reading(db, bus, "end")
    assert "cannot be below today" in _post(client, "end", "990").get_data(as_text=True)
    assert "cannot be above today" in client.post(f"/driver/odometer/{start.id}/edit", data={"km": "1090"},
                                                  follow_redirects=True).get_data(as_text=True)
    assert "cannot be below today" in client.post(f"/driver/odometer/{end.id}/edit", data={"km": "999"},
                                                  follow_redirects=True).get_data(as_text=True)
    assert "Enter the odometer reading" in client.post(f"/driver/odometer/{end.id}/edit", data={"km": "x"},
                                                       follow_redirects=True).get_data(as_text=True)
    assert odo.day_km(bus.id, NOV(15)).km == Decimal("80")
    # delete: the start goes only after the end
    r = client.post(f"/driver/odometer/{start.id}/delete", follow_redirects=True).get_data(as_text=True)
    assert "Delete or fix the end of day reading first" in r and _reading(db, bus, "start") is not None
    client.post(f"/driver/odometer/{end.id}/delete")
    assert _reading(db, bus, "end") is None
    client.post(f"/driver/odometer/{start.id}/delete")
    assert _reading(db, bus, "start") is None
    deleted = db.session.query(AuditLog).filter(AuditLog.action == "delete",
                                                AuditLog.entity_type == "odometer_readings").all()
    assert len(deleted) == 2 and all('"photo_file_id"' in a.before for a in deleted)
    _post(client, "start", "1000")  # entered again
    assert odo.day_km(bus.id, NOV(15)).start.km == Decimal("1000")
    # the daily summary (built when sent) uses the readings as they are now
    assert "km: no end reading yet" in ds.push_body(ds.build(NOV(15)))


def test_next_day_both_refused(world, client, db, app):
    bus = world["bus1"]
    login(client, "driver1")
    _post(client, "start", "500")
    _post(client, "end", "560")
    start, end = _reading(db, bus, "start"), _reading(db, bus, "end")
    app.config["FIXED_TODAY"] = "2026-11-16"  # after midnight
    home = client.get("/driver/").get_data(as_text=True)
    assert f"/odometer/{end.id}/edit" not in home and f"/odometer/{end.id}/delete" not in home
    r = client.post(f"/driver/odometer/{end.id}/edit", data={"km": "570"}, follow_redirects=True)
    assert "only on the day it was taken" in r.get_data(as_text=True)
    r = client.post(f"/driver/odometer/{end.id}/delete", follow_redirects=True)
    assert "only on the day it was taken" in r.get_data(as_text=True)
    _post(client, "end", "570", day="2026-11-15")  # sent "again" for yesterday: refused too
    db.session.expire_all()
    assert (_reading(db, bus, "start").km, _reading(db, bus, "end").km) == (Decimal("500"), Decimal("560"))
    assert start.driver_edited_at is None


def test_other_driver_cannot_edit(world, client, db):
    from tests.conftest import make_user
    bus = world["bus1"]
    login(client, "driver1")
    _post(client, "start", "500")
    start = _reading(db, bus, "start")
    login(client, "driver2")  # another bus
    assert client.get(f"/driver/odometer/{start.id}/edit").status_code == 404
    assert client.post(f"/driver/odometer/{start.id}/edit", data={"km": "1"}).status_code == 404
    assert client.post(f"/driver/odometer/{start.id}/delete").status_code == 404
    make_user("relief", "driver", world["users"]["driver1"].driver)  # same bus, another login
    db.session.commit()
    login(client, "relief")
    assert f"/odometer/{start.id}/edit" not in client.get("/driver/").get_data(as_text=True)
    r = client.post(f"/driver/odometer/{start.id}/delete", follow_redirects=True)
    assert "only change readings you entered" in r.get_data(as_text=True)
    assert "only change readings you entered" in _post(client, "start", "600").get_data(as_text=True)
    login(client, "office")  # not a driver
    assert client.post(f"/driver/odometer/{start.id}/delete").status_code in (302, 403)
    db.session.expire_all()
    assert _reading(db, bus, "start").km == Decimal("500")


def test_office_edits_still_work_and_show_driver_mark(world, client, db):
    bus = world["bus1"]
    login(client, "driver1")
    _post(client, "start", "500")
    start = _reading(db, bus, "start")
    client.post(f"/driver/odometer/{start.id}/edit", data={"km": "510"})
    login(client, "office")
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    assert "Edited by driver" in page
    client.post(f"/fuel/odometer/{start.id}", data={"km": "505", "reason": "photo shows 505"})
    db.session.refresh(start)
    assert start.km == Decimal("505") and start.correction_reason == "photo shows 505"
    login(client, "driver1")  # once the office has corrected it, the driver cannot change it
    assert f"/odometer/{start.id}/edit" not in client.get("/driver/").get_data(as_text=True)
    r = client.post(f"/driver/odometer/{start.id}/edit", data={"km": "520"}, follow_redirects=True)
    assert "office has corrected" in r.get_data(as_text=True)
    db.session.refresh(start)
    assert start.km == Decimal("505")


def test_india_day(app, monkeypatch):
    from datetime import datetime as real
    app.config["FIXED_TODAY"] = None

    class Fake(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 11, 15, 19, 0, tzinfo=__import__("datetime").timezone.utc).astimezone(tz)
    monkeypatch.setattr(odo, "datetime", Fake)
    assert odo.today() == NOV(16)  # 19:00 UTC is 00:30 the next day in India


def test_photo_optional_add_and_edit(world, client, db):
    """Item 20: a reading saves with just the number; a photo is still accepted; bad files are still refused."""
    login(client, "driver1")
    r = _post(client, "start", "45000", photo=False)
    assert r.status_code == 302
    start = db.session.query(OdometerReading).one()
    assert start.km == Decimal("45000") and start.photo_file_id is None
    # an empty file part (the form sent with no photo chosen) is the same as no photo
    client.post("/driver/odometer", data={"kind": "end", "km": "45050", "photo": (b"", "")},
                content_type="multipart/form-data")
    end = db.session.query(OdometerReading).filter_by(kind="end").one()
    assert end.km == Decimal("45050") and end.photo_file_id is None
    assert odo.day_km(world["bus1"].id, NOV(15)).km == Decimal("50")
    # edit without a photo: the number alone
    page = client.get(f"/driver/odometer/{start.id}/edit").get_data(as_text=True)
    assert "No photo was saved with this reading." in page and 'capture="environment"' in page
    client.post(f"/driver/odometer/{start.id}/edit", data={"km": "45010"}, content_type="multipart/form-data")
    db.session.refresh(start)
    assert start.km == Decimal("45010") and start.photo_file_id is None
    # a photo added later on edit is accepted
    client.post(f"/driver/odometer/{start.id}/edit", data={"km": "45010", "photo": (jpeg(), "o.jpg")},
                content_type="multipart/form-data")
    db.session.refresh(start)
    assert start.photo_file_id
    # sent again without a photo: the earlier photo stays
    photo_id = start.photo_file_id
    _post(client, "start", "45005", photo=False)
    db.session.refresh(start)
    assert start.km == Decimal("45005") and start.photo_file_id == photo_id
    # bad file types are refused as before, on add and on edit, and nothing changes
    from io import BytesIO
    r = client.post(f"/driver/odometer/{end.id}/edit", data={"km": "45060", "photo": (BytesIO(b"not an image"), "x.jpg")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "not a supported image" in r.get_data(as_text=True)
    r = client.post(f"/driver/odometer/{end.id}/edit", data={"km": "45060", "photo": (BytesIO(b"%PDF-1.4 x"), "x.pdf")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "not a PDF" in r.get_data(as_text=True)
    db.session.refresh(end)
    assert end.km == Decimal("45050") and end.photo_file_id is None
    db.session.query(OdometerReading).filter_by(kind="end").delete()
    db.session.commit()
    r = client.post("/driver/odometer", data={"kind": "end", "km": "45070", "photo": (BytesIO(b"GIF89a....."), "x.gif")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "not a supported image" in r.get_data(as_text=True)
    assert db.session.query(OdometerReading).filter_by(kind="end").count() == 0


def test_office_list_marks_no_photo_and_summary(world, client, db):
    _add(db, world["bus1"], 14, "start", "100")
    _add(db, world["bus1"], 14, "end", "160")
    _add(db, world["bus1"], 15, "start", "170")
    db.session.commit()
    login(client, "office")
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    assert page.count("No photo") >= 3
    d = odo.day_km(world["bus1"].id, NOV(15))
    assert d.flags == ["ran_unrecorded"] and d.gap_km == Decimal("10")
    assert odo.day_km(world["bus1"].id, NOV(14)).km == Decimal("60")


def test_photo_pick_on_upload_forms(world, client, db):
    """Item 20: every phone photo field offers the camera and the gallery; only the gallery input has the name."""
    login(client, "driver1")
    for url, name in [("/driver/odometer?kind=start", "photo"), ("/driver/fuel/new", "bill_photo"),
                      ("/driver/fuel/new", "odometer_photo"), ("/driver/expenses/new", "bill_photo")]:
        page = client.get(url).get_data(as_text=True)
        assert "Take photo" in page and "Choose from gallery" in page, url
        assert f'name="{name}"' in page, url
        assert 'capture="environment" data-pp-camera' in page, url
    odo_page = client.get("/driver/odometer?kind=start").get_data(as_text=True)
    assert 'name="photo" accept="image/*" required' not in odo_page and "(optional)" in odo_page
    login(client, "root")
    for url, name in [("/expenses/new", "bill"), ("/service/new", "files"), ("/documents/new", "files")]:
        page = client.get(url).get_data(as_text=True)
        assert "Take photo" in page and "Choose from gallery" in page and f'name="{name}"' in page, url


# --- Item 22: the office page: summary, missing days, Correct dialog, readings added by the office -----------------

def _office_add(client, bus, day, kind, km, reason="driver forgot", photo=False, json=True):
    data = {"bus_id": str(bus.id), "day": day, "kind": kind, "km": km, "reason": reason}
    if photo:
        data["photo"] = (jpeg(), "odo.jpg")
    headers = {"Accept": "application/json"} if json else {}
    return client.post("/fuel/odometer/add", data=data, content_type="multipart/form-data", headers=headers)


def test_month_view_totals_and_missing_days(world, client, db):
    bus = world["bus1"]
    for d, s, e in ((9, 900, 950), (10, 950, 1010), (13, 1010, 1040)):  # 11th, 12th: no readings at all
        _add(db, bus, d, "start", s)
        _add(db, bus, d, "end", e)
    _add(db, bus, 14, "start", 1060)  # 20 km since the 13th's end without a reading; no end
    _add(db, bus, 15, "start", 1060)  # today: matches the 14th's start, waiting for the end
    db.session.commit()
    m = odo.month_of(bus, NOV(1))
    assert [r.day.day for r in m.rows] == [15, 14, 13, 12, 11, 10, 9]  # from the first reading, newest first
    assert m.km == Decimal("140") and m.days_run == 3 and m.avg == Decimal("47")
    assert (m.missing_days, m.open_days, m.mismatches, m.unrecorded_km) == (2, 1, 1, Decimal("20"))
    rows = {r.day.day: r for r in m.rows}
    assert rows[12].flags == rows[11].flags == ["missing"] and rows[15].flags == [] and rows[14].flags == ["ran_unrecorded", "no_end"]
    assert m.today.day == NOV(15) and m.last.day == NOV(15)
    assert odo.month_of(bus, date(2026, 10, 1)).rows == []  # before the bus's first reading: no empty rows
    login(client, "office")
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    assert 'id="odo-%d-2026-11-12"' % bus.id in page and "Missing" in page and "Needs a look" in page
    assert "2 days with no readings" in page and "Mismatch +20 km" in page and "1,010" in page
    assert 'data-day="2026-11-12" data-kind="start"' in page  # Add on the missing slot
    only = client.get("/fuel/odometer?month=2026-11&show=problems").get_data(as_text=True)
    assert 'data-filter="problems"' in only  # the history opens at the days that need a look
    assert re.search(r'id="odo-%d-2026-11-12" class="odo-row is-missing is-problem"' % bus.id, only)
    assert re.search(r'id="odo-%d-2026-11-13" class="odo-row"' % bus.id, only)  # hidden by the filter
    future = client.get("/fuel/odometer?month=2027-01").get_data(as_text=True)  # never past this month
    assert 'value="2026-11"' in future


def test_office_adds_start_end_and_past_day(world, client, db):
    from balseva.models import Notification
    bus = world["bus1"]
    _add(db, bus, 10, "start", 1000)
    _add(db, bus, 10, "end", 1050)
    _add(db, bus, 12, "start", 1100)
    db.session.commit()
    login(client, "office")
    r = _office_add(client, bus, "2026-11-11", "start", "1,050", photo=True)
    assert r.status_code == 200 and r.json["ok"] and r.json["url"].endswith("#odo-%d-2026-11-11" % bus.id)
    r = _office_add(client, bus, "2026-11-11", "end", "1100", reason="read from the fuel bill")
    assert r.json["ok"]
    d = odo.day_km(bus.id, NOV(11))
    assert d.km == Decimal("50") and d.flags == []
    assert d.start.added_by_id == world["users"]["admin"].id and d.start.photo_file_id
    assert d.end.added_reason == "read from the fuel bill" and d.end.photo_file_id is None
    assert odo.day_km(bus.id, NOV(12)).flags == ["no_end"]  # no mismatch any more: the 12th's start now matches the reading before
    logs = db.session.query(AuditLog).filter(AuditLog.entity_type == "odometer_readings", AuditLog.action == "create").all()
    assert len(logs) == 2 and all("added by the office" in l.summary for l in logs)
    db.session.commit()
    n = db.session.query(Notification).filter_by(kind="odometer_added").order_by(Notification.id).all()
    assert n and '"office": true' in n[-1].params
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    assert page.count("Added by office</span>") == 1  # both readings of the 11th: one badge for the day
    # today, without JS: a redirect to the row, and the daily summary counts it
    r = _office_add(client, bus, "2026-11-15", "start", "1150", json=False)
    assert r.status_code == 302 and "#odo-" in r.headers["Location"]
    assert odo.day_km(bus.id, NOV(15)).start.km == Decimal("1150")
    assert ds.build(NOV(11)) is not None


def test_office_add_refusals(world, client, db):
    bus = world["bus1"]
    _add(db, bus, 14, "start", 1000)
    _add(db, bus, 14, "end", 1050)
    db.session.commit()
    login(client, "office")
    r = _office_add(client, bus, "2026-11-16", "start", "1100")  # tomorrow
    assert r.status_code == 422 and "cannot be in the future" in r.json["error"]
    r = _office_add(client, bus, "2026-11-14", "start", "990")  # already there
    assert "14 Nov already has a reading for the start of day" in r.json["error"]
    _add(db, bus, 13, "start", 900)
    db.session.commit()
    r = _office_add(client, bus, "2026-11-13", "end", "890")  # end below that day's start
    assert "cannot be below the start reading of 13 Nov" in r.json["error"]
    r = _office_add(client, bus, "2026-11-13", "end", "950", reason=" ")
    assert "reason" in r.json["error"]
    assert "Enter the odometer reading" in _office_add(client, bus, "2026-11-12", "end", "abc").json["error"]
    _add(db, bus, 11, "end", 1200)
    db.session.commit()
    with __import__("pytest").raises(odo.OdometerError):
        odo.office_add(world["users"]["admin"], bus, NOV(11), "start", "1300", "x")  # start above that day's end
    # below the reading before is flagged, not refused (same rule as the driver)
    assert _office_add(client, bus, "2026-11-15", "start", "1000").json["ok"]
    assert "below_previous" in odo.day_km(bus.id, NOV(15)).flags
    assert db.session.query(OdometerReading).filter(OdometerReading.added_by_id.isnot(None)).count() == 1
    login(client, "accounts")
    assert _office_add(client, bus, "2026-11-12", "start", "999").status_code == 403


def test_correct_dialog_saves_and_audits(world, client, db):
    bus = world["bus1"]
    _add(db, bus, 14, "start", 500)
    _add(db, bus, 14, "end", 560)
    db.session.commit()
    reading = db.session.query(OdometerReading).filter_by(day=NOV(14), kind="end").one()
    login(client, "office")
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    assert 'id="odoCorrect"' in page and "data-odo-correct" in page and "Save correction" in page
    r = client.post(f"/fuel/odometer/{reading.id}", data={"km": "565", "reason": ""}, headers={"Accept": "application/json"})
    assert r.status_code == 422 and "Give a reason" in r.json["error"]
    r = client.post(f"/fuel/odometer/{reading.id}", data={"km": "565", "reason": "digit misread"},
                    headers={"Accept": "application/json"})
    assert r.json["ok"] and r.json["url"].endswith("#odo-%d-2026-11-14" % bus.id)
    db.session.refresh(reading)
    assert reading.km == Decimal("565") and reading.correction_reason == "digit misread"
    log = db.session.query(AuditLog).filter(AuditLog.entity_type == "odometer_readings",
                                            AuditLog.entity_id == str(reading.id)).order_by(AuditLog.id.desc()).first()
    assert "corrected to 565" in log.summary and "560" in (log.before or "")
    assert odo.month_of(bus, NOV(1)).km == Decimal("65")


# --- Item 23: the latest day by default, the month's history on demand --------------------------------------------

def test_latest_day_and_history_on_demand(world, client, db):
    bus, bus2 = world["bus1"], world["bus2"]
    for d, s, e in ((12, 1000, 1040), (13, 1040, 1090)):
        _add(db, bus, d, "start", s)
        _add(db, bus, d, "end", e)
    _add(db, bus2, 13, "start", 500)
    _add(db, bus2, 13, "end", 560)
    _add(db, bus2, 15, "start", 560)  # today
    db.session.commit()
    m = odo.month_of(bus, NOV(1))
    assert m.latest.day == NOV(15) and m.latest.start is None  # this month: today, even before the first reading
    assert m.problem_days == 1  # the 14th: no readings at all
    assert odo.month_of(bus2, NOV(1)).latest.start.km == Decimal("560")
    # a past month: the latest day with a reading
    assert odo.month_of(bus, date(2026, 10, 1)).latest is None
    login(client, "office")
    page = client.get("/fuel/odometer?month=2026-11").get_data(as_text=True)
    sec = page[page.index('id="odo-bus-%d"' % bus.id):page.index('id="odo-bus-%d"' % bus2.id)]
    assert 'id="odo-latest-%d" data-day="2026-11-15"' % bus.id in sec and ">Today<" in sec
    assert "Last reading: 1,090 km" in sec  # nothing in yet today: the last reading, labelled
    assert "Show earlier days (3)" in sec and 'data-odo-toggle aria-controls="odoH%d"' % bus.id in sec
    assert re.search(r'id="odoH%d" data-filter="all"[^>]* hidden>' % bus.id, sec)  # history closed by default
    assert "Average 45 km a day" in sec and "Average per day" not in sec
    opened = client.get("/fuel/odometer?month=2026-11&show=all").get_data(as_text=True)
    assert not re.search(r'id="odoH%d"[^>]* hidden>' % bus.id, opened) and "Hide history" in opened
    assert odo.month_of(bus, NOV(1)).last.kind == "end"  # the day's end, not its start


def test_history_never_repeats_the_latest_day(world, client, db):
    """Live report: with the history open, today showed on its card and again as the first history row."""
    bus = world["bus1"]
    _add(db, bus, 13, "start", 1000)
    _add(db, bus, 13, "end", 1050)
    _add(db, bus, 15, "start", 1080)  # today: 30 km above the 13th's end, a problem day itself
    db.session.commit()
    m = odo.month_of(bus, NOV(1))
    assert m.latest.day == NOV(15) and [r.day.day for r in m.earlier] == [14, 13]
    assert m.problem_days == 1  # the 14th only: today's mismatch is shown by the badges on its card
    login(client, "office")
    page = client.get("/fuel/odometer?month=2026-11&bus=%d" % bus.id).get_data(as_text=True)
    assert 'id="odo-%d-2026-11-15"' % bus.id not in page  # not in the history
    assert 'id="odo-latest-%d" data-day="2026-11-15"' % bus.id in page and "Mismatch +30 km" in page
    assert "Show earlier days (2)" in page and "Earlier days" in page
    assert page.count('class="odo-row') == 2  # the count matches what opens
    assert 'data-odo-filter-btn="problems"' in page and '<span class="odo-count">1</span>' in page
    # only the latest day needs a look: no empty filtered history to open
    _add(db, bus, 14, "start", 1050)
    _add(db, bus, 14, "end", 1050)
    db.session.commit()
    page = client.get("/fuel/odometer?month=2026-11&bus=%d" % bus.id).get_data(as_text=True)
    assert "Needs a look" in page and "Show only these days" not in page and 'data-odo-filter-btn' not in page


def test_km_rule_month_summary_and_notification(world, client, db):
    """Km run = end minus start of each day. Km between days (a start above the reading before) is shown apart and
    is not a day run, in the month box, the average, the daily summary and the owner's notification alike."""
    from balseva.models import Notification
    from balseva.services import notifications
    bus = world["bus1"]
    _add(db, bus, 14, "start", 39467)  # no end
    _add(db, bus, 15, "start", 39513)  # 46 km later, nothing recorded in between
    db.session.commit()
    m = odo.month_of(bus, NOV(1))
    assert (m.km, m.days_run, m.avg, m.unrecorded_km) == (Decimal(0), 0, None, Decimal(46))
    login(client, "office")
    page = client.get("/fuel/odometer?month=2026-11&bus=%d" % bus.id).get_data(as_text=True)
    assert "0 days run" in page and "+46 km without a reading, not counted" in page and "Average" not in page
    assert ds.km_text(next(b for b in ds.build(NOV(14)).buses if b.bus_id == bus.id)) == "km unknown ⚠ no end reading"
    today = ds.km_text(next(b for b in ds.build(NOV(15)).buses if b.bus_id == bus.id))
    assert today.startswith("km: no end reading yet") and "ran 46 km without a reading" in today
    # the office fills in the 14th's end: a recorded day of 46 km, nothing unrecorded any more
    assert _office_add(client, bus, "2026-11-14", "end", "39513").json["ok"]
    m = odo.month_of(bus, NOV(1))
    assert (m.km, m.days_run, m.avg, m.unrecorded_km) == (Decimal(46), 1, Decimal(46), Decimal(0))
    page = client.get("/fuel/odometer?month=2026-11&bus=%d" % bus.id).get_data(as_text=True)
    assert "1 day run" in page and "Average 46 km a day" in page and "without a reading, not counted" not in page
    assert ds.km_text(next(b for b in ds.build(NOV(14)).buses if b.bus_id == bus.id)) == "46 km"
    db.session.commit()
    n = db.session.query(Notification).filter_by(kind="odometer_added").order_by(Notification.id.desc()).first()
    title, body = notifications.text(n)
    assert "46 km run on 14 Nov" in body and "km today" not in body
